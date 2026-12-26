"""Own the loopback Hy-MT3 worker for the lifetime of the local workbench."""
from __future__ import annotations

import atexit
import http.client
import json
import logging
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

from engine import OwnedProcess
import settings_store
import edition

SERVER = Path(settings_store.get()["translation_server"])
WEIGHTS = Path(settings_store.get()["translation_model"])
MODEL = edition.MODEL
HOST, PORT = "127.0.0.1", 8119
CONTEXT, SLEEP_SECONDS = 8192, 600
logger = logging.getLogger("uvicorn.error")


class TranslationError(Exception):
    pass


class TranslationCancelled(TranslationError):
    pass


def _inspect(*, retry=True):
    """Check identity before sending text, without a slow Windows connect to an empty port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as test:
        test.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            test.bind((HOST, PORT))
        except OSError:
            pass
        else:
            return "absent"
    conn = http.client.HTTPConnection(HOST, PORT, timeout=4)
    try:
        conn.request("GET", "/props")
        with conn.getresponse() as response:
            if response.status == 503:
                return "loading"
            if response.status != 200:
                raise TranslationError("本机 8119 端口已被其他服务占用。")
            data = json.loads(response.read(2_000_000))
            if (not isinstance(data, dict) or data.get("model_alias") != MODEL or
                    data.get("default_generation_settings", {}).get("n_ctx") != CONTEXT):
                raise TranslationError("8119 上的模型或上下文与 Hy-MT3 8K 配置不符。")
            return "sleeping" if data.get("is_sleeping") else "ready"
    except ConnectionRefusedError:
        return "absent"
    except (ConnectionResetError, http.client.RemoteDisconnected) as exc:
        # The previous console can close between connect() and the first byte.
        if retry:
            conn.close()
            time.sleep(0.25)
            return _inspect(retry=False)
        raise TranslationError("本机翻译服务正在重启，请稍后重试。") from exc
    except (OSError, http.client.HTTPException, ValueError, AttributeError) as exc:
        raise TranslationError("暂时无法核对本机翻译服务，请稍后重试。") from exc
    finally:
        conn.close()


def _spawn():
    if not SERVER.is_file() or not WEIGHTS.is_file():
        raise TranslationError("未找到本机 Hy-MT3 模型或对应推理程序。")
    command = [
        str(SERVER), "-m", str(WEIGHTS), "--alias", MODEL,
        "--host", HOST, "--port", str(PORT), "--ctx-size", str(CONTEXT),
        "--parallel", "1", *edition.arguments(settings_store.get().get("translation_backend",edition.TRANSLATION)), "--threads", "4",
        "--threads-batch", "16", "--cache-type-k", "q4_0", "--cache-type-v", "q4_0",
        "--flash-attn", "on", "--temp", "0", "--offline",
        "--sleep-idle-seconds", str(SLEEP_SECONDS),
    ]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("LLAMA_")}
    try:
        return OwnedProcess(command, cwd=SERVER.parent, env=env,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    except OSError as exc:
        raise TranslationError("工作台无法启动本机翻译模型，请检查本版本的推理环境。") from exc


class TranslationService:
    def __init__(self):
        self._lock = threading.Lock()
        self._closing = threading.Event()
        self._child = None
        self._starting = False
        self._worker = None

    def _owned(self):
        child = self._child
        return child is not None and child.process.poll() is None

    def _release(self):
        if self._child is not None:
            child, self._child = self._child, None
            child.close()

    def _check(self, cancel):
        if self._closing.is_set() or (cancel is not None and cancel.is_set()):
            raise TranslationCancelled("翻译已取消")

    def ensure(self, cancel=None, *, verify=False):
        """Serialize process startup only. Waiting for inference never holds this lock."""
        self._check(cancel)
        while not self._lock.acquire(timeout=0.15):
            self._check(cancel)
        try:
            self._check(cancel)
            if self._owned() and not verify:
                return
            if not self._owned():
                self._release()
            state = _inspect()
            if state in ("ready", "sleeping"):
                return
            self._starting = True
            started = None
            if state == "absent" and not self._owned():
                self._check(cancel)
                started = time.perf_counter()
                self._child = _spawn()
            deadline = time.monotonic() + 100
            while time.monotonic() < deadline:
                self._check(cancel)
                if self._child is not None and not self._owned():
                    raise TranslationError("Hy-MT3 启动失败，请检查本机可用显存和模型文件。")
                self._closing.wait(0.2)
                try:
                    if _inspect() in ("ready", "sleeping"):
                        return (started, time.perf_counter()-started) if started is not None else None
                except TranslationError as exc:
                    if not isinstance(exc.__cause__, (TimeoutError, ConnectionResetError)):
                        raise
            raise TranslationError("本机翻译模型加载超时，请稍后重试。")
        except BaseException:
            if self._starting:
                self._release()
            raise
        finally:
            self._starting = False
            self._lock.release()

    def start(self):
        if edition.NAME=="Workbench" and (not SERVER.is_file() or not WEIGHTS.is_file()):
            return
        def warm():
            try:
                self.ensure()
            except TranslationCancelled:
                pass
            except Exception:
                logger.exception("Hy-MT3 startup failed; will retry on translation")
        self._worker = threading.Thread(target=warm, daemon=True, name="hy-mt3-start")
        self._worker.start()

    def info(self):
        if self._starting:
            mode = "starting"
        else:
            state = _inspect()
            if state == "absent":
                if not SERVER.is_file() or not WEIGHTS.is_file():
                    raise TranslationError("请检查本机 Hy-MT3 模型和推理程序路径。")
                mode = "standby"
            elif state == "loading":
                mode = "starting"
            elif state == "sleeping":
                mode = "sleeping"
            else:
                mode = "managed" if self._owned() else "external"
        return {"model": MODEL, "context": CONTEXT, "mode": mode,
                "managed": self._owned(), "worker_port": PORT}

    def reconfigure(self, settings):
        global SERVER, WEIGHTS
        with self._lock:
            self._release()
            SERVER=Path(settings["translation_server"])
            WEIGHTS=Path(settings["translation_model"])
        self.start()

    def close(self):
        self._closing.set()
        with self._lock:
            self._release()
        if self._worker:
            self._worker.join(timeout=2)


service = TranslationService()
atexit.register(service.close)
