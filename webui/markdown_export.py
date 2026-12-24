"""Markdown math sanitization, external-image extraction and ZIP bundling for PaperMT."""
from __future__ import annotations

import base64
import hashlib
import io
import re
import unicodedata
import zipfile

import layout_postprocess as lp


_FENCE_LINE_RE = re.compile(r"^\s*(```|~~~)")
_TAG_START_RE = re.compile(r"^<(?:/?(?:table|caption|thead|tbody|tfoot|tr|th|td|pre|code)(?=[\s/>]))", re.IGNORECASE)
_CURRENCY_INNER_RE = re.compile(
    r"^\s*\d[\d,]*(?:\.\d+)?\s+(?:and|or|to|per|for|from|in|of|at|by|with|million|billion|thousand|EUR|USD|CNY)\b",
    re.IGNORECASE,
)
_LATEX_SIGNAL_RE = re.compile(r"[\\^_=<>±×÷∑∫≤≥≈≠∞α-ωΑ-Ω{}]")
# A standalone inline equation must not contain another `$`: otherwise a whole
# prose paragraph that both starts and ends with `$...$` (e.g. "$x=1$ is the
# value of $y$.") would be swallowed into a single display formula.
_STANDALONE_INLINE_EQ_RE = re.compile(
    r"^\s*\$(?!\$)([^$\n]+?)(?<!\\)\$\s*([,.;]?)\s*$"
)
_BAR_DELIMITER_RE = re.compile(
    r"\\(?:left|right|middle|big|Big|bigg|Bigg|bigm|Bigm|biggm|Biggm|"
    r"bigl|bigr|Bigl|Bigr|biggl|biggr|Biggl|Biggr|bigml|bigmr|Bigml|Bigmr)\s*\|"
)
_TAG_NUM_RE = re.compile(r"\\tag\*?\{\s*[(\（]?\s*(\d+)\s*[)\）]?\s*\}")

_DATA_URI_IMG_TAG_RE = re.compile(
    r'(?:<div\s+style="text-align:\s*center;">\s*)?'
    r'<img\s+[^>]*?src="(data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+))"[^>]*?/?>'
    r'(?:\s*</div>)?',
    re.IGNORECASE,
)
_DATA_URI_MD_IMG_RE = re.compile(
    r'!\[([^\]]*)\]\((data:image/(png|jpeg|jpg|webp);base64,([A-Za-z0-9+/=\s]+))\)',
    re.IGNORECASE,
)


def _clean_line_inline_math(line: str) -> str:
    """Trim inner leading/trailing spaces inside single-dollar `$ ... $` math spans."""
    if "$" not in line:
        return line
    out: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        # Skip inline code spans (`...` or ``...``).
        if ch == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            ticks = line[i:j]
            end = line.find(ticks, j)
            if end != -1:
                out.append(line[i : end + len(ticks)])
                i = end + len(ticks)
                continue
            out.append(ticks)
            i = j
            continue

        # Skip HTML tag attributes (`<img ...>`, `<td ...>`) without touching cell text.
        if ch == "<":
            close_gt = line.find(">", i + 1)
            if close_gt != -1 and re.match(r"^<[!/]?[A-Za-z]", line[i : i + 3]):
                out.append(line[i : close_gt + 1])
                i = close_gt + 1
                continue

        # Escaped dollar sign `\$`.
        if ch == "\\" and i + 1 < n and line[i + 1] == "$":
            out.append("\\$")
            i += 2
            continue

        # Display math `$$...$$`: preserve delimiters (trim inner padding cleanly).
        if ch == "$" and i + 1 < n and line[i + 1] == "$":
            end = i + 2
            while end < n - 1:
                if line[end] == "\\":
                    end += 2
                    continue
                if line[end] == "$" and line[end + 1] == "$":
                    break
                end += 1
            if end < n - 1 and line[end : end + 2] == "$$":
                body = line[i + 2 : end].strip()
                out.append(f"$${body}$$")
                i = end + 2
                continue
            out.append("$$")
            i += 2
            continue

        # Inline math `$ ... $`.
        if ch == "$":
            j = i + 1
            close = -1
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == "<" and _TAG_START_RE.match(line[j : j + 16]):
                    break
                if line[j] == "$":
                    if j + 1 < n and line[j + 1] == "$":
                        break
                    close = j
                    break
                j += 1
            if close > i + 1:
                inner = line[i + 1 : close]
                trimmed = inner.strip()
                # Do not rewrite plain currency spans like "$5 to $10".
                if trimmed and not (_CURRENCY_INNER_RE.match(inner) and not _LATEX_SIGNAL_RE.search(inner)):
                    # Collapse PaddleOCR's extra space directly before `$` (e.g. "at  $ 1072 $").
                    if len(out) >= 2 and out[-1] == " " and out[-2] == " ":
                        out.pop()
                    out.append(f"${trimmed}$")
                    i = close + 1
                    continue
            out.append("$")
            i += 1
            continue

        out.append(ch)
        i += 1
    return "".join(out)


