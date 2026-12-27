"""Check a fresh installation without touching any running workbench or user data."""
from contextlib import contextmanager
from pathlib import Path
import os
import sys
import tempfile
import time

base = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(base / "webui"))


@contextmanager
def step(name):
    start = time.monotonic()
    print("CHECK|" + name, flush=True)
    try:
        yield
    except BaseException:
        print(f"[verify] {name} failed after {time.monotonic()-start:.3f}s", flush=True)
        raise
    print(f"[verify] {name} OK {time.monotonic()-start:.3f}s", flush=True)


def paths():
    with step("模型路径与文件头"):
        import settings_store, page_merge
        issues = settings_store.validate_paths(settings_store.get())
        if issues:
            raise RuntimeError(str(issues))
        # A user-level PaddleX cache must not mask a missing installed bundle.
        os.environ["PADDLEX_DOC_POSTPROCESS_MODELS"] = str(base / "models" / "doc_postprocess")
        if not page_merge.pin_model_bundle():
            raise RuntimeError("安装目录缺少后处理模型 bundle.json")


def runtime(*, core_only=False):
    with step("工作台与文档组件"):
        import edition
        edition.setup_gpu()
        import app, uvicorn, mistune, docx, pypdfium2
    if core_only or edition.NAME == "Workbench":
        print(edition.info(), flush=True)
        return
    with step("PaddlePaddle"):
        import paddle
    with step("PaddleOCR"):
        from paddleocr import PaddleOCRVL
    if edition.NAME == "CUDA":
        with step("CUDA 设备与计算"):
            if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count() < 1:
                raise RuntimeError("Paddle 无法使用 CUDA")
            import cupy
            cupy.cuda.Device(0).use()
            if float(cupy.sum(cupy.array([1., 2.])).get()) != 3.:
                raise RuntimeError("CuPy 计算检查失败")
            paddle.set_device(edition.LAYOUT)
            if float(paddle.sum(paddle.to_tensor([1., 2.])).item()) != 3.:
                raise RuntimeError("Paddle GPU 计算检查失败")
    print(edition.info(), flush=True)


if __name__ == "__main__":
    mode = sys.argv[1:] or ["--all"]
    if mode not in (["--all"], ["--runtime"], ["--paths"], ["--workbench"]):
        raise SystemExit("verify.py [--runtime | --paths | --workbench | --all]")
    os.environ.update(PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True", HF_HUB_OFFLINE="1")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["PADDLE_WORKBENCH_DATA"] = tmp
        import edition
        if edition.NAME != "Workbench" and mode in (["--paths"], ["--all"]):
            paths()
        if mode != ["--paths"]:
            runtime(core_only=mode == ["--workbench"])
