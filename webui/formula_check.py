"""Conservative, local PDF-text verification of ambiguous inline OCR symbols."""
from __future__ import annotations

import logging
import re
import unicodedata

_LOG = logging.getLogger("uvicorn.error")
_GREEK = {"α":"alpha", "β":"beta", "γ":"gamma", "δ":"delta", "ε":"epsilon",
          "η":"eta", "θ":"theta", "λ":"lambda", "μ":"mu", "ν":"nu",
          "π":"pi", "ρ":"rho", "σ":"sigma", "τ":"tau", "φ":"phi", "χ":"chi", "ω":"omega"}
_LOOKALIKE = {"a":"α", "p":"ρ", "v":"ν", "u":"μ", "x":"χ", "y":"γ", "n":"η", "w":"ω"}
_COMMAND = {name:ch for ch,name in _GREEK.items()}
_SPAN = re.compile(
    r"(?P<skip>^[ \t]*(?P<f>\x60{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^[ \t]*(?P=f)[ \t]*$|\Z)"
    r"|\x60[^\x60\n]*\x60|<(?P<tag>pre|code|table)\b[^>]*>[\s\S]*?</(?P=tag)>"
    r"|<[^<>\n]+>|!\[[^\n]*?\]\([^\n]*?\)|\$\$[\s\S]*?\$\$)"
    r"|(?<![\\$])\$(?P<body>[^$\n]{1,96})\$(?!\$)",re.M|re.I)
_INDEX = re.compile(r"\\(?P<base>[a-z]+)_\{(?P<index>[a-z])\}\^\{(?P<sup>[a-zA-Z/]{2,16})\}")
_ACCENT = re.compile(r"\\(?:overline|bar|hat|tilde)\{([a-z])\}")


def _flat(s):
    return re.sub(r"[\s\u00ad\ufffe\x02\u0305\u0304∕/‐-]+","",
                  unicodedata.normalize("NFKC",s))


def reconcile(markdown, text):
    """Require unique flanking prose and a single unambiguous glyph difference."""
    if not text or "$" not in markdown:
        return markdown
    native = _flat(text)
    def revise(m):
        body = m["body"]
        if not body:
            return m[0]
        accent = _ACCENT.fullmatch(body)
        idx = _INDEX.fullmatch(body)
        if not (accent or idx and idx["base"] in _COMMAND):
            return m[0]
        l = re.search(r"[a-zA-Z \t-]{8,}$",markdown[max(0,m.start()-60):m.start()])
        r = re.match(r"[a-zA-Z \t-]{8,}",markdown[m.end():m.end()+60])
        if not l or not r:
            return m[0]
        left,right = _flat(l[0])[-20:],_flat(r[0])[:20]
        if min(len(left),len(right))<7 or len(left)+len(right)<22:
            return m[0]
        pos = native.find(left)
        if pos<0 or native.find(left,pos+1)>=0:
            return m[0]
        pos += len(left)
        end = native.find(right,pos,pos+26+len(right))
        if end<=pos:
            return m[0]
        actual = native[pos:end]
        if accent and _LOOKALIKE.get(accent[1]) == actual:
            return "$"+body[:accent.start(1)]+"\\"+_GREEK[actual]+"}$"
        if idx:
            # PDF content order may put a superscript before or after its index.
            base,sup = _COMMAND[idx["base"]],_flat(idx["sup"])
            candidates = {i for i in "ijklmnrt" if actual in (base+sup+i,base+i+sup)}
            if len(candidates)==1 and idx["index"] in "ijklmnrt" and idx["index"] not in candidates:
                return "$"+body[:idx.start("index")]+candidates.pop()+body[idx.end("index"):]+"$"
        return m[0]
    return _SPAN.sub(revise,markdown)


def check_pdf_page(lib,path,number,markdown):
    if not markdown or "$" not in markdown or not path.is_file():
        return markdown
    try:
        with lib.render_lock, lib.pdfium.PdfDocument(path) as doc:
            page = doc[number-1]
            try:
                tp = page.get_textpage()
                try:
                    text = tp.get_text_bounded()
                finally:
                    tp.close()
            finally:
                page.close()
        return reconcile(markdown,text)
    except Exception:
        _LOG.warning("PDF formula comparison unavailable on page %d",number,exc_info=True)
        return markdown
