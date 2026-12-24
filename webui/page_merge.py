"""PaddleX cross-page decisions. Never replace a user's page with the flattened document."""
from pathlib import Path
import os
import time


def pin_model_bundle():
    """Resolve the local PaddleX bundle before importing the inference stack."""
    key = "PADDLEX_DOC_POSTPROCESS_MODELS"
    preferred = os.environ.get(key)
    paths = ([Path(preferred)] if preferred else [
        Path(__file__).resolve().parents[1]/"models"/"doc_postprocess",
        Path.home()/".paddlex"/"doc_postprocess"/"models"])
    for candidate in paths:
        if str(candidate).startswith("\\\\"):
            continue
        if (candidate/"bundle.json").is_file():
            os.environ[key] = str(candidate.resolve())
            return os.environ[key]
    return None


def compact_page(page):
    """Keep block geometry and text for one page, not renderings or image crops."""
    def size(key):
        value = page[key]
        return int(value[0] if isinstance(value, (list,tuple)) else value)
    ignored = (page.get("model_settings") or {}).get("markdown_ignore_labels") or ()
    blocks = []
    for b in page["parsing_res_list"]:
        if b.label in ignored:
            continue
        blocks.append({"block_label": b.label, "block_content": b.content or "",
                       "block_bbox": list(map(int,b.bbox)), "block_id": len(blocks),
                       "block_order": len(blocks)+1})
    return {"width": size("width"), "height": size("height"),
            "model_settings": {}, "parsing_res_list": blocks}


def linked_blocks(pages):
    """Require the boundary blocks themselves to share a native group across pages."""
    left, right = [p["parsing_res_list"] for p in pages]
    for label in ("text", "table"):
        a = next((b for b in reversed(left) if b["block_label"] == label), None)
        b = next((b for b in right if b["block_label"] == label), None)
        if a and b and a.get("global_group_id") is not None and (
            a["global_group_id"] == b.get("global_group_id")
        ):
            yield label


class NativePages:
    """Worker-local rolling pair. Errors are optional-feature failures, not OCR failures."""
    def __init__(self, pipeline=None):
        self.pipeline = pipeline
        self.previous = None
        self.processor = None
        self.disabled = False

    def _restructure(self, left, right, current_page):
        if self.pipeline is None:
            return self.processor.process([left, right])["pages"]
        # Use the same, already loaded offline processor for each consecutive pair.
        wrapper = getattr(self.pipeline, "paddlex_pipeline", self.pipeline)
        core = getattr(wrapper, "_pipeline", wrapper)
        core._doc_postprocessor = self.processor
        core.use_doc_postprocess = True
        results = list(self.pipeline.restructure_pages(
            [{"res": left}, {"res": right}], merge_tables=True, relevel_titles=True,
            concatenate_pages=False))
        if len(results) != 2:
            raise ValueError("Expected two page results")
        # Copy title levels only to matching blocks. Never overwrite the OCR text
        # with a merged page, which would duplicate prose on retranslation.
        levels = {(b.label, tuple(map(int, b.bbox))): b.title_level
                  for b in results[1]["parsing_res_list"]
                  if getattr(b, "title_level", None) and getattr(b, "bbox", None)}
        for b in current_page["parsing_res_list"]:
            if getattr(b, "bbox", None):
                level = levels.get((b.label, tuple(map(int, b.bbox))))
                if level:
                    b.title_level = level
        return [{"parsing_res_list": [
            {"block_label": b.label, "global_group_id": getattr(b, "global_group_id", None)}
            for b in result["parsing_res_list"]]} for result in results]

    def observe(self, path, page):
        previous, self.previous = self.previous, None
        path = Path(path)
        if self.disabled or not path.stem.isdecimal() or not (path.parent/"original.pdf").is_file():
            return {}
        try:
            n = int(path.stem)
            current = compact_page(page)
            self.previous = (path.parent,n,current)
            if not previous or previous[:2] != (path.parent,n-1):
                return {}
            start = time.monotonic()
            if self.processor is None:
                # The workbench is offline. Never trigger PaddleX auto-download from the worker.
                from paddlex.inference.pipelines.paddleocr_vl.doc_postprocess import DocPostprocessor
                bundle = pin_model_bundle()
                if not bundle:
                    self.disabled = True
                    print("No local bundle.json. Using local continuity rules.", flush=True)
                    return {}
                from edition import POST
                proc = DocPostprocessor(models_dir=bundle, device=POST, download_models=False)
                if not proc.available():
                    self.disabled = True
                    print("PaddleX document models unavailable. Using local continuity rules.", flush=True)
                    return {}
                self.processor = proc
            links = set(linked_blocks(self._restructure(previous[2], current, page)))
            elapsed = round((time.monotonic()-start)*1000)
            print(f"PaddleX page {n-1}->{n}: {sorted(links)}, {elapsed} ms",flush=True)
            return {"text": "text" in links, "table": "table" in links, "ms": elapsed}
        except ImportError as e:
            self.disabled = True
            print(f"PaddleX document postprocessing unavailable: {type(e).__name__}",flush=True)
        except Exception as e:
            print(f"PaddleX document postprocessing skipped this pair: {type(e).__name__}",flush=True)
        return {}
