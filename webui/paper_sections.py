"""One bibliography state machine for both translation and terminology scans."""
import re
import unicodedata
from types import SimpleNamespace


# Match section titles, not prose such as "The references are listed in ...".
_SECTION_NUMBER = re.compile(
    r"^(?:(?:\d+(?:\.\d+)*|[ivxlcdm]+)(?:\s*[.):、-]\s*|\s+)|第[一二三四五六七八九十\d]+章\s*)",
    re.I,
)
_REFERENCES = re.compile(
    r"(?:references?(?:\s+(?:and notes|cited))?|bibliography|works cited|literature cited|"
    r"参\s*[考攷]\s*(?:文\s*[献獻]|资\s*料|書\s*目|书\s*目)|參\s*考\s*文\s*獻)",
    re.I,
)
_AFTER_REFS = re.compile(
    r"(?:(?:appendix|appendices|supplementary (?:materials?|information))(?:[\s:.-].*)?|"
    r"(?:附录|附錄|补充材料)(?:[a-z0-9一二三四五六七八九十]|[\s:.-].*)?|"
    r"acknowledg(?:e)?ments?(?:\s*(?:and|&)\s*(?:funding|financial support))?|"
    r"(?:funding|financial support)(?:\s+(?:statement|information|sources?|acknowledg(?:e)?ments?))?|"
    r"author(?:s|['’]s)?\s+(?:biographies|contributions?|information)(?:\s+statement)?|"
    r"authorship\s+statement|"
    r"credit\s+(?:authorship\s+contribution\s+statement|author\s+statement)|"
    r"biographies|data availability(?: statement)?|code availability(?: statement)?|"
    r"(?:conflicts?\s+of\s+interests?|competing\s+interests?)(?:\s+statement)?|"
    r"declaration\s+of\s+(?:(?:competing|conflicting)\s+)?interests?|"
    r"ethics(?:\s+statement|\s+approval(?:\s+statement)?)?|"
    r"致谢|致謝|作者简介|作者介绍|作者信息|作者贡献|基金项目|利益冲突|竞争性利益声明)",
    re.I,
)
_FENCE = re.compile(r"^\s*(\x60{3,}|~{3,})")


def _after_reference_exit(snippet, compact):
    """Post-reference headings; OCR may merge the first sentence after a colon/dash."""
    if _AFTER_REFS.fullmatch(snippet) or compact in (
            "appendix", "appendices", "acknowledgments", "acknowledgements"):
        return True
    head = re.split(r"\s*[:：]\s*|\s+[—–-]\s+", snippet, maxsplit=1)[0].strip(" \t*_#.:")
    return bool(head and len(head) < len(snippet) and _AFTER_REFS.fullmatch(head))


def _section(line):
    # Inspect only a bounded prefix even when a figure is embedded as data:.
    raw = unicodedata.normalize("NFKC", line[:300]).replace("\u200b", "").replace("\u00ad", "").strip()
    explicit_heading = bool(re.match(r"^(?:#{1,6}\s|<h[1-6][^>]*>|\\(?:sub)*section\*?\{)", raw, re.I))
    snippet = raw
    snippet = re.sub(r"^(?:#{1,6}|<h[1-6][^>]*>|\\(?:sub)*section\*?\{)\s*", "", snippet, flags=re.I)
    snippet = re.sub(r"</h[1-6]>$|}$", "", snippet, flags=re.I).strip(" \t*_#.:")
    snippet = _SECTION_NUMBER.sub("", snippet).strip(" \t*_#.:")
    # OCR may merge a heading and the first numbered bibliographic entry.
    heading = re.split(r"\s*\[\s*1\s*\]", snippet, maxsplit=1)[0].strip(" \t*_#.:")
    # Small-caps fonts sometimes give the PDF text layer a space after the
    # initial letter. A sentence starting with "Reference [1]" is not a title.
    if heading.lower() == "reference" and heading != snippet:
        return None
    compact = re.sub(r"\s+", "", heading).lower()
    if _REFERENCES.fullmatch(heading) or compact in ("references", "bibliography", "workscited"):
        # A wrapped sentence fragment ("... the OPF reference." / "reference.")
        # is body prose, not a bibliography heading. Singular plain "Reference"
        # is also too ambiguous unless it carries an explicit heading marker.
        if not explicit_heading:
            if heading.lower() == "reference":
                return None
            if raw.rstrip("*_ ").endswith((".", "。", ",", "，", ";", "；")):
                return None
        return True
    if _after_reference_exit(snippet, compact):
        return False
    return None


def _bibliography_continuation(markdown):
    """High-confidence numbered reference list on a scan without the preceding page."""
    start = markdown.lstrip()[:6000]
    if not re.match(r"^\[\d{1,4}\]\s+[A-ZÀ-Þ]",start):
        return False
    entries = list(re.finditer(r"(?m)^\s*\[(\d{1,4})\]\s+[A-ZÀ-Þ]",start))
    if not entries or int(entries[0][1]) < 2:
        return False
    years = r"(?:19|20)\d{2}\b"
    first = start[:entries[1].start() if len(entries)>1 else 780]
    if not re.search(years,first):
        return False
    if len(entries)>1 and int(entries[1][1]) == int(entries[0][1])+1:
        second = start[entries[1].end():entries[1].end()+750]
        if re.search(years,second) and re.search(r"(?i)\b(?:doi|vol|pp|journal|proc|ieee|press)\b|https?://|\d{4}\s*;\s*\d+",first+second):
            return True
    return bool(re.search(r"(?i)\b(?:doi[.:]|https?://|[a-z]+ \d{4};\d+:)",first)
                and re.match(r"^\[\d+\] [^.\n]{2,85}\. ",first))


def sections(state, markdown):
    if not state.skip_references:
        yield False, markdown
        return
    begin = offset = 0
    if not state.in_references and not state.fence and _bibliography_continuation(markdown):
        state.in_references = True
    for line in markdown.splitlines(keepends=True):
        fence = _FENCE.match(line)
        if fence:
            if state.fence is None:
                state.fence = fence[1]
            elif fence[1].startswith(state.fence):
                state.fence = None
        elif not state.fence:
            section = _section(line)
            if section is not None and section != state.in_references:
                if begin < offset:
                    yield state.in_references, markdown[begin:offset]
                state.in_references = section
                begin = offset
        offset += len(line)
    if begin < len(markdown):
        yield state.in_references, markdown[begin:]

def body_pages(pages):
    """Keep chapter state across pages, separately for each document or text layer."""
    state = SimpleNamespace(skip_references=True, in_references=False, fence=None)
    for page in pages:
        yield "".join(text for keep, text in sections(state, page or "") if not keep)