# Protect literal input before mathematical and typographic cleanup. A destination
# can contain escaped or balanced parentheses, so don't split paths at the first ')'.
_LITERAL_RE = re.compile(
    r"(?m)^[ \t]{0,3}(?P<fence>\x60{3,}|~{3,})[^\r\n]*\r?\n"
    r"[\s\S]*?(?:^[ \t]{0,3}(?P=fence)[\x60~]*[ \t]*(?=\r?$)|\Z)"
    r"|^(?: {4}|\t)(?![ \t]*(?:[-*+•]\s|\d{1,3}[.)]\s|</?[A-Za-z]))"
    r"(?=[^\r\n]*(?:[=;'\"`]|(?<![_^\\])[{}()]|\b(?:def|class|import|from|return|if|for|while)\b))[^\r\n]*"
    r"|^ {0,3}\[[^\]\r\n]+\]:[ \t]*[^\r\n]+"
    r"|<(?P<tag>pre|code|kbd|samp)\b[^>]*>[\s\S]*?</(?P=tag)\s*>"
    r"|(?P<ticks>\x60+)[^\x60\n]+(?P=ticks)"
    r"|(?<=\])\(data:image/[\w.+-]+;base64,[a-z0-9+/=]+\)"
    r"|(?<=\])\((?:\\.|[^\\()\r\n]|\((?:\\.|[^\\()\r\n]|\([^()\r\n]*\))*\))*\)"
    r"|(?:https?://|mailto:)\S+"
    r"|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]", re.I,
)


class _Literals:
    def __init__(self, pages):
        self.prefix = "\ue020"
        while any(self.prefix in p for p in pages):
            self.prefix += "\ue020"
        self.key = re.compile(re.escape(self.prefix) + r"(\d+)\ue021")
        self.saved = []

    def hide(self, text):
        def store(m):
            self.saved.append(m[0])
            return f"{self.prefix}{len(self.saved)-1}\ue021"
        return _LITERAL_RE.sub(store, text)

    def restore(self, text):
        return self.key.sub(lambda m: self.saved[int(m[1])], text)


# Only parse TeX atoms carrying braced scripts. Walk nested groups without
# interpreting their contents, never wrap a truncated prefix of a broken atom.
_ATOM_START = re.compile(
    r"(?<![$\\A-Za-z0-9_}])(?:\\[a-zA-Z]+|[A-Za-z][A-Za-z0-9]*|(?=[_^]\{))"
    r"(?=[ \t]*[_^]\{|\{|_[A-Za-z0-9]\^\{|\^[A-Za-z0-9*°+\-]_\{)"
)
_DETACHED_BASES = set(
    "Round Clip Clamp Proj Softmax Quant smin smax argmin argmax min max arg log ln exp lim "
    "sup inf sin cos tan det dim diag sign sgn norm rank Pr Var Cov".split()
)
_URL_SCHEME_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_SCRIPT_MARK = re.compile(r"[ \t]*([_^])")
_APPLIED_DOT = re.compile(r"\(\s*\\cdot\s*\)")


def _brace_end(text, start):
    depth = 0
    i = start
    while i < len(text):
        char = text[i]
        if char in "\r\n$":
            break
        if char == "\\":
            i += 2
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return None


