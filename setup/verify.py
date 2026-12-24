"""Run locally before marking an installation usable. Never start or contact an existing workbench."""
from pathlib import Path
import os
import sys
import tempfile

base=Path(__file__).resolve().parent.parent
web=base/"webui"
sys.path.insert(0,str(web))
os.environ.update(PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",HF_HUB_OFFLINE="1")
with tempfile.TemporaryDirectory() as tmp:
    os.environ["PADDLE_WORKBENCH_DATA"]=tmp
    import edition, settings_store, page_merge
    edition.setup_gpu()
    issues=settings_store.validate_paths(settings_store.get())
    if issues:
        raise RuntimeError(str(issues))
    assert page_merge.pin_model_bundle()
    import app, uvicorn, mistune, docx, pypdfium2, paddle
    from paddleocr import PaddleOCRVL
    if edition.NAME=="CUDA":
        if not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count()<1:
            raise RuntimeError("Paddle 无法使用 CUDA")
        import cupy
        cupy.cuda.Device(0).use()
        assert float(cupy.sum(cupy.array([1.,2.])).get())==3.
        paddle.set_device(edition.LAYOUT)
        assert float(paddle.sum(paddle.to_tensor([1.,2.])).item())==3.
    print(edition.info(),flush=True)
