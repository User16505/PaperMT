"""Layout-level and Markdown-level post-processing for PaperMT OCR pages.

Layer 1 (`postprocess_page`) operates on PaddleOCR-VL's block list with pixel
bounding boxes *before* Markdown conversion:
  1. Nested image/chart bbox deduplication (IoM / IoS > 0.80) + subplot label
     pruning inside dropped sub-figures.
  2. Atomic pairing of display formulas with their equation numbers.
  3. Decoupling floating elements (images, charts, tables + their captions and
     table footnotes) from the body reading flow.
  4. Strict two-column body ordering via recursive XY-cut (left column top-to-
     bottom, then right column top-to-bottom; single-column and mixed banner +
     two-column pages preserved naturally).
  5. Intra-page broken-sentence stitching across column breaks / floats, and
     re-inserting each bound float group after the nearest complete paragraph.

Layer 2 (`postprocess_markdown`) cleans the rendered Markdown/HTML text:
  1. Author-line ORCID `iD` artifact filtering.
  2. Heading hierarchy calibration from section numbering (`1.` -> `##`,
     `1.1.` -> `###`, `1.1.1.` -> `####`) and downgrading unnumbered run-in
     subheadings to `**bold**`.
  3. Duplicate / split caption prefix merging and deduplication (`Table 17` +
     `Table 17 ...` -> single caption).
  4. Two-column Nomenclature table alignment repair.
  5. Safe Markdown-level paragraph stitching & cross-page continuation helpers.
"""
from __future__ import annotations

from collections import defaultdict
import copy
import difflib
import html
from html.parser import HTMLParser
import logging
from pathlib import Path
import re

_logger = logging.getLogger(__name__)


IMAGE_LABELS = frozenset({"image", "chart"})
FLOAT_ANCHOR_LABELS = frozenset({"image", "chart", "table", "algorithm"})
CAPTION_LABELS = frozenset({"table_title", "figure_title", "chart_title"})
FOOTNOTE_LABELS = frozenset({"vision_footnote"})
FORMULA_LABELS = frozenset({"display_formula", "formula"})
HEADING_LABELS = frozenset({
    "doc_title", "paragraph_title", "abstract_title",
    "reference_title", "content_title",
})
DEFAULT_IGNORED_LABELS = frozenset({
    "header", "header_image", "footer", "footer_image",
    "number", "aside_text", "footnote",
})

_ROMAN_NUM_PAT = r"(?:XX|XIX|XVIII|XVII|XVI|XV|XIV|XIII|XII|XI|IX|X|VIII|VII|VI|IV|V|III|II|I)"
_CAP_NUM_PAT = rf"(?:[A-Za-z]?\d+(?:[.\-]\d+)*[a-zA-Z]?|{_ROMAN_NUM_PAT})"

_CAPTION_PREFIX_RE = re.compile(
    rf"^(?:Table|Tab\.?|Fig\.?|Figure|Scheme|Chart|Algorithm|表|图)\s*"
    rf"({_CAP_NUM_PAT})\b",
    re.IGNORECASE,
)
_PROSE_REF_VERB_RE = re.compile(
    rf"^(?:Table|Tab\.?|Fig\.?|Figure|Scheme|Chart|Algorithm)\s*"
    rf"{_CAP_NUM_PAT}\s+"
    r"(?:shows?|presents?|reports?|compares?|illustrates?|summari[sz]es?|gives?|lists?|"
    r"plots?|displays?|depicts?|provides?|demonstrates?|confirms?|indicates?|describes?|"
    r"contains?|reveals?|highlights?|outlines?|details?|evaluates?|quantifies?|"
    r"is|are|was|were|has|have|can|may|will|also|further|then|respectively)\b",
    re.IGNORECASE,
)
_TABLE_CAPTION_RE = re.compile(
    rf"^(?:Table|Tab\.?|表)\s*({_CAP_NUM_PAT})\b",
    re.IGNORECASE,
)
_FIG_CAPTION_RE = re.compile(
    r"^(?:Fig\.?|Figure|Scheme|Chart|图)\s*([A-Za-z]?\d+(?:[.\-]\d+)*[a-zA-Z]?)\b",
    re.IGNORECASE,
)
_ALGO_CAPTION_RE = re.compile(
    rf"^(?:Algorithm|Alg\.?|算法)\s*({_CAP_NUM_PAT})\b",
    re.IGNORECASE,
)
_PARA_SPLIT_RE = re.compile(r"(?:\r?\n){2,}")
_TABLE_NOTE_RE = re.compile(
    r"^(?:Note[s]?|Source|Abbreviations?|Legend|Annual\s+costs?|All\s+(?:values|costs|figures|results)"
    r"|Values\s+are|Data\s+are|Costs?\s+(?:columns?\s+)?are|Replacement\s+costs?\s+are"
    r"|Entries\s+are|Columns?\s+(?:show|report|give|are)|Rows?\s+(?:show|report|give|are)"
    r"|Units?\s+(?:are|in)|Bold\s+(?:values|entries)|(?:表注|说明|注)[：:]|成本列|更换成本"
    r"|[A-Z]{1,4}\s*=\s*\S)",
    re.IGNORECASE,
)
_TERMINAL_PUNCT_RE = re.compile(
    r"(?:[.?!:。？！：…])(?:[\"'”’\)\]\}]|\s*\[\d+(?:[,\-–—]\s*\d+)*\]|\s*\^\{\[[^\}]+\]\}|\s*\$\s*)*$"
)
_BULLET_OR_REF_RE = re.compile(
    r"^(?:[•●▪▸‣\-–—*+]\s+|\d+[.)]\s+|\[\d+\]\s+|(?:\(\d+\)|\（\d+\）)\s+)"
)
# A run-in enumerated subheading followed by prose ("2) Applications: With ...")
# is a normal paragraph, not a short list item or bibliography entry.
_RUNIN_ENUM_PROSE_RE = re.compile(
    r"^(?:(?:\(\d+\)|\（\d+\）|\d+[.)])\s+)[A-Z][A-Za-z-]*(?:\s+[A-Za-z-]+){0,5}:\s+[A-Za-z]"
)
_LOWER_CONT_RE = re.compile(
    r"^(?:[a-z]|[,;:\)\]]|\$(?!\$)|(?:and|or|but|where|with|which|that|who|whose|when|while|as|of|in|to|for|by|on|at|from|into|than|then|versus)\b)"
)
_AFFILIATION_RE = re.compile(
    r"^(?:Department\s+of|School\s+of|Faculty\s+of|Institute\s+of|College\s+of|"
    r"University\s+of|Universidad\s+de|Laboratory|Center\s+for|Centre\s+for|"
    r"Affiliation\s*:|Research\s+interests?\s*:|Biography\s*:|Address\s*:|"
    r"ORCID\s*:|Tel(?:ephone)?\s*:|Fax\s*:|"
    r"Keywords?\s*:|E-?mail|Corresponding\s+author|\*\s*Corresponding)",
    re.IGNORECASE,
)

# Recognized unnumbered top-level academic headings kept at `##`.
_MAJOR_UNNUMBERED_EXACT = frozenset({
    "abstract", "highlights", "article info", "article information",
    "keywords", "nomenclature", "abbreviations", "notation", "symbols",
    "list of symbols", "introduction", "background", "related work",
    "methods", "methodology", "materials and methods", "experimental",
    "results", "results and discussion", "discussion", "limitations",
    "conclusion", "conclusions", "concluding remarks", "summary",
    "references", "bibliography", "acknowledgements", "acknowledgments",
    "acknowledgement", "acknowledgment", "funding", "data availability",
    "code availability", "ethics statement", "author contributions",
    "authors' contributions", "conflict of interest", "conflicts of interest",
    "competing interests", "supplementary material", "supporting information",
    "appendix", "appendices",
    "摘要", "关键词", "引言", "绪论", "方法", "结果", "讨论",
    "结论", "参考文献", "致谢", "附录", "符号说明", "术语表", "缩略语",
})
_MAJOR_UNNUMBERED_PREFIXES = (
    "credit authorship",
    "declaration of ",
    "declarations of ",
    "appendix ",
    "acknowledgement",
    "acknowledgment",
    "supplementary ",
    "data availability",
    "code availability",
    "funding",
    "附录",
    "参考文献",
)

_NUM_HEADING_RE = re.compile(
    r"^(\d{1,2}(?:\.\d+)*)(\.?)\s+(\S.*)$"
)
_APP_NUM_HEADING_RE = re.compile(
    r"^([A-Z](?:\.\d+)+)(\.?)\s+(\S.*)$"
)
_ROMAN_HEADING_RE = re.compile(
    r"^(I|II|III|IV|V|VI|VII|VIII|IX|X|XI|XII)\.\s+(\S.*)$"
)
_CN_CHAPTER_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百\d]+[章节部分]|[一二三四五六七八九十]+、)\s*\S"
)
_NOMENCLATURE_TITLE_RE = re.compile(
    r"^(?:Nomenclature|Abbreviations?|Notation|Symbols?|Acronyms?|术语表|缩略语|符号说明)\s*:?$",
    re.IGNORECASE,
)
_COL_HEADER_WORDS = frozenset({
    "description", "definition", "meaning", "unit", "units", "value", "values",
    "symbol", "term", "abbreviation", "说明", "含义", "定义", "单位",
})


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def _valid_bbox(bbox) -> tuple[float, float, float, float] | None:
    if not bbox or len(bbox) < 4:
        return None
    x1, y1, x2, y2 = float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2, y2)