def _wrap_plain_bare_subscripts(part: str) -> str:
    out = []
    pos = search = 0
    while (m := _ATOM_START.search(part, search)) is not None:
        base = m[0]
        j = m.end()
        search = max(j, m.start()+1)
        if j < len(part) and part[j] == "{":
            if not base.startswith("\\"):
                continue
            broken_base = False
            while j < len(part) and part[j] == "{":
                end_b = _brace_end(part, j)
                if end_b is None:
                    broken_base = True
                    search = j + 1
                    break
                j = end_b
            if broken_base:
                continue
            base = part[m.start():j]
            search = j
        if j < len(part) and part[j] in " \t" and len(base)>1 and not (
                base.startswith("\\") or base in _DETACHED_BASES):
            continue
        scripts = {}
        saw_braced = False
        broken_script = False
        while True:
            mark = _SCRIPT_MARK.match(part, j)
            if not mark:
                break
            op, k = mark[1], mark.end()
            if op in scripts or k >= len(part):
                break
            if part[k] == "{":
                end = _brace_end(part, k)
                if end is None:
                    broken_script = True
                    search = k + 1
                    break
                saw_braced = True
            elif (
                not mark[0].startswith((" ", "\t"))
                and re.match(r"[a-zA-Z0-9*°+\-]", part[k])
                and (
                    scripts
                    or (k + 2 < len(part) and part[k + 1] in "_^" and part[k + 1] != op and part[k + 2] == "{")
                )
            ):
                end = k+1
            else:
                break
            scripts[op] = part[k:end]
            j = end
        if broken_script or not scripts or not saw_braced:
            continue
        dot = _APPLIED_DOT.match(part, j)
        if dot:
            j = dot.end()
        out.append(part[pos:m.start()])
        atom = (base or "{}") + "".join(op+val for op,val in scripts.items()) + (dot[0] if dot else "")
        out.append("$"+atom+"$")
        search = pos = j
    return "".join(out) + part[pos:]


def _wrap_line_bare_subscripts(line: str) -> str:
    """Wrap bare LaTeX braced subscripts/superscripts (e.g. `I_{REGC1}/A`) outside math/code/tags."""
    if "_{" not in line and "^{" not in line:
        return line
    out: list[str] = []
    i = 0
    n = len(line)
    plain_start = 0

    def flush_plain(end_idx: int) -> None:
        if end_idx > plain_start:
            seg = line[plain_start:end_idx]
            if "_{" in seg or "^{" in seg:
                # Preserve URLs untouched within plain text segments.
                parts = _URL_SCHEME_RE.split(seg)
                urls = _URL_SCHEME_RE.findall(seg)
                rebuilt: list[str] = []
                for idx, part in enumerate(parts):
                    rebuilt.append(_wrap_plain_bare_subscripts(part))
                    if idx < len(urls):
                        rebuilt.append(urls[idx])
                out.append("".join(rebuilt))
            else:
                out.append(seg)

    while i < n:
        ch = line[i]
        # Skip inline code spans.
        if ch == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            ticks = line[i:j]
            end = line.find(ticks, j)
            if end != -1:
                flush_plain(i)
                out.append(line[i : end + len(ticks)])
                i = end + len(ticks)
                plain_start = i
                continue
            i = j
            continue
        # Skip HTML tag markup (`<td ...>`, `<img ...>`), keeping inner cell text scanned.
        if ch == "<":
            close_gt = line.find(">", i + 1)
            if close_gt != -1 and re.match(r"^<[!/]?[A-Za-z]", line[i : i + 3]):
                flush_plain(i)
                out.append(line[i : close_gt + 1])
                i = close_gt + 1
                plain_start = i
                continue
        # Escaped dollar sign.
        if ch == "\\" and i + 1 < n and line[i + 1] == "$":
            i += 2
            continue
        # Existing display math `$$...$$`.
        if ch == "$" and i + 1 < n and line[i + 1] == "$":
            end = i + 2
            while end < n - 1:
                if line[end] == "\\":
                    end += 2
                    continue
                if line[end] == "$" and line[end + 1] == "$":
                    break
                end += 1
            if end < n - 1 and line[end : end + 2] == "$$":
                flush_plain(i)
                out.append(line[i : end + 2])
                i = end + 2
                plain_start = i
                continue
            i += 2
            continue
        # Existing inline math `$...$`.
        if ch == "$":
            j = i + 1
            close = -1
            while j < n:
                if line[j] == "\\":
                    j += 2
                    continue
                if line[j] == "<" and _TAG_START_RE.match(line[j : j + 16]):
                    break
                if line[j] == "$":
                    if j + 1 < n and line[j + 1] == "$":
                        break
                    close = j
                    break
                j += 1
            if close > i + 1:
                flush_plain(i)
                out.append(line[i : close + 1])
                i = close + 1
                plain_start = i
                continue
        i += 1
    flush_plain(n)
    return "".join(out)


