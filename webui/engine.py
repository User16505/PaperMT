"""Lifetime and request management for the local Windows OCR worker."""

import atexit
import ctypes as ct
from ctypes import wintypes as wt
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import psutil


ROOT = Path(__file__).resolve().parent
PYTHON = ROOT.parent / ".venv" / "Scripts" / "python.exe"
if not PYTHON.exists():
    PYTHON = Path(sys.executable)
DATA = Path(os.environ.get("PADDLE_WORKBENCH_DATA", ROOT / "data")).resolve()
LOG = DATA / "logs" / "engine.log"


class _BasicLimits(ct.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ct.c_longlong),
        ("PerJobUserTimeLimit", ct.c_longlong),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ct.c_size_t),
        ("MaximumWorkingSetSize", ct.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ct.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]


class _Limits(ct.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ct.c_ulonglong * 6),
        ("MemoryLimitsAndPeaks", ct.c_size_t * 4),
    ]


_kernel = ct.WinDLL("kernel32", use_last_error=True)
_kernel.CreateJobObjectW.argtypes = [wt.LPVOID, wt.LPCWSTR]
_kernel.CreateJobObjectW.restype = wt.HANDLE
_kernel.SetInformationJobObject.argtypes = [wt.HANDLE, ct.c_int, wt.LPVOID, wt.DWORD]
_kernel.SetInformationJobObject.restype = wt.BOOL
_kernel.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
_kernel.AssignProcessToJobObject.restype = wt.BOOL
_kernel.CloseHandle.argtypes = [wt.HANDLE]
_kernel.CloseHandle.restype = wt.BOOL


class OwnedProcess:
    """The host owns the only job handle. All descendants die on close."""

    def __init__(self, command, **options):
        self.process = None
        self.job = _kernel.CreateJobObjectW(None, None)
        if not self.job:
            raise ct.WinError(ct.get_last_error())
        try:
            limits = _Limits()
            limits.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
            if not _kernel.SetInformationJobObject(
                self.job, 9, ct.byref(limits), ct.sizeof(limits)
            ):
                raise ct.WinError(ct.get_last_error())
            # Start suspended so even the venv redirector's first child is
            # guaranteed to be part of the same private job.
            self.process = subprocess.Popen(
                command, creationflags=subprocess.CREATE_NO_WINDOW | 0x4, **options
            )
            if not _kernel.AssignProcessToJobObject(self.job, int(self.process._handle)):
                raise ct.WinError(ct.get_last_error())
            psutil.Process(self.process.pid).resume()
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.job:
            _kernel.CloseHandle(self.job)
            self.job = None
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=5)
            for pipe in (self.process.stdin, self.process.stdout, self.process.stderr):
                if pipe is not None:
                    pipe.close()


class _Session(OwnedProcess):
    def __init__(self):
        import edition, settings_store
        python = PYTHON
        if edition.NAME == "Workbench":
            config = settings_store.get()
            for key in ("ocr_python", "ocr_server", "ocr_model", "vision", "layout"):
                error = settings_store.verify(key, config[key])
                if error:
                    raise RuntimeError("请在设置 → 本地引擎配置" + settings_store.LABELS[key] + "。" + error)
            python = Path(config["ocr_python"])
        self.ready = False
        self.expired = False
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("wb") as log:
            super().__init__(
                [str(python), "-I", "-B", "-X", "utf8", "-u", str(ROOT / "ocr_worker.py")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, cwd=ROOT,
            )


class Engine:
    """Serial page requests, with immediate cancellation from another thread."""

    def __init__(self):
        self._session = None
        self._lock = threading.Lock()
        self._serial = threading.Lock()
        atexit.register(self.stop)

    @property
    def ready(self):
        with self._lock:
            s = self._session
            return bool(s and s.ready and s.process.poll() is None)

    def _close(self, expected=None, *, expired=False):
        with self._lock:
            if self._session and (expected is None or expected is self._session):
                old, self._session = self._session, None
                old.expired = expired
                old.close()

    def stop(self):
        self._close()

    def _reply(self, s, timeout, path=None):
        timer = threading.Timer(timeout, self._close, args=(s,), kwargs={"expired": True})
        timer.daemon = True
        timer.start()
        try:
            if path is not None:
                s.process.stdin.write(json.dumps(path).encode("ascii") + b"\n")
                s.process.stdin.flush()
            line = s.process.stdout.readline()
            if not line:
                raise EOFError
            response = json.loads(line)
            if "error" in response:
                raise RuntimeError(response["error"])
            return response
        except (EOFError, OSError, ValueError) as exc:
            if s.expired:
                raise RuntimeError(f"识别引擎超时，请检查 {LOG}") from exc
            if self._session is not s:
                raise RuntimeError("识别已取消") from exc
            raise RuntimeError(f"识别进程异常退出，请检查 {LOG}") from exc
        finally:
            timer.cancel()

    def start(self):
        with self._serial:
            if self.ready:
                return
            self._close()
            with self._lock:
                s = self._session = _Session()
            try:
                response = self._reply(s, 180)
                with self._lock:
                    if s is not self._session or not response.get("ready"):
                        raise RuntimeError("识别引擎启动已取消")
                    s.ready = True
            except BaseException:
                self._close(s)
                raise

    def predict(
        self,
        image_path: Path,
        *,
        metrics=None,
        edge_filters: list[dict] | None = None,
        edge_blocks_out: list[dict] | None = None,
        boundary_out: dict | None = None,
    ) -> str:
        path = Path(image_path).resolve(strict=True)
        if not path.is_file() or path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
            raise ValueError("请传入单页 PNG 或 JPEG 图片")
        with self._serial:
            with self._lock:
                s = self._session
                if not s or not s.ready:
                    raise RuntimeError("识别引擎尚未启动或已停止")
            try:
                import settings_store
                req = {"path": str(path),
                       "formula_image_fallback": settings_store.get()["formula_image_fallback"]}
                if edge_filters:
                    req["edge_filters"] = edge_filters
                response = self._reply(s, 1800, req)
                if boundary_out is not None and isinstance(response.get("boundary"), dict):
                    boundary_out.update(response["boundary"])
                if edge_blocks_out is not None and isinstance(response.get("edge_blocks"), list):
                    edge_blocks_out.extend(response["edge_blocks"])
                if metrics is not None:
                    report = response.get("timing", {})
                    if hasattr(metrics, "ocr_report"):
                        metrics.ocr_report(report)
                    else:
                        for key in ("layout", "formula", "table"):
                            if report.get(key) is not None:
                                metrics.add(key, report[key])
                return response["markdown"]
            except BaseException:
                self._close(s)
                raise