def _area(b: tuple[float, float, float, float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    return (ix2 - ix1) * (iy2 - iy1)


def compute_iom(a, b) -> float:
    """Intersection over smaller box area (IoM / IoS)."""
    ba = _valid_bbox(a)
    bb = _valid_bbox(b)
    if ba is None or bb is None:
        return 0.0
    min_area = min(_area(ba), _area(bb))
    if min_area <= 0.0:
        return 0.0
    return _inter_area(ba, bb) / min_area


def _x_overlap_ratio(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    inter = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    min_w = min(a[2] - a[0], b[2] - b[0])
    return inter / min_w if min_w > 0 else 0.0


def _y_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    return max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _union_bbox(boxes: list[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


# ---------------------------------------------------------------------------
# Layer 1A: Nested Image BBox Deduplication
# ---------------------------------------------------------------------------

def _is_numbered_caption_text(text: str) -> bool:
    s = (text or "").strip()
    prefix = _CAPTION_PREFIX_RE.match(s)
    if not prefix:
        return False
    if _PROSE_REF_VERB_RE.match(s):
        return False
    # "as illustrated in / Fig. 1a, need rethinking ..." is a continuing
    # sentence whose parenthetical reference happens to start the new page.
    # Captions use a period/colon/dash before their title, not ", lowercase".
    tail = s[prefix.end():]
    if re.match(r",\s+[a-z]", tail):
        return False
    return True


def _looks_like_panel_label(text: str) -> bool:
    s = (text or "").strip()
    if not s or len(s) > 80:
        return False
    if _is_numbered_caption_text(s):
        return False
    if len(s) > 45 and _TERMINAL_PUNCT_RE.search(s):
        return False
    return True


def dedup_nested_images(
    blocks: list,
    page_w: float,
    page_h: float,
    *,
    iom_threshold: float = 0.80,
) -> tuple[list, set[str]]:
    """Drop inner image/chart boxes whose area overlaps >80% with a larger image/chart box.

    Also drops short non-caption panel labels (e.g. 'LFP / Base') enclosed inside
    a kept composite figure or sitting directly on top of a dropped sub-image.
    """
    image_entries = []
    for idx, blk in enumerate(blocks):
        if getattr(blk, "label", None) in IMAGE_LABELS:
            bbox = _valid_bbox(getattr(blk, "bbox", None))
            if bbox is not None:
                image_entries.append((idx, blk, bbox, _area(bbox)))

    if len(image_entries) < 2:
        return list(blocks), set()

    # Largest outer images first; ties preserve original order.
    image_entries.sort(key=lambda item: (-item[3], item[0]))
    kept_images: list[tuple[int, object, tuple[float, float, float, float], float]] = []
    dropped_indices: set[int] = set()
    dropped_by_outer: dict[int, list[tuple[float, float, float, float]]] = {}
    dropped_paths: set[str] = set()

    for idx, blk, bbox, area in image_entries:
        parent_outer_idx = None
        for k_idx, _k_blk, k_bbox, k_area in kept_images:
            if area <= k_area and compute_iom(bbox, k_bbox) > iom_threshold:
                parent_outer_idx = k_idx
                break
        if parent_outer_idx is not None:
            dropped_indices.add(idx)
            dropped_by_outer.setdefault(parent_outer_idx, []).append(bbox)
            img = getattr(blk, "image", None)
            if isinstance(img, dict) and img.get("path"):
                dropped_paths.add(img["path"])
        else:
            kept_images.append((idx, blk, bbox, area))

    if not dropped_indices:
        return list(blocks), set()

    kept_outer_map = {k_idx: k_bbox for k_idx, _b, k_bbox, _a in kept_images}
    tol_y = max(18.0, 0.035 * page_h)
    tol_x = max(12.0, 0.02 * page_w)

    # Prune leaked subplot panel titles enclosed inside kept composite figures
    # or attached right above/below dropped inner sub-images.
    for idx, blk in enumerate(blocks):
        if idx in dropped_indices:
            continue
        label = getattr(blk, "label", "")
        if label in IMAGE_LABELS or label in {"table", "display_formula", "formula", "formula_number"}:
            continue
        bbox = _valid_bbox(getattr(blk, "bbox", None))
        if bbox is None:
            continue
        if not _looks_like_panel_label(getattr(blk, "content", "")):
            continue

        drop_label = False
        for outer_idx, inner_boxes in dropped_by_outer.items():
            outer_bbox = kept_outer_map[outer_idx]
            if compute_iom(bbox, outer_bbox) > 0.75:
                drop_label = True
                break
            # Adjacent to a dropped sub-image and within the composite figure envelope.
            if (
                bbox[0] >= outer_bbox[0] - tol_x
                and bbox[2] <= outer_bbox[2] + tol_x
                and bbox[1] >= outer_bbox[1] - tol_y
                and bbox[3] <= outer_bbox[3] + 0.5 * tol_y
            ):
                for inner_bbox in inner_boxes:
                    if _x_overlap_ratio(bbox, inner_bbox) >= 0.45:
                        gap_above = inner_bbox[1] - bbox[3]
                        gap_below = bbox[1] - inner_bbox[3]
                        if (-8.0 <= gap_above <= tol_y) or (-8.0 <= gap_below <= tol_y):
                            drop_label = True
                            break
            if drop_label:
                break
        if drop_label:
            dropped_indices.add(idx)

    kept_blocks = [blk for idx, blk in enumerate(blocks) if idx not in dropped_indices]
    return kept_blocks, dropped_paths


def prune_in_figure_leaks(
    blocks: list,
    page_w: float,
    page_h: float,
    *,
    iom_threshold: float = 0.80,
) -> list:
    """Drop text/formula/label blocks enclosed inside ANY kept image/chart bbox (IoM > 0.80)."""
    img_boxes = [
        _valid_bbox(getattr(b, "bbox", None))
        for b in blocks
        if getattr(b, "label", None) in IMAGE_LABELS
    ]
    img_boxes = [b for b in img_boxes if b is not None]
    if not img_boxes:
        return list(blocks)

    kept: list = []
    for blk in blocks:
        lbl = getattr(blk, "label", "")
        if lbl in IMAGE_LABELS or lbl == "table":
            kept.append(blk)
            continue
        bbox = _valid_bbox(getattr(blk, "bbox", None))
        if bbox is None:
            kept.append(blk)
            continue
        txt = (getattr(blk, "content", "") or "").strip()
        # Never drop a genuine numbered Fig./Table caption.
        if _is_numbered_caption_text(txt):
            kept.append(blk)
            continue
        # Only prune blocks strictly smaller than the enclosing image box with IoM > threshold.
        b_area = _area(bbox)
        leaked = any(
            b_area <= _area(ib) and compute_iom(bbox, ib) > iom_threshold
            for ib in img_boxes
        )
        if not leaked:
            kept.append(blk)
    return kept


def merge_split_layout_table_boxes(
    boxes: list[dict],
    page_w: float,
    page_h: float,
) -> list[dict]:
    """Merge vertically stacked identical-width PP-DocLayoutV4 `table` boxes split mid-table.

    Runs on raw layout detection dicts before VLM table recognition so multi-case tables
    (e.g. Table X Case 1 + Case 2) are recognized as one aligned grid without dropping columns.
    """
    if len(boxes) < 2 or page_w <= 0 or page_h <= 0:
        return list(boxes)

    out = [dict(b) for b in boxes]
    x_tol = max(18.0, 0.02 * page_w)
    max_y_gap = max(16.0, 0.018 * page_h)

    changed = True
    while changed:
        changed = False
        table_indices = [
            i for i, b in enumerate(out)
            if b.get("label") == "table" and _valid_bbox(b.get("coordinate")) is not None
        ]
        table_indices.sort(key=lambda i: (out[i]["coordinate"][1], out[i]["coordinate"][0]))
        non_table_boxes = [
            (i, out[i].get("label", ""), _valid_bbox(out[i].get("coordinate")))
            for i in range(len(out))
            if out[i].get("label") != "table" and _valid_bbox(out[i].get("coordinate")) is not None
        ]
        for idx_pos in range(len(table_indices)):
            i = table_indices[idx_pos]
            bi = _valid_bbox(out[i]["coordinate"])
            for jdx_pos in range(idx_pos + 1, len(table_indices)):
                j = table_indices[jdx_pos]
                bj = _valid_bbox(out[j]["coordinate"])
                if abs(bi[0] - bj[0]) > x_tol or abs(bi[2] - bj[2]) > x_tol:
                    continue
                gap = bj[1] - bi[3]
                if not (-12.0 <= gap <= max_y_gap):
                    continue
                # Ensure no caption, heading, or body prose sits strictly between them.
                strip = (min(bi[0], bj[0]), bi[3], max(bi[2], bj[2]), bj[1])
                intervening = False
                for _ni, nlbl, nb in non_table_boxes:
                    if nlbl in DEFAULT_IGNORED_LABELS:
                        continue
                    nyc = (nb[1] + nb[3]) / 2.0
                    if bi[3] - 4.0 <= nyc <= bj[1] + 4.0 and _x_overlap_ratio(nb, strip) >= 0.25:
                        intervening = True
                        break
                if intervening:
                    continue
                union = _union_bbox([bi, bj])
                out[i]["coordinate"] = [union[0], union[1], union[2], union[3]]
                out[i]["score"] = max(float(out[i].get("score", 0.0)), float(out[j].get("score", 0.0)))
                out.pop(j)
                changed = True
                break
            if changed:
                break
    return out


def _figure_margin(image, x1, x2, edge, default, direction):
    """Snap a horizontal cut to nearby white space, away from labels and prose."""
    import itertools
    radius = min(12, max(5, round(image.height*.005)))
    start, end = max(0,edge-radius), min(image.height,edge+radius+1)
    if end-start < 3:
        return default
    strip = image.crop((x1,start,x2,end)).convert("L")
    rows = [strip.crop((0,y,strip.width,y+1)).getextrema()[0] >= 238
            for y in range(strip.height)]
    if all(rows):
        return default
    candidates = []
    for blank, run in itertools.groupby(range(len(rows)),key=rows.__getitem__):
        if not blank:
            continue
        section = list(run)
        if len(section) < 2:
            continue
        mid = start+(section[0]+section[-1]+1)//2
        offset = direction*(mid-edge)
        if offset < -radius*.6:
            continue
        candidates.append((abs(offset),-offset,mid))
    return min(candidates)[2] if candidates else default


def _crop_page_region(page_image, bbox: tuple[float, float, float, float], pad: int = 5, *, figure=True):
    """Crop `[x1, y1, x2, y2]` from a PIL page image and return `(path, pil_img)`."""
    if page_image is None:
        return None
    iw, ih = page_image.size
    x1 = max(0, int(round(bbox[0])) - pad)
    y1 = max(0, int(round(bbox[1])) - pad)
    x2 = min(iw, int(round(bbox[2])) + pad)
    y2 = min(ih, int(round(bbox[3])) + pad)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    if figure and y2-y1 > 55:
        y1 = _figure_margin(page_image,x1,x2,round(bbox[1]),y1,-1)
        y2 = _figure_margin(page_image,x1,x2,round(bbox[3]),y2,1)
    cropped = page_image.crop((x1, y1, x2, y2)).convert("RGB")
    rel_path = f"imgs/pmt_crop_{x1}_{y1}_{x2}_{y2}.png"
    return {"path": rel_path, "img": cropped}


_DIAGRAM_ARROW_RE = re.compile(
    r"\\(?:xrightarrow|xleftarrow|longrightarrow|longleftarrow|leftrightarrow|rightarrow|leftarrow|downarrow|uparrow)\b"
)
_FORMULA_REL_RE = re.compile(r"(?:=|\\leq?\b|\\geq?\b|\\approx\b|\\equiv\b|\\propto\b)")


def _table_looks_like_coord_plot(table_html: str) -> bool:
    """True when an HTML table is actually a headerless coordinate-axis numeric tick grid."""
    rows = _parse_table_rows(table_html)
    if len(rows) < 3:
        return False
    # Check first row is pure numeric ticks (no real text headers).
    if not _row_looks_numeric_data(rows[0]):
        return False
    total_cells = 0
    num_cells = 0
    for row in rows:
        for _tag, _attrs, inner in row:
            txt = _strip_html_tags(inner)
            if not txt:
                continue
            total_cells += 1
            if re.match(r"^[+-]?\d+(?:\.\d+)?(?:e[+-]?\d+)?$", txt, re.IGNORECASE):
                num_cells += 1
    return total_cells >= 12 and (num_cells / total_cells) >= 0.65


def _split_leading_fig_caption_from_text(text: str) -> tuple[str, str] | None:
    """If `text` starts with `Fig. N. Caption sentence. Body prose...`, split caption and body."""
    s = (text or "").strip()
    if not _FIG_CAPTION_RE.match(s) or _PROSE_REF_VERB_RE.match(s):
        return None
    # Locate the first sentence-ending period after the `Fig. N.` prefix.
    prefix_m = _FIG_CAPTION_RE.match(s)
    search_from = prefix_m.end()
    # Skip optional `.` or `:` right after the figure number.
    while search_from < len(s) and s[search_from] in ".:： ":
        search_from += 1
    abbrev = re.compile(r"(?:\b(?:Fig|Figs|Eq|Eqs|Tab|Sec|Ref|No|Vol|al|e\.g|i\.e|vs|etc)\.|[A-Z]\.)$")
    for m in re.finditer(r"\.(?=\s+[A-Z])", s[search_from:]):
        cut = search_from + m.end()
        head = s[:cut].strip()
        tail = s[cut:].strip()
        if abbrev.search(head):
            continue
        if len(head) >= 18 and len(tail) >= 20:
            return head, tail
    return None


def recover_misclassified_figures(
    blocks: list,
    page_w: float,
    page_h: float,
    page_image=None,
    *,
    ignored_labels: set[str] | frozenset[str] | None = None,
) -> list:
    """Recover control diagrams misclassified as `display_formula` (e.g. Fig. 6) and
    coordinate plots misclassified as `table` (e.g. Fig. 12) by cropping from `page_image`.
    """
    if not blocks or page_image is None or page_h <= 0:
        return list(blocks)

    ignore = set(DEFAULT_IGNORED_LABELS)
    if ignored_labels:
        ignore.update(ignored_labels)

    valid_boxes = [
        _valid_bbox(getattr(b, "bbox", None))
        for b in blocks
        if getattr(b, "label", "") not in ignore and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]
    if not valid_boxes:
        return list(blocks)
    cx1 = min(b[0] for b in valid_boxes)
    cx2 = max(b[2] for b in valid_boxes)
    cw = cx2 - cx1
    gutter = _find_central_gutter(valid_boxes, cx1, cx2, page_w)

    # Identify display formulas that already have a paired formula_number on the same row.
    formula_nums = [
        (_valid_bbox(b.bbox), _classify_column(_valid_bbox(b.bbox), gutter, page_w, cw))
        for b in blocks
        if getattr(b, "label", "") == "formula_number" and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]

    def _has_formula_number(fb: tuple[float, float, float, float]) -> bool:
        fc = _classify_column(fb, gutter, page_w, cw)
        fyc = (fb[1] + fb[3]) / 2.0
        for nb, nc in formula_nums:
            if fc != "full" and nc != "full" and fc != nc:
                continue
            if _y_overlap(fb, nb) > 0 or abs((nb[1] + nb[3]) / 2.0 - fyc) <= max(18.0, 0.025 * page_h):
                return True
        return False

    out: list = []
    skip_next_split: dict[int, tuple[object, object]] = {}

    # Pre-scan to detect conversions and split merged `Fig. N. ... Body...` blocks cleanly.
    converted_idx: set[int] = set()
    for idx, blk in enumerate(blocks):
        lbl = getattr(blk, "label", "")
        bbox = _valid_bbox(getattr(blk, "bbox", None))
        if bbox is None or lbl in ignore:
            continue
        b_col = _classify_column(bbox, gutter, page_w, cw)

        # Case A: Control/signal-flow diagram misclassified as `display_formula` (no formula_number).
        if lbl in FORMULA_LABELS and not _has_formula_number(bbox):
            tex = (getattr(blk, "content", "") or "").strip()
            is_diagram_arrows = (
                len(_DIAGRAM_ARROW_RE.findall(tex)) >= 2
                and not _FORMULA_REL_RE.search(tex)
            )
            below_fig_idx = None
            for j, other in enumerate(blocks):
                if j == idx:
                    continue
                ob = _valid_bbox(getattr(other, "bbox", None))
                if ob is None:
                    continue
                o_col = _classify_column(ob, gutter, page_w, cw)
                if b_col != "full" and o_col != "full" and b_col != o_col:
                    continue
                gap = ob[1] - bbox[3]
                if not (-8.0 <= gap <= 0.04 * page_h) or _x_overlap_ratio(bbox, ob) < 0.25:
                    continue
                otxt = (getattr(other, "content", "") or "").strip()
                if _FIG_CAPTION_RE.match(otxt) and not _PROSE_REF_VERB_RE.match(otxt):
                    below_fig_idx = j
                    break
            if is_diagram_arrows or below_fig_idx is not None:
                crop = _crop_page_region(page_image, bbox, pad=6)
                if crop is not None:
                    img_blk = copy.copy(blk)
                    img_blk.label = "image"
                    img_blk.content = ""
                    img_blk.image = crop
                    converted_idx.add(idx)
                    skip_next_split[idx] = (img_blk,)
                    if below_fig_idx is not None and getattr(blocks[below_fig_idx], "label", "") == "text":
                        otxt = (getattr(blocks[below_fig_idx], "content", "") or "").strip()
                        split_res = _split_leading_fig_caption_from_text(otxt)
                        if split_res is not None:
                            cap_txt, body_txt = split_res
                            ob = _valid_bbox(blocks[below_fig_idx].bbox)
                            oh = ob[3] - ob[1]
                            frac = max(0.22, min(0.55, len(cap_txt) / max(1, len(otxt))))
                            mid_y = ob[1] + oh * frac
                            cap_blk = copy.copy(blocks[below_fig_idx])
                            cap_blk.label = "figure_title"
                            cap_blk.content = cap_txt
                            cap_blk.bbox = [ob[0], ob[1], ob[2], mid_y]
                            body_blk = copy.copy(blocks[below_fig_idx])
                            body_blk.label = "text"
                            body_blk.content = body_txt
                            body_blk.bbox = [ob[0], mid_y + 1.0, ob[2], ob[3]]
                            skip_next_split[below_fig_idx] = (cap_blk, body_blk)

        # Case B: Coordinate-axis / parallel-coordinate plot misclassified as `table` (e.g. Fig. 12).
        elif lbl == "table":
            html_str = (getattr(blk, "content", "") or "").strip()
            has_table_cap_above = False
            fig_cap_below = None
            fig_cap_gap = float("inf")
            for j, other in enumerate(blocks):
                if j == idx:
                    continue
                ob = _valid_bbox(getattr(other, "bbox", None))
                if ob is None:
                    continue
                o_col = _classify_column(ob, gutter, page_w, cw)
                if b_col != "full" and o_col != "full" and b_col != o_col:
                    continue
                if _x_overlap_ratio(bbox, ob) < 0.25:
                    continue
                otxt = (getattr(other, "content", "") or "").strip()
                gap_above = bbox[1] - ob[3]
                if -8.0 <= gap_above <= 0.06 * page_h and _TABLE_CAPTION_RE.match(otxt):
                    has_table_cap_above = True
                gap_below = ob[1] - bbox[3]
                if (
                    -8.0 <= gap_below <= 0.045 * page_h
                    and _FIG_CAPTION_RE.match(otxt)
                    and not _PROSE_REF_VERB_RE.match(otxt)
                    and gap_below < fig_cap_gap
                ):
                    fig_cap_below = other
                    fig_cap_gap = gap_below
            if not has_table_cap_above and fig_cap_below is not None:
                is_plot = _table_looks_like_coord_plot(html_str) or (
                    getattr(fig_cap_below, "label", "") in CAPTION_LABELS
                    and fig_cap_gap <= 0.025 * page_h
                )
                if is_plot:
                    crop = _crop_page_region(page_image, bbox, pad=6)
                    if crop is not None:
                        img_blk = copy.copy(blk)
                        img_blk.label = "image"
                        img_blk.content = ""
                        img_blk.image = crop
                        converted_idx.add(idx)
                        skip_next_split[idx] = (img_blk,)

    for idx, blk in enumerate(blocks):
        if idx in skip_next_split:
            out.extend(skip_next_split[idx])
        else:
            out.append(blk)
    return out


def merge_subfigure_clusters(
    blocks: list,
    page_w: float,
    page_h: float,
    page_image=None,
    *,
    ignored_labels: set[str] | frozenset[str] | None = None,
) -> tuple[list, set[str]]:
    """Merge tightly-packed multi-panel image/chart grids (e.g. 6-panel Fig. 20(a),
    side-by-side Fig. 22) into single outer-box composite crops when `page_image` is available.
    """
    if not blocks or page_image is None or page_w <= 0 or page_h <= 0:
        return list(blocks), set()

    ignore = set(DEFAULT_IGNORED_LABELS)
    if ignored_labels:
        ignore.update(ignored_labels)

    valid_boxes = [
        _valid_bbox(getattr(b, "bbox", None))
        for b in blocks
        if getattr(b, "label", "") not in ignore and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]
    if not valid_boxes:
        return list(blocks), set()
    cx1 = min(b[0] for b in valid_boxes)
    cx2 = max(b[2] for b in valid_boxes)
    cw = cx2 - cx1
    gutter = _find_central_gutter(valid_boxes, cx1, cx2, page_w)
    col_ref_w = (cw / 2.0) if gutter is not None else cw

    img_indices = [
        i for i, b in enumerate(blocks)
        if getattr(b, "label", "") in IMAGE_LABELS and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]
    if len(img_indices) < 2:
        return list(blocks), set()

    non_img_active = [
        (i, blocks[i], _valid_bbox(blocks[i].bbox))
        for i in range(len(blocks))
        if i not in img_indices
        and getattr(blocks[i], "label", "") not in ignore
        and _valid_bbox(getattr(blocks[i], "bbox", None)) is not None
    ]

    # Exclude narrow side-wrapped author portraits from panel merging.
    portraits: set[int] = set()
    for i in img_indices:
        ib = _valid_bbox(blocks[i].bbox)
        iw, ih = ib[2] - ib[0], ib[3] - ib[1]
        if col_ref_w > 0 and iw <= 0.45 * col_ref_w and ih > 0:
            icol = _classify_column(ib, gutter, page_w, cw)
            ycov = sum(
                _y_overlap(ib, ob)
                for _oi, oblk, ob in non_img_active
                if getattr(oblk, "label", "") == "text"
                and _x_overlap_ratio(ib, ob) < 0.15
                and (icol == "full" or _classify_column(ob, gutter, page_w, cw) in {icol, "full"})
            )
            if ycov >= 0.45 * ih:
                portraits.add(i)

    candidates = [i for i in img_indices if i not in portraits]
    if len(candidates) < 2:
        return list(blocks), set()

    # Check if two panels share a full-width Fig. caption directly below them (e.g. Fig. 22).
    full_fig_captions = [
        ob for _oi, oblk, ob in non_img_active
        if _FIG_CAPTION_RE.match((getattr(oblk, "content", "") or "").strip())
        and not _PROSE_REF_VERB_RE.match((getattr(oblk, "content", "") or "").strip())
    ]

    def _has_blocker_between(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
        # Vertical gap check (catches `(a)` / `(b)` sub-labels or captions separating rows!).
        v_top = min(a[3], b[3])
        v_bot = max(a[1], b[1])
        if v_bot > v_top + 2.0:
            strip = (min(a[0], b[0]), v_top, max(a[2], b[2]), v_bot)
            for _oi, _oblk, ob in non_img_active:
                yc = (ob[1] + ob[3]) / 2.0
                if v_top - 4.0 <= yc <= v_bot + 4.0 and _x_overlap_ratio(ob, strip) >= 0.15:
                    return True
        # Horizontal gap check (catches body text separating left/right column figures!).
        h_left = min(a[2], b[2])
        h_right = max(a[0], b[0])
        if h_right > h_left + 2.0:
            strip = (h_left, min(a[1], b[1]), h_right, max(a[3], b[3]))
            for _oi, _oblk, ob in non_img_active:
                xc = (ob[0] + ob[2]) / 2.0
                if h_left - 4.0 <= xc <= h_right + 4.0 and _y_overlap(ob, strip) >= 0.25 * (ob[3] - ob[1]):
                    return True
        return False

    def _shares_full_fig_caption_below(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
        ub = _union_bbox([a, b])
        for cb in full_fig_captions:
            gap = cb[1] - ub[3]
            if -12.0 <= gap <= 0.045 * page_h:
                if _x_overlap_ratio(a, cb) >= 0.25 and _x_overlap_ratio(b, cb) >= 0.25:
                    return True
        return False

    def _has_individual_sublabels_below(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
        # True only when `a` and `b` each have their own DISTINCT `(a)` / `(b)` sub-label directly below.
        sub_re = re.compile(r"^\([a-z]\)$", re.IGNORECASE)
        matched_ids: set[int] = set()
        for box in (a, b):
            for oi, oblk, ob in non_img_active:
                txt = (getattr(oblk, "content", "") or "").strip()
                if not sub_re.match(txt):
                    continue
                gap = ob[1] - box[3]
                if -6.0 <= gap <= 0.03 * page_h and _x_overlap_ratio(ob, box) >= 0.5:
                    matched_ids.add(oi)
                    break
        return len(matched_ids) >= 2

    # Build connected components via Union-Find.
    parent = {i: i for i in candidates}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    for idx_a in range(len(candidates)):
        ia = candidates[idx_a]
        ba = _valid_bbox(blocks[ia].bbox)
        ca = _classify_column(ba, gutter, page_w, cw)
        ha = ba[3] - ba[1]
        for idx_b in range(idx_a + 1, len(candidates)):
            ib = candidates[idx_b]
            bb = _valid_bbox(blocks[ib].bbox)
            cb = _classify_column(bb, gutter, page_w, cw)
            hb = bb[3] - bb[1]

            same_col = (ca == cb) or (ca == "full") or (cb == "full")
            y_ov = _y_overlap(ba, bb)
            x_gap = max(ba[0], bb[0]) - min(ba[2], bb[2])
            y_gap = max(ba[1], bb[1]) - min(ba[3], bb[3])

            # 1. Same visual row (side-by-side panels).
            same_row = (
                min(ha, hb) > 0
                and y_ov >= 0.55 * min(ha, hb)
                and -24.0 <= x_gap <= 0.08 * page_w
                and (same_col or _shares_full_fig_caption_below(ba, bb))
                and (_shares_full_fig_caption_below(ba, bb)
                     or not _has_individual_sublabels_below(ba, bb))
            )
            # 2. Vertically abutting grid panels in the same column (no caption/sublabel between).
            vert_abut = (
                same_col
                and _x_overlap_ratio(ba, bb) >= 0.50
                and -16.0 <= y_gap <= 0.025 * page_h
            )
            if (same_row or vert_abut) and not _has_blocker_between(ba, bb):
                union(ia, ib)

    clusters: dict[int, list[int]] = defaultdict(list)
    for i in candidates:
        clusters[find(i)].append(i)

    merge_groups = [sorted(members) for members in clusters.values() if len(members) >= 2]
    if not merge_groups:
        return list(blocks), set()

    dropped_indices: set[int] = set()
    dropped_paths: set[str] = set()
    replacements: dict[int, object] = {}

    for members in merge_groups:
        ubox = _union_bbox([_valid_bbox(blocks[m].bbox) for m in members])
        # Include panel tags printed immediately below a composite. Capturing
        # them with the pixels prevents a page break between a plot and its tag.
        tags = [(i, box) for i, block, box in non_img_active
                if _SUBFIG_TAG_RE.fullmatch((block.content or "").strip())
                and -6 <= box[1]-ubox[3] <= .012*page_h
                and ubox[0] <= (box[0]+box[2])/2 <= ubox[2]]
        if len(tags) >= 2:
            ubox = _union_bbox([ubox]+[box for _,box in tags])
        crop = _crop_page_region(page_image, ubox, pad=4)
        if crop is None:
            continue
        rep_idx = members[0]
        if len(tags) >= 2:
            dropped_indices.update(i for i, _ in tags)
        merged_blk = copy.copy(blocks[rep_idx])
        merged_blk.label = "image"
        merged_blk.bbox = [ubox[0], ubox[1], ubox[2], ubox[3]]
        merged_blk.image = crop
        merged_blk.content = ""
        replacements[rep_idx] = merged_blk
        for m in members:
            img = getattr(blocks[m], "image", None)
            if isinstance(img, dict) and img.get("path"):
                dropped_paths.add(img["path"])
            if m != rep_idx:
                dropped_indices.add(m)

    out_blocks: list = []
    for i, blk in enumerate(blocks):
        if i in dropped_indices:
            continue
        out_blocks.append(replacements.get(i, blk))
    return out_blocks, dropped_paths


# ---------------------------------------------------------------------------
# Layer 1D: Complex / Corrupt Display-Formula Image Fallback (P1.4)
# ---------------------------------------------------------------------------

_MATRIX_ENV_RE = re.compile(r"\\begin\{(?:bmatrix|pmatrix|vmatrix|Bmatrix|Vmatrix|matrix|smallmatrix|array)\}")


def _check_balanced_braces(tex: str) -> bool:
    depth = 0
    i = 0
    n = len(tex)
    while i < n:
        if tex[i] == "\\":
            i += 2
            continue
        if tex[i] == "{":
            depth += 1
        elif tex[i] == "}":
            depth -= 1
            if depth < 0:
                return False
        i += 1
    return depth == 0


def _check_balanced_envs(tex: str) -> bool:
    stack: list[str] = []
    for m in re.finditer(r"\\(begin|end)\{([A-Za-z*]+)\}", tex):
        kind, env = m.group(1), m.group(2)
        if kind == "begin":
            stack.append(env)
        else:
            if not stack or stack[-1] != env:
                return False
            stack.pop()
    return not stack


def _check_balanced_left_right(tex: str) -> bool:
    n_left = len(re.findall(r"\\left(?![A-Za-z])", tex))
    n_right = len(re.findall(r"\\right(?![A-Za-z])", tex))
    return n_left == n_right


def _has_matrix_col_mismatch(tex: str) -> bool:
    for m in re.finditer(
        r"\\begin\{(bmatrix|pmatrix|vmatrix|Bmatrix|Vmatrix|matrix)\}(.*?)\\end\{\1\}",
        tex,
        re.DOTALL,
    ):
        body = m.group(2)
        # Skip nested environments when counting top-level `&` and `\\`.
        if "\\begin{" in body:
            continue
        rows = [r.strip() for r in re.split(r"\\\\", body) if r.strip()]
        if len(rows) >= 2:
            counts = {len(re.findall(r"(?<!\\)&", r)) for r in rows}
            if len(counts) > 1:
                return True
    return False


def _has_nested_frac(tex: str) -> bool:
    # Detect `\frac{...\frac{...}...}` or matrix inside `\frac`.
    for m in re.finditer(r"\\frac\s*\{", tex):
        depth = 1
        i = m.end()
        n = len(tex)
        start = i
        while i < n and depth > 0:
            if tex[i] == "\\":
                i += 2
                continue
            if tex[i] == "{":
                depth += 1
            elif tex[i] == "}":
                depth -= 1
            i += 1
        arg1 = tex[start:i]
        if "\\frac" in arg1 or _MATRIX_ENV_RE.search(arg1):
            return True
        # Also inspect denominator `{...}` right after numerator.
        while i < n and tex[i].isspace():
            i += 1
        if i < n and tex[i] == "{":
            depth = 1
            i += 1
            start2 = i
            while i < n and depth > 0:
                if tex[i] == "\\":
                    i += 2
                    continue
                if tex[i] == "{":
                    depth += 1
                elif tex[i] == "}":
                    depth -= 1
                i += 1
            arg2 = tex[start2:i]
            if "\\frac" in arg2 or _MATRIX_ENV_RE.search(arg2):
                return True
    return False


def is_corrupt_or_complex_formula(
    tex: str,
    *,
    allow_complex_fallback: bool = True,
) -> tuple[bool, str]:
    """Return `(should_fallback, reason)` for a recognized `display_formula` LaTeX string."""
    s = (tex or "").strip()
    if not s:
        return False, ""
    if s.startswith("$$") and s.endswith("$$"):
        s = s[2:-2].strip()
    # Strip trailing \tag*{...} before structural checks.
    s_expr = re.sub(r"\s*\\tag\*?\{[^}]*\}\s*$", "", s).strip()

    # 1. Definite OCR structural corruption (always fall back to original crop).
    if re.search(r"(?<!\\)\$", s_expr):
        return True, "stray_dollar"
    if not _check_balanced_braces(s_expr):
        return True, "unbalanced_braces"
    if not _check_balanced_envs(s_expr):
        return True, "unbalanced_env"
    if not _check_balanced_left_right(s_expr):
        return True, "unbalanced_left_right"
    if "\ufffd" in s_expr or re.search(r"([^\w\s{}\\.\-+])\1{9,}", s_expr):
        return True, "garbled_characters"
    if _has_matrix_col_mismatch(s_expr):
        return True, "matrix_col_mismatch"
    if len(_DIAGRAM_ARROW_RE.findall(s_expr)) >= 2 and not _FORMULA_REL_RE.search(s_expr):
        return True, "diagram_as_formula"

    if not allow_complex_fallback:
        return False, ""

    # Abnormally fragmented subscripts and an orphan relation inside a
    # script can compile correctly even when OCR confused an index with a bar.
    if len(s_expr)>140 and len(re.findall(r"\s[_^]\s+\{",s_expr)) >= 3 and re.search(
            r"\\(?:mid|vert|parallel)\s*\}",s_expr):
        return True, "fragmented_indices"

    # 2. High-complexity multi-matrix / mega-equation fallback (e.g. Appendix (A2)-(A4), (28), (30)).
    mat_count = len(_MATRIX_ENV_RE.findall(s_expr))
    row_count = s_expr.count("\\\\") + 1
    if mat_count >= 2 and len(s_expr) >= 420:
        return True, "multi_matrix_system"
    if len(s_expr) >= 500 and (row_count >= 4 or _has_nested_frac(s_expr)):
        return True, "mega_nested_formula"
    return False, ""


def fallback_complex_formulas_to_images(
    blocks: list,
    page_w: float,
    page_h: float,
    page_image=None,
    *,
    allow_complex_fallback: bool = True,
    ignored_labels: set[str] | frozenset[str] | None = None,
) -> list:
    """Replace corrupt or ultra-complex display formulas with crisp original-page crops."""
    if not allow_complex_fallback or not blocks or page_image is None or page_h <= 0:
        return list(blocks)

    ignore = set(DEFAULT_IGNORED_LABELS)
    if ignored_labels:
        ignore.update(ignored_labels)

    valid_boxes = [
        _valid_bbox(getattr(b, "bbox", None))
        for b in blocks
        if getattr(b, "label", "") not in ignore and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]
    if not valid_boxes:
        return list(blocks)
    cx1 = min(b[0] for b in valid_boxes)
    cx2 = max(b[2] for b in valid_boxes)
    cw = cx2 - cx1
    gutter = _find_central_gutter(valid_boxes, cx1, cx2, page_w)

    num_indices = [
        i for i, b in enumerate(blocks)
        if getattr(b, "label", "") == "formula_number" and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]

    dropped: set[int] = set()
    replaced: dict[int, object] = {}

    for idx, blk in enumerate(blocks):
        if getattr(blk, "label", "") not in FORMULA_LABELS:
            continue
        fb = _valid_bbox(getattr(blk, "bbox", None))
        if fb is None:
            continue
        tex = (getattr(blk, "content", "") or "").strip()
        should_fb, reason = is_corrupt_or_complex_formula(
            tex, allow_complex_fallback=allow_complex_fallback
        )
        if not should_fb:
            continue
        # Gather any formula_number blocks paired with this display formula (a stacked block
        # like Eq. (28)-(29) can even have 2 numbers on its right edge!).
        f_col = _classify_column(fb, gutter, page_w, cw)
        paired_nums: list[int] = []
        boxes_to_crop = [fb]
        for ni in num_indices:
            if ni in dropped:
                continue
            nb = _valid_bbox(blocks[ni].bbox)
            n_col = _classify_column(nb, gutter, page_w, cw)
            if f_col != "full" and n_col != "full" and f_col != n_col:
                continue
            nyc = (nb[1] + nb[3]) / 2.0
            if fb[1] - 12.0 <= nyc <= fb[3] + 12.0:
                paired_nums.append(ni)
                boxes_to_crop.append(nb)

        ubox = _union_bbox(boxes_to_crop)
        crop = _crop_page_region(page_image, ubox, pad=6, figure=False)
        if crop is None:
            continue
        _logger.info("Formula image fallback (%s) at bbox=%s", reason, [round(x, 1) for x in ubox])
        img_blk = copy.copy(blk)
        img_blk.label = "image"
        img_blk.bbox = [ubox[0], ubox[1], ubox[2], ubox[3]]
        img_blk.image = crop
        img_blk.content = ""
        replaced[idx] = img_blk
        for ni in paired_nums:
            dropped.add(ni)

    if not replaced:
        return list(blocks)
    return [replaced.get(i, blk) for i, blk in enumerate(blocks) if i not in dropped]


# ---------------------------------------------------------------------------
# Layer 1B: Reading-Order Decoupling, Float Binding & Intra-Page Stitching
# ---------------------------------------------------------------------------

_ALGO_META_START_RE = re.compile(
    r"^\s*(?:Require|Ensure|Input|Inputs|Output|Outputs|Parameters?|Initialize|"
    r"Initialisation|Initialization|Result|Results|Data|Begin|End|Step\s+\d+)\s*[:：]",
    re.IGNORECASE,
)
_ALGO_KW_LINE_RE = re.compile(
    r"^\s*(?:[-•*]\s+)?(?:(?:for|while|if|elsif|elseif)\b.*?\b(?:do|then)\b|"
    r"(?:for\s+each|for\s+all|repeat|else)\b|"
    r"end\s*(?:for|if|while|function|procedure)?\b|until\b|return\b)",
    re.IGNORECASE,
)
_ALGO_CLOSER_ONLY_RE = re.compile(
    r"^\s*(?:\d{1,3}\s*[:.]\s*)?end(?:\s+(?:for|if|while|function|procedure))?\s*$",
    re.IGNORECASE,
)
_ALGO_CLOSER_GLUED_RE = re.compile(
    r"^(\s*(?:\d{1,3}\s*[:.]\s*)?end\s+(?:for|if|while|function|procedure))\s+([A-Za-z\\$][^/\n%#]{15,})$",
    re.IGNORECASE,
)


def _clean_algo_raw_lines(text: str) -> list[str]:
    if not text:
        return []
    raw = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    return [ln.strip() for ln in raw.splitlines() if ln.strip()]


def _is_algorithm_block_text(text: str) -> bool:
    lines = _clean_algo_raw_lines(text)
    if len(lines) < 3:
        return False
    head_plain = re.sub(r"^(?:#{1,6}\s+|\*\*)", "", lines[0]).strip("* ").strip()
    if not _ALGO_CAPTION_RE.match(head_plain) or _PROSE_REF_VERB_RE.match(head_plain):
        return False
    step_hits = sum(
        1 for ln in lines[1:]
        if re.match(r"^\d{1,3}\s*:\s*\S", ln)
        or _ALGO_META_START_RE.match(ln)
        or _ALGO_KW_LINE_RE.match(ln)
    )
    return step_hits >= 2


def _is_headerless_pseudocode_block(text: str) -> bool:
    lines = _clean_algo_raw_lines(text)
    if len(lines) < 3:
        return False
    if not (re.match(r"^\d{1,3}\s*:\s*\S", lines[0]) or _ALGO_META_START_RE.match(lines[0])):
        return False
    num_hits = sum(1 for ln in lines if re.match(r"^\d{1,3}\s*:\s*\S", ln))
    kw_hits = sum(1 for ln in lines if _ALGO_META_START_RE.match(ln) or _ALGO_KW_LINE_RE.match(ln))
    return num_hits >= 2 and (num_hits + kw_hits) >= 3


def _extract_ref_key(text: str) -> tuple[str, str] | None:
    s = (text or "").strip()
    m = _TABLE_CAPTION_RE.match(s)
    if m:
        return ("table", m.group(1).lower())
    m = _FIG_CAPTION_RE.match(s)
    if m:
        return ("fig", m.group(1).lower())
    m = _ALGO_CAPTION_RE.match(s)
    if m and not _PROSE_REF_VERB_RE.match(s):
        return ("algo", m.group(1).lower())
    return None


def _text_mentions_ref(text: str, ref_key: tuple[str, str] | None) -> bool:
    if not ref_key or not text:
        return False
    kind, num = ref_key
    esc = re.escape(num)
    if kind == "table":
        pat = rf"\b(?:Tables?|Tab\.?)\s*[^.\n]{{0,24}}?\b{esc}\b|表\s*{esc}\b"
    elif kind == "algo":
        pat = rf"\b(?:Algorithms?|Alg\.?)\s*[^.\n]{{0,24}}?\b{esc}\b|算法\s*{esc}\b"
    else:
        pat = rf"\b(?:Figs?\.?|Figures?|Schemes?|Charts?)\s*[^.\n]{{0,24}}?\b{esc}\b|图\s*{esc}\b"
    return bool(re.search(pat, text, re.IGNORECASE))


def _ends_with_terminal_punct(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return True
    return bool(_TERMINAL_PUNCT_RE.search(s))


_SECTION_LEADIN_RE = re.compile(
    r"^(?:Abstract|Index\s+Terms?|Keywords?|Key\s+words?|Nomenclature|Highlights|Summary|摘要|关键词)\s*[—–:\-]",
    re.IGNORECASE,
)
_TABLE_SUBHEAD_RE = re.compile(
    r"^(?:Case|Scenario|Stage|Group|Part|Phase|Set|Model|Test|Condition|案例|场景|阶段|工况)\s*"
    r"(?:[A-Za-z0-9]+|[IVX]+)\s*[:：.\-–—]",
    re.IGNORECASE,
)
_IEEE_AUTHOR_RE = re.compile(
    r"\b(?:(?:Senior|Student|Graduate\s+Student|Life)\s+)?(?:Member|Fellow),?\s+IEEE\b"
)
_AUTHOR_BIO_HEAD_RE = re.compile(
    r"^[A-Z][A-Za-z.\-]+\s+[A-Z][A-Za-z.\-]+(?:\s+[A-Z][A-Za-z.\-]+){0,2}\s*"
    r"(?:\([^)\n]{0,80}(?:Member|Fellow|IEEE|ACM)[^)\n]{0,40}\)\s*)?"
    r"(?:received\s+the\b|was\s+born\b|is\s+(?:currently|a|an|the|with)\b|joined\s+the\b|holds\s+the\b)"
)
_NEW_SENT_STARTER_RE = re.compile(
    r"^(?:The|This|These|Those|It|We|They|He|She|Here|There|However|Moreover|Furthermore|"
    r"Therefore|Thus|Hence|Meanwhile|Nevertheless|Specifically|Finally|First|Second|Third|"
    r"In|On|At|For|With|From|By|Under|During|After|Before|When|While|Where|If|Since|"
    r"Although|Though|Because|As|To)\b"
)
_FINITE_CLAUSE_VERB_RE = re.compile(
    r"\b(?:is|are|was|were|has|have|had|can|could|will|would|may|might|shall|should|must|"
    r"do|does|did|received|joined|obtained|graduated|works|worked|serves|served|"
    r"shows|presents|demonstrates|indicates|denotes|represents|begins|starts|provides|requires)\b"
)


def _is_stitchable_tail(text: str) -> bool:
    """True when `text` is a genuine prose paragraph ending mid-sentence."""
    s = (text or "").strip()
    if not s or _ends_with_terminal_punct(s):
        return False
    if (_BULLET_OR_REF_RE.match(s) and not _RUNIN_ENUM_PROSE_RE.match(s)) or _AFFILIATION_RE.match(s):
        return False
    if _TABLE_SUBHEAD_RE.match(s) and len(s) < 90:
        return False
    if s.startswith(("#", "<table", "<div", "$$")):
        return False
    if (
        _is_algorithm_block_text(s)
        or _is_headerless_pseudocode_block(s)
        or re.search(
            r"(?:^|\n|<br\s*/?>)\s*(?:\d{1,3}\s*[:.]\s*)?end\s+(?:for|if|while|function|procedure)\s*$",
            s,
            re.IGNORECASE,
        )
    ):
        return False
    # Guard against short standalone subheadings, author names, and keyword items.
    words = s.split()
    if len(s) < 35 and len(words) < 6 and not (
            len(words) >= 4 and re.search(r"\b(?:depends?|rel(?:y|ies)|is based|are based)\s+on$", s)):
        return False
    # Author line heuristic: IEEE/ACM membership tags, Elsevier asterisk markers,
    # or comma-separated capitalized author lists without English prose function words.
    if _IEEE_AUTHOR_RE.search(s):
        return False
    if "*" in s and len(s) < 160 and not re.search(r"\b(?:the|is|are|was|were|and|that|with|for|in|of|to)\b", s):
        return False
    if len(s) < 220 and s.count(",") >= 2 and not re.search(
        r"\b(?:the|is|are|was|were|be|been|have|has|had|can|could|will|would|may|might|"
        r"that|which|with|for|in|of|to|by|from|on|at|as|into|this|these|those|our|we|it)\b",
        s,
    ):
        tokens = [t.strip(",;*†‡()[]0123456789") for t in words]
        tokens = [t for t in tokens if t]
        if tokens and sum(1 for t in tokens if t[0].isupper()) / len(tokens) >= 0.7:
            return False
    return True


def _is_stitchable_head(text: str) -> bool:
    """True when `text` can validly continue an unfinished prose paragraph."""
    s = (text or "").strip()
    if not s:
        return False
    if (
        _BULLET_OR_REF_RE.match(s)
        or _AFFILIATION_RE.match(s)
        or _SECTION_LEADIN_RE.match(s)
        or _TABLE_SUBHEAD_RE.match(s)
        or _AUTHOR_BIO_HEAD_RE.match(s)
    ):
        return False
    if s.startswith(("#", "<table", "<div", "$$")):
        return False
    if _is_numbered_caption_text(s) or _is_algorithm_block_text(s) or _is_headerless_pseudocode_block(s):
        return False
    # Short standalone unnumbered heading (e.g. "Investment cost", "Planning layer")
    # has no terminal punctuation and starts uppercase.
    if len(s) < 40 and not _ends_with_terminal_punct(s) and not _LOWER_CONT_RE.match(s):
        return False
    return True


def _join_prose(a: str, b: str) -> str:
    left = (a or "").rstrip()
    right = (b or "").lstrip()
    if not left:
        return right
    if not right:
        return left
    # Rejoin trailing soft-hyphen word break at line/column/page boundary.
    if re.search(r"[A-Za-z]{2,}-$", left) and re.match(r"^[a-z]{2,}", right):
        # Preserve well-known compound prefixes (e.g. 'multi-', 'non-', 're-', 'co-', 'two-').
        prefix = re.search(r"([A-Za-z]+)-$", left).group(1).lower()
        if prefix not in {"non", "multi", "semi", "quasi", "sub", "pre", "post", "inter", "intra",
                          "over", "under", "cross", "self", "two", "three", "full", "half", "high",
                          "low", "long", "short", "real", "time", "load", "cost", "depth", "state",
                          "round", "fixed", "grid", "power", "energy", "cycle", "lead", "medium"}:
            return left[:-1] + right
    # Join CJK without inserting space; otherwise single space.
    if re.search(r"[\u4e00-\u9fff]$", left) and re.match(r"^[\u4e00-\u9fff]", right):
        return left + right
    return left + " " + right


def _find_central_gutter(
    boxes: list[tuple[float, float, float, float]],
    content_x1: float,
    content_x2: float,
    page_w: float,
) -> float | None:
    """Detect a central two-column gutter if the page has side-by-side columns."""
    content_w = content_x2 - content_x1
    if content_w <= 0 or (page_w > 0 and content_w < 0.55 * page_w) or len(boxes) < 2:
        return None
    tol = max(6.0, 0.015 * page_w)
    lo = content_x1 + 0.40 * content_w
    hi = content_x1 + 0.60 * content_w

    narrow = [b for b in boxes if (b[2] - b[0]) <= 0.58 * content_w]
    if len(narrow) < 2:
        return None

    candidates = [content_x1 + 0.50 * content_w]
    for b in narrow:
        if lo <= b[2] <= hi:
            candidates.append(b[2] + 1.0)
        if lo <= b[0] <= hi:
            candidates.append(b[0] - 1.0)

    best_gx = None
    best_score = (-1, -1, -1.0)
    for gx in candidates:
        if not (lo <= gx <= hi):
            continue
        left = [b for b in narrow if b[2] <= gx + tol]
        right = [b for b in narrow if b[0] >= gx - tol]
        if not left or not right:
            continue
        crossing = sum(1 for b in narrow if b[0] < gx - tol and b[2] > gx + tol)
        max_crossing = 0 if len(narrow) < 8 else max(1, int(0.08 * len(narrow)))
        if crossing > max_crossing:
            continue
        # Verify vertical overlap between at least one left and one right block.
        overlap = any(_y_overlap(lb, rb) > 0 for lb in left for rb in right)
        if not overlap:
            continue
        gap = min(rb[0] for rb in right) - max(lb[2] for lb in left)
        score = (-crossing, min(len(left), len(right)), len(left) + len(right), gap)
        if score > best_score:
            best_score = score
            best_gx = (max(lb[2] for lb in left) + min(rb[0] for rb in right)) / 2.0
    return best_gx


def _is_full_width_block(
    bbox: tuple[float, float, float, float],
    page_gutter: float | None,
    page_w: float,
    content_w: float,
) -> bool:
    """True only when a block crosses the central gutter AND spans > 60% of content width."""
    if page_gutter is None or content_w <= 0:
        return False
    tol = max(8.0, 0.02 * page_w)
    crosses = bbox[0] < page_gutter - tol and bbox[2] > page_gutter + tol
    return (crosses and bbox[0] < page_w * 0.5 < bbox[2]
            and (bbox[2] - bbox[0]) > 0.60 * content_w)


def _classify_column(
    bbox: tuple[float, float, float, float],
    page_gutter: float | None,
    page_w: float,
    content_w: float | None = None,
) -> str:
    if page_gutter is None:
        return "full"
    tol = max(8.0, 0.02 * page_w)
    if bbox[2] <= page_gutter + tol:
        return "left"
    if bbox[0] >= page_gutter - tol:
        return "right"
    # Strict full-width gate: must both cross the gutter AND exceed 60% content width.
    if not _is_full_width_block(bbox, page_gutter, page_w, content_w or page_w):
        xc = (bbox[0] + bbox[2]) / 2.0
        return "left" if xc < page_gutter else "right"
    return "full"


def _find_band_xcut(
    units: list[dict],
    content_x1: float,
    content_x2: float,
    page_w: float,
    page_gutter: float | None,
) -> tuple[list[dict], list[dict]] | None:
    """Attempt a clean vertical X-cut separating Left and Right columns."""
    if len(units) < 2:
        return None
    content_w = content_x2 - content_x1
    if content_w <= 0:
        return None
    # Never sub-split an already single-column slice (prevents wrap-around bio text
    # or indented lines inside one column from triggering fake X-cuts).
    slice_x1 = min(u["bbox"][0] for u in units)
    slice_x2 = max(u["bbox"][2] for u in units)
    if (slice_x2 - slice_x1) <= 0.56 * content_w:
        return None

    tol = max(6.0, 0.015 * page_w)

    # 1. First try the page's detected central gutter with strict full-width gating:
    #    only blocks crossing the gutter with width > 60% of content width block the cut;
    #    narrower blocks grazing the gutter are assigned to their center's column.
    if page_gutter is not None:
        if not any(_is_full_width_block(u["bbox"], page_gutter, page_w, content_w) for u in units):
            left = [
                u for u in units
                if _classify_column(u["bbox"], page_gutter, page_w, content_w) == "left"
            ]
            right = [
                u for u in units
                if _classify_column(u["bbox"], page_gutter, page_w, content_w) == "right"
            ]
            if left and right and len(left) + len(right) == len(units):
                return left, right

    # 2. Also test whitespace gaps between sorted x-intervals (handles asymmetric
    #    full-width bands like Elsevier's ARTICLE INFO | ABSTRACT).
    candidates: list[tuple[float, bool]] = []
    sorted_by_x = sorted(units, key=lambda u: (u["bbox"][0], u["bbox"][2]))
    max_x2 = sorted_by_x[0]["bbox"][2]
    for nxt in sorted_by_x[1:]:
        if nxt["bbox"][0] >= max_x2 - tol:
            gx = (max_x2 + nxt["bbox"][0]) / 2.0
            if content_x1 + 0.18 * content_w <= gx <= content_x1 + 0.82 * content_w:
                is_central = (content_x1 + 0.40 * content_w <= gx <= content_x1 + 0.60 * content_w)
                candidates.append((gx, is_central))
        if nxt["bbox"][2] > max_x2:
            max_x2 = nxt["bbox"][2]

    for gx, is_central in candidates:
        left = [u for u in units if u["bbox"][2] <= gx + tol]
        right = [u for u in units if u["bbox"][0] >= gx - tol]
        if not left or not right or (len(left) + len(right) != len(units)):
            continue
        direct_overlap = any(
            _y_overlap(lu["bbox"], ru["bbox"]) > 0.25 * min(
                lu["bbox"][3] - lu["bbox"][1], ru["bbox"][3] - ru["bbox"][1]
            )
            for lu in left for ru in right
        )
        if direct_overlap:
            return left, right
        if is_central and page_gutter is not None and abs(gx - page_gutter) <= 0.05 * content_w:
            return left, right
    return None


def _sort_body_units(
    units: list[dict],
    content_x1: float,
    content_x2: float,
    page_w: float,
    page_gutter: float | None,
) -> list[dict]:
    """Strictly order body blocks: X-cut (left->right) before Y-cut (top->bottom)."""
    if len(units) <= 1:
        return list(units)

    content_w = content_x2 - content_x1
    # Fast path: an already single-column slice is strictly top-to-bottom.
    slice_x1 = min(u["bbox"][0] for u in units)
    slice_x2 = max(u["bbox"][2] for u in units)
    if content_w > 0 and (slice_x2 - slice_x1) <= 0.56 * content_w:
        return sorted(units, key=lambda u: (u["bbox"][1], u["bbox"][0]))

    # 1. Try X-cut first so two-column flow is preserved even across full-width floats.
    xcut = _find_band_xcut(units, content_x1, content_x2, page_w, page_gutter)
    if xcut is not None:
        left, right = xcut
        return (
            _sort_body_units(left, content_x1, content_x2, page_w, page_gutter)
            + _sort_body_units(right, content_x1, content_x2, page_w, page_gutter)
        )

    # 2. Otherwise split into non-overlapping horizontal Y-bands (e.g. Title / Abstract / 2-col body).
    by_y = sorted(units, key=lambda u: (u["bbox"][1], u["bbox"][0]))
    bands: list[list[dict]] = []
    cur_band = [by_y[0]]
    cur_y2 = by_y[0]["bbox"][3]
    for u in by_y[1:]:
        if u["bbox"][1] >= cur_y2 - 2.0:
            bands.append(cur_band)
            cur_band = [u]
            cur_y2 = u["bbox"][3]
        else:
            cur_band.append(u)
            if u["bbox"][3] > cur_y2:
                cur_y2 = u["bbox"][3]
    bands.append(cur_band)

    if len(bands) > 1:
        # Coalesce consecutive columnar Y-bands (bands containing NO true full-width
        # block) into a single two-column region! This prevents right-column top blocks
        # (e.g. Eq. 3 on p3 or Eq. 41 on p7 when a left-column float sits above left prose)
        # from jumping ahead of the left column.
        def _band_has_full(band: list[dict]) -> bool:
            return page_gutter is not None and any(
                _is_full_width_block(u["bbox"], page_gutter, page_w, content_w)
                for u in band
            )

        merged_bands: list[list[dict]] = [bands[0]]
        for band in bands[1:]:
            prev = merged_bands[-1]
            if page_gutter is not None and (not _band_has_full(prev)) and (not _band_has_full(band)):
                merged_bands[-1] = prev + band
                continue
            combined = prev + band
            if _find_band_xcut(combined, content_x1, content_x2, page_w, page_gutter) is not None:
                merged_bands[-1] = combined
            else:
                merged_bands.append(band)
        if len(merged_bands) > 1:
            ordered: list[dict] = []
            for band in merged_bands:
                ordered.extend(_sort_body_units(band, content_x1, content_x2, page_w, page_gutter))
            return ordered

    # 3. Inseparable single band fallback.
    return sorted(units, key=lambda u: (u["bbox"][1], u["bbox"][0]))


def _has_intervening_body(
    a_bbox: tuple[float, float, float, float],
    b_bbox: tuple[float, float, float, float],
    body_bboxes: list[tuple[float, float, float, float]],
) -> bool:
    top = min(a_bbox[3], b_bbox[3])
    bot = max(a_bbox[1], b_bbox[1])
    if bot <= top + 2.0:
        return False
    strip = (min(a_bbox[0], b_bbox[0]), top, max(a_bbox[2], b_bbox[2]), bot)
    for bb in body_bboxes:
        cy = (bb[1] + bb[3]) / 2.0
        if top < cy < bot and _x_overlap_ratio(bb, strip) >= 0.30:
            return True
    return False


def _caption_compatible(cap_blk, float_blk, flt_kind: str | None = None) -> bool:
    # Note: PP-DocLayoutV4 emits `figure_title` for BOTH table captions and
    # figure captions (it has no separate `table_title` class). Judge compatibility
    # primarily by caption text prefix rather than rejecting `figure_title` on tables.
    cap_label = getattr(cap_blk, "label", "")
    flt_label = flt_kind or getattr(float_blk, "label", "")
    text = (getattr(cap_blk, "content", "") or "").strip()
    if flt_label == "algorithm":
        return bool(_ALGO_CAPTION_RE.match(text)) and not _PROSE_REF_VERB_RE.match(text)
    if flt_label == "table":
        if cap_label == "chart_title" or _FIG_CAPTION_RE.match(text) or _ALGO_CAPTION_RE.match(text):
            return False
        return True
    # image / chart
    if cap_label == "table_title" or _TABLE_CAPTION_RE.match(text) or _ALGO_CAPTION_RE.match(text):
        return False
    return True


def _pair_formulas(
    blocks: list,
    page_h: float,
    page_gutter: float | None,
    page_w: float,
    content_w: float | None = None,
) -> list[dict]:
    """Bind each `formula_number` block to its matching `display_formula` block."""
    consumed: set[int] = set()
    units: list[dict] = []
    formula_indices = [
        i for i, b in enumerate(blocks)
        if getattr(b, "label", "") in FORMULA_LABELS and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]
    num_indices = [
        i for i, b in enumerate(blocks)
        if getattr(b, "label", "") == "formula_number" and _valid_bbox(getattr(b, "bbox", None)) is not None
    ]

    pair_map: dict[int, int] = {}
    used_nums: set[int] = set()
    for fi in formula_indices:
        fb = _valid_bbox(blocks[fi].bbox)
        f_col = _classify_column(fb, page_gutter, page_w, content_w)
        f_yc = (fb[1] + fb[3]) / 2.0
        best_ni = None
        best_dist = float("inf")
        for ni in num_indices:
            if ni in used_nums:
                continue
            nb = _valid_bbox(blocks[ni].bbox)
            n_col = _classify_column(nb, page_gutter, page_w, content_w)
            if f_col != "full" and n_col != "full" and f_col != n_col:
                continue
            n_yc = (nb[1] + nb[3]) / 2.0
            dy = abs(n_yc - f_yc)
            if _y_overlap(fb, nb) > 0 or dy <= max(18.0, 0.025 * page_h):
                if dy < best_dist:
                    best_dist = dy
                    best_ni = ni
        if best_ni is not None:
            pair_map[fi] = best_ni
            used_nums.add(best_ni)

    for idx, blk in enumerate(blocks):
        if idx in consumed or idx in used_nums:
            continue
        bbox = _valid_bbox(getattr(blk, "bbox", None))
        if bbox is None:
            bbox = (0.0, float(idx), 1.0, float(idx) + 1.0)
        if idx in pair_map:
            ni = pair_map[idx]
            nb = _valid_bbox(blocks[ni].bbox) or bbox
            units.append({
                "kind": "formula",
                "blocks": [blk, blocks[ni]],
                "bbox": _union_bbox([bbox, nb]),
                "orig_idx": idx,
            })
            consumed.add(idx)
            consumed.add(ni)
        else:
            kind = getattr(blk, "label", "text")
            txt = (getattr(blk, "content", "") or "").strip()
            if kind == "text" and (_is_algorithm_block_text(txt) or _is_headerless_pseudocode_block(txt)):
                kind = "algorithm"
            units.append({
                "kind": kind,
                "blocks": [blk],
                "bbox": bbox,
                "orig_idx": idx,
            })
            consumed.add(idx)
    return units


def reorder_page_blocks(
    blocks: list,
    page_w: float,
    page_h: float,
    *,
    ignored_labels: set[str] | frozenset[str] | None = None,
) -> list:
    """Decouple floats from two-column body flow, sort body strictly left->right,
    stitch intra-page broken sentences, and insert bound float groups cleanly.
    """
    if len(blocks) <= 1:
        return list(blocks)

    ignore = set(DEFAULT_IGNORED_LABELS)
    if ignored_labels:
        ignore.update(ignored_labels)

    active: list = []
    ignored: list = []
    for blk in blocks:
        if getattr(blk, "label", "") in ignore:
            ignored.append(blk)
        else:
            active.append(blk)

    if len(active) <= 1:
        return active + ignored

    valid_boxes = [_valid_bbox(getattr(b, "bbox", None)) for b in active]
    valid_boxes = [b for b in valid_boxes if b is not None]
    if not valid_boxes:
        return active + ignored

    content_x1 = min(b[0] for b in valid_boxes)
    content_x2 = max(b[2] for b in valid_boxes)
    content_w = content_x2 - content_x1
    if page_w <= 0:
        page_w = content_x2
    if page_h <= 0:
        page_h = max(b[3] for b in valid_boxes)

    page_gutter = _find_central_gutter(valid_boxes, content_x1, content_x2, page_w)
    units = _pair_formulas(active, page_h, page_gutter, page_w, content_w)

    # Separate float anchors, caption candidates, footnote candidates, and body units.
    float_indices = [i for i, u in enumerate(units) if u["kind"] in FLOAT_ANCHOR_LABELS]
    if not float_indices:
        # Pure body page: still apply strict two-column ordering & stitching!
        ordered_body = _sort_body_units(units, content_x1, content_x2, page_w, page_gutter)
        stitched = _stitch_body_units(ordered_body)
        return [b for u in stitched for b in u["blocks"]] + ignored

    # Identify explicit captions, text-labeled captions, and table footnotes.
    caption_indices: list[int] = []
    footnote_indices: list[int] = []
    for i, u in enumerate(units):
        if i in float_indices:
            continue
        lbl = u["kind"]
        txt = (getattr(u["blocks"][0], "content", "") or "").strip()
        if lbl in CAPTION_LABELS:
            caption_indices.append(i)
        elif lbl in FOOTNOTE_LABELS:
            footnote_indices.append(i)
        elif lbl == "text" and len(txt) <= 450 and _is_numbered_caption_text(txt):
            # Only treat as caption if adjacent to a compatible float.
            for fi in float_indices:
                fb = units[fi]["bbox"]
                if not _caption_compatible(u["blocks"][0], units[fi]["blocks"][0], units[fi]["kind"]):
                    continue
                gap = min(abs(fb[1] - u["bbox"][3]), abs(u["bbox"][1] - fb[3]))
                if gap <= 0.08 * page_h and _x_overlap_ratio(u["bbox"], fb) >= 0.20:
                    caption_indices.append(i)
                    break
        elif lbl == "text" and len(txt) <= 240 and _TABLE_NOTE_RE.match(txt):
            for fi in float_indices:
                if units[fi]["kind"] != "table":
                    continue
                fb = units[fi]["bbox"]
                gap_below = u["bbox"][1] - fb[3]
                if -8.0 <= gap_below <= 0.035 * page_h and _x_overlap_ratio(u["bbox"], fb) >= 0.25:
                    footnote_indices.append(i)
                    break

    reserved = set(float_indices) | set(caption_indices) | set(footnote_indices)
    raw_body_units = [units[i] for i in range(len(units)) if i not in reserved]
    raw_body_bboxes = [u["bbox"] for u in raw_body_units]

    # Detect narrow side-wrapped inset images (e.g. IEEE author biography portraits)
    # whose body prose wraps alongside them inside the same column.
    col_ref_w = (content_w / 2.0) if page_gutter is not None else content_w
    side_wrapped_floats: set[int] = set()
    for fi in float_indices:
        if units[fi]["kind"] not in IMAGE_LABELS:
            continue
        ab = units[fi]["bbox"]
        aw, ah = ab[2] - ab[0], ab[3] - ab[1]
        if col_ref_w <= 0 or aw > 0.48 * col_ref_w or ah <= 0:
            continue
        f_col = _classify_column(ab, page_gutter, page_w, content_w)
        y_cov = 0.0
        for bu in raw_body_units:
            if bu["kind"] != "text":
                continue
            bb = bu["bbox"]
            b_col = _classify_column(bb, page_gutter, page_w, content_w)
            if f_col != "full" and b_col != "full" and f_col != b_col:
                continue
            if _x_overlap_ratio(ab, bb) < 0.15:
                y_cov += _y_overlap(ab, bb)
        if y_cov >= 0.45 * ah:
            side_wrapped_floats.add(fi)

    # Bind captions & footnotes to their parent float anchor.
    float_groups: dict[int, dict] = {
        fi: {
            "anchor_idx": fi,
            "anchor": units[fi],
            "above": [],
            "below": [],
            "notes": [],
        }
        for fi in float_indices
    }
    bound_indices: set[int] = set(float_indices)

    # Sort captions closest-to-float first so multi-line captions attach cleanly.
    def _cap_min_dist(ci: int) -> float:
        cb = units[ci]["bbox"]
        best = float("inf")
        for fi in float_indices:
            if not _caption_compatible(units[ci]["blocks"][0], units[fi]["blocks"][0], units[fi]["kind"]):
                continue
            ab = units[fi]["bbox"]
            d = min(abs(ab[1] - cb[3]), abs(cb[1] - ab[3]))
            if d < best:
                best = d
        return best

    remaining_caps = sorted(caption_indices, key=_cap_min_dist)
    for _pass in range(3):
        progressed = False
        still_unmatched = []
        for ci in remaining_caps:
            cu = units[ci]
            cb = cu["bbox"]
            c_col = _classify_column(cb, page_gutter, page_w, content_w)
            best_fi = None
            best_pos = None
            best_score = float("inf")
            for fi in float_indices:
                grp = float_groups[fi]
                anchor_u = grp["anchor"]
                ab = anchor_u["bbox"]
                # Include already-attached captions when checking stacked caption gap.
                ref_boxes = [ab] + [units[x]["bbox"] for x in grp["above"] + grp["below"]]
                gb = _union_bbox(ref_boxes)
                f_col = _classify_column(ab, page_gutter, page_w, content_w)
                if not _caption_compatible(cu["blocks"][0], anchor_u["blocks"][0], anchor_u["kind"]):
                    continue
                if c_col != "full" and f_col != "full" and c_col != f_col:
                    continue
                if _x_overlap_ratio(cb, gb) < 0.20 and not (
                    cb[0] >= gb[0] - 15 and cb[2] <= gb[2] + 15
                ):
                    continue
                if _has_intervening_body(cb, ab, raw_body_bboxes):
                    continue
                max_gap = 0.09 * page_h if _pass == 0 else 0.045 * page_h
                gap_above = min(gb[1] - cb[3], ab[1] - cb[3])
                in_above_band = (gb[1] - 12.0 <= cb[1] and cb[3] <= ab[1] + 12.0)
                if (-12.0 <= gap_above <= max_gap) or in_above_band:
                    # Tables strongly prefer captions above; figures tolerate above.
                    penalty = 0.0 if anchor_u["kind"] == "table" else 0.02 * page_h
                    score = max(0.0, ab[1] - cb[3]) + penalty
                    if score < best_score:
                        best_score = score
                        best_fi = fi
                        best_pos = "above"
                gap_below = min(cb[1] - gb[3], cb[1] - ab[3])
                in_below_band = (ab[3] - 12.0 <= cb[1] and cb[3] <= gb[3] + 12.0)
                if (-12.0 <= gap_below <= max_gap) or in_below_band:
                    penalty = 0.0 if anchor_u["kind"] != "table" else 0.04 * page_h
                    score = max(0.0, cb[1] - ab[3]) + penalty
                    if score < best_score:
                        best_score = score
                        best_fi = fi
                        best_pos = "below"
            if best_fi is not None:
                float_groups[best_fi][best_pos].append(ci)
                bound_indices.add(ci)
                progressed = True
            else:
                still_unmatched.append(ci)
        remaining_caps = still_unmatched
        if not progressed or not remaining_caps:
            break

    # Bind footnotes directly below floats.
    for ni in footnote_indices:
        nu = units[ni]
        nb = nu["bbox"]
        n_col = _classify_column(nb, page_gutter, page_w, content_w)
        best_fi = None
        best_gap = float("inf")
        for fi in float_indices:
            if fi in side_wrapped_floats:
                continue
            grp = float_groups[fi]
            ref_boxes = [grp["anchor"]["bbox"]] + [units[x]["bbox"] for x in grp["below"]]
            gb = _union_bbox(ref_boxes)
            f_col = _classify_column(grp["anchor"]["bbox"], page_gutter, page_w, content_w)
            if n_col != "full" and f_col != "full" and n_col != f_col:
                continue
            if _x_overlap_ratio(nb, gb) < 0.20:
                continue
            if _has_intervening_body(nb, gb, raw_body_bboxes):
                continue
            gap_below = nb[1] - gb[3]
            if not (-10.0 <= gap_below <= 0.045 * page_h):
                continue
            # If this is an image (not table) and a same-column body text block sits
            # immediately above the footnote ending mid-sentence, keep it in body prose.
            if grp["anchor"]["kind"] != "table":
                has_closer_unfinished_body = False
                for bu in raw_body_units:
                    if bu["kind"] != "text":
                        continue
                    bb = bu["bbox"]
                    b_col = _classify_column(bb, page_gutter, page_w, content_w)
                    if n_col != "full" and b_col != "full" and n_col != b_col:
                        continue
                    b_gap = nb[1] - bb[3]
                    if -6.0 <= b_gap <= max(12.0, gap_below + 2.0):
                        b_txt = (getattr(bu["blocks"][0], "content", "") or "").strip()
                        if _is_stitchable_tail(b_txt):
                            has_closer_unfinished_body = True
                            break
                if has_closer_unfinished_body:
                    continue
            if gap_below < best_gap:
                best_gap = gap_below
                best_fi = fi
        if best_fi is not None:
            float_groups[best_fi]["notes"].append(ni)
            bound_indices.add(ni)

    # Finalize bound float group objects.
    bound_floats: list[dict] = []
    for fi in float_indices:
        grp = float_groups[fi]
        above_idx = sorted(grp["above"], key=lambda x: (units[x]["bbox"][1], units[x]["bbox"][0]))
        below_idx = sorted(grp["below"], key=lambda x: (units[x]["bbox"][1], units[x]["bbox"][0]))
        notes_idx = sorted(grp["notes"], key=lambda x: (units[x]["bbox"][1], units[x]["bbox"][0]))
        member_indices = above_idx + [fi] + below_idx + notes_idx
        member_blocks = [b for mi in member_indices for b in units[mi]["blocks"]]
        group_bbox = _union_bbox([units[mi]["bbox"] for mi in member_indices])
        caption_text = " ".join(
            (getattr(units[ci]["blocks"][0], "content", "") or "").strip()
            for ci in (above_idx + below_idx)
        )
        if not caption_text and grp["anchor"]["kind"] == "algorithm":
            algo_lines = _clean_algo_raw_lines(getattr(grp["anchor"]["blocks"][0], "content", "") or "")
            if algo_lines:
                caption_text = re.sub(r"^(?:#{1,6}\s+|\*\*)", "", algo_lines[0]).strip("* ").strip()
        bound_floats.append({
            "kind": grp["anchor"]["kind"],
            "anchor_block": grp["anchor"]["blocks"][0],
            "above_blocks": [b for mi in above_idx for b in units[mi]["blocks"]],
            "below_blocks": [b for mi in below_idx for b in units[mi]["blocks"]],
            "note_blocks": [b for mi in notes_idx for b in units[mi]["blocks"]],
            "blocks": member_blocks,
            "bbox": group_bbox,
            "anchor_bbox": grp["anchor"]["bbox"],
            "col": _classify_column(group_bbox, page_gutter, page_w, content_w),
            "ref_key": _extract_ref_key(caption_text),
            "orig_idx": fi,
        })

    # Remaining units (including any orphan unmatched captions/notes) stay in body flow.
    body_units = [units[i] for i in range(len(units)) if i not in bound_indices]
    if not body_units:
        bound_floats = _merge_continuation_tables(bound_floats, [], page_h, page_gutter is not None)
        bound_floats.sort(key=lambda f: (0 if f["col"] != "right" else 1, f["bbox"][1], f["bbox"][0]))
        return [b for f in bound_floats for b in f["blocks"]] + ignored

    ordered_body = _sort_body_units(body_units, content_x1, content_x2, page_w, page_gutter)
    for u in ordered_body:
        u["col"] = _classify_column(u["bbox"], page_gutter, page_w, content_w)
        u["spans"] = [(u["col"], u["bbox"][1], u["bbox"][3])]

    # Merge stacked and cross-column continuation tables (e.g. Table XII split across columns)
    # and group multi-panel / cross-column split figures (e.g. Fig. 13, Fig. 22) cleanly.
    bound_floats = _merge_continuation_tables(bound_floats, ordered_body, page_h, page_gutter is not None)
    bound_floats = _group_and_order_subfigure_floats(
        bound_floats, ordered_body, page_w, page_h, page_gutter is not None
    )

    stitched_body = _stitch_body_units(ordered_body)

    # Insert each bound float group after its nearest complete paragraph boundary.
    merged_blocks = _insert_floats_into_body(stitched_body, bound_floats, page_gutter is not None)
    return merged_blocks + ignored


def _parse_table_rows(table_html: str) -> list[list[tuple[str, dict[str, str], str]]]:
    if not table_html or "<table" not in table_html.lower():
        return []
    parser = _SimpleTableParser()
    parser.feed(table_html)
    parser.close()
    if parser.nested_table:
        return []
    return parser.rows


def _row_col_width(row: list[tuple[str, dict[str, str], str]]) -> int:
    total = 0
    for _tag, attrs, _inner in row:
        try:
            total += max(1, int(attrs.get("colspan") or 1))
        except ValueError:
            total += 1
    return total


def _compute_table_logical_row_widths(
    rows: list[list[tuple[str, dict[str, str], str]]],
) -> tuple[int, list[int]]:
    """Compute `(max_cols, per_row_logical_width)` accounting for both `colspan` and `rowspan`."""
    if not rows:
        return 0, []
    occupied: set[tuple[int, int]] = set()
    row_widths: list[int] = []
    max_cols = 0
    n_rows = len(rows)
    for r, row in enumerate(rows):
        c = 0
        for _tag, attrs, _inner in row:
            while (r, c) in occupied:
                c += 1
            try:
                rs = min(n_rows - r, max(1, int(attrs.get("rowspan") or 1)))
            except ValueError:
                rs = 1
            try:
                cs = max(1, int(attrs.get("colspan") or 1))
            except ValueError:
                cs = 1
            for dr in range(rs):
                for dc in range(cs):
                    occupied.add((r + dr, c + dc))
            c += cs
        while (r, c) in occupied:
            c += 1
        rightmost = max((col + 1 for (rr, col) in occupied if rr == r), default=c)
        width_r = max(c, rightmost)
        row_widths.append(width_r)
        if width_r > max_cols:
            max_cols = width_r
    return max_cols, row_widths


def _table_col_count(rows: list[list[tuple[str, dict[str, str], str]]]) -> int:
    return _compute_table_logical_row_widths(rows)[0]


def _row_is_full_subhead(row: list[tuple[str, dict[str, str], str]], ncols: int) -> bool:
    if len(row) != 1 or ncols < 2:
        return False
    try:
        cs = int(row[0][1].get("colspan") or 1)
    except ValueError:
        cs = 1
    return cs >= ncols


def _row_looks_numeric_data(row: list[tuple[str, dict[str, str], str]]) -> bool:
    if len(row) < 2:
        return False
    num_cells = 0
    non_empty = 0
    for _tag, _attrs, inner in row:
        txt = _strip_html_tags(inner)
        if not txt:
            continue
        non_empty += 1
        if re.search(r"^\s*[+-]?\d+(?:\.\d+)?(?:\s*%|\s*°)?\s*$", txt):
            num_cells += 1
    return non_empty >= 2 and num_cells >= max(2, int(0.5 * non_empty))


def _render_table_rows(rows: list[list[tuple[str, dict[str, str], str]]]) -> str:
    tr_parts: list[str] = []
    for row in rows:
        td_parts: list[str] = []
        for tag, attrs, inner in row:
            attr_s = "".join(f' {k}="{v}"' if v != "" else f" {k}" for k, v in attrs.items())
            td_parts.append(f"<{tag}{attr_s}>{inner}</{tag}>")
        tr_parts.append("<tr>" + "".join(td_parts) + "</tr>")
    return "<table border=1 style='margin: auto; word-wrap: break-word;'>" + "".join(tr_parts) + "</table>"


def _norm_cell_text(s: str) -> str:
    return re.sub(r"\s+", " ", _strip_html_tags(s or "")).strip().lower()


def _is_continuation_table_html(
    parent_rows: list[list[tuple[str, dict[str, str], str]]],
    cont_rows: list[list[tuple[str, dict[str, str], str]]],
) -> tuple[bool, bool]:
    """Return `(is_continuation, drop_first_row_as_dup_header)`."""
    if not parent_rows or not cont_rows:
        return False, False
    p_cols = _table_col_count(parent_rows)
    c_cols = _table_col_count(cont_rows)
    if p_cols < 2 or p_cols != c_cols:
        return False, False
    first_c = cont_rows[0]
    # 1. Continuation begins with a full-width sub-section banner row (e.g. `Case 3: ...`).
    if _row_is_full_subhead(first_c, c_cols):
        return True, False
    # 2. Continuation repeats the parent table's exact column header row.
    if len(first_c) == len(parent_rows[0]) and [
        _norm_cell_text(c[2]) for c in first_c
    ] == [_norm_cell_text(c[2]) for c in parent_rows[0]]:
        return True, True
    # 3. Headerless data continuation: first row is numeric data while parent's first row is header text.
    if _row_looks_numeric_data(first_c) and not _row_looks_numeric_data(parent_rows[0]):
        return True, False
    return False, False


def _merge_two_table_groups(parent: dict, cont: dict, drop_dup_header: bool) -> None:
    """Merge continuation table float group `cont` into `parent` in-place."""
    p_blk = parent["anchor_block"]
    c_blk = cont["anchor_block"]
    p_rows = _parse_table_rows(getattr(p_blk, "content", "") or "")
    c_rows = _parse_table_rows(getattr(c_blk, "content", "") or "")
    if not p_rows or not c_rows:
        return
    ncols = _table_col_count(p_rows)
    if drop_dup_header and len(c_rows) > 1:
        c_rows = c_rows[1:]

    # Convert a trailing non-footnote sub-header attached to `parent` (e.g. `Case 2: ...`
    # sitting at bottom of left column) into an inline `<td colspan=N>` banner row.
    sep_rows: list[list[tuple[str, dict[str, str], str]]] = []
    kept_parent_notes: list = []
    for nb in parent.get("note_blocks") or []:
        ntxt = (getattr(nb, "content", "") or "").strip()
        if (
            ntxt
            and not _TABLE_NOTE_RE.match(ntxt)
            and not ntxt.endswith(".")
            and len(ntxt) <= 120
            and not _row_is_full_subhead(c_rows[0], ncols)
        ):
            sep_rows.append([("td", {"colspan": str(ncols), "style": "text-align: center; word-wrap: break-word;"}, ntxt)])
        else:
            kept_parent_notes.append(nb)

    # Also check external unnumbered sub-caption above `cont`: drop if it duplicates
    # `cont`'s first colspan subhead row, otherwise convert it to a colspan banner row.
    first_c_norm = _norm_cell_text(c_rows[0][0][2]) if _row_is_full_subhead(c_rows[0], ncols) else ""
    for ab in cont.get("above_blocks") or []:
        atxt = (getattr(ab, "content", "") or "").strip()
        if not atxt:
            continue
        if first_c_norm and _norm_cell_text(atxt) == first_c_norm:
            continue
        sep_rows.append([("td", {"colspan": str(ncols), "style": "text-align: center; word-wrap: break-word;"}, atxt)])

    merged_rows = p_rows + sep_rows + c_rows
    new_blk = copy.copy(p_blk)
    new_blk.content = _render_table_rows(merged_rows)
    parent["anchor_block"] = new_blk
    parent["note_blocks"] = kept_parent_notes + list(cont.get("note_blocks") or [])
    parent["below_blocks"] = list(parent.get("below_blocks") or []) + list(cont.get("below_blocks") or [])
    parent["blocks"] = (
        list(parent.get("above_blocks") or [])
        + [new_blk]
        + list(parent["below_blocks"])
        + list(parent["note_blocks"])
    )


def _merge_continuation_tables(
    floats: list[dict],
    ordered_body: list[dict],
    page_h: float,
    is_two_col: bool,
) -> list[dict]:
    """Merge stacked same-column and cross-column (bottom-left -> top-right) continuation tables."""
    if len(floats) < 2:
        return floats

    # Work in column reading order: full/left top-to-bottom, then right top-to-bottom.
    def _order_key(f: dict):
        c = f["col"]
        rank = 0 if c == "left" else (2 if c == "right" else 1)
        return (rank, f["bbox"][1], f["bbox"][0])

    ordered = sorted(floats, key=_order_key)

    # Pass 1: Merge vertically stacked continuation tables within the same column.
    stacked: list[dict] = []
    for flt in ordered:
        if (
            stacked
            and stacked[-1]["kind"] == "table"
            and flt["kind"] == "table"
            and flt["ref_key"] is None
            and stacked[-1]["col"] == flt["col"]
        ):
            prev = stacked[-1]
            gap = flt["bbox"][1] - prev["bbox"][3]
            if -12.0 <= gap <= 0.06 * page_h:
                same_col_body = [
                    u["bbox"] for u in ordered_body
                    if u.get("col") in {prev["col"], "full"}
                ]
                if not _has_intervening_body(prev["bbox"], flt["bbox"], same_col_body):
                    p_rows = _parse_table_rows(getattr(prev["anchor_block"], "content", "") or "")
                    c_rows = _parse_table_rows(getattr(flt["anchor_block"], "content", "") or "")
                    is_cont, drop_hdr = _is_continuation_table_html(p_rows, c_rows)
                    if is_cont:
                        _merge_two_table_groups(prev, flt, drop_hdr)
                        prev["bbox"] = _union_bbox([prev["bbox"], flt["bbox"]])
                        continue
        stacked.append(flt)

    if not is_two_col or len(stacked) < 2:
        return stacked

    # Pass 2: Merge a bottom-of-left-column table with a top-of-right-column continuation table.
    left_body = [u for u in ordered_body if u.get("col") == "left"]
    right_body = [u for u in ordered_body if u.get("col") == "right"]
    left_tables = [i for i, f in enumerate(stacked) if f["kind"] == "table" and f["col"] == "left"]
    right_tables = [i for i, f in enumerate(stacked) if f["kind"] == "table" and f["col"] == "right"]

    if left_tables and right_tables:
        li = left_tables[-1]
        ri = right_tables[0]
        lt, rt = stacked[li], stacked[ri]
        if rt["ref_key"] is None:
            no_left_body_below = not any(
                (u["bbox"][1] + u["bbox"][3]) / 2.0 > lt["bbox"][3] - 4.0
                for u in left_body
            )
            no_right_body_above = not any(
                (u["bbox"][1] + u["bbox"][3]) / 2.0 < rt["bbox"][1] + 4.0
                for u in right_body
            )
            if no_left_body_below and no_right_body_above:
                p_rows = _parse_table_rows(getattr(lt["anchor_block"], "content", "") or "")
                c_rows = _parse_table_rows(getattr(rt["anchor_block"], "content", "") or "")
                is_cont, drop_hdr = _is_continuation_table_html(p_rows, c_rows)
                if is_cont:
                    _merge_two_table_groups(lt, rt, drop_hdr)
                    stacked.pop(ri)

    return stacked


_SUBFIG_TAG_RE = re.compile(r"^\(\s*([a-z])\s*\)$", re.IGNORECASE)


def _sort_float_blocks_row_wise(items: list[dict]) -> list[dict]:
    """Order subfigure float items row-by-row (top->bottom) and left->right within each row."""
    if len(items) <= 1:
        return list(items)
    by_y = sorted(items, key=lambda f: (f["anchor_bbox"][1], f["anchor_bbox"][0]))
    rows: list[list[dict]] = []
    for item in by_y:
        ab = item["anchor_bbox"]
        ah = ab[3] - ab[1]
        placed = False
        for row in rows:
            rb = row[0]["anchor_bbox"]
            rh = rb[3] - rb[1]
            if min(ah, rh) > 0 and _y_overlap(ab, rb) >= 0.45 * min(ah, rh):
                row.append(item)
                placed = True
                break
        if not placed:
            rows.append([item])
    ordered: list[dict] = []
    for row in sorted(rows, key=lambda r: min(x["anchor_bbox"][1] for x in r)):
        row.sort(key=lambda x: (x["anchor_bbox"][0], x["anchor_bbox"][1]))
        ordered.extend(row)
    return ordered


def _group_and_order_subfigure_floats(
    floats: list[dict],
    ordered_body: list[dict],
    page_w: float,
    page_h: float,
    is_two_col: bool,
) -> list[dict]:
    """Bind adjacent uncaptioned sibling subfigures (e.g. Fig. 22 left+right waveforms)
    and cross-column split multi-part figures (e.g. Fig. 13 (a) bottom-left + (b) top-right)
    into single row-wise ordered float units.
    """
    if len(floats) < 2:
        return floats

    # Pass 1: Bind side-by-side sibling image/chart floats sharing the same row directly
    # above a shared `Fig.` caption (handles Fig. 22 even when no page_image crop ran).
    consumed: set[int] = set()
    merged_list: list[dict] = []
    for i, flt in enumerate(floats):
        if i in consumed:
            continue
        if flt["kind"] in IMAGE_LABELS and flt["ref_key"] and flt["ref_key"][0] == "fig":
            # Look for uncaptioned same-row sibling image(s) directly above this figure's caption.
            cap_boxes = [
                _valid_bbox(getattr(b, "bbox", None))
                for b in flt.get("below_blocks") or []
                if _valid_bbox(getattr(b, "bbox", None)) is not None
            ]
            siblings = [i]
            ab_i = flt["anchor_bbox"]
            hi = ab_i[3] - ab_i[1]
            for j, other in enumerate(floats):
                if j == i or j in consumed:
                    continue
                if other["kind"] not in IMAGE_LABELS or other["ref_key"] is not None:
                    continue
                ab_j = other["anchor_bbox"]
                hj = ab_j[3] - ab_j[1]
                if min(hi, hj) <= 0 or _y_overlap(ab_i, ab_j) < 0.45 * min(hi, hj):
                    continue
                x_gap = max(ab_i[0], ab_j[0]) - min(ab_i[2], ab_j[2])
                if not (-20.0 <= x_gap <= 0.12 * page_w):
                    continue
                # Must align horizontally with the shared caption OR sit in the same column.
                aligns_cap = any(_x_overlap_ratio(ab_j, cb) >= 0.20 for cb in cap_boxes)
                if aligns_cap or other["col"] == flt["col"]:
                    siblings.append(j)
            if len(siblings) >= 2:
                sib_items = _sort_float_blocks_row_wise([floats[k] for k in siblings])
                # Emit each subfigure (with its own sub-label if any) in strict left->right order,
                # followed by the shared `Fig. N.` caption at the end!
                shared_below: list = []
                body_parts: list = []
                for s in sib_items:
                    body_parts.extend(s.get("above_blocks") or [])
                    body_parts.append(s["anchor_block"])
                    for bb in s.get("below_blocks") or []:
                        btxt = (getattr(bb, "content", "") or "").strip()
                        if _FIG_CAPTION_RE.match(btxt):
                            shared_below.append(bb)
                        else:
                            body_parts.append(bb)
                    body_parts.extend(s.get("note_blocks") or [])
                group_bbox = _union_bbox([s["bbox"] for s in sib_items])
                new_flt = dict(flt)
                new_flt["blocks"] = body_parts + shared_below
                new_flt["bbox"] = group_bbox
                new_flt["col"] = "full" if any(s["col"] != sib_items[0]["col"] for s in sib_items) else sib_items[0]["col"]
                merged_list.append(new_flt)
                consumed.update(siblings)
                continue
        merged_list.append(flt)
        consumed.add(i)

    if not is_two_col or len(merged_list) < 2:
        return merged_list

    # Pass 2: Cross-column split multi-part figure merge (e.g. Fig. 13: `(a)` at bottom-left,
    # `(b)` + `Fig. 13.` at top-right).
    left_body = [u for u in ordered_body if u.get("col") == "left"]
    right_body = [u for u in ordered_body if u.get("col") == "right"]
    left_figs = [i for i, f in enumerate(merged_list) if f["kind"] in IMAGE_LABELS and f["col"] == "left"]
    right_figs = [i for i, f in enumerate(merged_list) if f["kind"] in IMAGE_LABELS and f["col"] == "right"]
    if left_figs and right_figs:
        li = max(left_figs, key=lambda idx: merged_list[idx]["bbox"][3])
        ri = min(right_figs, key=lambda idx: merged_list[idx]["bbox"][1])
        lf, rf = merged_list[li], merged_list[ri]
        l_sub = " ".join((getattr(b, "content", "") or "").strip() for b in lf.get("below_blocks") or []).strip()
        r_below_txts = [(getattr(b, "content", "") or "").strip() for b in rf.get("below_blocks") or []]
        has_r_sub = any(_SUBFIG_TAG_RE.match(t) for t in r_below_txts)
        if (
            lf["ref_key"] is None
            and _SUBFIG_TAG_RE.match(l_sub)
            and rf["ref_key"] is not None
            and rf["ref_key"][0] == "fig"
            and has_r_sub
        ):
            no_left_body_below = not any(
                (u["bbox"][1] + u["bbox"][3]) / 2.0 > lf["bbox"][3] - 4.0
                for u in left_body
            )
            no_right_body_above = not any(
                (u["bbox"][1] + u["bbox"][3]) / 2.0 < rf["bbox"][1] + 4.0
                for u in right_body
            )
            if no_left_body_below and no_right_body_above:
                lf["blocks"] = list(lf["blocks"]) + list(rf["blocks"])
                lf["ref_key"] = rf["ref_key"]
                merged_list.pop(ri)

    return merged_list


def _stitch_body_units(ordered_body: list[dict]) -> list[dict]:
    """Stitch adjacent body `text` blocks when the earlier one ends mid-sentence."""
    if len(ordered_body) < 2:
        return list(ordered_body)
    out: list[dict] = []
    for u in ordered_body:
        u_is_prose = u["kind"] == "text" or (
            u["kind"] in FOOTNOTE_LABELS
            and len(u["blocks"]) == 1
            and not _TABLE_NOTE_RE.match((getattr(u["blocks"][0], "content", "") or "").strip())
        )
        if (
            out
            and out[-1]["kind"] == "text"
            and u_is_prose
            and len(out[-1]["blocks"]) == 1
            and len(u["blocks"]) == 1
        ):
            prev_blk = out[-1]["blocks"][0]
            curr_blk = u["blocks"][0]
            prev_txt = getattr(prev_blk, "content", "") or ""
            curr_txt = getattr(curr_blk, "content", "") or ""
            if _is_stitchable_tail(prev_txt) and _is_stitchable_head(curr_txt):
                merged_blk = copy.copy(prev_blk)
                merged_blk.content = _join_prose(prev_txt, curr_txt)
                merged_spans = list(out[-1].get("spans") or []) + list(u.get("spans") or [])
                out[-1] = {
                    "kind": "text",
                    "blocks": [merged_blk],
                    "bbox": _union_bbox([out[-1]["bbox"], u["bbox"]]),
                    "col": out[-1].get("col", "full"),
                    "spans": merged_spans,
                    "orig_idx": out[-1]["orig_idx"],
                }
                continue
        out.append(u)
    return out


def _is_complete_boundary(body: list[dict], idx: int) -> bool:
    """True if inserting a float immediately AFTER `body[idx]` won't split a heading or sentence."""
    u = body[idx]
    if u["kind"] in HEADING_LABELS:
        return False
    if u["kind"] == "formula":
        # Don't insert between a display formula and its `where ...` / lowercase continuation.
        if idx + 1 < len(body) and body[idx + 1]["kind"] == "text":
            nxt = (getattr(body[idx + 1]["blocks"][0], "content", "") or "").strip()
            if _LOWER_CONT_RE.match(nxt):
                return False
        return True
    txt = (getattr(u["blocks"][-1], "content", "") or "").strip()
    if not txt:
        return True
    # Avoid breaking between an incomplete sentence and its following display formula.
    if not _ends_with_terminal_punct(txt):
        return False
    if idx + 1 < len(body) and body[idx + 1]["kind"] == "formula":
        if txt.endswith(":"):
            return False
    return True


def _unit_precedes_float_in_col(unit: dict, flt: dict) -> bool:
    f_yc = (flt["bbox"][1] + flt["bbox"][3]) / 2.0
    f_col = flt["col"]
    for col, y1, y2 in unit.get("spans") or [(unit.get("col", "full"), unit["bbox"][1], unit["bbox"][3])]:
        # Right-column floats must never treat top-of-page full-width banners as
        # preceding anchors, or they would jump ahead of the entire left column.
        if f_col == "right":
            if col == "right" and (y1 + y2) / 2.0 < f_yc:
                return True
        elif f_col == "left":
            if col in {"left", "full"} and (y1 + y2) / 2.0 < f_yc:
                return True
        else:
            if (y1 + y2) / 2.0 < f_yc:
                return True
    return False


def _unit_in_col(unit: dict, col: str) -> bool:
    if col == "full":
        return True
    return any(c == col for c, _, _ in (unit.get("spans") or [(unit.get("col", "full"), 0, 0)]))


def _insert_floats_into_body(
    body: list[dict],
    floats: list[dict],
    is_two_col: bool,
) -> list:
    if not floats:
        return [b for u in body for b in u["blocks"]]

    min_body_y = min(u["bbox"][1] for u in body)
    max_body_y = max(u["bbox"][3] for u in body)

    def float_sort_key(flt: dict):
        col = flt["col"]
        y1 = flt["bbox"][1]
        if not is_two_col:
            return (0, y1, flt["bbox"][0])
        if col == "full":
            if flt["bbox"][3] <= min_body_y + 10:
                return (0, y1, flt["bbox"][0])
            if y1 >= max_body_y - 10:
                return (3, y1, flt["bbox"][0])
            return (2, y1, flt["bbox"][0])
        return (1 if col == "left" else 2, y1, flt["bbox"][0])

    ordered_floats = sorted(floats, key=float_sort_key)

    # slots[-1] = before body[0]; slots[i] = immediately after body[i].
    slots: dict[int, list[dict]] = {}
    n = len(body)

    first_text = (getattr(body[0]["blocks"][0], "content", "") or "").strip() if body else ""
    first_is_continuation = (
        body[0]["kind"] == "text" and bool(_LOWER_CONT_RE.match(first_text))
    )

    for flt in ordered_floats:
        f_col = flt["col"]
        ref_key = flt["ref_key"]

        # Body indices geometrically above this float in its column/page.
        above_indices = [i for i in range(n) if _unit_precedes_float_in_col(body[i], flt)]
        col_indices = [i for i in range(n) if _unit_in_col(body[i], f_col)]

        chosen_slot: int | None = None

        if not above_indices:
            # Top-of-column or top-of-page float.
            is_top_of_page = (f_col in {"full", "left"}) or (not col_indices) or (col_indices[0] == 0)
            if is_top_of_page:
                cited_in_first = _text_mentions_ref(first_text, ref_key)
                if first_is_continuation or cited_in_first:
                    # Advance past the opening continuation paragraph so cross-page sentences stay unbroken.
                    for p in range(n):
                        if _is_complete_boundary(body, p):
                            chosen_slot = p
                            break
                    if chosen_slot is None:
                        chosen_slot = n - 1
                else:
                    # Clean top-of-page float (e.g. Nomenclature on page 2).
                    chosen_slot = -1
            else:
                # Top of right column (e.g. Table 14 on page 14): prefer cited paragraph
                # in right column, or first complete paragraph in right column.
                for p in col_indices[:5]:
                    ptxt = " ".join((getattr(b, "content", "") or "") for b in body[p]["blocks"])
                    if _text_mentions_ref(ptxt, ref_key):
                        for q in range(p, n):
                            if _is_complete_boundary(body, q):
                                chosen_slot = q
                                break
                        if chosen_slot is not None:
                            break
                if chosen_slot is None:
                    for p in col_indices:
                        if _is_complete_boundary(body, p):
                            chosen_slot = p
                            break
                if chosen_slot is None:
                    chosen_slot = col_indices[0] - 1
        else:
            k = above_indices[-1]
            # First check if a complete boundary exists at or shortly after k.
            if _is_complete_boundary(body, k):
                chosen_slot = k
            else:
                # Look forward within this page for the next complete paragraph.
                fwd = None
                for p in range(k + 1, n):
                    if _is_complete_boundary(body, p):
                        fwd = p
                        break
                if fwd is not None:
                    chosen_slot = fwd
                else:
                    # Tail of page ends mid-sentence (continues on next page!):
                    # walk backward past the incomplete tail & its heading so the
                    # page tail stays cleanly exposed for cross-page stitching.
                    bwd = None
                    for p in range(k - 1, -1, -1):
                        if _is_complete_boundary(body, p):
                            bwd = p
                            break
                    chosen_slot = bwd if bwd is not None else k

        slots.setdefault(chosen_slot, []).append(flt)

    result_blocks: list = []
    for flt in slots.get(-1, []):
        result_blocks.extend(flt["blocks"])
    for idx, u in enumerate(body):
        result_blocks.extend(u["blocks"])
        for flt in slots.get(idx, []):
            result_blocks.extend(flt["blocks"])
    return result_blocks


# ---------------------------------------------------------------------------
# Layer 1C: Cross-Page Repeated Running Header / Footer Filtering (P0.1)
# ---------------------------------------------------------------------------

_TEMPLATE_EDGE_RE = re.compile(
    r"(?:replace\s+this\s+line\s+with\s+your\s+manuscript|double\s*[-–—]?\s*click\s+here\s+to\s+edit|"
    r"请将此行替换为您的手稿编号|替换为您的手稿|点击此处编辑)",
    re.IGNORECASE,
)


_PAGE_COUNTER = re.compile(r"(?:page\s+)?([1-9]\d{0,3})\s+of\s+([1-9]\d{0,3})", re.I)
_DOI_URL = re.compile(r"\b(?:https?://)?(?:dx\.)?doi\.org/10\.\d{4,9}/", re.I)


def _page_counter(s: str):
    m = _PAGE_COUNTER.fullmatch(s)
    if m and int(m[1]) <= int(m[2]):
        return int(m[1]), int(m[2])
    return None


def _normalize_edge_key(text: str) -> str:
    """Normalize header/footer text by removing Markdown syntax, digits, punctuation, and whitespace."""
    if not text:
        return ""
    s = re.sub(r"<[^>]+>", " ", text)
    s = re.sub(r"^[#>*_\s]+", "", s)
    s = re.sub(r"[*_`]+", "", s)
    counter = _page_counter(s.strip())
    if counter:
        # "3 of 21" otherwise collapses to "of". Never pool different totals.
        return f"pageof:{counter[1]}"
    return re.sub(r"[^a-z\u4e00-\u9fff]+", "", s.lower())


def _is_template_placeholder_edge(text: str) -> bool:
    s = (text or "").strip()
    return bool(s) and len(s) <= 220 and bool(_TEMPLATE_EDGE_RE.search(s))


# A journal imprint is safe to drop even before the third OCR page arrives.
# Never infer this from capitalization, sentence length or a shared prefix.
_IMPRINT = re.compile(
    r"^(?:\d{1,5}\s+)?(?:"
    r"(?:IEEE(?:/[\w-]+)?\s+(?:transactions|journal|access|letters)\b|"
    r"(?:international\s+)?journal\s+of\b)[^!?。\n]{0,166}?"
    r"(?:\bvol(?:ume)?\.?\s*\d+[^!?\n]{0,70}|\bmanuscript\s+(?:draft|id|number)\b.{0,35})"
    r"|authorized licensed use limited to\b.{0,195}"
    r"|©\s*(?:19|20)\d{2}\s+(?:IEEE|Elsevier|Springer|Wiley)\b.{0,105}"
    r"|downloaded\s+from\s+https?://\S+.{0,120}"
    r")(?:[ \t]+\d{1,5})?$",
    re.I,
)
_CAPTION_OR_VALUE = re.compile(
    r"^(?:fig(?:s|ures?)?\.?|tab(?:le)?s?\.?|algorithm|scheme|case|scenario|"
    r"图|表|算法|工况|案例)\s*(?:[.:\-]?\s*(?:\d|[IVXLCDM]+\b|[A-Z]\d))"
    r"|(?:\d\s*(?:%|％|°|[kMGT]?(?:Wh?|V(?:Ar?|A)?|Hz|A)\b|USD\b|EUR\b|CNY\b|元)|"
    r"\d[.,]\d|[=$⟦⟧]|\\(?:frac|mathrm|sum)\b)", re.I,
)
_EDGE_PROSE_VERB_RE = re.compile(
    r"\b(?:is|are|was|were|has|have|had|can|could|will|would|may(?!\s+(?:19|20)\d{2}\b)|might|shall|should|must|"
    r"costs?|requires?|reaches?|shows?|presents?|denotes?|equals?|exceeds?|remains?)\b",
    re.I,
)
_EDGE_TRAIL_ABBR_RE = re.compile(
    r"\b(?:al|vol|no|nos|pp|trans|distrib|gener|syst|lett|proc|conf|mag|rev|soc|eng|int|ed|jr|inc|ltd)\.$",
    re.I,
)
# With no coordinates, repeated prose or capitalisation alone is not evidence.
# Accept journal/year/volume patterns, bylines with a separator and explicit
# running-page labels. Never infer that every title with a year is a header.
_PUBLICATION_EDGE_RE = re.compile(
    r"(?:\bet\s+al\.?\s*[:/–—-]\s*\S"
    r"|\b\d+\s*\((?:19|20)\d{2}\)\s*\d+"
    r"|\((?:19|20)\d{2}\)\s*\d+\s*:\s*\d+"
    r"|\b(?:19|20)\d{2}\s*[;,]\s*\d+\s*[:,]\s*\d+"
    r"|\b(?:IEEE(?:/[\w-]+)?\s+(?:transactions|journal|access|letters)|journal\s+of|proceedings\s+of)\b"
    r".{0,140}\b(?:19|20)\d{2}\b"
    r"|^(?:\d{1,6}\s+)?vol(?:ume)?\.?\s+\d+,\s*(?:19|20)\d{2}(?:\s+\d{1,6})?$"
    r"|^ISBN(?:-1[03])?\s+[\d\- ]{10,24}\s*©"
    r"|^(?:international|IEEE)\b.{0,70}\b(?:cong[\w ]{0,12}ress|conference|symposium)\b"
    r".{0,45}\b\d{1,2}\s*[-–—]\s*\d{1,2},?\s+(?:19|20)\d{2}\b"
    r"|\bfor\s+peer\s+review\b"
    r"|^(?:manuscript\s*[-–—:]\s*\d+|(?:.{1,80}\s+[-–—|]\s+)?page\s+\d+)$)",
    re.I,
)


def _edge_line(text: str) -> str:
    return re.sub(r"<[^>]{1,300}>", " ", text).strip(" \t\r\n*#_")


def _is_imprint(text: str) -> bool:
    return len(text) <= 280 and not _DOI_URL.search(text) and bool(_IMPRINT.fullmatch(_edge_line(text)))


def _safe_edge(text: str, *, positioned: bool) -> bool:
    """Validate candidate running headers/footers while protecting prose, captions and equations."""
    if not text or len(text) > 280 or _DOI_URL.search(text):
        return False
    if _is_template_placeholder_edge(text) or _is_imprint(text):
        return True
    s = _edge_line(text)
    if _page_counter(s):
        return True
    if (
        not s
        or _CAPTION_OR_VALUE.search(s)
        or _EDGE_PROSE_VERB_RE.search(s)
        or re.search(r"[A-Za-z\u4e00-\u9fff]{2,}\s+\d+\s*[.。]$", s)
        or re.search(r"[。！？!?]", s)
        or (re.search(r"[a-z]{3,}\.$", s) and not _EDGE_TRAIL_ABBR_RE.search(s))
        or len(s.split()) > 22
    ):
        return False
    if _PUBLICATION_EDGE_RE.search(s):
        return True
    # Do not collapse bus numbers, customer counts, years or section indexes
    # to the same signature, even for blocks close to the page margin.
    return positioned and not re.search(r"\d", s) and not text.lstrip().startswith("#")


def _edge_keys_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    if a.startswith("pageof:") or b.startswith("pageof:"):
        return False
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    if len(shorter) >= 14 and len(shorter) >= 0.72 * len(longer):
        if shorter in longer or difflib.SequenceMatcher(None, a, b).ratio() >= 0.92:
            return True
    return False


def extract_pdf_repeated_edge_filters(
    pdf_path: Path | str,
    *,
    top_ratio: float = 0.12,
    bottom_ratio: float = 0.88,
    min_pages: int = 3,
) -> list[dict]:
    """Pre-scan a PDF's text layer for repeated running headers/footers in edge margins."""
    path = Path(pdf_path)
    if not path.is_file():
        return []
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []

    edge_hits: dict[tuple[str, str], list[tuple[int, float, float]]] = defaultdict(list)
    try:
        with pdfium.PdfDocument(path) as pdf:
            n_pages = len(pdf)
            if n_pages < min_pages:
                return []
            for pi in range(n_pages):
                page = pdf[pi]
                try:
                    pw, ph = page.get_size()
                    if pw <= 0 or ph <= 0:
                        continue
                    tp = page.get_textpage()
                    try:
                        n_rects = tp.count_rects()
                        lines: list[tuple[float, float, float, str]] = []
                        for ri in range(n_rects):
                            l, b, r, t = tp.get_rect(ri)
                            tr = 1.0 - (t / ph)
                            br = 1.0 - (b / ph)
                            if tr < top_ratio or br > bottom_ratio:
                                txt = tp.get_text_bounded(l - 1, b - 1, r + 1, t + 1).strip()
                                if txt:
                                    lines.append((tr, br, l / pw, txt))
                    finally:
                        tp.close()
                finally:
                    page.close()
                if not lines:
                    continue
                lines.sort(key=lambda item: (round(item[0] / 0.008), item[2]))
                merged: list[tuple[float, float, str]] = []
                for tr, br, _xl, txt in lines:
                    if merged and abs(tr - merged[-1][0]) < 0.008:
                        p_tr, p_br, p_txt = merged[-1]
                        merged[-1] = (min(p_tr, tr), max(p_br, br), p_txt + " " + txt)
                    else:
                        merged.append((tr, br, txt))
                for tr, br, txt in merged:
                    if not _safe_edge(txt, positioned=True):
                        continue
                    zone = "top" if tr < top_ratio else "bot"
                    key = _normalize_edge_key(txt)
                    if len(key) >= 6:
                        edge_hits[(zone, key)].append((pi + 1, tr, br))
    except Exception:
        return []

    filters: list[dict] = []
    for (zone, key), occ in edge_hits.items():
        # Cluster occurrences by similar y position (±3.5% of page height).
        occ_sorted = sorted(occ, key=lambda o: o[1])
        clusters: list[list[tuple[int, float, float]]] = []
        for item in occ_sorted:
            if clusters and abs(item[1] - clusters[-1][0][1]) <= 0.035:
                clusters[-1].append(item)
            else:
                clusters.append([item])
        for cluster in clusters:
            distinct_pages = {o[0] for o in cluster}
            if len(distinct_pages) >= min_pages:
                filters.append({
                    "zone": zone,
                    "y1": round(min(o[1] for o in cluster), 4),
                    "y2": round(max(o[2] for o in cluster), 4),
                    "key": key,
                })
    return filters


def scan_edge_candidates(history, page_number):
    """The matching block on this page supplies the third distinct hit."""
    candidates = []
    for (zone, key), hits in history.items():
        if len(hits) < 2:
            continue
        prior = sorted((y, end, n) for n, y, end in hits if n != page_number)
        for (y, end, n), (other_y, other_end, other) in zip(prior, prior[1:]):
            if n != other and other_y-y <= .035:
                candidates.append(dict(zone=zone, key=key, y1=y, y2=max(end, other_end),
                                       scan_range=(other_y-.035, y+.035)))
                break
    return candidates


def collect_page_edge_blocks(
    blocks: list,
    page_h: float,
    *,
    ignored_labels: set[str] | frozenset[str] | None = None,
    top_ratio: float = 0.12,
    bottom_ratio: float = 0.88,
) -> list[dict]:
    """Collect normalized top/bottom edge text signatures from one OCR page."""
    if not blocks or page_h <= 0:
        return []
    ignore = set(DEFAULT_IGNORED_LABELS)
    if ignored_labels:
        ignore.update(ignored_labels)
    found: list[dict] = []
    for blk in blocks:
        lbl = getattr(blk, "label", "")
        if lbl in ignore or lbl in FLOAT_ANCHOR_LABELS or lbl in FORMULA_LABELS:
            continue
        bbox = _valid_bbox(getattr(blk, "bbox", None))
        if bbox is None:
            continue
        y1_r, y2_r = bbox[1] / page_h, bbox[3] / page_h
        if y1_r >= top_ratio and y2_r <= bottom_ratio:
            continue
        txt = (getattr(blk, "content", "") or "").strip()
        if not _safe_edge(txt, positioned=True):
            continue
        key = _normalize_edge_key(txt)
        if len(key) < 6:
            continue
        found.append({
            "zone": "top" if y1_r < top_ratio else "bot",
            "y1": round(y1_r, 4),
            "y2": round(y2_r, 4),
            "key": key,
        })
    return found


def filter_page_edge_blocks(
    blocks: list,
    page_h: float,
    edge_filters: list[dict] | None = None,
    *,
    ignored_labels: set[str] | frozenset[str] | None = None,
    top_ratio: float = 0.12,
    bottom_ratio: float = 0.88,
) -> list:
    """Drop blocks sitting in top/bottom edge margins that match repeated headers/footers or template lines."""
    if not blocks or page_h <= 0:
        return list(blocks)
    ignore = set(DEFAULT_IGNORED_LABELS)
    if ignored_labels:
        ignore.update(ignored_labels)
    filters = edge_filters or []
    kept: list = []
    for blk in blocks:
        lbl = getattr(blk, "label", "")
        if lbl in ignore or lbl in FLOAT_ANCHOR_LABELS or lbl in FORMULA_LABELS:
            kept.append(blk)
            continue
        bbox = _valid_bbox(getattr(blk, "bbox", None))
        if bbox is None:
            kept.append(blk)
            continue
        y1_r, y2_r = bbox[1] / page_h, bbox[3] / page_h
        in_top = y1_r < top_ratio and y2_r < top_ratio + 0.06
        in_bot = y2_r > bottom_ratio and y1_r > bottom_ratio - 0.06
        if not (in_top or in_bot):
            kept.append(blk)
            continue
        txt = (getattr(blk, "content", "") or "").strip()
        if not txt or len(txt) > 280:
            kept.append(blk)
            continue
        if _is_template_placeholder_edge(txt) or _is_imprint(txt):
            continue
        if not _safe_edge(txt, positioned=True):
            kept.append(blk)
            continue
        key = _normalize_edge_key(txt)
        zone = "top" if in_top else "bot"
        matched = False
        if len(key) >= 6:
            for flt in filters:
                if flt.get("zone") != zone:
                    continue
                if "scan_range" in flt:
                    low, high = flt["scan_range"]
                    if not (low <= y1_r <= high and _edge_keys_match(key, flt.get("key", ""))):
                        continue
                fy1 = float(flt.get("y1", 0.0))
                fy2 = float(flt.get("y2", 1.0))
                if y2_r < fy1 - 0.035 or y1_r > fy2 + 0.035:
                    continue
                if _edge_keys_match(key, flt.get("key", "")):
                    matched = True
                    break
        if not matched:
            kept.append(blk)
    return kept


def _is_md_edge_header_candidate(block: str) -> bool:
    """True if a single Markdown block could plausibly be a running header/footer line."""
    s = block.strip()
    if not s or len(s) > 240 or "\n" in s or block.startswith(("    ", "\t")):
        return False
    low = s.lower()
    if low.startswith(("<table", "<img", "![", "<figure", "<code", "<pre", "|", "$", "`", "~~~")):
        return False
    if low.startswith("<div") and ("<img" in low or "<table" in low):
        return False
    if _BULLET_OR_REF_RE.match(s):
        return False
    # Never treat a real numbered section heading (`## 1. Intro`, `## IV. ...`) as a running header.
    hm = re.match(r"^#{1,6}\s+(.+)$", s)
    if hm:
        ht = hm.group(1).strip()
        if _NUM_HEADING_RE.match(ht) or _APP_NUM_HEADING_RE.match(ht) or _ROMAN_HEADING_RE.match(ht) or _CN_CHAPTER_RE.match(ht):
            return False
        if _is_major_unnumbered_heading(ht):
            return False
    # Multi-sentence lowercase prose is body text, not a running header/footer.
    # (Avoid tripping on journal abbreviations like `VOL.`, `NO.`, `TRANS.`, `J.`).
    if not (_is_template_placeholder_edge(s) or _PUBLICATION_EDGE_RE.search(s) or _is_imprint(s)):
        sent_ends = re.findall(r"[a-z\u4e00-\u9fff]{3,}[.?!。？！](?:\s|$)", s)
        if len(sent_ends) >= 2:
            return False
    return True


def detect_repeated_edge_keys(
    pages: list[str],
    *,
    min_pages: int = 3,
) -> tuple[set[str], set[str]]:
    """Detect normalized keys repeating at page top or bottom edge across `>= min_pages` pages."""
    top_counts: dict[tuple[str, int | None], int] = defaultdict(int)
    bot_counts: dict[tuple[str, int | None], int] = defaultdict(int)
    for index, md in enumerate(pages):
        if not md:
            continue
        blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(md) if b.strip()]
        if not blocks:
            continue
        for group, counts in ((blocks[:2], top_counts), (blocks[-2:], bot_counts)):
            seen = set()
            for blk in group:
                if not (_is_md_edge_header_candidate(blk) and _safe_edge(blk, positioned=False)):
                    continue
                key = _normalize_edge_key(blk)
                # Permit an offset for excerpts. A repeated "2 of 21" result
                # does not advance with the page and must not count three times.
                counter = _page_counter(_edge_line(blk))
                signature = (key, counter[0] - index if counter else None)
                if len(key) >= 6 and signature not in seen:
                    seen.add(signature)
                    counts[signature] += 1
    top_keys = {k for (k, _), cnt in top_counts.items() if cnt >= min_pages}
    bot_keys = {k for (k, _), cnt in bot_counts.items() if cnt >= min_pages}
    return top_keys, bot_keys


def strip_edge_headers_from_page(
    md: str,
    top_keys: set[str] | frozenset[str] = frozenset(),
    bot_keys: set[str] | frozenset[str] = frozenset(),
) -> str:
    """Remove matching repeated running headers/footers or template banners from page edges."""
    if not md:
        return md
    blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(md) if b.strip()]
    if not blocks:
        return md

    def _matches(blk: str, keys: set[str] | frozenset[str]) -> bool:
        if not _is_md_edge_header_candidate(blk):
            return False
        if _is_template_placeholder_edge(blk) or _is_imprint(blk):
            return True
        if not keys or len(blocks) == 1 or not _safe_edge(blk, positioned=True):
            return False
        k = _normalize_edge_key(blk)
        return len(k) >= 6 and any(_edge_keys_match(k, fk) for fk in keys)

    # Trim at most 2 leading edge blocks and 2 trailing edge blocks.
    trimmed_top = 0
    while blocks and trimmed_top < 2 and _matches(blocks[0], top_keys):
        blocks.pop(0)
        trimmed_top += 1
    trimmed_bot = 0
    while blocks and trimmed_bot < 2 and _matches(blocks[-1], bot_keys):
        blocks.pop()
        trimmed_bot += 1
    return "\n\n".join(blocks)


def strip_repeated_edge_headers(pages: list[str], *, min_pages: int = 3) -> list[str]:
    """Strip cross-page repeated top/bottom headers/footers across a sequence of Markdown pages."""
    if not pages:
        return list(pages)
    top_keys, bot_keys = detect_repeated_edge_keys(pages, min_pages=min_pages)
    return [strip_edge_headers_from_page(p, top_keys, bot_keys) for p in pages]


_CASE_LABEL = re.compile(r"^(?:case|scenario|案例|工况)\s*(\d+)(?=\s*[:.：\-])", re.I)
_NUMBER_CELL = re.compile(r"[+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[Ee][+-]?\d+)?(?:%|°)?")


def _restore_case_rows(rows, lines, labels):
    """Only append a missing numeric section if both its subheading and grid are confirmed."""
    columns = _table_col_count(rows)
    if columns < 3:
        return
    sections = {m[1]: i for i, row in enumerate(rows)
                if _row_is_full_subhead(row, columns)
                and (m := _CASE_LABEL.match(_strip_html_tags(row[0][2]).strip()))}
    if not sections:
        return
    for i, line in enumerate(lines):
        m = _CASE_LABEL.match(line)
        if not m or m[1] in sections or m[1] not in labels:
            continue
        prev = sections.get(str(int(m[1])-1))
        if prev is None or not i:
            continue
        grid = [[c[2].strip() for c in row] for row in rows[prev+1:]]
        if len(grid)<2 or lines[i-1].split() != grid[-1]:
            continue
        extra = [s.split() for s in lines[i+1:i+1+len(grid)]]
        if (len(extra) != len(grid) or any(len(r) != columns for r in grid+extra)
                or [r[0] for r in extra] != [r[0] for r in grid]
                or not all(_NUMBER_CELL.fullmatch(c) for r in extra for c in r)):
            continue
        rows.append([("td", {"colspan": str(columns)}, labels[m[1]].content.strip())])
        rows.extend([("td", {}, c) for c in row] for row in extra)
        sections[m[1]] = len(rows)-len(grid)-1


def _restore_trailing_column(rows, lines, expected):
    """Recover a clipped final column only from unique, fully matched PDF rows."""
    if expected < 5:
        return False
    def normal(value):
        return re.sub(r"\s+", "", _strip_html_tags(value)).replace("−","-").replace(
            r"^{\circ}", "°").replace(r"\%", "%").replace("$", "")
    candidates = defaultdict(list)
    for line in lines:
        parts = line.split()
        if len(parts) == expected and _NUMBER_CELL.fullmatch(parts[-1]):
            candidates[tuple(map(normal,parts[:-1]))].append(parts[-1])
    updates = []
    for row in rows:
        if len(row)==1 or len(row) not in (expected-1, expected):
            continue
        if len(row)==expected and normal(row[-1][2]):
            continue
        if any("rowspan" in attrs or "colspan" in attrs for _,attrs,_ in row):
            continue
        prefix = tuple(normal(c[2]) for c in row[:expected-1])
        if len(set(prefix)) < 3:
            continue
        options = candidates.get(prefix, [])
        if len(options) == 1:
            updates.append((row,options[0]))
    if not updates:
        return False
    for row,value in updates:
        row[expected-1:] = [("td", {}, value)]
    for row in rows:
        if _row_is_full_subhead(row,expected-1):
            row[0][1]["colspan"] = str(expected)
    return True


def _verify_header_indices(rows, lines):
    """Accept a 1/i subscript correction only in a uniquely aligned PDF header."""
    if not rows or len(rows[0])<5:
        return
    header = rows[0]
    flat = [re.sub(r"[{}$_\s]", "", c[2]) for c in header]
    for j, (tag, attrs, value) in enumerate(header):
        m = re.fullmatch(r"\$([A-Za-z])_\{1\}\$", value)
        if not m:
            continue
        candidates = [s.split() for s in lines if len(s.split())>=5
                      and len(s.split())<=len(header) and len(s.split())>j
                      and s.split()[j] == m[1]+"i"
                      and all(k==j or s.split()[k]==flat[k] for k in range(len(s.split())))]
        if len(candidates)==1:
            header[j] = (tag,attrs,"$"+m[1]+"_{i}$")


def _repair_pdf_tables(blocks, image_path, page_w, page_h):
    """Use the local text layer only within a detected table, before float ordering."""
    if not image_path or not page_w or not page_h:
        return blocks
    image_path = Path(image_path)
    source = image_path.parent / "original.pdf"
    tables = [b for b in blocks if b.label == "table" and _valid_bbox(b.bbox)]
    if not tables or not image_path.stem.isdecimal() or not source.is_file():
        return blocks
    try:
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(source) as pdf:
            page = pdf[int(image_path.stem)-1]
            text = None
            try:
                text = page.get_textpage()
                pw, ph = page.get_size()
                repaired, dropped = {}, set()
                table_id = re.compile(r"^(?:TABLE|表)\s*(?:[IVXLCDM]+|\d+)\s*[.:：]?$", re.I)
                # A fresh table number sometimes carries the previous table's
                # footnote label. Treat it as a caption before considering a merge.
                for item in blocks:
                    if item.label in FOOTNOTE_LABELS and table_id.fullmatch((item.content or "").strip()):
                        repaired[id(item)] = copy.copy(item)
                        repaired[id(item)].label = "table_title"
                for b in tables:
                    rows = _parse_table_rows(b.content)
                    if not rows:
                        continue
                    x, y, r, bottom = map(float, b.bbox)
                    prior = [t for t in blocks if t.label in CAPTION_LABELS | FOOTNOTE_LABELS
                             and _valid_bbox(t.bbox) and -.01*page_h <= y-t.bbox[3] < .05*page_h
                             and x < (t.bbox[0]+t.bbox[2])/2 < r]
                    if prior and not any(table_id.fullmatch((t.content or "").strip()) for t in prior):
                        title = max(prior,key=lambda t:t.bbox[3])
                        actual = (title.content or "").strip()
                        if (title.label in CAPTION_LABELS and len(actual)>10
                                and not _is_numbered_caption_text(actual) and not _CASE_LABEL.match(actual)):
                            above = text.get_text_bounded(max(0,x-.05*page_w)*pw/page_w, (1-y/page_h)*ph,
                                                          min(page_w,r+.05*page_w)*pw/page_w,
                                                          (1-y/page_h+.05)*ph)
                            chunks = [s.strip() for s in above.splitlines() if s.strip()]
                            if (len(chunks)>=2 and table_id.fullmatch(chunks[-2])
                                    and _norm_cell_text(chunks[-1]) == _norm_cell_text(actual)):
                                restored = copy.copy(title)
                                restored.label = "table_title"
                                restored.content = chunks[-2]+" "+actual
                                repaired[id(title)] = restored
                    native = text.get_text_bounded((x-5)*pw/page_w, (1-(bottom+3)/page_h)*ph,
                                                   (r+5)*pw/page_w, (1-(y-9)/page_h)*ph)
                    lines = [s.strip() for s in native.splitlines() if s.strip()]
                    labels = {m[1]: t for t in blocks if t.label in CAPTION_LABELS
                              and (m := _CASE_LABEL.match((t.content or "").strip()))
                              and x < (t.bbox[0]+t.bbox[2])/2 < r
                              and y-0.012*page_h < (t.bbox[1]+t.bbox[3])/2 < bottom}
                    original = _render_table_rows(rows)
                    _verify_header_indices(rows, lines)
                    _restore_case_rows(rows, lines, labels)
                    expected = _table_col_count(rows)
                    for other in tables:
                        if (other is not b and abs(other.bbox[0]-x)<.025*page_w
                                and abs(other.bbox[2]-r)<.025*page_w
                                and -.01*page_h <= y-other.bbox[3] <= .04*page_h):
                            ncols = _table_col_count(_parse_table_rows(other.content))
                            if ncols == expected+1:
                                expected = ncols
                    _restore_trailing_column(rows, lines, expected)
                    for row in rows:
                        if len(row) != 1:
                            continue
                        m = _CASE_LABEL.match(_strip_html_tags(row[0][2]).strip())
                        if m and m[1] in labels:
                            label = labels[m[1]]
                            if (re.sub(r"\s+","",label.content) == re.sub(r"\s+","",row[0][2])
                                    or any(_norm_cell_text(line)==_norm_cell_text(label.content) for line in lines)):
                                row[0] = (row[0][0],row[0][1],label.content.strip())
                                dropped.add(id(label))
                    if _render_table_rows(rows) != original:
                        revised = copy.copy(b)
                        revised.content = _render_table_rows(rows)
                        repaired[id(b)] = revised
                return [repaired.get(id(b), b) for b in blocks if id(b) not in dropped]
            finally:
                if text is not None:
                    text.close()
                page.close()
    except Exception:
        _logger.warning("Cannot verify table against PDF text layer", exc_info=True)
        return blocks


def _capture_figure_groups(blocks, page_image, page_w, page_h):
    """Link panel tags to their own crops before ordinary caption assignment."""
    if page_image is None:
        return blocks, set()
    images = {i: _valid_bbox(b.bbox) for i,b in enumerate(blocks)
              if b.label in IMAGE_LABELS and _valid_bbox(b.bbox)}
    # Paddle may append a right-column caption to the final left paragraph
    # while leaving an empty text box under the image. Restore only this
    # explicit line boundary and its corresponding vacant caption box.
    for i, block in enumerate(blocks):
        if block.label != "text" or not block.content or "\n" not in block.content:
            continue
        prefix, _, tail = block.content.rstrip().rpartition("\n")
        if not prefix.strip() or not re.match(r"^Fig(?:ure)?\.\s*\d+\.\s+\S", tail.strip(), re.I):
            continue
        for j in range(i+1,min(len(blocks),i+4)):
            vacant = blocks[j]
            if (vacant.label != "text" or (vacant.content or "").strip()
                    or not _valid_bbox(vacant.bbox)):
                continue
            if any(abs(vacant.bbox[1]-bb[3])<.017*page_h
                   and _x_overlap_ratio(vacant.bbox,bb)>.55 for bb in images.values()):
                blocks[i],blocks[j] = copy.copy(block),copy.copy(vacant)
                blocks[i].content = prefix.rstrip()
                blocks[j].label,blocks[j].content = "figure_title",tail.strip()
                break
    tags = []
    captions = []
    for i,b in enumerate(blocks):
        if b.label not in CAPTION_LABELS | FOOTNOTE_LABELS | {"text"}:
            continue
        text, box = (b.content or "").strip(), _valid_bbox(b.bbox)
        if not box:
            continue
        if _FIG_CAPTION_RE.match(text) and not _PROSE_REF_VERB_RE.match(text):
            captions.append(box)
        m = _SUBFIG_TAG_RE.fullmatch(text)
        if not m:
            continue
        xc = (box[0]+box[2])/2
        near = [(abs(box[1]-bb[3]), idx) for idx,bb in images.items()
                if bb[0] < xc < bb[2] and -.01*page_h < box[1]-bb[3] < .022*page_h]
        if near:
            tags.append((m[1].lower(), i, min(near)[1], box))
    removed, paths, replacements = set(), set(), {}
    for cb in captions:
        ends = [(abs(cb[1]-tag[3][3]), tag) for tag in tags
                if tag[1] not in removed and "b"<=tag[0]<="h"
                and -.01*page_h < cb[1]-tag[3][3] < .025*page_h
                and _x_overlap_ratio(cb,tag[3])>.5]
        if not ends:
            continue
        group = [min(ends)[1]]
        split = False
        while group[0][0] != "a":
            letter, _, k, _ = group[0]
            box = images[k]
            options = []
            for tag in tags:
                if tag[1] in removed or ord(tag[0])+1 != ord(letter):
                    continue
                prev = images[tag[2]]
                same_row = (_y_overlap(prev,box) > .45*min(prev[3]-prev[1],box[3]-box[1])
                            and prev[0]<box[0] and abs(prev[2]-box[0])<.10*page_w)
                above = (_x_overlap_ratio(prev,box)>.2 and -.012*page_h < box[1]-prev[3] < .055*page_h)
                across = (prev[2]<page_w*.52 and box[0]>page_w*.48
                          and prev[3]>.70*page_h and box[1]<.23*page_h)
                if same_row or above or across:
                    options.append((across,abs(prev[3]-box[1]),tag))
            if not options:
                break
            across, _, tag = min(options)
            split |= across
            group.insert(0,tag)
        if group[0][0] != "a" or len({t[2] for t in group}) != len(group):
            continue
        ids = {i for t in group for i in t[1:3]}
        boxes = [_union_bbox([images[t[2]],t[3]]) for t in group]
        regions = boxes if split else [_union_bbox(boxes)]
        # Never include an unrelated paragraph, caption, table, or untagged plot.
        if any(i not in ids and b.label not in DEFAULT_IGNORED_LABELS and
               _valid_bbox(b.bbox) and any(compute_iom(region,b.bbox)>.5 for region in regions)
               for i,b in enumerate(blocks)):
            continue
        crops = [_crop_page_region(page_image,r,pad=1) for r in regions]
        if not all(crops):
            continue
        rep = group[-1][2]
        new = copy.copy(blocks[rep])
        new.bbox, new.label, new.content = list(regions[-1]), "image", ""
        new.image = crops[0]
        if split:
            from PIL import Image
            panels = [c["img"] for c in crops]
            width = max(p.width for p in panels)
            joined = Image.new("RGB", (width,sum(p.height for p in panels)+6*(len(panels)-1)), "white")
            y = 0
            for panel in panels:
                joined.paste(panel, ((width-panel.width)//2,y))
                y += panel.height+6
            new.image = {"img": joined,"path":f"imgs/pmt_panels_{rep}.png"}
        replacements[rep] = new
        removed.update(ids-{rep})
        for _,_,idx,_ in group:
            old = getattr(blocks[idx],"image",None)
            if isinstance(old,dict) and old.get("path"):
                paths.add(old["path"])
    remaining = [replacements.get(i,b) for i,b in enumerate(blocks) if i not in removed]
    return remaining, paths


def _sharpen_crops(blocks, image_path, page_w, page_h):
    """Re-render only the selected PDF regions, with a bounded pixel budget."""
    if not image_path or not page_w or not page_h:
        return
    path = Path(image_path)
    pdf_path = path.parent/"original.pdf"
    crops = []
    for block in blocks:
        image = getattr(block,"image",None)
        if isinstance(image,dict):
            match = re.fullmatch(r"imgs/pmt_crop_(\d+)_(\d+)_(\d+)_(\d+)\.png",image.get("path") or "")
            if match:
                crops.append((image, list(map(int, match.groups()))))
    if not crops or not path.stem.isdecimal() or not pdf_path.is_file():
        return
    try:
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(pdf_path) as pdf:
            page = pdf[int(path.stem)-1]
            try:
                w,h = page.get_size()
                for image,(x,y,r,b) in crops:
                    scale = min(4.5, (3_600_000*page_w*page_h/(w*h*(r-x)*(b-y)))**.5)
                    if scale <= page_w/w:
                        continue
                    crop = (x*w/page_w, h*(1-b/page_h), w*(1-r/page_w), y*h/page_h)
                    bitmap = page.render(scale=scale,crop=tuple(max(0,c) for c in crop))
                    try:
                        image["img"] = bitmap.to_pil().convert("RGB").copy()
                    finally:
                        bitmap.close()
            finally:
                page.close()
    except Exception:
        _logger.warning("Keeping original-resolution crops", exc_info=True)


def postprocess_page(
    page,
    *,
    edge_filters: list[dict] | None = None,
    source_path: Path | str | None = None,
    edge_blocks_out: list[dict] | None = None,
    page_image=None,
    formula_image_fallback: bool = True,
) -> None:
    """In-place Layer 1 layout post-processing on a `PaddleOCRVLResult` page."""
    blocks = page.get("parsing_res_list") if hasattr(page, "get") else None
    if not blocks:
        return
    w = page.get("width", 0)
    h = page.get("height", 0)
    page_w = float(w[0] if isinstance(w, list) else (w or 0))
    page_h = float(h[0] if isinstance(h, list) else (h or 0))
    ignored = set((page.get("model_settings") or {}).get("markdown_ignore_labels") or ())

    # 0. Collect edge block signatures (for scanned-PDF cross-page tracking) and drop
    #    repeated running headers/footers & template lines before layout analysis.
    if edge_blocks_out is not None:
        edge_blocks_out.extend(collect_page_edge_blocks(blocks, page_h, ignored_labels=ignored))
    filtered = filter_page_edge_blocks(blocks, page_h, edge_filters, ignored_labels=ignored)
    filtered = _repair_pdf_tables(filtered, source_path, page_w, page_h)

    # 1. Recover misclassified block diagrams (Fig. 6) & coordinate plots (Fig. 12),
    #    then replace corrupt / ultra-complex display formulas with original crops.
    recovered = recover_misclassified_figures(
        filtered, page_w, page_h, page_image=page_image, ignored_labels=ignored
    )
    recovered = prune_in_figure_leaks(recovered, page_w, page_h, iom_threshold=.80)
    recovered = fallback_complex_formulas_to_images(
        recovered,
        page_w,
        page_h,
        page_image=page_image,
        allow_complex_fallback=formula_image_fallback,
        ignored_labels=ignored,
    )

    # 2. Nested image bbox deduplication (IoM > 0.80) + tightly-packed subfigure
    #    outer-box merging + in-figure text/formula leak pruning (IoM > 0.80).
    deduped, dropped_paths = dedup_nested_images(recovered, page_w, page_h, iom_threshold=0.80)
    merged_figs, merged_dropped = merge_subfigure_clusters(
        deduped, page_w, page_h, page_image=page_image, ignored_labels=ignored
    )
    merged_figs, panel_paths = _capture_figure_groups(merged_figs,page_image,page_w,page_h)
    all_dropped = dropped_paths | merged_dropped | panel_paths
    if all_dropped:
        existing_dropped = set(getattr(page, "_dropped_markdown_image_paths", ()))
        page._dropped_markdown_image_paths = existing_dropped | all_dropped
        imgs = page.get("imgs_in_doc")
        if isinstance(imgs, list):
            page["imgs_in_doc"] = [
                img for img in imgs
                if not (isinstance(img, dict) and img.get("path") in all_dropped)
            ]
    # Some axis keys straddle the lower bound of a chart, so their overlap
    # alone is insufficient. Include the key in the image before suppressing it.
    if page_image is not None:
        for i, block in enumerate(merged_figs):
            if block.label not in IMAGE_LABELS:
                continue
            box = _valid_bbox(block.bbox)
            if not box:
                continue
            for note in merged_figs:
                panel_tag = note.label in CAPTION_LABELS and _SUBFIG_TAG_RE.fullmatch((note.content or "").strip())
                if note.label != "vision_footnote" and not panel_tag:
                    continue
                nb = _valid_bbox(note.bbox)
                s = (note.content or "").strip()
                if (not nb or not box[1] < nb[1] <= box[3] or nb[3] > box[3]+.015*page_h
                        or (not panel_tag and nb[3] <= box[3])
                        or _x_overlap_ratio(nb,box)<.85 or _is_numbered_caption_text(s)
                        or _TABLE_NOTE_RE.match(s) or (not panel_tag and s.count("$")<6 and not re.fullmatch(r"[\d+\-.\s%]+",s))):
                    continue
                box = _union_bbox([box,nb])
                crop = _crop_page_region(page_image,box,pad=1)
                if crop:
                    replacement = copy.copy(block)
                    replacement.bbox, replacement.image = list(box), crop
                    merged_figs[i] = replacement
    pruned = prune_in_figure_leaks(merged_figs, page_w, page_h, iom_threshold=0.80)
    _sharpen_crops(pruned, source_path, page_w, page_h)

    # 3. Reading-order & float decoupling + intra-page paragraph stitching.
    reordered = reorder_page_blocks(pruned, page_w, page_h, ignored_labels=ignored)
    page["parsing_res_list"] = reordered


# ---------------------------------------------------------------------------
# Layer 2: Markdown / HTML Post-Processing
# ---------------------------------------------------------------------------

def clean_author_orcid(md: str) -> str:
    """Strip ORCID green-icon OCR artifacts (`iD`) from author lines."""
    if not md or "iD" not in md and "ⓘ" not in md and "🆔" not in md:
        return md
    lines = md.splitlines()
    has_doc_title = any(line.startswith("# ") for line in lines[:8])
    out = []
    for idx, line in enumerate(lines):
        s = line.strip()
        # Only touch author-like lines: near top `# ` title, OR comma-separated
        # name list containing mixed-case ORCID `iD` / icon glyphs.
        near_top = has_doc_title and idx < 12 and not s.startswith("#")
        looks_author = (
            bool(re.search(r"(?:,\s*|\s+)iD(?:\s*,|\s*$)", s))
            and "," in s
            and len(s) <= 320
            and not s.startswith(("<table", "<div", "$$"))
            and bool(re.search(r"[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+", s))
        )
        if s and (near_top or looks_author):
            cleaned = re.sub(r"[ⓘ🆔]", "", line)
            # Remove `, iD` / ` iD` after author names or superscripts (*, †, digits).
            cleaned = re.sub(r"(?<=\S)(?:\s*,\s*|\s+)iD(?=\s*,|\s*$|\s*[a-z0-9*†‡§]+\s*(?:,|$))", "", cleaned)
            cleaned = re.sub(r",\s*,+", ",", cleaned)
            cleaned = re.sub(r"\s+,", ",", cleaned)
            cleaned = re.sub(r"[ \t]{2,}", " ", cleaned).strip()
            out.append(cleaned)
        else:
            out.append(line)
    return "\n".join(out)


def _is_major_unnumbered_heading(text: str) -> bool:
    norm = re.sub(r"\s+", " ", text.strip()).rstrip(":.").lower()
    if norm in _MAJOR_UNNUMBERED_EXACT:
        return True
    return any(norm.startswith(p) for p in _MAJOR_UNNUMBERED_PREFIXES)


def calibrate_headings(md: str) -> str:
    """Recalibrate Markdown heading levels by section numbering and downgrade
    unnumbered run-in paragraph subheadings to bold text (`**...**`).
    """
    if not md or "#" not in md:
        return md
    lines = md.splitlines()
    out: list[str] = []
    in_fence = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_fence = not in_fence
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        m = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if not m:
            out.append(line)
            continue
        hashes, text = m.group(1), m.group(2).strip()
        # Preserve document title (`# ...`).
        if len(hashes) == 1:
            out.append(f"# {text}")
            continue

        # 1. Numeric section heading: `1. Intro` -> ##, `1.1. Sub` -> ###, `1.1.1.` -> ####
        nm = _NUM_HEADING_RE.match(text)
        if nm:
            num_str = nm.group(1)
            top = int(num_str.split(".")[0])
            if 1 <= top <= 99:
                depth = num_str.count(".") + 1
                level = min(6, depth + 1)
                out.append(f"{'#' * level} {text}")
                continue

        # 2. Appendix letter-number heading: `A.1. ...` -> ###, `A.1.1.` -> ####
        am = _APP_NUM_HEADING_RE.match(text)
        if am:
            depth = am.group(1).count(".") + 1
            level = min(6, depth + 1)
            out.append(f"{'#' * level} {text}")
            continue

        # 3. Roman numeral top-level section or Chinese chapter heading -> ##
        if _ROMAN_HEADING_RE.match(text) or _CN_CHAPTER_RE.match(text):
            out.append(f"## {text}")
            continue

        # 4. Recognized major unnumbered academic sections -> ##
        if _is_major_unnumbered_heading(text):
            out.append(f"## {text}")
            continue

        # 5. Unnumbered paragraph/run-in subheading -> **bold**
        clean_bold = text.strip("*").strip()
        out.append(f"**{clean_bold}**" if clean_bold else "")
    return "\n".join(out)


_CENTER_DIV_RE = re.compile(
    r'^<div\s+style="text-align:\s*center;">(.*?)</div>\s*$',
    re.IGNORECASE,
)
_BARE_LABEL_RE = re.compile(
    rf"^(Table|Tab\.?|Fig\.?|Figure|Scheme|Chart|表|图)\s*({_CAP_NUM_PAT})[.:：]?\s*$",
    re.IGNORECASE,
)
_DUP_INLINE_CAPTION_RE = re.compile(
    rf"^((?:Table|Tab\.?|Fig\.?|Figure|Scheme|Chart|表|图)\s*{_CAP_NUM_PAT})"
    r"[.:：]?\s+\1(?=[.:：\s]|$)",
    re.IGNORECASE,
)


def _norm_caption_kind(word: str) -> str:
    w = word.lower().rstrip(".")
    if w in {"table", "tab", "表"}:
        return "table"
    return "fig"


def _strip_duplicate_prefix(text: str) -> str:
    s = text.strip()
    while True:
        new_s = _DUP_INLINE_CAPTION_RE.sub(r"\1", s)
        if new_s == s:
            return s
        s = new_s


def dedup_captions(md: str) -> str:
    """Merge split caption label/body divs and deduplicate repeated `Table X` / `表 X` prefixes."""
    if not md:
        return md
    # Split into non-empty blocks while preserving blank-line separation.
    raw_blocks = _PARA_SPLIT_RE.split(md)
    blocks = [b.strip("\r\n") for b in raw_blocks if b.strip()]
    out: list[str] = []
    i = 0
    while i < len(blocks):
        cur = blocks[i].strip()
        m_div = _CENTER_DIV_RE.match(cur)
        if m_div:
            inner = _strip_duplicate_prefix(m_div.group(1).strip())
            m_bare = _BARE_LABEL_RE.match(inner)
            if m_bare and i + 1 < len(blocks):
                nxt = blocks[i + 1].strip()
                m_nxt_div = _CENTER_DIV_RE.match(nxt)
                if m_nxt_div and "<img" not in m_nxt_div.group(1).lower():
                    nxt_inner = _strip_duplicate_prefix(m_nxt_div.group(1).strip())
                    m_nxt_cap = _CAPTION_PREFIX_RE.match(nxt_inner)
                    if m_nxt_cap and (
                        _norm_caption_kind(m_bare.group(1)) == _norm_caption_kind(nxt_inner.split()[0])
                        and m_bare.group(2).lower() == m_nxt_cap.group(1).lower()
                    ):
                        # Redundant bare label (`Table 17`) followed by full `Table 17 ...`
                        out.append(f'<div style="text-align: center;">{nxt_inner}</div>')
                        i += 2
                        continue
                    if not m_nxt_cap and not nxt_inner.startswith("<"):
                        # Split label (`Table 14`) + title (`PV forecast-error...`) -> merge into one caption!
                        merged = _strip_duplicate_prefix(f"{inner} {nxt_inner}")
                        out.append(f'<div style="text-align: center;">{merged}</div>')
                        i += 2
                        continue
            out.append(f'<div style="text-align: center;">{inner}</div>')
            i += 1
            continue

        # Also deduplicate plain-text caption lines (`表 17 表 17 ...` / `Table 17 Table 17 ...`).
        if "\n" not in cur and _CAPTION_PREFIX_RE.match(cur):
            out.append(_strip_duplicate_prefix(cur))
        else:
            out.append(cur)
        i += 1
    return "\n\n".join(out)


class _SimpleTableParser(HTMLParser):
    """Parse a single HTML `<table>` into rows of `(tag, attrs_dict, inner_html)`."""
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.rows: list[list[tuple[str, dict[str, str], str]]] = []
        self._in_row = False
        self._in_cell = False
        self._cell_depth = 0
        self._cell_tag = "td"
        self._cell_attrs: dict[str, str] = {}
        self._cell_buf: list[str] = []
        self._cur_row: list[tuple[str, dict[str, str], str]] = []
        self.nested_table = False
        self._table_depth = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "table":
            self._table_depth += 1
            if self._table_depth > 1:
                self.nested_table = True
            return
        if self._table_depth != 1:
            return
        if t == "tr":
            self._in_row = True
            self._cur_row = []
        elif t in ("td", "th") and self._in_row and not self._in_cell:
            self._in_cell = True
            self._cell_depth = 1
            self._cell_tag = t
            self._cell_attrs = {k.lower(): (v or "") for k, v in attrs}
            self._cell_buf = []
        elif self._in_cell:
            if t in ("td", "th"):
                self._cell_depth += 1
            attr_s = "".join(f' {k}="{v}"' if v is not None else f" {k}" for k, v in attrs)
            self._cell_buf.append(f"<{tag}{attr_s}>")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "table":
            self._table_depth -= 1
            return
        if self._table_depth != 1:
            return
        if t in ("td", "th") and self._in_cell:
            self._cell_depth -= 1
            if self._cell_depth == 0:
                self._cur_row.append((self._cell_tag, self._cell_attrs, "".join(self._cell_buf).strip()))
                self._in_cell = False
            else:
                self._cell_buf.append(f"</{tag}>")
        elif t == "tr" and self._in_row:
            if self._cur_row:
                self.rows.append(self._cur_row)
            self._in_row = False
        elif self._in_cell:
            self._cell_buf.append(f"</{tag}>")

    def handle_data(self, data):
        if self._in_cell:
            self._cell_buf.append(data)

    def handle_entityref(self, name):
        if self._in_cell:
            self._cell_buf.append(f"&{name};")

    def handle_charref(self, name):
        if self._in_cell:
            self._cell_buf.append(f"&#{name};")


def _strip_html_tags(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s or "").strip()


def _fix_single_nomenclature_table(table_html: str) -> str:
    parser = _SimpleTableParser()
    parser.feed(table_html)
    parser.close()
    rows = parser.rows
    if parser.nested_table or len(rows) < 4:
        return table_html
    if any(len(r) != 2 for r in rows):
        return table_html
    # Skip tables that already use colspan/rowspan.
    for r in rows:
        for _tag, attrs, _inner in r:
            try:
                colspan = int(str(attrs.get("colspan") or "1").strip())
                rowspan = int(str(attrs.get("rowspan") or "1").strip())
            except (TypeError, ValueError):
                # Dirty OCR attributes (e.g. colspan="x") must skip this repair,
                # never abort post-processing of the whole page.
                return table_html
            if colspan > 1 or rowspan > 1:
                return table_html

    r0c0 = _strip_html_tags(rows[0][0][2])
    r0c1 = _strip_html_tags(rows[0][1][2])
    if not _NOMENCLATURE_TITLE_RE.match(r0c0):
        return table_html
    if not r0c1 or r0c1.lower().rstrip(":.") in _COL_HEADER_WORDS:
        return table_html

    # Confirm left column was pushed down by the title cell: collect entries
    # from rows[1:] col 0, stripping trailing blank padding cells.
    col0 = [r[0][2] for r in rows[1:]]
    while col0 and not _strip_html_tags(col0[-1]):
        col0.pop()
    col1 = [r[1][2] for r in rows]
    while col1 and not _strip_html_tags(col1[-1]):
        col1.pop()

    if not col0:
        return table_html

    n_rows = max(len(col0), len(col1))
    col0.extend([""] * (n_rows - len(col0)))
    col1.extend([""] * (n_rows - len(col1)))

    body_rows = []
    for left_cell, right_cell in zip(col0, col1):
        body_rows.append(
            "<tr>"
            f"<td style='text-align: left; word-wrap: break-word;'>{left_cell}</td>"
            f"<td style='text-align: left; word-wrap: break-word;'>{right_cell}</td>"
            "</tr>"
        )
    return (
        "<table border=1 style='margin: auto; word-wrap: break-word;'>"
        f"<thead><tr><th colspan='2' style='text-align: center; word-wrap: break-word;'>{rows[0][0][2]}</th></tr></thead>"
        "<tbody>" + "".join(body_rows) + "</tbody></table>"
    )


def fix_nomenclature_tables(md: str) -> str:
    """Repair two-column Nomenclature tables where the title squeezed into R1C1."""
    if not md or "<table" not in md.lower():
        return md
    return re.sub(
        r"<table\b[^>]*>.*?</table>",
        lambda m: _fix_single_nomenclature_table(m.group(0)),
        md,
        flags=re.IGNORECASE | re.DOTALL,
    )


_SUBHEAD_NUM_RE = re.compile(
    r"^(?:Case|Scenario|Stage|Group|Part|Phase|Set|Model|Test|Condition|案例|场景|阶段|工况)\s*"
    r"([A-Za-z0-9]+|[IVX]+)\s*[:：.\-–—]",
    re.IGNORECASE,
)


def _subhead_case_id(text: str) -> str | None:
    m = _SUBHEAD_NUM_RE.match((text or "").strip())
    return m.group(1).lower() if m else None


def _clean_single_table_consistency(table_html: str) -> str:
    """Check column consistency inside one HTML table and deduplicate adjacent Case X subheaders."""
    rows = _parse_table_rows(table_html)
    if len(rows) < 2:
        return table_html
    ncols, row_widths = _compute_table_logical_row_widths(rows)
    if ncols < 2:
        return table_html

    cleaned_rows: list[list[tuple[str, dict[str, str], str]]] = []
    modified = False
    for r_idx, row in enumerate(rows):
        if _row_is_full_subhead(row, ncols):
            cur_txt = _strip_html_tags(row[0][2])
            if cleaned_rows and _row_is_full_subhead(cleaned_rows[-1], ncols):
                prev_txt = _strip_html_tags(cleaned_rows[-1][0][2])
                c_id, p_id = _subhead_case_id(cur_txt), _subhead_case_id(prev_txt)
                if _norm_cell_text(cur_txt) == _norm_cell_text(prev_txt) or (c_id and c_id == p_id):
                    _logger.warning("Dropping duplicate adjacent table subheader row: %r", cur_txt)
                    modified = True
                    continue
        else:
            rw = row_widths[r_idx]
            if rw < ncols:
                _logger.warning(
                    "Table column-count mismatch at row %d: got %d cols, expected %d",
                    r_idx, rw, ncols,
                )
        cleaned_rows.append(row)
    return _render_table_rows(cleaned_rows) if modified else table_html


def clean_html_tables(md: str) -> str:
    """Check HTML table column consistency, deduplicate adjacent `Case X` / `案例 X` subheaders,
    and merge split stacked tables separated only by a duplicate subheader (e.g. Table X).
    """
    if not md or "<table" not in md.lower():
        return md

    raw_blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(md) if b.strip()]
    out: list[str] = []
    i = 0
    while i < len(raw_blocks):
        cur = raw_blocks[i]
        low = cur.strip().lower()
        if low.startswith("<table") and low.endswith("</table>"):
            cur_rows = _parse_table_rows(cur)
            cur_cols = _table_col_count(cur_rows)
            # Check for pattern: Table A -> optional centered `Case X` div -> Table B starting with `Case X` subhead.
            if cur_cols >= 4 and i + 1 < len(raw_blocks):
                ext_subhead_txt = None
                next_tbl_idx = None
                nxt = raw_blocks[i + 1].strip()
                m_div = _CENTER_DIV_RE.match(nxt)
                if m_div and "<img" not in m_div.group(1).lower() and _subhead_case_id(m_div.group(1)) and i + 2 < len(raw_blocks):
                    nxt2 = raw_blocks[i + 2].strip()
                    if nxt2.lower().startswith("<table") and nxt2.lower().endswith("</table>"):
                        ext_subhead_txt = m_div.group(1).strip()
                        next_tbl_idx = i + 2
                elif nxt.lower().startswith("<table") and nxt.lower().endswith("</table>"):
                    next_tbl_idx = i + 1

                if next_tbl_idx is not None:
                    b_rows = _parse_table_rows(raw_blocks[next_tbl_idx])
                    b_cols = _table_col_count(b_rows)
                    if (
                        b_rows
                        and b_cols in {cur_cols, cur_cols - 1}
                        and _row_is_full_subhead(b_rows[0], b_cols)
                    ):
                        inner_sub_txt = _strip_html_tags(b_rows[0][0][2])
                        ext_id = _subhead_case_id(ext_subhead_txt or "")
                        in_id = _subhead_case_id(inner_sub_txt)
                        if (ext_subhead_txt is None and in_id is not None) or (ext_id and ext_id == in_id):
                            # Prefer the clean external subheader (e.g. `Case2: Filter parameter variations`
                            # over OCR-misread `Case2. Inter-parameter variations`), updating colspan to `cur_cols`.
                            chosen_sub = ext_subhead_txt if ext_subhead_txt else b_rows[0][0][2]
                            sub_row = [("td", {"colspan": str(cur_cols), "style": "text-align: center; word-wrap: break-word;"}, chosen_sub)]
                            _, b_body_widths = _compute_table_logical_row_widths(b_rows[1:])
                            data_rows = []
                            for r_idx, r in enumerate(b_rows[1:]):
                                rw = b_body_widths[r_idx]
                                if rw < cur_cols:
                                    _logger.warning(
                                        "Split continuation table row %d missing %d trailing column(s) (%d vs %d)",
                                        r_idx, cur_cols - rw, rw, cur_cols,
                                    )
                                    padded = list(r) + [
                                        ("td", {"style": "text-align: center; word-wrap: break-word;"}, "")
                                        for _ in range(cur_cols - rw)
                                    ]
                                    data_rows.append(padded)
                                else:
                                    data_rows.append(r)
                            merged_html = _render_table_rows(cur_rows + [sub_row] + data_rows)
                            out.append(_clean_single_table_consistency(merged_html))
                            i = next_tbl_idx + 1
                            continue
            out.append(_clean_single_table_consistency(cur))
            i += 1
            continue
        out.append(cur)
        i += 1
    return "\n\n".join(out)


def _is_plain_md_para(block: str) -> bool:
    s = block.strip()
    if not s or block.startswith(("    ", "\t")):
        return False
    if s.startswith(("#", "<", "$$", "```", "~~~", ">", "|", "---", "![")):
        return False
    if (_BULLET_OR_REF_RE.match(s) and not _RUNIN_ENUM_PROSE_RE.match(s)) or _is_imprint(s):
        return False
    # Exclude bold-only standalone subheadings (`**Cycle identification**`).
    if re.fullmatch(r"\*\*[^*]+\*\*", s):
        return False
    return True


def stitch_markdown_paragraphs(md: str) -> str:
    """Join consecutive plain Markdown prose paragraphs when the first ends mid-sentence."""
    if not md:
        return md
    blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(md) if b.strip()]
    if len(blocks) < 2:
        return "\n\n".join(blocks)
    out: list[str] = []
    for blk in blocks:
        if (
            out
            and _is_plain_md_para(out[-1])
            and _is_plain_md_para(blk)
            and _is_stitchable_tail(out[-1])
            and _is_stitchable_head(blk)
        ):
            out[-1] = _join_prose(out[-1], blk)
        else:
            out.append(blk)
    return "\n\n".join(out)


def normalize_algorithm_blocks(md: str) -> str:
    """Unwrap hard column-wrapped pseudocode steps into `<br>`-delimited logical lines
    and detach body prose glued onto the final `end for` / `end if` / `end while` rule.
    """
    if not md:
        return md
    blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(md) if b.strip()]
    if not blocks:
        return md
    out: list[str] = []
    changed = False
    for blk in blocks:
        has_header = _is_algorithm_block_text(blk)
        if not (has_header or _is_headerless_pseudocode_block(blk)):
            out.append(blk)
            continue
        lines = _clean_algo_raw_lines(blk)
        body_start = 1 if has_header else 0
        is_numbered = sum(1 for ln in lines[body_start:] if re.match(r"^\d{1,3}\s*:\s*\S", ln)) >= 2

        def _starts_algo_step(ln: str) -> bool:
            if (
                re.match(r"^\d{1,3}\s*:\s*\S", ln)
                or _ALGO_META_START_RE.match(ln)
                or _ALGO_CLOSER_ONLY_RE.match(ln)
                or _ALGO_CLOSER_GLUED_RE.match(ln)
            ):
                return True
            if not is_numbered:
                return bool(_ALGO_KW_LINE_RE.match(ln) or re.match(r"^(?:[-•*]|\d{1,3}\.)\s+\S", ln))
            return False

        trailing_prose_lines: list[str] = []
        last_closer = None
        for idx in range(len(lines) - 1, body_start - 1, -1):
            if _ALGO_CLOSER_ONLY_RE.match(lines[idx]) or _ALGO_CLOSER_GLUED_RE.match(lines[idx]):
                if not any(_starts_algo_step(lines[k]) for k in range(idx + 1, len(lines))):
                    last_closer = idx
                break
        if last_closer is not None:
            m_glue = _ALGO_CLOSER_GLUED_RE.match(lines[last_closer])
            if m_glue:
                lines[last_closer] = m_glue.group(1).strip()
                trailing_prose_lines = [m_glue.group(2).strip()] + lines[last_closer + 1:]
                lines = lines[: last_closer + 1]
            elif last_closer < len(lines) - 1:
                trailing_prose_lines = lines[last_closer + 1:]
                lines = lines[: last_closer + 1]

        logical: list[str] = []
        for idx, ln in enumerate(lines):
            if idx == 0 and has_header:
                logical.append(ln)
            elif not logical or _starts_algo_step(ln):
                logical.append(ln)
            else:
                logical[-1] = _join_prose(logical[-1], ln)

        formatted = "<br>\n".join(logical)
        if formatted != blk or trailing_prose_lines:
            changed = True
        out.append(formatted)
        if trailing_prose_lines:
            prose = ""
            for pln in trailing_prose_lines:
                prose = _join_prose(prose, pln) if prose else pln
            if prose:
                out.append(prose)
    return "\n\n".join(out) if changed else md


def postprocess_markdown(md: str) -> str:
    """Run all Layer 2 Markdown/HTML cleanups on one OCR page."""
    if not md:
        return md
    import markdown_export
    md = strip_edge_headers_from_page(md)
    md = clean_author_orcid(md)
    md = calibrate_headings(md)
    md = dedup_captions(md)
    md = fix_nomenclature_tables(md)
    md = clean_html_tables(md)
    md = normalize_algorithm_blocks(md)
    md = markdown_export.wrap_bare_latex_subscripts(md)
    md = markdown_export.clean_inline_math_spaces(md)
    md = markdown_export.clean_ocr_math_artifacts(md)
    md = stitch_markdown_paragraphs(md)
    return md


# ---------------------------------------------------------------------------
# Cross-Page Paragraph Stitching (for Translation & Continuous Export)
# ---------------------------------------------------------------------------

def _split_first_sentence(paragraph: str) -> tuple[str, str]:
    """Split a continuation paragraph at its first sentence boundary."""
    # Avoid breaking on common abbreviations like `Fig.`, `Eq.`, `Std.`, `et al.`, `e.g.`, `i.e.`.
    abbrev = re.compile(
        r"(?:\b(?:Fig|Figs|Eq|Eqs|Tab|Tabs|Sec|Secs|Ref|Refs|No|Nos|Vol|Dr|Prof|Std|al|e\.g|i\.e|vs|etc|approx|cf)\.|(?<![A-Za-z])[A-Z]\.)$"
    )
    for m in re.finditer(
        r"([.?!。？！])(?:[\"'”’\)\]]|\s*\[\d+(?:[\s,\-–—;]*\d+)*\])*(?=\s+[A-Z0-9\u4e00-\u9fff\"'“‘(]|\s*$)",
        paragraph,
    ):
        end = m.end()
        before = paragraph[: m.start() + 1]
        if abbrev.search(before):
            continue
        return paragraph[:end].strip(), paragraph[end:].strip()
    return paragraph, ""


_STRONG_CONT_HEAD_RE = re.compile(
    r"^(?:[a-z]|[,;:\)\]]|\((?![A-Za-z0-9]{1,2}\)\s)|\$\s*(?!\$))"
)
_TRAILING_CONNECTOR_RE = re.compile(
    r"(?:[,;\-–—]|\b(?:of|in|to|for|with|and|or|by|on|at|from|as|that|which|between|"
    r"across|under|over|into|through|than|the|a|an|is|are|was|were|be|been|has|have|"
    r"had|can|could|may|might|will|would|such|both|either|neither|including|excluding|"
    r"regarding|versus|vs\.?))$",
    re.IGNORECASE,
)


def _is_md_float_block(block: str) -> bool:
    """True for tables, figures, image divs, and centered/numbered captions."""
    s = block.strip()
    if not s:
        return False
    low = s.lower()
    if low.startswith(("<table", "<img", "![", "<figure")):
        return True
    if low.startswith("<div"):
        return "<img" in low or "<table" in low or _is_numbered_caption_text(_strip_html_tags(s))
    if len(s) <= 450 and _is_numbered_caption_text(s):
        return True
    if _is_algorithm_block_text(s) or _is_headerless_pseudocode_block(s):
        return True
    return False


def ends_mid_sentence(md: str) -> bool:
    """True when `md` ends with a plain prose paragraph lacking terminal punctuation."""
    if not md:
        return False
    blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(md) if b.strip()]
    if not blocks:
        return False
    tail = blocks[-1]
    return _is_plain_md_para(tail) and _is_stitchable_tail(tail)


def extract_cross_page_continuation(
    prev_md: str,
    next_md: str,
    *,
    max_pull_chars: int = 1200,
    native: bool = False,
    translating: bool = False,
) -> tuple[str, str, str] | None:
    """Check whether `prev_md` ends mid-sentence and `next_md` continues it.

    When `next_md` begins with leading floating tables/figures (and their captions
    or table footnotes), skips past those floats to locate a strongly signaled
    continuation paragraph so floats stay intact on the next page while the split
    sentence is rejoined before translation.

    Returns `(stitched_prev_md, pulled_text, remaining_next_md)` or `None`.
    """
    if not prev_md or not next_md:
        return None
    prev_blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(prev_md) if b.strip()]
    next_blocks = [b.strip("\r\n") for b in _PARA_SPLIT_RE.split(next_md) if b.strip()]
    if not prev_blocks or not next_blocks:
        return None

    tail = prev_blocks[-1]
    if not (_is_plain_md_para(tail) and _is_stitchable_tail(tail)):
        return None

    head_idx = 0
    if not _is_plain_md_para(next_blocks[0]):
        if not _is_md_float_block(next_blocks[0]):
            return None
        # Walk past contiguous leading floats (and any table footnote right after a table).
        i = 0
        saw_table = False
        while i < len(next_blocks):
            blk = next_blocks[i]
            if _is_md_float_block(blk):
                saw_table = "<table" in blk.lower()
                i += 1
                continue
            if (
                saw_table
                and _is_plain_md_para(blk)
                and len(blk) <= 500
                and _TABLE_NOTE_RE.match(blk.strip())
            ):
                saw_table = False
                i += 1
                continue
            break
        if i >= len(next_blocks):
            return None
        head_idx = i

    head = next_blocks[head_idx]
    if not (_is_plain_md_para(head) and _is_stitchable_head(head)):
        return None
    head_s = head.strip()
    tail_s = tail.strip()
    has_strong_signal = bool(_STRONG_CONT_HEAD_RE.match(head_s) or _TRAILING_CONNECTOR_RE.search(tail_s))
    if head_idx > 0 and not (has_strong_signal or native):
        # Require an explicit continuation cue when bridging across leading floats.
        return None

    first_sent, rest_head = _split_first_sentence(head)
    # Guard against merging an unrelated Title-Case opening sentence (e.g. a new author
    # biography `Jitao Zhang received...` or `The proposed method...`) onto an unpunctuated tail
    # while still allowing genuine capitalized noun-phrase completions (`Electrical and Energy Conference.`)
    # and technical acronyms (`PV`, `DoD`, `BESS`).
    if not has_strong_signal and re.match(r"^[A-Z][a-z]+\b", head_s):
        if _NEW_SENT_STARTER_RE.match(first_sent) or _FINITE_CLAUSE_VERB_RE.search(first_sent):
            return None

    # When PaddleX confirms the same paragraph, preserve its sentence context.
    # Never cut a long sentence (especially a formula or inline code) at a raw character offset.
    if (native and (not translating or len(next_blocks) > 1)
            and len(head_s) <= max_pull_chars and _ends_with_terminal_punct(head_s)):
        first_sent, rest_head = head_s, ""
    if len(first_sent) > max_pull_chars or first_sent.count("$") % 2 or first_sent.count("`") % 2:
        return None
    pulled = first_sent
    rest_tail = ([rest_head] if rest_head else []) + next_blocks[head_idx + 1:]

    rest_blocks = next_blocks[:head_idx] + rest_tail
    prev_blocks[-1] = _join_prose(tail, pulled)
    stitched_prev = "\n\n".join(prev_blocks)
    remaining_next = "\n\n".join(rest_blocks)
    return stitched_prev, pulled, remaining_next


def _join_continued_table(left, right, native=False):
    """Append original rows, never PaddleX's rewritten HTML, to keep formulas and edits."""
    end = left.rstrip()
    if not end.lower().endswith("</table>"):
        return None
    start = end.lower().rfind("<table")
    if start < 0 or (start and end[start-1] != "\n"):
        return None
    head = right.lstrip()
    caption = re.match(
        r"(?i)^(?:<div\b[^>]*>\s*)?(?:#{1,5}\s+)?(?:table|表)\s*(\d+|[ivxlcdm]+)\s*[.，:：]?\s*"
        r"(?:[（(]?\s*(?:continued|cont[.']?d|续表|续)\s*[）)]?)[.。]?\s*(?:</div>)?\s*\n+", head)
    if caption:
        ids = re.findall(r"(?im)^(?:<div\b[^>]*>\s*)?(?:#{1,5}\s+)?(?:table|表)\s*(\d+|[ivxlcdm]+)(?!\w)",end[:start])
        if not ids or ids[-1].casefold() != caption[1].casefold():
            return None
        head = head[caption.end():].lstrip()
    if not re.match(r"(?i)<table\b",head):
        return None
    match = re.search(r"(?i)</table>", head)
    if not match:
        return None
    a, b = end[start:], head[:match.end()]
    # Reject nested/captioned tables and partial markup, including unmatched row spans.
    def rows(table):
        plain = re.sub(r"(?i)</?(?:thead|tbody)\b[^>]*>", "",table)
        chunks = list(re.finditer(r"(?is)<tr\b[^>]*>.*?</tr>",plain))
        if not chunks or not re.fullmatch(r"(?is)<table\b[^>]*>\s*</table>",
                                          re.sub(r"(?is)<tr\b[^>]*>.*?</tr>", "",plain)):
            return None
        parsed = _parse_table_rows(plain)
        if len(parsed) != len(chunks) or any(not row for row in parsed):
            return None
        if any(not re.fullmatch(r"[1-9]\d{0,2}",attrs.get("colspan") or "1") or
               not re.fullmatch(r"[1-9]\d{0,3}",attrs.get("rowspan") or "1") or
               int(attrs.get("rowspan") or "1") > len(parsed)-i
               for i,row in enumerate(parsed) for tag,attrs,inner in row):
            return None
        width, widths = _compute_table_logical_row_widths(parsed)
        if width < 2 or len(set(widths)) != 1:
            return None
        return width,parsed,[m.group() for m in chunks]
    lhs, rhs = rows(a), rows(b)
    if not lhs or not rhs or lhs[0] != rhs[0] or len(lhs[1]) < 2:
        return None
    def signature(row):
        return [(attrs.get("colspan","1"), attrs.get("rowspan","1"),
                 re.sub(r"\s+"," ",inner.strip())) for _,attrs,inner in row]
    first, other = lhs[1][0], rhs[1][0]
    repeat = signature(first) == signature(other)
    def numeric(cell):
        return bool(re.fullmatch(r"[-+−–.,%\d\s$]+", _strip_html_tags(cell[2]).strip()))
    if repeat:
        # Never deduplicate coincidentally identical data rows.
        if (len(rhs[1]) < 2 or len(first) < 2 or
            any(c[1].get("rowspan","1") != "1" or numeric(c) for c in first) or
            (all(c[0] == "td" for c in first) and any(re.search(r"\d",c[2]) for c in first)) or
            sum(bool(re.search(r"[A-Za-z\u4e00-\u9fff]",_strip_html_tags(c[2]))) for c in first) < 2 or
            any("<img" in c[2].lower() for c in first)):
            return None
        if not (native or caption or any(numeric(c) for c in lhs[1][1]+rhs[1][1])):
            return None
    else:
        # Without a repeated header require explicit continuity and matching data types.
        mask = [numeric(c) for c in other]
        if (not (native or caption) or not any(mask) or any(c[0]=="th" for c in other)
                or mask != [numeric(c) for c in lhs[1][-1]]):
            return None
    insertion = re.search(r"(?is)(?:</tbody>\s*)?</table>$",a).start()
    extra = "".join(rhs[2][int(repeat):])
    return end[:start+insertion]+extra+a[insertion:], head[match.end():].lstrip("\r\n")


def normalize_extracted_math(markdown: str) -> str:
    """Repair known OCR-broken inline LaTeX without touching ordinary prose.

    Vision OCR sometimes splits ``\\mathbb{P}\\{\\bullet\\}`` into the invalid
    token ``\\mathbb{P\\{\\bullet\\}``. MathJax then shows raw TeX source (or a
    fallback) instead of the probability notation. This is the only scanned
    construct repaired here; every other formula stays byte-for-byte intact.
    """
    if not markdown:
        return markdown

    def repair(segment):
        # OCR may copy HTML entities into TeX ($x&#x27;_d$). Decode inside
        # math only: outside it remains ordinary Markdown/HTML content.
        segment = html.unescape(segment)
        # "\post" is not a TeX command; the post-fault offset in this scanned
        # paper is upright \mathrm{post}. Do not touch prose or \post... names.
        segment = re.sub(r"\\post(?![A-Za-z])", lambda _: r"\mathrm{post}", segment)
        segment = segment.replace(r"\mathbb{P\{\bullet\}", r"\mathbb{P}\{\bullet\}")
        return segment

    markdown = re.sub(r"\$\$[\s\S]*?\$\$", lambda m: repair(m.group()), markdown)
    markdown = re.sub(r"(?<!\$)\$(?!\$)[^$\n]*?\$(?!\$)", lambda m: repair(m.group()), markdown)
    # Vision OCR flattened a LaTeX cross-reference into this literal token.
    # Keep the equation key as readable prose instead of leaking refeq: into
    # translated text or treating it as an untranslated English word.
    markdown = re.sub(
        r"\bEq\.?\s+refeq:([A-Za-z0-9_-]+)",
        lambda m: "Eq. (" + m.group(1) + ")", markdown, flags=re.I)
    markdown = re.sub(
        r"\s*refeq:([A-Za-z0-9_-]+)",
        lambda m: "（" + m.group(1) + "）", markdown)
    return markdown


def normalize_front_matter_layout(markdown: str) -> str:
    """Repair deterministic publisher-layout reading-order defects.

    * Merge a nomenclature table split around a centered category heading, so
      the category becomes a normal spanning table row.
    * Put a trailing NOMENCLATURE heading before its table and keep DOI
      metadata with the front-matter footnotes.
    * If the extractor emitted a nomenclature table before the article title
      and also its partial prose reading order after Keywords, keep the full
      table once in that section instead of duplicating malformed fragments.
    """
    markdown = normalize_extracted_math(markdown)
    if not markdown:
        return markdown
    blocks = [block.strip("\r\n") for block in _PARA_SPLIT_RE.split(markdown) if block.strip()]

    # Gather "table + centered category label + table continuation" into one
    # valid table. The centered label becomes a full-width category row.
    merged = []
    index = 0
    while index < len(blocks):
        first = blocks[index]
        if (first.lstrip().lower().startswith("<table")
                and first.rstrip().lower().endswith("</table>")
                and index + 2 < len(blocks)):
            label = re.fullmatch(r"<div[^>]*>\s*([^<>]{1,80}?)\s*</div>", blocks[index + 1].strip(), re.I)
            second = blocks[index + 2].strip()
            if label and second.lower().startswith("<table") and second.lower().endswith("</table>"):
                label_text = html.unescape(label.group(1)).strip()
                first_cols = _table_col_count(_parse_table_rows(first))
                second_cols = _table_col_count(_parse_table_rows(second))
                # Only a two-column table split by a *symbol-table category
                # heading* is a continuation. Independent adjacent tables may
                # share this table+div+table shape, with captions like
                # "Table 4 Summary..." or "Case 1 ..."; never splice those.
                caption_like = bool(
                    _is_numbered_caption_text(label_text)
                    or re.match(r"(?i)^(?:table|tab\.?|figure|fig\.?|scheme|chart|algorithm)\b", label_text)
                    or _CASE_LABEL.match(label_text))
                if first_cols != 2 or second_cols != 2 or caption_like:
                    merged.append(blocks[index])
                    index += 1
                    continue
                open_end = second.find(">")
                rows = second[open_end + 1:second.lower().rfind("</table>")].strip()
                first = (first.rstrip()[:-len("</table>")].rstrip()
                         + '<tr><td colspan="2" style="text-align: center; font-weight: bold;">'
                         + label_text + "</td></tr>" + rows + "</table>")
                blocks[index:index + 3] = [first]
                # The gathered table may itself be followed by another split.
                # Re-examine the same index so Sets + Parameters + Variables
                # and longer runs are all gathered into one table.
                continue
        merged.append(blocks[index])
        index += 1
    blocks = merged

    # Front page extracted as: table, title..., Nomenclature, partial prose,
    # Manuscript received... Move the complete table to the Nomenclature slot.
    if blocks and blocks[0].lstrip().lower().startswith("<table"):
        titled = next((i for i, b in enumerate(blocks[:8]) if re.match(r"^#\s+\S", b.strip())), None)
        heading = next((i for i, b in enumerate(blocks[:20])
                        if re.fullmatch(r"(?i)(?:#{1,6}\s*)?Nomenclature\s*", b.strip())), None)
        if titled is not None and heading is not None and heading > titled:
            metadata = next((i for i in range(heading + 1, len(blocks))
                             if _PUBLICATION_HISTORY_RE.match(blocks[i].strip())), None)
            if metadata is not None:
                table = blocks[0]
                blocks = (blocks[1:heading] + ["## 符号说明", table]
                          + blocks[metadata:])

    # A trailing Nomenclature heading belongs above its table; keep DOI lines
    # that followed the table with the metadata just before that heading.
    heading = next((i for i, b in enumerate(blocks)
                    if re.fullmatch(r"(?i)##?\s+Nomenclature\s*", b.strip())), None)
    if heading is not None and heading > 0:
        table = next((i for i in range(heading - 1, -1, -1)
                      if blocks[i].lstrip().lower().startswith("<table")), None)
        if table is not None:
            between = blocks[table + 1:heading]
            if between and all(re.match(r"(?i)^(?:Digital Object Identifier\b|©|Copyright\b)", b.strip())
                               for b in between):
                blocks = (blocks[:table] + between + [blocks[heading], blocks[table]]
                          + blocks[heading + 1:])
    return "\n\n".join(blocks)


_PUBLICATION_HISTORY_RE = re.compile(
    r"(?i)^(?:\*{0,2})?(?:Manuscript\s+received\b|Date of publication\b|©|Copyright\b)")


def stitch_markdown_pages(pages: list[str], *, hints=None) -> list[str]:
    """Join adjacent blocks within a single uninterrupted run of document pages."""
    if len(pages) < 2:
        return list(pages)
    out = [pages[0]]
    for i, nxt in enumerate(pages[1:],1):
        hint = hints[i] if hints else None
        table = _join_continued_table(out[-1], nxt, getattr(hint,"tables",False))
        if table:
            out[-1], rest = table
            if rest.strip():
                out.append(rest)
            continue
        if getattr(hint, "pre_joined", False):
            out.append(nxt)
            continue
        res = extract_cross_page_continuation(out[-1], nxt, native=getattr(hint,"prose",False))
        if res is not None:
            stitched_prev, _pulled, remaining_next = res
            out[-1] = stitched_prev
            if remaining_next:
                out.append(remaining_next)
        else:
            out.append(nxt)
    return out