def wrap_bare_latex_subscripts(md: str) -> str:
    """Wrap unwrapped LaTeX braced subscripts/superscripts like `I_{REGC1}` in `$...$`."""
    if not md or ("_{" not in md and "^{" not in md):
        return md
    protected = _Literals([md])
    return protected.restore(_wrap_unprotected(protected.hide(md)))


def _wrap_unprotected(md):
    if "_{" not in md and "^{" not in md:
        return md
    lines = md.splitlines(keepends=True)
    out: list[str] = []
    in_fence = False
    fence_char = ""
    in_display_math = False
    for line in lines:
        m = _FENCE_LINE_RE.match(line)
        if m:
            ch = m.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif ch == fence_char:
                in_fence = False
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        stripped = line.strip()
        if stripped == "$$":
            in_display_math = not in_display_math
            out.append(line)
            continue
        if in_display_math:
            if stripped.endswith("$$"):
                in_display_math = False
            out.append(line)
            continue
        # Handle unclosed multiline `$$...` starting on this line.
        if stripped.startswith("$$") and not stripped.endswith("$$"):
            in_display_math = True
            out.append(line)
            continue
        out.append(_wrap_line_bare_subscripts(line))
    return "".join(out)


def clean_inline_math_spaces(md: str) -> str:
    """Remove inner leading/trailing spaces inside inline `$ ... $` formulas across `md`."""
    if not md or "$" not in md:
        return md
    lines = md.splitlines(keepends=True)
    out: list[str] = []
    in_fence = False
    fence_char = ""
    for line in lines:
        m = _FENCE_LINE_RE.match(line)
        if m:
            ch = m.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif ch == fence_char:
                in_fence = False
            out.append(line)
            continue
        if in_fence:
            out.append(line)
            continue
        out.append(_clean_line_inline_math(line))
    return "".join(out)


def _clean_display_body(body: str) -> str:
    """Fix unambiguous OCR dirty characters inside a display formula body."""
    s = body.strip()
    if not s:
        return s

    # Separate trailing \tag*{...} so bar counts ignore tag contents.
    tag_match = re.search(r"\s*(\\tag\*?\{[^}]*\})\s*$", s)
    expr = s[: tag_match.start()].rstrip() if tag_match else s
    tag = (" " + tag_match.group(1)) if tag_match else ""

    # Skip table/array environments whose `|` is a column border specifier.
    if not re.search(r"\\begin\{(?:array|tabular)\}", expr):
        # Remove stray trailing `,|` or `.|` OCR artifact (e.g. Eq. 29 `\forall i,t,|`).
        if re.search(r"[,.;]\s*\|$", expr):
            expr = re.sub(r"([,.;])\s*\|$", r"\1", expr)

        # Count unescaped bare `|` characters (not `\|`, `\mid` or the `|`
        # belonging to a `\left|` / `\right|` / `\big|` / `\middle|` delimiter).
        counted = _BAR_DELIMITER_RE.sub("", expr)
        bare_bars = re.findall(r"(?<!\\)\|", counted)
        if len(bare_bars) % 2 == 1 and expr.startswith("|"):
            # Odd bar count with leading bare `|` before a variable/operator:
            # e.g. `|V_i^{min} \leq |V_{i,t}| \leq V_i^{max}` -> strip stray leading `|`.
            rest = expr[1:].lstrip()
            if rest and not rest.startswith("|"):
                expr = rest
        elif len(bare_bars) % 2 == 1 and expr.endswith("|") and not expr.endswith("\\|"):
            expr = expr[:-1].rstrip()

    return (expr + tag).strip()


