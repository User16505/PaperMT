"""Private line-oriented worker for PaddleOCR-VL and its paired llama-server."""

import base64
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
import traceback
import threading
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar


ROOT = Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import layout_postprocess
import settings_store
import edition
config = settings_store.get()
if config.get("postprocess"):
    os.environ["PADDLEX_DOC_POSTPROCESS_MODELS"] = config["postprocess"]
SERVER = Path(config["ocr_server"])
MODEL = Path(config["ocr_model"])
VISION = Path(config["vision"])
LAYOUT = Path(config["layout"])
HOST = "127.0.0.1"


def start_server():
    for required in (SERVER, MODEL, VISION, LAYOUT / "inference.pdiparams",
                     LAYOUT / "inference.json", LAYOUT / "inference.yml"):
        if not required.is_file():
            raise FileNotFoundError(f"找不到本地模型或程序 {required}")
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    key = secrets.token_hex(24)
    env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_")}
    env["LLAMA_API_KEY"] = key
    server = subprocess.Popen(
        [
            str(SERVER), "-m", str(MODEL), "--mmproj", str(VISION),
            "--alias", "PaddleOCR-VL-1.8-0.9B", "--host", HOST, "--port", str(port),
            "--ctx-size", "65536", "--parallel", "4", *edition.arguments(config.get("ocr_backend",edition.OCR), visual=True),
            "--threads", "16", "--threads-batch", "16", "--temp", "0",
            "--offline", "--no-webui",
        ],
        stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=sys.stderr,
        cwd=SERVER.parent, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return server, port, key


def create_pipeline(server, port, key):
    edition.setup_gpu()
    from page_merge import pin_model_bundle
    pin_model_bundle()
    os.environ.update(
        PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
        HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", TRANSFORMERS_OFFLINE="1",
        NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost",
    )
    # Windows asyncio also uses a transient loopback socket pair internally.
    def local_only(event, args):
        if event == "socket.connect" and args[1][0] not in (HOST, "::1"):
            raise OSError("离线模式仅允许回环连接")
        if event == "socket.getaddrinfo" and args[0] not in (HOST, "::1", "localhost"):
            raise OSError("离线模式不解析外部域名")

    sys.addaudithook(local_only)
    from paddleocr import PaddleOCRVL

    until = time.monotonic() + 100
    while time.monotonic() < until:
        if server.poll() is not None:
            raise RuntimeError("llama-server 启动失败，详见 data/logs/engine.log")
        conn = http.client.HTTPConnection(HOST, port, timeout=1)
        try:
            conn.request("GET", "/health", headers={"Authorization": "Bearer " + key})
            if conn.getresponse().status == 200:
                break
        except (OSError, http.client.HTTPException):
            pass
        finally:
            conn.close()
        time.sleep(0.2)
    else:
        raise RuntimeError("本机模型未能及时加载，请检查 data/logs/engine.log")
    return PaddleOCRVL(
        pipeline_version="v1.8", device=edition.LAYOUT, layout_detection_model_name="PP-DocLayoutV4",
        layout_detection_model_dir=str(LAYOUT), use_chart_recognition=False, use_seal_recognition=False,
        use_layout_deform=os.environ.get("PAPERMT_LAYOUT_DEFORM","0")=="1",
        vl_rec_backend="llama-cpp-server", vl_rec_server_url=f"http://{HOST}:{port}/v1",
        vl_rec_api_key=key, vl_rec_max_concurrency=4,
    )


def inline_images(markdown):
    text = markdown["markdown_texts"]
    for relative, image in (markdown.get("markdown_images") or {}).items():
        if relative and relative in text and image is not None:
            data = io.BytesIO()
            image.save(data, format="PNG")
            uri = "data:image/png;base64," + base64.b64encode(data.getvalue()).decode("ascii")
            text = text.replace(relative, uri)
    return text


def _busy(intervals):
    """Duration of the union of [start, end) intervals, including concurrent VL calls once."""
    end = total = 0.0
    for start, stop in sorted(intervals):
        total += max(0, stop - max(end, start))
        end = max(end, stop)
    return total


@contextmanager
def _override(obj, name, value):
    """Only instrument the worker's current instances, never the SDK or Paddle classes."""
    owned = name in vars(obj)
    previous = getattr(obj, name)
    setattr(obj, name, value)
    try:
        yield
    finally:
        if owned:
            setattr(obj, name, previous)
        else:
            delattr(obj, name)


def _fingerprint(messages):
    # Hash the encoded crop that Paddle has already prepared. Never retain an
    # image, the request/response text, API keys, or a document path in metrics.
    try:
        uri = messages[0]["content"][0]["image_url"]["url"]
        if uri.startswith("data:image/"):
            return hashlib.sha256(uri.encode("ascii")).hexdigest()[:16]
    except (IndexError, KeyError, TypeError, AttributeError, UnicodeError):
        pass
    return None


class _RegionMeter:
    """Correlate post-merge crops with each asynchronous llama.cpp completion.

    Predict() batches heterogeneous prompts and yields results in input order.
    Timing next() or dividing the batch duration would misattribute their cost.
    The OpenAI SDK is invoked *after* PaddleX acquires its concurrency slot.
    """
    def __init__(self, zero):
        self.zero = zero
        self.labels = {}
        self.rows = []
        self.pending = {}
        self.lock = threading.Lock()
        self.active = ContextVar("papermt_ocr_call", default=None)
        self.spans = {"body": [], "formula": [], "table": []}

    def install(self, stack, core):
        vl = getattr(core, "vl_rec_model", None)
        build = getattr(vl, "_doc_vlm_genai_build_request_specs", None)
        client = getattr(getattr(vl, "genai_client", None), "openai_client", None)
        completions = getattr(getattr(client, "chat", None), "completions", None)
        create = getattr(completions, "create", None)
        if not (callable(build) and callable(create)):
            return False

        # The core maps the final (cropped and possibly rotated) arrays to
        # semantic layout labels. Do not assume batch order equals reading order.
        collect = getattr(core, "_paddleocr_vl_collect_page_vlm_entries_core", None)
        if callable(collect):
            def annotated(page_idx, blocks_for_img, *args, **kwargs):
                result = collect(page_idx, blocks_for_img, *args, **kwargs)
                try:
                    for entry in result[0]:
                        idx, image = entry[1:3]
                        self.labels[id(image)] = (int(idx) + 1, str(blocks_for_img[idx]["label"]))
                except (TypeError, KeyError, IndexError, ValueError):
                    pass  # On other Paddle versions, use the actual request type.
                return result
            stack.enter_context(_override(core, "_paddleocr_vl_collect_page_vlm_entries_core", annotated))

        def specs(client, data, *args, **kwargs):
            result = build(client, data, *args, **kwargs)
            for item, spec in zip(data, result):
                image, messages = item["image"], spec[0]
                index, label = self.labels.get(id(image), (None, ""))
                query = item.get("query", "").lower()
                if query.startswith("formula") or label == "formula_number":
                    kind = "formula"
                elif query.startswith("table"):
                    kind = "table"
                else:
                    kind = "body"
                shape = getattr(image, "shape", ())
                row = dict(index=index, kind=kind, label=label or kind,
                           width=int(shape[1]) if len(shape) > 1 else None,
                           height=int(shape[0]) if len(shape) > 1 else None,
                           fingerprint=_fingerprint(messages), calls=0, retries=None,
                           start=None, wait=None, seconds=None, tokens=None, input_tokens=None,
                           generation=None, truncated=None)
                with self.lock:
                    self.rows.append(row)
                    self.pending[id(messages)] = (row, time.perf_counter())
            return result

        # Count actual transport attempts (including SDK retries). ContextVar
        # keeps concurrent requests distinct, even if the SDK copies messages.
        transport = getattr(client, "_client", None)
        send = getattr(transport, "send", None)
        if callable(send):
            async def attempt(*args, **kwargs):
                row = self.active.get()
                if row is not None:
                    row["calls"] += 1
                    row["retries"] = row["calls"] - 1
                return await send(*args, **kwargs)
            stack.enter_context(_override(transport, "send", attempt))

        async def timed(*args, **kwargs):
            with self.lock:
                item = self.pending.pop(id(kwargs.get("messages")), None)
            if item is None:
                return await create(*args, **kwargs)
            row, queued = item
            started = time.perf_counter()
            row["start"], row["wait"] = started - self.zero, started - queued
            token = self.active.set(row)
            try:
                result = await create(*args, **kwargs)
            finally:
                self.active.reset(token)
                finished = time.perf_counter()
                row["seconds"] = finished - started
                row["calls"] = max(1, row["calls"])
                self.spans[row["kind"]].append((started, finished))
            usage = getattr(result, "usage", None)
            row["tokens"] = getattr(usage, "completion_tokens", None)
            row["input_tokens"] = getattr(usage, "prompt_tokens", None)
            timings = getattr(result, "timings", None)
            if isinstance(timings, dict) and isinstance(timings.get("predicted_ms"), (float, int)):
                row["generation"] = timings["predicted_ms"] / 1000
            if getattr(result, "choices", None):
                row["truncated"] = getattr(result.choices[0], "finish_reason", None) == "length"
            return result

        stack.enter_context(_override(vl, "_doc_vlm_genai_build_request_specs", specs))
        stack.enter_context(_override(completions, "create", timed))
        return True

    def finish(self, report):
        if self.pending:
            # Do not turn a missing SDK match into a zero-duration measurement.
            for row, _ in self.pending.values():
                row["calls"] = None
        report["regions"] = sorted(self.rows, key=lambda row: row["index"] or float("inf"))
        for kind, spans in self.spans.items():
            if not any(row["kind"] == kind and row["seconds"] is None for row in self.rows):
                report[kind] = _busy(spans)


@contextmanager
def measure_steps(pipeline, report):
    meter = _RegionMeter(time.perf_counter())
    report.update(layout=None, body=None, formula=None, table=None, layout_calls=None, regions=[])
    core = getattr(getattr(pipeline, "paddlex_pipeline", None), "_pipeline", None)
    layout = getattr(core, "layout_det_model", None)
    if layout is None:
        yield
        return

    class LayoutTimer:
        def __getattr__(self, name):
            return getattr(layout, name)

        def __call__(self, *args, **kwargs):
            started = time.perf_counter()
            try:
                results = list(layout(*args, **kwargs))
                # Merge PP-DocLayoutV4 split table boxes (e.g. Table X Case 1 + Case 2)
                # BEFORE VLM recognition so all columns align cleanly.
                for res in results:
                    if isinstance(res, dict) and isinstance(res.get("boxes"), list):
                        img = res.get("img")
                        shape = getattr(img, "shape", ()) if img is not None else ()
                        pw = float(shape[1]) if len(shape) > 1 else max((b["coordinate"][2] for b in res["boxes"]), default=0.0)
                        ph = float(shape[0]) if len(shape) > 1 else max((b["coordinate"][3] for b in res["boxes"]), default=0.0)
                        if pw > 0 and ph > 0:
                            res["boxes"] = layout_postprocess.merge_split_layout_table_boxes(res["boxes"], pw, ph)
                return results
            finally:
                report["layout_calls"] = (report["layout_calls"] or 0) + 1
                report["layout"] = (report["layout"] or 0.0) + (time.perf_counter() - started)

    with _override(core, "layout_det_model", LayoutTimer()), ExitStack() as hooks:
        try:
            enabled = meter.install(hooks, core)
        except (AttributeError, TypeError):
            hooks.close()
            enabled = False
        try:
            yield
        finally:
            if enabled:
                meter.finish(report)


def main():
    # Keep the original stdout only for replies. Redirect native library
    # diagnostics as well as Python print() calls into the private engine log.
    pipe = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def reply(**fields):
        pipe.write(json.dumps(fields, ensure_ascii=False).encode("utf-8") + b"\n")
        pipe.flush()

    server = None
    try:
        server, port, key = start_server()
        pipeline = create_pipeline(server, port, key)
        from page_merge import NativePages
        native_pages = NativePages(pipeline)
        reply(ready=True)
        for request in sys.stdin.buffer:
            if server.poll() is not None:
                raise RuntimeError("本机模型服务已退出，请重试")
            job=json.loads(request)
            timing={}
            with measure_steps(pipeline,timing):
                pages=pipeline.predict(input=job["path"],use_layout_detection=True)
            if len(pages) != 1:
                raise RuntimeError("未能解析为单页图片")
            # PaddleOCR-VL's .markdown shortcut drops equation numbers by default.
            page = pages[0]
            edge_blocks = []
            orig_img = None
            try:
                from PIL import Image
                with Image.open(job["path"]) as im:
                    orig_img = im.convert("RGB")
            except Exception:
                orig_img = None
            layout_postprocess.postprocess_page(
                page,
                edge_filters=job.get("edge_filters"),
                source_path=job["path"],
                edge_blocks_out=edge_blocks,
                page_image=orig_img,
                formula_image_fallback=bool(job.get("formula_image_fallback", True)),
            )
            boundary = native_pages.observe(job["path"], page)
            export = getattr(page, "_to_markdown", None)
            markdown = export(show_formula_number=True) if export else page.markdown
            reply(
                markdown=layout_postprocess.postprocess_markdown(inline_images(markdown)),
                timing=timing,
                edge_blocks=edge_blocks,
                boundary=boundary,
            )
            del page, markdown, export, orig_img
            del pages
    except Exception as exc:
        traceback.print_exc()
        reply(error=f"{type(exc).__name__}: {str(exc)[:400]}")
    finally:
        if server is not None:
            server.kill()
            server.wait()


if __name__ == "__main__":
    main()
