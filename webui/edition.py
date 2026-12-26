"""Package-specific inference defaults. No probing or switching of other editions."""
from pathlib import Path
import os

VERSION = "1.0.0-Beta.2"
ROOT = Path(__file__).resolve().parent
TAG = ROOT / "edition.txt"
NAME = TAG.read_text("utf-8").strip() if TAG.exists() else "Hybrid"
BACKENDS = {
    "Workbench": ("cpu", "cpu", "cpu"),
    "CPU": ("cpu", "cpu", "cpu"),
    "Hybrid": ("cpu", "vulkan", "cpu"),
    "Vulkan": ("vulkan", "vulkan", "cpu"),
    "CUDA": ("cuda", "cuda", "gpu:0"),
}
if NAME not in BACKENDS:
    raise RuntimeError("安装版本标识损坏，请重新解压或运行该版本安装程序。")
OCR, TRANSLATION, LAYOUT = BACKENDS[NAME]
LABELS = {"cpu":"CPU", "vulkan":"Vulkan", "cuda":"CUDA"}
MODEL = "Hy-MT3-Q4-" + LABELS[TRANSLATION] + "-KV4-8K"
if NAME == "Workbench":
    MODEL = "Hy-MT3-Workbench-8K"
POST = "cuda:0" if LAYOUT != "cpu" else "cpu"
_handles = []


def setup_gpu():
    """Expose only the CUDA worker's own wheel DLLs to Paddle and CuPy."""
    if NAME != "CUDA" or _handles:
        return
    import sys
    nvidia = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    folders = [p for p in nvidia.glob("*/bin") if p.is_dir()]
    for p in folders:
        _handles.append(os.add_dll_directory(str(p)))
    if folders:
        os.environ["PATH"] = os.pathsep.join([*(str(p) for p in folders),os.environ.get("PATH","")])
        os.environ.setdefault("CUDA_PATH",str(nvidia/"cuda_runtime"))


def arguments(backend, *, visual=False):
    # Pin both llama workers to a single device. Avoid silently opening a
    # second adapter, especially on laptops with a small integrated GPU.
    if backend == "cpu":
        return ["--device","none","--n-gpu-layers","0","--no-kv-offload"] + (
            ["--no-mmproj-offload"] if visual else [])
    if backend not in ("cuda","vulkan"):
        raise ValueError("Unknown inference backend")
    device = os.getenv("PAPERMT_DEVICE", LABELS[backend]+"0")
    if not device.startswith(LABELS[backend]) or not device.removeprefix(LABELS[backend]).isdigit():
        raise ValueError("PAPERMT_DEVICE 与安装版本不匹配")
    return ["--device",device,"--n-gpu-layers","99"] + (
        ["--mmproj-offload"] if visual else [])


def info():
    ocr, translation = OCR, TRANSLATION
    if NAME == "Workbench":
        import settings_store
        settings = settings_store.get()
        ocr, translation = settings["ocr_backend"], settings["translation_backend"]
    return {"version":VERSION,"name":NAME,"ocr":LABELS[ocr],"translation":LABELS[translation],
            "layout":"CUDA" if LAYOUT != "cpu" else "CPU"}