def clean_ocr_math_artifacts(md: str) -> str:
    """Clean OCR dirty display-math characters and promote standalone inline equation paragraphs."""
    if not md or "$" not in md:
        return md

    # 1. Clean display formulas `$$ ... $$` (outside code fences).
    parts = re.split(r"(^```.*?^```|^~~~.*?^~~~)", md, flags=re.MULTILINE | re.DOTALL)
    for idx in range(0, len(parts), 2):
        chunk = parts[idx]
        chunk = re.sub(
            r"\$\$(.+?)\$\$",
            lambda m: f"$${_clean_display_body(m.group(1))}$$",
            chunk,
            flags=re.DOTALL,
        )
        # 2. Promote standalone inline-equation paragraphs (e.g. `$ \min f_2 = C_{BESS}^{ann} $,`)
        #    to display equations `$$...$$`.
        blocks = re.split(r"((?:\r?\n){2,})", chunk)
        for bi in range(0, len(blocks), 2):
            blk = blocks[bi]
            if "\n" in blk.strip():
                continue
            m = _STANDALONE_INLINE_EQ_RE.match(blk)
            if m:
                inner = m.group(1).strip()
                punct = m.group(2)
                if re.search(r"(?:=|\\le\b|\\leq\b|\\ge\b|\\geq\b|\\approx\b|\\min\b|\\max\b|\\sum\b|\\int\b|\\frac\b)", inner):
                    blocks[bi] = f"$${_clean_display_body(inner + punct)}$$"
        parts[idx] = "".join(blocks)
    return "".join(parts)


def recover_missing_equation_tags(md: str) -> str:
    """When exactly ONE untagged display equation sits between `(N)` and `(N+2)`, restore `\\tag*{(N+1)}`."""
    if not md or "$$" not in md:
        return md
    matches = list(re.finditer(r"\$\$(.+?)\$\$", md, flags=re.DOTALL))
    if len(matches) < 3:
        return md

    # Extract tag number for each display equation (None if untagged).
    tags: list[int | None] = []
    for m in matches:
        tm = _TAG_NUM_RE.search(m.group(1))
        tags.append(int(tm.group(1)) if tm else None)

    replacements: dict[int, int] = {}
    for i in range(1, len(matches) - 1):
        if tags[i] is not None:
            continue
        prev_tag = tags[i - 1]
        next_tag = tags[i + 1]
        if prev_tag is not None and next_tag is not None and next_tag == prev_tag + 2:
            # Verify the untagged equation is a real equation (contains `=` / inequality).
            body = matches[i].group(1)
            if re.search(r"(?:=|\\le|\\ge|\\leq|\\geq|\\min|\\max)", body):
                replacements[i] = prev_tag + 1

    if not replacements:
        return md

    out = []
    last = 0
    for i, m in enumerate(matches):
        out.append(md[last : m.start()])
        if i in replacements:
            body = m.group(1).strip()
            out.append(f"$${body} \\tag*{{({replacements[i]})}}$$")
        else:
            out.append(m.group(0))
        last = m.end()
    out.append(md[last:])
    return "".join(out)


def recover_missing_equation_tags_pages(pages: list[str]) -> list[str]:
    """Cross-page version of `recover_missing_equation_tags` preserving page boundaries."""
    if not pages:
        return pages
    sentinel = "\n\n<<<PAPERMT_PAGE_SEP_9F3A>>>\n\n"
    joined = sentinel.join(pages)
    recovered = recover_missing_equation_tags(joined)
    return recovered.split(sentinel)


def clean_markdown_math(md: str) -> str:
    """Apply full math sanitization (bare LaTeX wrap + inline spaces + dirty display math + tag recovery)."""
    if not md:
        return md
    protected = _Literals([md])
    md = _wrap_unprotected(protected.hide(md))
    md = clean_inline_math_spaces(md)
    md = clean_ocr_math_artifacts(md)
    md = recover_missing_equation_tags(md)
    return protected.restore(md)


def _ext_for_mime(mime: str) -> str:
    m = mime.lower()
    if m in ("jpeg", "jpg"):
        return "jpg"
    if m == "webp":
        return "webp"
    return "png"


