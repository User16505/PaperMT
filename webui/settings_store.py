"""Per-installation local preferences. Nothing here is copied into the distribution."""
import json
import os
from pathlib import Path
import tempfile
import threading
import disciplines
import edition

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PADDLE_WORKBENCH_DATA", ROOT / "data")).resolve()
FILE = DATA / "papermt.json"
BASE = Path(os.environ.get("PAPERMT_LLAMA_DIR", ROOT.parent / "llama.cpp"))
DEFAULTS = {
    "ocr_server": str(BASE / edition.OCR / "llama-server.exe"),
    "ocr_model": str(BASE / "models" / "PaddleOCR-VL-1.8-Q4_K_M.gguf"),
    "vision": str(BASE / "models" / "PaddleOCR-VL-1.8-GGUF-mmproj.gguf"),
    "layout": str(ROOT.parent / "models" / "PP-DocLayoutV4"),
    "translation_server": str(BASE / edition.TRANSLATION / "llama-server.exe"),
    "translation_model": str(BASE / "models" / "Hy-MT3-1.8B-Q4_K_M.gguf"),
}
LABELS = dict(zip(DEFAULTS, ("识别引擎", "识别模型", "视觉投影模型", "版面模型目录", "翻译引擎", "翻译模型")))
if edition.NAME == "Workbench":
    DEFAULTS.update(ocr_backend="cpu", translation_backend="cpu",
                    ocr_python="", postprocess="")
    LABELS.update(ocr_backend="OCR 后端", translation_backend="翻译后端",
                  ocr_python="PaddleOCR Python 环境", postprocess="跨页后处理目录")
_lock = threading.RLock()


def get():
    with _lock:
        data = {"theme": "light", "prompt": "", "skip_references": True,
                "discipline": disciplines.DEFAULT, "profiles": {}, "original_prompt": "",
                "formula_image_fallback": True, "auto_save": True, "revision": 0, **DEFAULTS}
        if FILE.exists():
            saved = json.loads(FILE.read_text("utf-8-sig"))
            data.update({k: saved[k] for k in data if k in saved})
            if "profiles" not in saved and data["prompt"]:
                # The pre-profile workbench was electrical. Keep an independent
                # recovery copy even if the user later resets that preset.
                data["profiles"] = {disciplines.DEFAULT: {"prompt": data["prompt"]}}
                data["original_prompt"] = data["prompt"]
        if data["discipline"] not in disciplines.PROFILES:
            data["discipline"] = disciplines.DEFAULT
        if edition.NAME == "Workbench":
            for name in ("ocr_backend", "translation_backend"):
                if data[name] not in edition.LABELS:
                    data[name] = DEFAULTS[name]
        data["prompt"] = data["profiles"].get(data["discipline"], {}).get("prompt", "")
        return data


def verify(key, value):
    if key.endswith("_backend"):
        return "" if value in edition.LABELS else "请选择 CPU、Vulkan 或 CUDA"
    if key=="postprocess" and not value:
        return ""
    if key=="ocr_python" and not value:
        return "请选择装有 PaddleOCR 的 python.exe"
    p = Path(value)
    if not p.is_absolute() or str(p).startswith("\\\\") or '"' in value:
        return "请填写本机绝对路径"
    if key == "postprocess":
        return "" if (p/"bundle.json").is_file() else "请选择包含 bundle.json 的目录"
    if key == "layout":
        if not all((p / n).is_file() for n in ("inference.pdiparams", "inference.json", "inference.yml")):
            return "缺少 PP-DocLayoutV4 模型文件"
        return ""
    if not p.is_file():
        return "文件不存在"
    if key == "ocr_python":
        return "" if p.name.lower()=="python.exe" else "请选择 python.exe"
    if key.endswith("_server"):
        if p.name.lower() != "llama-server.exe":
            return "请选择 llama-server.exe"
    else:
        if p.suffix.lower() != ".gguf":
            return "请选择 GGUF 模型"
        with p.open("rb") as f:
            if f.read(4) != b"GGUF":
                return "无法识别 GGUF 文件"
    return ""


def validate_paths(values):
    issues = {}
    for key in DEFAULTS:
        try:
            error = verify(key, values[key])
        except (ValueError, OSError):
            error = "路径不可读取"
        if error:
            issues[key] = error
    return issues


def save(values, revision):
    with _lock:
        old = get()
        if revision != old["revision"]:
            raise ValueError("设置已在其他窗口更新，请重新打开设置。")
        data = {**old, **values, "revision": revision + 1}
        key = data["discipline"]
        if key not in disciplines.PROFILES:
            raise ValueError("请选择有效的学科预设。")
        if "prompt" in values:
            entry = {**data["profiles"].get(key, {}), "prompt": values["prompt"]}
            data["profiles"] = {**data["profiles"], key: entry}
        data["prompt"] = data["profiles"].get(key, {}).get("prompt", "")
        data["original_prompt"] = old["original_prompt"]
        issues = validate_paths(data)
        for key, issue in issues.items():
            if old[key] != data[key]:
                raise ValueError(f"{LABELS[key]} · {issue}")
        DATA.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=DATA, delete=False) as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.replace(f.name, FILE)
        finally:
            Path(f.name).unlink(missing_ok=True)
        return data