def extract_images_for_markdown(
    md: str,
    *,
    image_dir: str = "images",
) -> tuple[str, list[tuple[str, bytes]]]:
    """Extract embedded Base64 images to `images/fig_XX.<ext>` and rewrite Markdown links."""
    if not md or "data:image/" not in md:
        return md, []

    images: list[tuple[str, bytes]] = []
    hash_to_rel: dict[str, str] = {}

    def register(mime: str, b64_payload: str) -> str:
        raw = base64.b64decode("".join(b64_payload.split()))
        digest = hashlib.sha256(raw).hexdigest()
        if digest in hash_to_rel:
            return hash_to_rel[digest]
        ext = _ext_for_mime(mime)
        idx = len(images) + 1
        rel = f"{image_dir}/fig_{idx:02d}.{ext}"
        images.append((rel, raw))
        hash_to_rel[digest] = rel
        return rel

    def repl_html(m: re.Match) -> str:
        mime, payload = m.group(2), m.group(3)
        alt_m = re.search(r'alt="([^"]*)"', m.group(0), re.IGNORECASE)
        alt = (alt_m.group(1).strip() if alt_m else "")
        if alt.lower() == "image":
            alt = ""
        try:
            rel = register(mime, payload)
        except (ValueError, base64.binascii.Error):
            return m.group(0)
        return f"![{alt}]({rel})"

    def repl_md(m: re.Match) -> str:
        alt, mime, payload = m.group(1).strip(), m.group(3), m.group(4)
        if alt.lower() == "image":
            alt = ""
        try:
            rel = register(mime, payload)
        except (ValueError, base64.binascii.Error):
            return m.group(0)
        return f"![{alt}]({rel})"

    rewritten = _DATA_URI_IMG_TAG_RE.sub(repl_html, md)
    rewritten = _DATA_URI_MD_IMG_RE.sub(repl_md, rewritten)
    return rewritten, images


_WIN_RESERVED_STEM_RE = re.compile(
    r"^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])\s*(?:\.|$)",
    re.IGNORECASE,
)


def safe_filename_stem(name: str) -> str:
    """Return a Windows-safe, UTF-8 bounded filename stem (matching PaperArchive.safeStem)."""
    norm = unicodedata.normalize("NFC", str(name or ""))
    chars: list[str] = []
    for ch in norm:
        if ch in '\\/:*?"<>|' or unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"}:
            chars.append("_")
        else:
            chars.append(ch)
    clean = "".join(chars).strip()
    stem_chars: list[str] = []
    used_bytes = 0
    for ch in clean:
        b = len(ch.encode("utf-8"))
        if used_bytes + b > 184:
            break
        used_bytes += b
        stem_chars.append(ch)
    stem = "".join(stem_chars).rstrip(". ") or "识别结果"
    if _WIN_RESERVED_STEM_RE.match(stem):
        stem = "_" + stem
    return stem


def prepare_export_pages(pages: list[str]) -> list[str]:
    """Run unified export cleanups (repeated headers, cross-page stitch, tables, math, zh) per page."""
    import glossary as gl

    raw_pages = [p for p in pages if p is not None]
    if not raw_pages:
        return [""]
    # A group may include different papers, and partial exports can have holes.
    # Keep both repeated-header detection and continuity local to consecutive pages.
    stitched = []
    start = 0
    for i, page in enumerate(raw_pages, 1):
        if i < len(raw_pages):
            after = raw_pages[i]
            if (getattr(page,"doc",None) == getattr(after,"doc",None)
                    and getattr(page,"number",i)+1 == getattr(after,"number",i+1)):
                continue
        run = raw_pages[start:i]
        stripped = lp.strip_repeated_edge_headers(run)
        stitched.extend(lp.stitch_markdown_pages(stripped,hints=run))
        start = i
    protected = _Literals(stitched)
    cleaned = [
        gl.normalize_zh_ordinals(
            gl.to_simplified_chinese(
                clean_ocr_math_artifacts(
                    clean_inline_math_spaces(
                        _wrap_unprotected(
                            lp.normalize_algorithm_blocks(lp.clean_html_tables(protected.hide(p)))
                        )
                    )
                )
            )
        )
        for p in stitched
    ]
    cleaned = recover_missing_equation_tags_pages(cleaned)
    return [protected.restore(p) for p in cleaned if p.strip()] or [""]


def prepare_markdown_export(pages: list[str]) -> tuple[str, list[tuple[str, bytes]]]:
    """Strip repeated edge headers, stitch cross-page sentences, clean tables/math/zh, and extract images."""
    prepared = prepare_export_pages(pages)
    combined = "\n\n".join(p.strip("\r\n") for p in prepared if p.strip())
    return extract_images_for_markdown(combined, image_dir="images")


def build_markdown_zip(stem: str, md_text: str, images: list[tuple[str, bytes]]) -> bytes:
    """Package `<safe_stem>.md` and `images/fig_XX.<ext>` into a portable UTF-8 ZIP archive."""
    safe_stem = safe_filename_stem(stem)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{safe_stem}.md", md_text.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED)
        for rel_path, blob in images:
            zf.writestr(rel_path, blob, compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()
