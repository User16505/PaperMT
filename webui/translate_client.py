"""Local, cancellable Markdown translation via the user's llama.cpp server."""
from __future__ import annotations

from contextvars import ContextVar
from collections import Counter, deque
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
import hashlib
import html
import http.client
import json
import math
import re
import socket
import threading
import time
import unicodedata
from paper_sections import sections, _section, _bibliography_continuation

from translation_service import (HOST, PORT, CONTEXT, TranslationError,
                                 TranslationCancelled, service)


import disciplines
from disciplines import SYSTEM_PROMPT


# The server's 8192-token window includes the chat template and system prompt
# (~450 tokens on Hy-MT3). Leave additional headroom for special tokens.
PROMPT_RESERVE = 768
SOURCE_LIMIT = 2600
# Keep per-call marker counts and paragraph counts bounded so 1.8B models do
# not drift into off-by-one counter cascades or merge blank lines in huge tables.
MAX_BATCH_MARKERS = 20
MAX_BATCH_LINES = 20
MAX_SHORT_BATCH_LINES = 8
# Shared by every section and nested recovery on one source page. Normal
# source-length chunking does not spend the recovery budget.
MAX_RETRIES = 8
# After a content-validation fallback, allow a small separate budget to retry
# any large English block that would otherwise be saved untranslated.
MAX_LEAK_RETRIES = 40
MAX_WORD_RETRIES = 16
# Real salvaged paragraphs measured ~1.4-1.8 Chinese characters per English
# word. 0.65 keeps legitimate concise translations while rejecting fragments
# that dropped whole sentences or only returned a short summary.
SALVAGE_MIN_CJK_PER_WORD = 0.65
# Keep each salvage call small enough for the 1.8B model to preserve markers.
SALVAGE_MAX_MARKERS = 8
SALVAGE_MAX_CHARS = 1200


class _NeedsReview(TranslationError):
    """Content that failed automatic validation falls back to its original text."""


# Model probes and tokenization can start the server too. Keep attribution
# local to this translation, even when /v1 is called in another thread.
_active_session = ContextVar("translation_metrics", default=None)


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise TranslationCancelled("翻译已取消")


def _request(path, payload, cancel, timeout=90):
    # A user closing a previous standalone console must not lose an entire page.
    # Only replay the current, stateless request after a transport interruption.
    session = _active_session.get()
    for attempt in range(2):
        if attempt and session and path == "/v1/chat/completions":
            session.charge_retry("transport")
        load = service.ensure(cancel, verify=bool(attempt))
        if load and session and hasattr(session.metrics, "translation_load"):
            session.metrics.translation_load(*load)
        result = None
        started = time.perf_counter()
        try:
            result = _send(path, payload, cancel, timeout)
            return result
        except (ConnectionError, http.client.IncompleteRead) as exc:
            _check(cancel)
            if attempt:
                raise TranslationError("本机翻译连接中断，请稍后重试。") from exc
        finally:
            if session and path == "/v1/chat/completions" and hasattr(session.metrics, "translation_call"):
                reason = "transport" if attempt else session.retry_reason
                session.metrics.translation_call(_call_report(payload, result, started, reason))


def _send(path, payload, cancel, timeout):
    """Do not use environment proxies, follow redirects or log request data."""
    _check(cancel)
    conn = http.client.HTTPConnection(HOST, PORT, timeout=timeout)
    done = threading.Event()
    try:
        conn.connect()
        sock = conn.sock

        def interrupt():
            # Interrupt both waiting for the first token and reading the body.
            while not done.wait(0.15):
                if cancel.is_set():
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

        if cancel is not None:
            threading.Thread(target=interrupt, daemon=True).start()
        _check(cancel)
        if payload is None:
            conn.request("GET", path)
        else:
            data = json.dumps(payload, ensure_ascii=False).encode()
            conn.request("POST", path, data, {"Content-Type": "application/json"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise TranslationError(f"本机翻译服务返回 HTTP {response.status}，请检查 8119 端口的模型服务。")
            if payload and payload.get("stream") and response.headers.get_content_type() == "text/event-stream":
                return _read_stream(response, cancel, _active_session.get())
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise TranslationError("本机翻译服务返回内容过长。")
            if response.length:
                raise http.client.IncompleteRead(raw)
            result = json.loads(raw)
            _check(cancel)
            return result
    except TimeoutError as exc:
        _check(cancel)
        raise TranslationError("本机翻译服务响应超时，请稍后重试。") from exc
    except (ConnectionError, http.client.IncompleteRead):
        raise
    except (OSError, http.client.HTTPException) as exc:
        _check(cancel)
        raise TranslationError("本机翻译服务暂时无法响应，请稍后重试。") from exc
    except (ValueError, UnicodeError) as exc:
        _check(cancel)
        raise TranslationError("本机翻译服务的返回格式异常。") from exc
    finally:
        done.set()
        conn.close()


def _read_stream(response, cancel, session):
    """Collect the same final data as the JSON path, including trailing usage."""
    chunks, result, finish = [], {}, None
    last = 0
    total = 0
    while True:
        _check(cancel)
        raw = response.readline(2_000_001)
        _check(cancel)
        if not raw:
            break
        total += len(raw)
        if len(raw)>2_000_000 or total>32_000_000:
            raise TranslationError("本机翻译服务返回内容过长。")
        if not raw.startswith(b"data:"):
            continue
        data = raw[5:].strip()
        if data == b"[DONE]":
            break
        if not data:
            continue
        item = json.loads(data)
        if not isinstance(item,dict) or item.get("error"):
            raise TranslationError("翻译服务未返回有效的流式内容。")
        for key in ("usage","timings"):
            if isinstance(item.get(key), dict):
                result.setdefault(key,{}).update(item[key])
        choices=item.get("choices")
        if not choices:
            continue
        choice=choices[0]
        finish=choice.get("finish_reason") or finish
        piece=(choice.get("delta") or choice.get("message") or {}).get("content")
        if isinstance(piece,str) and piece:
            chunks.append(piece)
            now=time.monotonic()
            if session and session.preview and now-last>=.065:
                session.preview.show("".join(chunks))
                last=now
    if not finish:
        raise TranslationError("译文传输中断，未保存本页。")
    result["choices"]=[{"message":{"content":"".join(chunks)}, "finish_reason":finish}]
    return result


def probe(cancel=None) -> str:
    data = _request("/v1/models", None, cancel)
    try:
        model = data["data"][0]["id"]
        if not isinstance(model, str) or not model.strip():
            raise ValueError
    except (TypeError, KeyError, IndexError, ValueError) as exc:
        raise TranslationError("8119 端口未提供可用的翻译模型。") from exc
    return model


# Code is protected verbatim. Multi-line/fenced/preformatted code blocks stay
# B block boundaries, while inline code/identifiers/method codes use X markers
# so they never shatter a surrounding English sentence into tiny fragments.
_IDENT = r"[A-Za-z_][A-Za-z_0-9]*+"
_QUALIFIED = rf"{_IDENT}(?:\.{_IDENT})*+"
_STRING = r"""(?:'(?:[^'\\\r\n]|\\.)*+'|"(?:[^"\\\r\n]|\\.)*+")"""
_LITERAL = r"(?:True|False|None)\b"
_ARG_TOKEN = rf"""(?:{_STRING}|[^'"()\r\n]++)"""
_NESTED = rf"(?:{_ARG_TOKEN}|\({_ARG_TOKEN}*+\))*+"
# Exclude ordinary English optional plurals like `Code(s)` or `bus(es)` from calls.
# A plural verb such as "uses(s)" is OCR noise, and a plain English word with
# a parenthesised percent sign ("feeders(%)") or unit list ("voltage(kV, kV)")
# is a table label, not a function call.
_CALL_UNIT = r"[kMGTμµnm]?(?:Wh?|V(?:A|Ar|ar)?h?|A|Hz|Ω|J|F|H|g|m|s)"
_CALL = (
    rf"(?![A-Za-z]+\((?:e?s|[%％])\)(?!\w)"
    rf"|[A-Za-z]+\([ \t]*{_CALL_UNIT}(?:(?:[ \t]*,[ \t]*|[ \t]+){_CALL_UNIT})*[ \t]*\))"
    rf"{_QUALIFIED}\((?:{_ARG_TOKEN}|\({_NESTED}\))*+\)"
)
_INDENT = r"(?:[ ]{4}|[ ]{0,3}\t)[ \t]*"
# OCR often indents ordinary prose by four spaces. Require syntax as well
# as indentation, then preserve continuation lines (including comments).
_CODE_LINE = (
    rf"(?:{_QUALIFIED}(?:\[[^\]\r\n]++\])?[ \t]*(?:[+*/:-]?=(?!=)|\()"
    r"|(?:async[ \t]+)?(?:def|class)[ \t]+\w+[ \t]*[:(]"
    r"|(?:from[ \t]+[.\w]+[ \t]+)?import[ \t]+[.\w]+"
    r"|(?:return|raise|yield|assert)[ \t]+(?:[.\w]+[ \t]*[([]|[.\w]+[ \t]*\r?$)"
    r"|(?:if|while|elif|else|try|except|finally)\b[^\r\n]*:[ \t]*(?:#.*)?\r?$"
    r"|for[ \t]+[\w, ]+[ \t]+in[ \t]+[^\r\n]+:"
    r"|with[ \t]+[^\r\n]*(?:\(|\bas\b)[^\r\n]*:"
    r"|(?:True|False|None|pass|continue|break)[.;]?[ \t]*\r?$"
    rf"|(?:#|//)[ \t]+[^\n]*\n{_INDENT}{_QUALIFIED}[ \t]*(?:=|\())"
)
_BLOCK_CODE = rf"(?-i:^{_INDENT}(?={_CODE_LINE})[^\n]*(?:\n{_INDENT}[^\n]+)*)"
_INLINE_CODE = (
    r"(?-i:(?<![\w.])(?:"
    rf"{_CALL}"
    rf"|{_QUALIFIED}[ \t]*(?:==|!=|:=|=)[ \t]*(?:{_LITERAL}|{_STRING}|{_CALL})"
    # A named argument with a bare enum value, e.g. scenario = load.
    r"|[a-z][a-z0-9_]+[ \t]*=[ \t]*[a-z][a-z0-9_]*\b(?=[,.;:)\]\s]|$)"
    rf"|(?:return|yield)[ \t]+{_LITERAL}"
    rf"|[a-z][a-z0-9]*_[a-z0-9_]+[ \t]+is(?:[ \t]+not)?[ \t]+{_LITERAL}"
    rf"|(?:(?<=set to )|(?<=returns )|(?<=default: )|(?<=defaults to )){_LITERAL}"
    r"|[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b"
    # A word following 'method' or 'parameter' can be ordinary prose (e.g.
    # "For each parameter configuration," or "For online parameter acquisition,").
    # Accept plain single-word names only when explicit code syntax (`=`, `is set to`,
    # `of type`) follows, or after `loader ` before `,`/`:`.
    r"|(?:(?<=function )|(?<=method )|(?<=loader )|(?<=parameter )|(?<=argument ))"
    r"(?!(?<=parameter )sets?\b)[a-z][a-z0-9_]*\b(?=[ \t]*(?:=|\bis set to\b|\bof type\b))"
    r"|(?<=loader )[a-z][a-z0-9_]*\b(?=[ \t]*[,:])"
    r"))"
)

# Inline `$...$` math: either a compact formula without whitespace, or a
# whitespace-separated formula built from LaTeX commands, brace groups and
# short symbols. Ordinary English prose between two currency amounts
# (`$5 ... $10`) must never be mistaken for a formula. The closing delimiter
# must not be followed by a digit, which is the next currency amount's `$`.
def _math_brace_groups(depth):
    """A deterministic, nested brace group up to ``depth`` levels."""
    group = r"\{[^{}$\r\n]*\}"
    for _ in range(depth - 1):
        group = r"\{(?:[^{}$\r\n]++|" + group + r")*+\}"
    return group


_MATH_BRACED = _math_brace_groups(5)
_MATH_COMMAND = r"\\[A-Za-z]++|\\[^\r\n$]"
# Compact formulas never contain whitespace; spaced formulas use the strict
# atom set unless a LaTeX/script/operator marker proves they are mathematics.
_MATH_ATOM = (
    r"(?:" + _MATH_BRACED + r"|" + _MATH_COMMAND
    + r"|[^\\${}\r\na-z]|[a-z]{1,2}(?![a-z]))"
)
_MATH_BROAD_ATOM = (
    r"(?:" + _MATH_BRACED + r"|" + _MATH_COMMAND
    + r"|[^\\${}\r\n]++)"
)
_MATH_INLINE = (
    # No whitespace: identifiers of any length are unambiguous.
    r"\$(?:[^\\$\s]|\\.){1,4096}\$(?!\d)"
    # Spaced LaTeX/scripted/equation formulas may contain longer bare names
    # (iter, max_l, eps, scen). Possessive atoms + atomic repetition keep this
    # linear even when an OCR-missing closing dollar forces eventual failure.
    r"|\$(?=[^$\r\n]*[\\_^{}=<>≤≥])(?>" + _MATH_BROAD_ATOM + r"){1,4096}\$(?!\d)"
    r"|\$(?>" + _MATH_ATOM + r"{1,4096})\$(?!\d)"
)


# Inline protected spans use X markers. Block boundaries use B markers and
# never enter the model, so a base64 image or a large table does not eat context.
_SPAN_PATTERN = (
    # Statistical model notation belongs to its sentence. A fenced or
    # explicitly marked code span is still consumed before its contents.
    r"(?<![\w.])(?-i:AR|MA|ARMA|ARIMA|VAR|GARCH)\(\d+(?:, *\d+){0,2}\)(?!\w)"
    r"|(?P<block>"
    # Preserve romanized bylines. Never invent Chinese characters from names.
    r"(?-i:^(?=[^\n]{1,700}(?:Correspondence:|Received:|University\b))"
    r"(?:[A-Z][a-zA-Z'-]+ [A-Z][a-zA-Z'-]+(?: iD)?[ \t]+\|[ \t]+){2,}"
    r"[A-Z][a-zA-Z'-]+ [A-Z][a-zA-Z'-]+(?: iD)?(?=[ \t]))"
    r"|"
    r"^[ \t]{0,3}(?P<fence>\x60{3,}|~{3,})[^\n]*(?:\n[\s\S]*?^[ \t]{0,3}(?P=fence)[ \t]*(?=\r?$)|[\s\S]*\Z)"
    r"|<pre\b[^>]*>[\s\S]*?</pre>"
    r"|<!--[\s\S]*?-->"
    # Real HTML tags only: no newlines, and attributes must be `name=value`
    # (quoted values may contain spaces). This keeps `<b and c>`/`x<y ... > 1.05`
    # out while still protecting `<td class="x">`, `<br/>`, `</sup>`, etc.
    r"|</?(?!code\b)[a-zA-Z][A-Za-z0-9-]*"
    r"(?:[ \t]+[A-Za-z_:][-A-Za-z0-9_:.]*(?:[ \t]*=[ \t]*(?:\"[^\"<>\n]*\"|'[^'<>\n]*'|[^\s\"'=<>`]+)))*"
    r"[ \t]*/?>"
    r"|!\[[^\]\r\n]*\](?:\((?:[^()\r\n]++|\([^()\r\n]*\))*\)|\[[^\]\r\n]*\])"
    r"|^[ \t]{0,3}\[[^\]\n]+\]:[^\n]*"
    r"|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]"
    r"|\\begin\{(?P<env>[a-z*]+)\}[\s\S]*?\\end\{(?P=env)\}"
    r"|(?P<program>" + _BLOCK_CODE + r")"
    r")"
    r"|(?P<inline_code>"
    r"<code\b[^>]*>[\s\S]*?</code>"
    r"|(?P<ticks>\x60+)[^\n]*?(?P=ticks)"
    r"|" + _INLINE_CODE + r")"
    r"|\\\$|(?:\\\([\s\S]*?\\\)|" + _MATH_INLINE + r")"
    # Keep a displayed amount and its following currency unit inseparable.
    r"(?:[ \t]+(?-i:EUR|USD|CNY)/(?:yr|year|a|h|[kmg]?wh?)(?!\w))?"
    r"|(?<=\])\((?:[^()\r\n]++|\([^()\r\n]*\))*\)"
    r"|\[\d+(?:[\d,\s;\-–—]*\d)?\]"
    r"|https?://[^\s<>]*|data:image/[\w.+-]+;base64,[a-z0-9+/=]+"
    # Keep a percentage as one placeholder. A standalone % placeholder can
    # migrate to the other side of Chinese punctuation or a comparison verb.
    r"|(?<!\d)(?:\d+(?:[.,]\d+)?[ \t]*[–—][ \t]*)?[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:[.,]\d+)?[ \t]*[%％]"
    r"|(?<!\w)(?-i:EUR|USD|CNY)/(?:yr|year|a|h|[kmg]?wh?)(?!\w)"
    # `s` after a 4-digit year is a plural (`1990s`), not seconds.
    r"|(?<=\d)(?<!(?:1[89]|20|21)\d\d)[ \t]*s(?:/[a-z]+)?(?!\w)"
    r"|(?<=\d)[ \t]*"
    r"(?:[kMGTμµnm](?:Wh?|V(?:A|Ar)?h?|A|Hz|Ω|J|F|H|g|m|s)|(?:Wh?|V(?:A|Ar)?h?|A|Hz|Ω|J|F|H|h|g|m)|"
    r"(?:min|sec|rpm|ppm|rad|bar|mol|psi|bits?|bytes?)|%|°C|p\.u\.|USD|EUR|CNY)"
    r"(?:/[a-z]+)?(?!\w)"
    r"|\\\||⟦[XB]\d+⟧|⟦"
)


def _protection_pattern(key, profile):
    # Units and statistical metrics are shared. Acronyms are case-sensitive
    # and tied to this profile, not the installation's current selection.
    tokens = ["RMSE", "MAE", *profile.abbreviations.split()]
    terms = "|".join(re.escape(t) for t in sorted(tokens, key=len, reverse=True))
    extra = guard = ""
    if key == disciplines.DEFAULT:
        extra = r"|(?<!\w)(?-i:HV/MV|MV/LV|HV/LV)(?!\w)"
        guard = r"(?!(?:PV\s+curtailment)\b)"
    return re.compile(_SPAN_PATTERN + extra + r"|(?<![a-z0-9_])" + guard +
                      r"(?-i:(?:" + terms + r")s?|[kMGTμµnm](?:Wh?|V(?:A|Ar|ar)?h?|A|Hz|Ω))(?![a-z0-9_])",
                      re.MULTILINE | re.IGNORECASE)


_PROTECTED_BY_SUBJECT = {k: _protection_pattern(k, v) for k, v in disciplines.PROFILES.items()}
_PROTECTED = _PROTECTED_BY_SUBJECT[disciplines.DEFAULT]
_MARKER = re.compile(r"⟦[BX]\d+⟧")
_BOUNDARY = re.compile(r"(\r\n?|\n|\||⟦B\d+⟧)")
_PREFIX = re.compile(r"^[ \t]*(?:>[ \t]*)*(?:(?:#{1,6}|[-+*]|\d+[.)])[ \t]+)?")
_LETTER = re.compile(r"[^\W\d_]")


def _cut(text):
    """Prefer sentence boundaries, then whitespace. Never bisect a placeholder."""
    center = len(text) // 2
    for pattern in (r"(?<=[.!?;。！？；])\s+", r"\s+"):
        points = re.compile(pattern).finditer(text, center//2, center+center//2)
        best = min(points, key=lambda m: abs(m.start()-center), default=None)
        if best:
            return text[:best.start()], best.group(), text[best.end():]
    for item in _MARKER.finditer(text):
        if item.start() < center < item.end():
            center = item.end()
            break
    return text[:center], "", text[center:]


def _token_count(text, cancel):
    tokens = _request("/tokenize", {"content": text, "add_special": False}, cancel)
    if not isinstance(tokens, dict) or not isinstance(tokens.get("tokens"), list):
        raise TranslationError("无法计算翻译文本的长度，请检查本机分词接口。")
    return len(tokens["tokens"])


def _measure_tokens(data, elapsed, metrics):
    # Prefer actual decode time. Servers that only report completion token
    # counts use elapsed request time, never a text-length estimate.
    if metrics is None or not isinstance(data, dict):
        return
    timings, usage = data.get("timings") or {}, data.get("usage") or {}
    if not isinstance(timings, dict) or not isinstance(usage, dict):
        return
    n = timings.get("predicted_n") or usage.get("completion_tokens")
    ms = timings.get("predicted_ms")
    if isinstance(n, int) and n > 0:
        seconds = ms / 1000 if isinstance(ms, (float, int)) and ms > 0 else elapsed
        if seconds > 0:
            metrics.tokens(n, seconds)


def _call_report(payload, result, started, retry_reason):
    """Only count engine-reported tokens. Cached prompt tokens do not incur prefill."""
    elapsed = time.perf_counter() - started
    def mapping(value):
        return value if isinstance(value, dict) else {}

    def count(*values):
        return next((v for v in values if type(v) is int and 0 <= v < 2**31), None)

    def seconds(ms):
        return ms / 1000 if type(ms) in (int, float) and 0 <= ms < 2**40 and math.isfinite(ms) else None

    data = mapping(result)
    usage = mapping(data.get("usage"))
    times = mapping(data.get("timings"))
    cached = count(mapping(usage.get("prompt_tokens_details")).get("cached_tokens"), times.get("cache_n"))
    prefill = count(times.get("prompt_n"))
    inputs = count(usage.get("prompt_tokens"))
    outputs = count(usage.get("completion_tokens"), times.get("predicted_n"))
    context = count(usage.get("total_tokens"))
    if inputs is None:
        if context is not None and outputs is not None:
            inputs = count(context - outputs)
        elif cached is not None and prefill is not None:
            inputs = cached + prefill
    if inputs is not None:
        if prefill is None and cached is not None:
            prefill = count(inputs - cached)
        if cached is None and prefill is not None:
            cached = count(inputs - prefill)
        if context is None and outputs is not None:
            context = inputs + outputs
    choices = data.get("choices")
    choice = mapping(choices[0]) if isinstance(choices, list) and choices else {}
    text = mapping(choice.get("message")).get("content")
    failed = choice.get("finish_reason") != "stop" or not isinstance(text, str) or not text.strip()
    # Only the digest is passed to the statistics store, never user text.
    identity = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    prefill_time, decode_time = seconds(times.get("prompt_ms")), seconds(times.get("predicted_ms"))
    overhead = max(0, elapsed-prefill_time-decode_time) if None not in (prefill_time,decode_time) else None
    return dict(start=started, seconds=elapsed, retry=bool(retry_reason), retry_reason=retry_reason,
                failed=failed, fingerprint=hashlib.blake2b(identity, digest_size=16).hexdigest(),
                input_tokens=inputs, output_tokens=outputs, prefill_tokens=prefill, cached_tokens=cached,
                prefill=prefill_time, generation=decode_time, overhead=overhead,
                context=context, limit=CONTEXT)


class _Preview:
    """Plain-text working draft. Only verified page results reach the editor."""
    def __init__(self, publish):
        self.publish=publish
        self.prefix=""
        self.saved=[]
        self.remap=None
        self.repairing = False

    def show(self, text, commit=False, repair=False):
        if self.repairing:
            return
        def restore(m):
            token=self.remap.get(m[0],m[0]) if self.remap else m[0]
            number=token[2:-1]
            if token[1]!="X" or len(number)>8 or int(number)>=len(self.saved):
                return "…"
            span=self.saved[int(number)]
            if len(span)>2048 or span.startswith(("data:","⟦")):
                return "…"
            return span
        # A delimiter may arrive a token at a time. Keep fragments out of the UI.
        # A malformed closing bracket otherwise hides the whole sentence
        # until validation finishes. This affects the visible draft only.
        text=_BROKEN_CLOSE.sub(r"⟦X\1⟧",text)
        text=_MARKER.sub(restore,text)
        text=re.sub(r"⟦(?:[BX]\d*)?|(?:[BX]\d+)?⟧","",text)
        draft=(self.prefix+text)[-32768:]
        self.repairing = repair
        self.publish(draft)
        if commit:
            self.prefix=draft+"\n\n"


_BROKEN_CLOSE = re.compile(r"⟦X([0-9]{1,8})(?:[⟨⟩〉】\]>]+|⟦(?![XB]\d))")
_LEFTOVER = re.compile(r"⟦|⟧|⟨\]|(?<!\w)X\d{1,8}⟧")
_CURRENCY = re.compile(r"\s(?:EUR|USD|CNY)/(?:yr|year|a|h|[kKmMgG]?[wW]h?)$")
_PLAIN_PERCENT = re.compile(r"(?:\d+(?:[.,]\d+)?[ \t]*[–—][ \t]*)?[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:[.,]\d+)?[ \t]*[%％]")
_CITATION = re.compile(r"\[\d+(?:[\d,\s;\-–—]*\d)?\]")
_UNIT = re.compile(
    r"(?:(?:EUR|USD|CNY)/(?:yr|year|a|h|[kKmMgG]?[wW]h?)"
    r"|[kMGTμµnm]?(?:Wh?|V(?:A|Ar|ar)?h?|A|Hz|Ω|J|F|H|h|min|sec|rpm|ppm|rad|bar|mol|psi|bits?|bytes?|g|m|s)|%|°C|p\.u\.|USD|EUR|CNY)"
    r"(?:/[a-zA-Z]+)?$"
)


def _role(span):
    """Identify only types whose movement can be checked independently."""
    if re.fullmatch(r"(?:[A-Z][A-Z0-9-]*(?:/[A-Z0-9]+)?|[A-Z][a-z]{1,3}[A-Z][A-Za-z0-9-]*)s?", span):
        return "abbreviation"
    if _CITATION.fullmatch(span):
        return "citation"
    if _PLAIN_PERCENT.fullmatch(span):
        return "percent"
    if span.startswith(("$", r"\(")):
        if _CURRENCY.search(span):
            return "cost"
        if re.search(r"\\in\b", span):
            return "index"
        if re.search(r"\\(?:leq?|geq?)\b|[<>≤≥]", span):
            return "constraint"
        return "math"
    if _UNIT.fullmatch(span.strip()):
        return "unit"
    if (span.startswith(("`", "<code"))
            or re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]*(?:\([^)\n]*\))?", span)):
        return "code"
    return "fixed"


def _comparison(source,target,x,y,saved):
    # "gain P over B" -> "相对于 B 的增益为 P". Both direction cues and the
    # exact adjacent IDs must agree. An arbitrary exchange of P and B fails.
    value=saved[int(x[2:-1])]
    if not (re.fullmatch(r"\$\s*[+\-−]?\d+(?:\.\d+)?\s*\\?%\s*\$",value)
            or re.fullmatch(r"[+\-−]?\d+(?:\.\d+)?[ \t]*[%％]",value)):
        return False
    return (re.search(r"\b(?:gain|increase|improvement)\s+"+x+r"\s+(?:over|relative to|compared with)\s+"+y,
                      source,re.I) is not None and
            re.search(r"(?:相对于|相较于|相比于)\s*"+y+r"[^⟦⟧。！？；]{0,20}(?:增益|提升|增长|增幅)\s*(?:为|了)?\s*"+x,
                      target) is not None)


_ABBREV_DOT = re.compile(
    r"(?:^|[\s(])(?:Fig|Figs|Eq|Eqs|Sec|Secs|Tab|Tabs|Ref|Refs|No|Nos|Vol|Ch|App|vs|e\.g|i\.e|Dr|Prof|cf|approx|al|etc|Rep|Inv|Tech|Temp|Min|Max|Avg|Std)\.$",
    re.I,
)
_SRC_COORD = re.compile(r"^\s*(?:,|and|or|to|[–—-]|vs\.?|versus)\s*$", re.I)
_TGT_BARE_OP = re.compile(r"^\s*(?:大于|小于|等于|高于|低于|超过|和|与|及|、|到|至)\s*$")
_SRC_QUANTIFIER = re.compile(r"\b(?:for|at|to|in|on|of|with)\s+(?:all|each|every|any)\b", re.I)
_TGT_QUANTIFIER = re.compile(r"(?:对于|对|针对)?\s*(?:所有|全部|每个|每一个|各|任意|任一)[^⟦⟧。！？；]{0,6}$")
_SRC_CONDITION = re.compile(
    r"\b(?:at|when|whenever|where|if|under|given|once|for|with|as|because|since|"
    r"due to|assuming|provided|unless|until|while|after|before|during|without|"
    r"via|through|using|by|together with|along with)\b",
    re.I,
)
_TGT_COND_PRE = re.compile(
    r"(?:在|当|每当|若|如果|只要|因为|由于|鉴于|假设|给定|对于|针对|随着|按|以|未经|无|"
    r"通过|经由|借助|采用|利用|基于|根据|由|与|同|连同)"
    r"(?:[^⟦⟧。！？；]{0,16}|[^⟦⟧。！？；]{0,12}⟦X\d+⟧\s*(?:和|与|及|、|或|到|至)\s*[^⟦⟧。！？；]{0,8})$"
)
_TGT_COND_MID = re.compile(
    r"(?:时|下|处|中|内|上|的|条件|情况|情形|后|前|而言|来说|，|,|都有|均有|均为|成立|则|我们|可|将|使|导致|引起|产生|涉及|"
    r"实现|求解|计算|执行|进行|强制|得到|一同|一起|共同|一并|进入|参与|"
    r"期间|之内|过程|维持|保持|持续|提供|能够)"
)
_SRC_MODIFIER = re.compile(
    r"\b(?:near|of|in|on|at|for|from|within|around|below|above|beyond|outside|inside|"
    r"along|across|between|through|towards?|under|during|throughout|relative to|compared (?:with|to)|"
    r"associated with|corresponding to|depending on|dependent on|caused by|induced by|"
    r"obtained (?:by|from)|defined (?:by|as|in)|evaluated (?:at|via|by|using)|"
    r"concerning|regarding|related to|specific to|pertaining to|with respect to|"
    r"scaled by|divided by|multiplied by|at which|for which|in which|where|with|via|using|by|"
    r"together with|along with|coupled with|combined with)\b",
    re.I,
)
_TGT_MOD_MID = re.compile(
    r"(?:的|附近|处|中|内|上|下|时|之间|对应|相关|所|得到|定义|计算|缩放|产生|引起|"
    r"实现|求解|执行|一同|一起|共同|一并|进入|参与|观察到|获得|取得|达到|呈现|出现|表明|显示|"
    r"部署|安装|设置|配置|期间|之内|过程|维持|保持|持续|提供|能够)"
)
# A numeric duration in an English post-modifier ("solved over 8760 h") may
# move in front of the verb in Chinese ("在 8760 h 时段内求解"). Require the
# number itself: "gain X over Y" must not become a generic fronting licence.
_SRC_DURATION = re.compile(
    r"\b(?:over|throughout|within|during|for|across)\s+"
    r"(?:(?:a|an|the|each|every)\s+)?\d[\d,.]*\s*$", re.I,
)


def _split_en(text):
    """Split English sentences without breaking common academic abbreviations."""
    parts, start = [], 0
    for m in re.finditer(r"(?<=[.!?])\s+(?=[A-Z⟦\"'(])", text):
        prefix = text[start:m.start()]
        if _ABBREV_DOT.search(prefix):
            continue
        parts.append((prefix, m.group()))
        start = m.end()
    parts.append((text[start:], ""))
    return parts


def _split_zh(text):
    """Split Chinese sentences while keeping sentence-ending punctuation attached."""
    parts, start = [], 0
    for m in re.finditer(r"(?<=[。！？])\s*|(?<=[.!?])\s+", text):
        seg = text[start:m.start()]
        if seg:
            parts.append((seg, m.group()))
            start = m.end()
    if start < len(text):
        parts.append((text[start:], ""))
    return parts


def _pair_sentences(left, right):
    """Pair sentences monotonically: allow 1-to-k or k-to-1 splits, never cross-sentence swaps."""
    pairs = []
    i = j = 0
    while i < len(left) and j < len(right):
        ls, la = left[i]
        rs, rb = right[j]
        ca, cb = Counter(la), Counter(rb)
        if ca == cb:
            pairs.append(((ls, la), (rs, rb)))
            i += 1
            j += 1
            continue
        # 1 English sentence split into k Chinese sentences
        if not (cb - ca):
            acc_s, acc_b, k = [rs], list(rb), j + 1
            acc_c = Counter(cb)
            while k < len(right) and acc_c != ca:
                nxt_s, nxt_b = right[k]
                acc_c.update(nxt_b)
                if acc_c - ca:
                    break
                acc_s.append(nxt_s)
                acc_b.extend(nxt_b)
                k += 1
            if acc_c == ca:
                pairs.append(((ls, la), ("".join(acc_s), acc_b)))
                i += 1
                j = k
                continue
        # k English sentences merged into 1 Chinese sentence
        if not (ca - cb):
            acc_s, acc_a, k = [ls], list(la), i + 1
            acc_c = Counter(ca)
            while k < len(left) and acc_c != cb:
                nxt_s, nxt_a = left[k]
                acc_c.update(nxt_a)
                if acc_c - cb:
                    break
                acc_s.append(nxt_s)
                acc_a.extend(nxt_a)
                k += 1
            if acc_c == cb:
                pairs.append(((" ".join(acc_s), acc_a), (rs, rb)))
                i = k
                j += 1
                continue
        return None
    return pairs if i == len(left) and j == len(right) else None


def _fronted(src_sent, tgt_sent, x, y, *, modifier=True, duration=False, long=False):
    """Allow English post-modifier/condition Y to front X in Chinese when both cues agree."""
    sx, sy = src_sent.find(x), src_sent.find(y)
    ty, tx = tgt_sent.find(y), tgt_sent.find(x)
    if sx < 0 or sy < 0 or ty < 0 or tx < 0 or sx >= sy or ty >= tx:
        return False
    between_src = src_sent[sx + len(x):sy]
    between_tgt = tgt_sent[ty + len(y):tx]
    if _SRC_COORD.fullmatch(between_src) or _TGT_BARE_OP.fullmatch(between_tgt):
        return False
    before_y_tgt = tgt_sent[max(0, ty - 28):ty]
    if _SRC_QUANTIFIER.search(between_src) and _TGT_QUANTIFIER.search(before_y_tgt):
        return True
    if _SRC_CONDITION.search(between_src) and _TGT_COND_PRE.search(before_y_tgt) and _TGT_COND_MID.search(between_tgt):
        return True
    between_limit = 200 if long else 80
    if (modifier and _SRC_MODIFIER.search(between_src)
            and len(between_tgt) <= between_limit
            and not re.search(r"[。！？；]", between_tgt)
            and _TGT_MOD_MID.search(between_tgt)):
        return True
    if (duration and _SRC_DURATION.search(between_src)
            and len(between_tgt) <= 45
            and not re.search(r"[。！？；]", between_tgt)
            and _TGT_MOD_MID.search(between_tgt)):
        return True
    return False


_SRC_MEASURE_CMP = re.compile(
    r"\b(?:below|under|less than|lower than|above|over|more than|greater than|"
    r"higher than|at least|at most|exceeding)\s+$", re.I,
)
_TGT_MEASURE_CMP = re.compile(
    r"低于|小于|不足|不到|少于|高于|大于|超过|不低于|不高于|至少|至多|最多|超出"
)


def _measure_fronted(src_sent, tgt_sent, x, y, roles):
    """'below 0.10% HC gain' -> 'HC 增益低于 0.10%' keeps value and comparator together."""
    if roles[x] != "percent" or roles[y] not in {"abbreviation", "code"}:
        return False
    sx, sy = src_sent.find(x), src_sent.find(y)
    ty, tx = tgt_sent.find(y), tgt_sent.find(x)
    if min(sx, sy, ty, tx) < 0 or sx >= sy or ty >= tx:
        return False
    # The percent value must directly follow the English comparator and be
    # immediately followed by the measure name (e.g. "below 0.10% HC gain").
    if src_sent[sx + len(x):sy].strip():
        return False
    before_x = src_sent[max(0, sx - 28):sx]
    between_tgt = tgt_sent[ty + len(y):tx]
    return bool(_SRC_MEASURE_CMP.search(before_x)
                and len(between_tgt) <= 24
                and not re.search(r"[。！？；]", between_tgt)
                and _TGT_MEASURE_CMP.search(between_tgt))


_RESPECTIVELY_TGT = re.compile(r"分别(?:为|是|对应|依次为)?|依次(?:为|是)")


def _respectively_fronted(src_sent, tgt_sent, x, y):
    """'X for VRFB (A) and Y for PbA (B)' -> 'VRFB 的 X 与 PbA 的 Y 分别为 A 和 B'."""
    sx, sy = src_sent.find(x), src_sent.find(y)
    ty, tx = tgt_sent.find(y), tgt_sent.find(x)
    if min(sx, sy, ty, tx) < 0 or sx >= sy or ty >= tx:
        return False
    between_src = src_sent[sx + len(x):sy]
    # A is the parenthesised value of the first subject, then "and Y for ...".
    if not re.fullmatch(r"\s*[)）]\s*,?\s*and\s+", between_src, re.I):
        return False
    if not re.search(r"[（(]\s*$", src_sent[:sx]):
        return False
    if not re.match(r"\s+for\s+[A-Za-z]", src_sent[sy + len(y):]):
        return False
    between_tgt = tgt_sent[ty + len(y):tx]
    return bool(len(between_tgt) <= 40
                and not re.search(r"[。！？；]", between_tgt)
                and _RESPECTIVELY_TGT.search(between_tgt))


_SRC_COMPARATIVE = re.compile(
    r"\b(?:higher|lower|greater|smaller|larger|better|worse|more|less|earlier|"
    r"later|faster|slower|stronger|weaker|cheaper|costlier)\b[^.;]{0,45}$", re.I,
)
_TGT_COMPARATIVE = re.compile(r"高于|低于|大于|小于|多于|少于|优于|劣于|超过|高过|低过|早于|晚于|快于|慢于")


def _comparative_fronted(src_sent, tgt_sent, x, y):
    """'achieve higher operational HC than the MILP' -> '实现高于 MILP 的运行 HC'."""
    sx, sy = src_sent.find(x), src_sent.find(y)
    ty, tx = tgt_sent.find(y), tgt_sent.find(x)
    if min(sx, sy, ty, tx) < 0 or sx >= sy or ty >= tx:
        return False
    between_src = src_sent[sx + len(x):sy]
    if not re.fullmatch(r"\s+than\s+(?:the\s+|that\s+of\s+(?:the\s+)?|those\s+of\s+(?:the\s+)?)?", between_src, re.I):
        return False
    before_x = src_sent[max(0, sx - 60):sx]
    between_tgt = tgt_sent[ty + len(y):tx]
    comparative_target = bool(
        _TGT_COMPARATIVE.search(tgt_sent[:ty])
        or (tgt_sent[max(0, ty - 2):ty].endswith("比")
            and re.search(r"更(?:高|低|大|小|多|少|好|差|早|晚|快|慢|强|弱)", between_tgt)))
    return bool(_SRC_COMPARATIVE.search(before_x)
                and comparative_target
                and len(between_tgt) <= 24
                and not re.search(r"[。！？；]", between_tgt)
                and re.search(r"的|运行|水平|数值|值|容量|性能|成本|效率", between_tgt))


_SRC_INSTRUMENT = re.compile(r"\b(?:by|using|via|through)\s+(?:the\s+|a\s+|an\s+)?[^;]{1,50}$", re.I)
_TGT_INSTRUMENT = re.compile(r"通过|借助|经由|利用|采用|使用")
_TGT_WITH_LINK = re.compile(r"^[^。！？；]{0,34}(?:与|和|同|跟)")


def _instrument_fronted(src_sent, tgt_sent, x, y, roles):
    """'decoupled from MV buses by the 24.9 kV transformer' -> '通过24.9 kV变压器与MV母线隔离'."""
    rx, ry = roles.get(x, ""), roles.get(y, "")
    if rx != "abbreviation" or ry not in ("unit", "math"):
        return False
    sx, sy = src_sent.find(x), src_sent.find(y)
    ty, tx = tgt_sent.find(y), tgt_sent.find(x)
    if min(sx, sy, ty, tx) < 0 or sx >= sy or ty >= tx:
        return False
    between_src = src_sent[sx + len(x):sy]
    before_y = tgt_sent[:ty]
    between_tgt = tgt_sent[ty + len(y):tx]
    return bool(_SRC_INSTRUMENT.search(between_src)
                and _TGT_INSTRUMENT.search(before_y[-50:])
                and len(between_tgt) <= 45
                and not re.search(r"[。！？；]", between_tgt)
                and _TGT_WITH_LINK.search(between_tgt))


_FACTOR_SRC_LINK = re.compile(
    r"\s+(?:by|via|using|through|with)\s+(?:the\s+|a\s+|an\s+)?"
    r"(?:factor|ratio|coefficient|multiplier|term)?\s*(?:of\s+)?"
    r"(?:the\s+|a\s+|an\s+)?$", re.I)
_FACTOR_TGT_BEFORE = re.compile(r"(?:通过|利用|借助|使用|采用|用|乘以|除以|经由)[^。！？；]{0,16}$")
_FACTOR_TGT_CHANGE = re.compile(
    r"转(?:换|化|成|为|换为)|换算|折合|归算|缩放|调整(?:到|至|为)|化(?:为|成|到)|变换(?:到|至|为)")


def _factor_fronted(src_sent, tgt_sent, x, y, roles):
    """A conversion factor may precede the target base in Chinese.

    "brought to the base X by the factor Y" -> "通过因子 Y 转换为基础 X".
    Both markers are mathematical quantities; only a short transform clause
    with an explicit instrumental link can invert them.
    """
    if roles.get(x) not in {"math", "cost", "index", "unit", "code"} or roles.get(y) not in {"math", "cost", "index", "unit", "code"}:
        return False
    sx, sy = src_sent.find(x), src_sent.find(y)
    ty, tx = tgt_sent.find(y), tgt_sent.find(x)
    if min(sx, sy, ty, tx) < 0 or sx >= sy or ty >= tx:
        return False
    between_src = src_sent[sx + len(x):sy]
    before_y = tgt_sent[max(0, ty - 50):ty]
    between_tgt = tgt_sent[ty + len(y):tx]
    return bool(_FACTOR_SRC_LINK.fullmatch(between_src)
                and _FACTOR_TGT_BEFORE.search(before_y)
                and _FACTOR_TGT_CHANGE.search(between_tgt)
                and len(between_tgt) <= 45
                and not re.search(r"[。！？；]", between_tgt))


_ATTR_SRC = re.compile(
    r"\b(?:according to|by the author(?:s)? of|as reported (?:in|by)|reported by|"
    r"introduced by|proposed by|presented in)\b", re.I,
)
_ATTR_TGT = re.compile(r"根据|依据|按照|作者|研究者|研究|文献|提出|报道")


def _attribution_fronted(src_sent, tgt_sent, x, y):
    """'12% improvement ... according to the author of [93]' -> '根据 [93] 的作者...'."""
    sx, sy = src_sent.find(x), src_sent.find(y)
    ty, tx = tgt_sent.find(y), tgt_sent.find(x)
    if min(sx, sy, ty, tx) < 0 or sx >= sy or ty >= tx:
        return False
    between_src = src_sent[sx + len(x):sy]
    between_tgt = tgt_sent[ty + len(y):tx]
    return bool(_ATTR_SRC.search(between_src)
                and _ATTR_TGT.search(between_tgt)
                and len(between_tgt) <= 60
                and not re.search(r"[。！？；]", between_tgt))


def _canonical_equal_markers(source, target, saved):
    """Relabel placeholders that restore to identical text.

    Repeated abbreviations such as DC, HC or AC each get their own ID. When
    the model writes the same set of values in a different ID assignment (or
    drops one of two identical IDs and repeats the other), restoration would
    produce exactly the same visible text. Map actual occurrences, in order,
    onto the expected IDs for each identical restored value.
    """
    expected = _MARKER.findall(source)
    by_value = {}
    for marker in expected:
        index = int(marker[2:-1])
        if index < len(saved):
            by_value.setdefault(saved[index], []).append(marker)
    used = Counter()

    def relabel(match):
        marker = match.group()
        index = int(marker[2:-1])
        if index >= len(saved):
            return marker
        value = saved[index]
        candidates = by_value.get(value)
        if not candidates or used[value] >= len(candidates):
            return marker
        replacement = candidates[used[value]]
        used[value] += 1
        return replacement

    return _MARKER.sub(relabel, target)


def _salvage_markers_ok(source, target, saved):
    """Marker integrity for a rescued translation.

    Identical restored values are canonicalized, and a repeated abbreviation
    may be omitted when the same visible abbreviation still occurs. All
    remaining markers must pass the normal strict validator: numeric/formula
    markers may only move when the existing grammatical rules prove it safe.
    """
    if _LEFTOVER.search(_MARKER.sub("", target)):
        return False
    canonical = _canonical_equal_markers(source, target, saved)
    expected = Counter(_MARKER.findall(source))
    actual = Counter(_MARKER.findall(canonical))
    if actual - expected:
        return False
    # A small model may omit a leading repeated abbreviation placeholder
    # ("a ⟦DC⟧ resource ... the ⟦DC⟧ link") while translating the sentence.
    # Tolerate only omissions of abbreviations whose visible value still
    # occurs elsewhere; never invent markers or lose numbers/units/formulas.
    actual_values = {saved[int(m[2:-1])] for m in actual if int(m[2:-1]) < len(saved)}
    remove = Counter()
    for marker, count in (expected - actual).items():
        index = int(marker[2:-1])
        if index >= len(saved) or _role(saved[index]) != "abbreviation":
            return False
        if saved[index] not in actual_values:
            return False
        remove[marker] = count
    if remove:
        remaining = remove.copy()
        def without_missing(match):
            marker = match.group()
            if remaining[marker]:
                remaining[marker] -= 1
                return ""
            return marker
        source_for_order = _MARKER.sub(without_missing, source)
    else:
        source_for_order = source
    if _valid_markers(source_for_order, canonical, saved):
        return True
    # The only order relaxation is movement among ordinary abbreviations and
    # citations *within the same aligned sentence*, never across sentences and
    # never formulas, variables, numbers, units or percentages.
    source_sentences = [ids for s, _ in _split_en(source_for_order)
                        if (ids := _MARKER.findall(s))]
    right = _MARKER.findall(canonical)
    cursor = 0
    for a in source_sentences:
        # Even when Chinese merges several English sentences into one, every
        # original sentence's own marker set must remain contiguous in the
        # same order. A marker may never migrate to a neighbouring sentence.
        b = right[cursor:cursor + len(a)]
        if Counter(a) != Counter(b):
            return False
        cursor += len(a)
        if a == b:
            continue
        position = {m: i for i, m in enumerate(b)}
        for i, x in enumerate(a):
            ix = int(x[2:-1])
            rx = _role(saved[ix]) if ix < len(saved) else ""
            for y in a[i + 1:]:
                if position.get(x, -1) < position.get(y, -1):
                    continue
                iy = int(y[2:-1])
                ry = _role(saved[iy]) if iy < len(saved) else ""
                if rx not in ("abbreviation", "citation") or ry not in ("abbreviation", "citation"):
                    return False
                if rx == ry == "citation":
                    return False
    return cursor == len(right)


def _salvage_coverage_ok(source, target):
    """Reject truncated summaries and untranslated/non-Chinese replacements."""
    plain_source = html.unescape(_MARKER.sub(" ", source))
    plain_target = html.unescape(_MARKER.sub(" ", target))
    # Japanese kana / Korean hangul are not Chinese output even if some Han
    # characters are present; Latin/Cyrillic/etc. fail the CJK count below.
    if re.search(r"[\u3040-\u30ff\uac00-\ud7af]", plain_target):
        return False
    words = len(_EN_PROSE_WORD.findall(plain_source))
    cjk = re.findall(r"[\u4e00-\u9fff]", plain_target)
    required = max(2, math.ceil(words * SALVAGE_MIN_CJK_PER_WORD))
    if len(cjk) < required:
        return False
    return words < 8 or len(set(cjk)) >= 4


_TRIVIAL_REPLIES = {
    "ok", "okay", "yes", "no",
}


def _short_coverage_ok(source, target):
    """Short sentences need real Chinese content, not OK/ellipses/empty filler."""
    plain_source = html.unescape(_MARKER.sub(" ", source))
    plain_target = html.unescape(_MARKER.sub(" ", target))
    if re.search(r"[\u3040-\u30ff\uac00-\ud7af]", plain_target):
        return False
    words = len(_EN_PROSE_WORD.findall(plain_source))
    cjk = re.findall(r"[\u4e00-\u9fff]", plain_target)
    required = 1 if words <= 1 else max(2, math.ceil(words * 0.35))
    if len(cjk) < required:
        # Table column labels "Without QVSC" / "With QVSC" legitimately become
        # "无QVSC" / "含QVSC": one Chinese function word plus the preserved
        # acronym is a complete translation of this short technical label.
        pair = re.fullmatch(r"(?i)(with|without)\s+([A-Z][A-Za-z0-9-]*)", plain_source.strip())
        if (pair and pair.group(2) in plain_target
                and re.search(r"有|无|含|带|不含|不带", plain_target)):
            return True
        # Proper nouns may stay in Latin script (per user preference). A short
        # phrase such as "GE and Wolfspeed" -> "GE 与 Wolfspeed" only has one
        # Chinese connector; do not reject it as incomplete when every name is
        # preserved verbatim and the only lowercase words are function words.
        names = re.findall(r"(?<![A-Za-z0-9])[A-Z][A-Za-z0-9/.-]*", plain_source)
        lower_words = re.findall(r"(?<![A-Za-z0-9])[a-z]{2,}(?![A-Za-z0-9])", plain_source)
        if not (cjk and names and lower_words
                and all(word in _EN_PROSE_FUNCTION for word in lower_words)
                and all(name in plain_target for name in names)):
            return False
    normalized = re.sub(r"[\s。．.!！?？…⋯,，、;；:：\"'“”‘’()（）]+", "", plain_target).lower()
    if words >= 3 and (not normalized or normalized in _TRIVIAL_REPLIES):
        return False
    return True


def _unchanged_technical_label(source_plain, target_plain_now):
    """An uppercase abbreviation/code label may stay verbatim; prose may not."""
    title_label = bool(_EN_TITLE_BLOCK.fullmatch(source_plain)) or bool(re.fullmatch(
        r"[A-Z][A-Za-z0-9-]*[A-Z0-9][A-Za-z0-9-]*\.?", source_plain))
    labels = re.sub(r"(?<=[A-Za-z])-[a-z]{2,}\b", " ", source_plain)
    labels = re.sub(r"\b([A-Z]{2,})[a-z]{1,5}\b", r"\1", labels)
    names_only = bool(
        re.search(r"[A-Za-z]", labels)
        and not re.search(r"(?<![A-Za-z])[a-z]{2,}(?![A-Za-z])", labels)
        and not re.fullmatch(r"[A-Z][a-z]{2,}\.?", source_plain))
    return target_plain_now == source_plain and (title_label or names_only)


def _relaxed_order_safe(source, target, saved):
    """Only markers that actually moved are checked (same-sentence abbreviation/citation pairs).

    A formula or variable elsewhere in the paragraph that stayed in its original
    order must not veto a safe abbreviation reordering in another sentence.
    """
    return _salvage_markers_ok(source, target, saved)


def _valid_markers(source, target, saved):
    """Preserve IDs, multiplicity and scope. Never renumber formulas by position."""
    expected = _MARKER.findall(source)
    if _LEFTOVER.search(_MARKER.sub("", target)):
        return False
    target = _canonical_equal_markers(source, target, saved)
    actual = _MARKER.findall(target)
    if expected == actual:
        return True
    if Counter(expected) != Counter(actual):
        return False
    # Chinese can front a qualifier, condition, annual cost, or post-modifier
    # within the same sentence (even if a long English sentence splits into two
    # Chinese sentences). Never accept cross-sentence jumps or unmotivated swaps
    # of identical-kind values (two prices, two percentages, two citations).
    left = [(s, ids) for s, _ in _split_en(source) if (ids := _MARKER.findall(s))]
    right = [(s, ids) for s, _ in _split_zh(target) if (ids := _MARKER.findall(s))]
    paired = _pair_sentences(left, right)
    if paired is None:
        return False
    for (src_sent, a), (tgt_sent, b) in paired:
        if a == b:
            continue
        if Counter(a) != Counter(b) or len(a) > 128:
            return False
        roles = {}
        for marker in a:
            index = int(marker[2:-1])
            if index >= len(saved):
                return False
            roles[marker] = _role(saved[index])
        positions = {m: i for i, m in enumerate(b)}
        for i, x in enumerate(a):
            for y in a[i + 1:]:
                if positions[x] < positions[y]:
                    continue
                rx, ry = roles[x], roles[y]
                pair = {rx, ry}
                # A trailing citation attached to a measured value often moves
                # forward to the named location in Chinese:
                # "59.5 Hz in NPCC [41]" -> "在 NPCC [41] ...为59.5 Hz".
                # Only the locator's trailing unit may be crossed this way;
                # citations still may not swap with percentages or each other.
                if rx == "unit" and ry == "citation":
                    continue
                # Abbreviations, costs and bound indices may only move past
                # another protected value when the source/target direction cues
                # agree (`_fronted`/`_comparison`). Never whitelist the swap
                # itself: "DER ... 12.5%" reversed or "cost $100 ... 1.25%"
                # reversed would silently invert the claim.
                cost_fronted = "cost" not in pair or ry == "cost"
                if _respectively_fronted(src_sent, tgt_sent, x, y):
                    continue
                if _measure_fronted(src_sent, tgt_sent, x, y, roles):
                    continue
                if _comparative_fronted(src_sent, tgt_sent, x, y):
                    continue
                if _instrument_fronted(src_sent, tgt_sent, x, y, roles):
                    continue
                if _factor_fronted(src_sent, tgt_sent, x, y, roles):
                    continue
                if pair == {"percent"}:
                    # Two percentages may still be a condition moved in front
                    # of the reported value ("from 1.30% ... to 1.71% under 50%
                    # load growth" -> "从 1.30% 增至 50% ... 下的 1.71%"), but
                    # only with the same direction cues as every other fronting.
                    if _fronted(src_sent, tgt_sent, x, y):
                        continue
                    return False
                if pair in ({"cost"}, {"citation"}):
                    return False
                if "citation" in pair:
                    if _attribution_fronted(src_sent, tgt_sent, x, y):
                        continue
                    if pair <= {"citation", "math", "constraint", "index"} and rx != ry and _fronted(src_sent, tgt_sent, x, y):
                        continue
                    return False
                if pair in ({"math"}, {"percent", "math"}) and _comparison(src_sent, tgt_sent, x, y, saved):
                    continue
                long_modifier = ((rx == "abbreviation" and ry in {"unit", "math", "code"})
                                 or (ry == "abbreviation" and rx in {"unit", "math", "code"}))
                if (pair <= {"math", "constraint", "index", "percent", "unit", "abbreviation", "code", "cost"}
                        and _fronted(src_sent, tgt_sent, x, y, modifier=cost_fronted,
                                     duration=(ry == "unit"), long=long_modifier)):
                    continue
                return False
    return True


def _align(lines, output):
    """Locate stable paragraph anchors. Only ambiguous gaps need inference."""
    if len(lines)==1:
        return [output.strip()]
    targets = re.split(r"\n\s*\n",output.strip())
    if len(targets)==len(lines):
        return targets
    flat = [s.strip() for s in output.splitlines() if s.strip()]
    if len(flat)==len(lines) and all(
            Counter(_MARKER.findall(src)) == Counter(_MARKER.findall(dst))
            for src,dst in zip(lines,flat)):
        return flat
    # Only a unique non-empty set of IDs can anchor a paragraph. Never
    # infer a boundary by proportional length or discard surplus text.
    keys = [tuple(sorted(_MARKER.findall(s))) for s in targets]
    frequencies = Counter(keys)
    anchors = {key:j for j,key in enumerate(keys) if key and frequencies[key]==1}
    aligned = [None]*len(lines)
    begin = prior = 0
    for i in range(len(lines)+1):
        if i==len(lines):
            j=len(targets)
        else:
            j=anchors.get(tuple(sorted(_MARKER.findall(lines[i]))))
            if j is None:
                continue
            if j < prior:
                return [None]*len(lines)
        if i-begin==j-prior:
            aligned[begin:i]=targets[prior:j]
        elif i==begin:
            # Extra, unanchored output adjacent to a known line makes that
            # line ambiguous too. Re-translate both sides of the gap.
            if begin:
                aligned[begin-1]=None
            if i<len(lines):
                begin,prior=i+1,j+1
                continue
        if i<len(lines):
            aligned[i]=targets[j]
        begin,prior=i+1,j+1
    return aligned


def _math_flex(body):
    tokens = body.strip().split()
    if not tokens:
        return ""
    parts = [re.escape(tokens[0])]
    for prev, curr in zip(tokens, tokens[1:]):
        parts.append(r"\s+" if prev[-1].isalpha() and curr[0].isalpha() else r"\s*")
        parts.append(re.escape(curr))
    return "".join(parts)


def _span_pattern(span):
    """Build a strict matcher for an unmasked protected span, allowing only harmless spacing."""
    if span.startswith("$"):
        end = span.rfind("$")
        if end > 0:
            body, tail = span[1:end], span[end + 1:]
            pat = r"\$\s*" + _math_flex(body) + r"\s*\$"
            if tail.strip():
                pat += r"\s*" + re.escape(tail.strip())
            return re.compile(pat)
    if span.startswith(r"\("):
        end = span.rfind(r"\)")
        if end > 1:
            body, tail = span[2:end], span[end + 2:]
            pat = r"\\\(\s*" + _math_flex(body) + r"\s*\\\)"
            if tail.strip():
                pat += r"\s*" + re.escape(tail.strip())
            return re.compile(pat)
    if _CITATION.fullmatch(span):
        inner = re.split(r"([,;])", span[1:-1].strip())
        pat = r"\[\s*" + "".join(r"\s*" + re.escape(p) + r"\s*" if p in ",;" else re.escape(p.strip()) for p in inner) + r"\s*\]"
        return re.compile(pat)
    if _PLAIN_PERCENT.fullmatch(span):
        body = span[:-1].rstrip()
        sign = span[-1]
        return re.compile(r"(?<!\d)" + re.escape(body) + r"\s*" + re.escape(sign))
    pat = re.escape(span)
    if span[0].isalnum() or span[0] == "_":
        pat = r"(?<![A-Za-z0-9_])" + pat
    if span[-1].isalnum() or span[-1] == "_":
        pat = pat + r"(?![A-Za-z0-9_])"
    return re.compile(pat)


def _can_unmask(marker, plain_source, saved, private_markers=()):
    if marker in private_markers:
        return False
    idx = int(marker[2:-1])
    if idx >= len(saved):
        return False
    span = saved[idx]
    if not span or len(span) > 256 or span.startswith("data:") or "⟦" in span or "⟧" in span:
        return False
    return _span_pattern(span).search(plain_source) is None


def _reinsert_markers(output, unmasked_pairs):
    """Strictly match unmasked literal spans back into their exact markers."""
    sentinels = []

    def hide(m):
        sentinels.append(m.group())
        return f"\ue000{len(sentinels) - 1}\ue001"

    work = _MARKER.sub(hide, output)
    if _LEFTOVER.search(work):
        return None
    by_span = {}
    for marker, span in unmasked_pairs:
        by_span.setdefault(span, []).append(marker)
    for span in sorted(by_span, key=len, reverse=True):
        markers = by_span[span]
        pat = _span_pattern(span)
        matches = [m for m in pat.finditer(work) if "\ue000" not in m.group() and "\ue001" not in m.group()]
        if len(matches) != len(markers):
            return None
        out_parts, pos = [], 0
        for m, marker in zip(matches, markers):
            out_parts.append(work[pos:m.start()])
            sentinels.append(marker)
            out_parts.append(f"\ue000{len(sentinels) - 1}\ue001")
            pos = m.end()
        out_parts.append(work[pos:])
        work = "".join(out_parts)
    return re.sub(r"\ue000(\d+)\ue001", lambda m: sentinels[int(m[1])], work)


def _translate_raw(text, model, cancel, session, retry_reason=None, *, temperature=0.0, system_note=None, charge=True):
    """Single stateless model call sharing retry budget, metrics and streaming preview."""
    _check(cancel)
    count = _token_count(text, cancel)
    budget = CONTEXT - session.reserve
    if count > min(SOURCE_LIMIT, budget // 3):
        return None, "too_long"
    session.retry_reason = retry_reason
    start = time.monotonic()
    draft = session.preview
    sys_prompt = (session.prompt + "\n" + system_note) if system_note else session.prompt
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": sys_prompt},
                     {"role": "user", "content": text}],
        "temperature": temperature,
        "max_tokens": min(4800, budget - count),
        "stream": bool(draft),
    }
    if draft:
        payload["stream_options"] = {"include_usage": True}
    if retry_reason and charge:
        session.charge_retry(retry_reason)
    response = _request("/v1/chat/completions", payload, cancel, timeout=420)
    _measure_tokens(response, time.monotonic() - start, session.metrics)
    try:
        choice = response["choices"][0]
        finish = choice["finish_reason"]
        if finish == "length":
            return None, "length"
        output = choice["message"]["content"]
        if finish != "stop" or not isinstance(output, str) or not output.strip():
            raise ValueError
    except (TypeError, ValueError, KeyError, IndexError) as exc:
        raise _NeedsReview("翻译模型未返回完整译文，已保留原文。") from exc
    return _BROKEN_CLOSE.sub(r"⟦X\1⟧", output), "stop"


def _try_unmask(source, subset, model, cancel, session):
    saved = session.saved
    unmasked_pairs = []

    def unmask(m):
        mk = m.group()
        if mk in subset:
            span = saved[int(mk[2:-1])]
            unmasked_pairs.append((mk, span))
            return span
        return mk

    prompt_text = _MARKER.sub(unmask, source)
    output, status = _translate_raw(prompt_text, model, cancel, session, "marker")
    if status != "stop" or not output:
        return None
    restored = _reinsert_markers(output.strip(), unmasked_pairs)
    if restored is not None and _valid_markers(source, restored, saved):
        return restored
    return None


def _shard_repair(source, model, cancel, session):
    """Last-resort marker-free prose translation, packed first then bounded individual shards."""
    parts = re.split(r"(⟦X\d+⟧)", source)
    indexes = [i for i in range(0, len(parts), 2) if _LETTER.search(parts[i])]
    if not indexes:
        return source
    natural = [parts[i].strip() for i in indexes]
    packed = "\n\n".join(natural)
    output, status = _translate_raw(packed, model, cancel, session, "marker")
    replacements = None
    if status == "stop" and output:
        aligned = _align(natural, output)
        if None not in aligned and all(not _MARKER.search(s) and not _LEFTOVER.search(s) for s in aligned):
            replacements = [s.strip() for s in aligned]
    if replacements is None:
        # When packed "\n\n" fragments merge on a small sentence, translate each
        # short prose shard directly instead of crashing, strictly within budget.
        # Reserve 1 retry for Tier 5 warm rescue on larger (4-5 shard) failures.
        remaining = MAX_RETRIES - session.retries
        max_indiv = min(5, max(0, remaining - 1)) if len(natural) >= 4 else min(6, remaining)
        if 1 < len(natural) <= max_indiv:
            indiv = []
            for frag in natural:
                out, st = _translate_raw(frag, model, cancel, session, "marker")
                if st != "stop" or not out or _MARKER.search(out) or _LEFTOVER.search(out):
                    indiv = None
                    break
                indiv.append(out.strip())
            replacements = indiv
    if replacements is None:
        raise _NeedsReview("合并补译后仍无法对应行内公式两侧的文字，已保留原文。")
    for i, s, t in zip(indexes, natural, replacements, strict=True):
        parts[i] = parts[i].replace(s, t, 1)
    return "".join(parts)


def _repair_line(source, bad_target, model, cancel, session, reason, grouped, *, allow_split=True):
    """Progressive 4-tier paragraph recovery without recursive retry-tree explosions."""
    saved = session.saved

    # Tier 1: Always isolate the paragraph with its markers first when it failed
    # inside a multi-paragraph batch (resolves batch attention drift cleanly).
    if grouped and reason != "marker":
        out, status = _translate_raw(source, model, cancel, session, "marker")
        if status == "stop" and out:
            candidate = out.strip()
            if _valid_markers(source, candidate, saved):
                return candidate
            bad_target = candidate

    # Tier 2: One natural-text unmask attempt (targeted if a subset dropped,
    # otherwise full unmask for moderate marker counts), verified strictly verbatim.
    expected = _MARKER.findall(source)
    plain_source = _MARKER.sub("", source)
    exp_counts = Counter(expected)
    act_counts = Counter(_MARKER.findall(bad_target or ""))
    missing_or_dup = {m for m in expected if exp_counts[m] != act_counts[m]}

    unmask_set = None
    private = getattr(session, "private_markers", ())
    if missing_or_dup and len(missing_or_dup) < len(exp_counts):
        if all(_can_unmask(m, plain_source, saved, private) for m in missing_or_dup):
            unmask_set = missing_or_dup
    if unmask_set is None and expected and len(expected) <= 10:
        if all(_can_unmask(m, plain_source, saved, private) for m in set(expected)):
            unmask_set = set(expected)
    if unmask_set:
        fixed = _try_unmask(source, unmask_set, model, cancel, session)
        if fixed is not None:
            return fixed

    # Tier 3: Split multi-sentence paragraphs, keeping already-valid sentences intact.
    if allow_split:
        src_parts = _split_en(source)
        if len(src_parts) >= 2:
            tgt_parts = _split_zh(bad_target or "")
            if len(tgt_parts) == len(src_parts):
                rebuilt = []
                changed = False
                for (src_s, _), (tgt_s, tgt_sep) in zip(src_parts, tgt_parts):
                    if _valid_markers(src_s, tgt_s, saved):
                        rebuilt.append(tgt_s + tgt_sep)
                    elif not _MARKER.search(src_s):
                        out, st = _translate_raw(src_s, model, cancel, session, "marker")
                        if st != "stop" or not out or _MARKER.search(out) or _LEFTOVER.search(out):
                            rebuilt = None
                            break
                        rebuilt.append(out.strip() + tgt_sep)
                        changed = True
                    else:
                        rebuilt.append(
                            _repair_line(src_s, tgt_s, model, cancel, session, "marker", False, allow_split=False) + tgt_sep
                        )
                        changed = True
                if rebuilt is not None and changed:
                    candidate = "".join(rebuilt).strip()
                    if _valid_markers(source, candidate, saved):
                        return candidate
            elif len(expected) > 6 and session.retries + 2 <= MAX_RETRIES:
                # When sentence counts diverge on a dense multi-sentence paragraph,
                # halve by English sentence boundary before resorting to markerless shards.
                mid = len(src_parts) // 2
                left_src = "".join(s + sep for s, sep in src_parts[:mid]).strip()
                right_src = "".join(s + sep for s, sep in src_parts[mid:]).strip()
                halves = []
                for half_src in (left_src, right_src):
                    if not _LETTER.search(_MARKER.sub("", half_src)):
                        halves.append(half_src)
                        continue
                    out, st = _translate_raw(half_src, model, cancel, session, "marker")
                    if st == "stop" and out and _valid_markers(half_src, out.strip(), saved):
                        halves.append(out.strip())
                    else:
                        halves.append(
                            _repair_line(
                                half_src, (out or "").strip(), model, cancel, session,
                                "marker", False, allow_split=len(_split_en(half_src)) >= 2,
                            )
                        )
                candidate = "".join(halves).strip()
                if _valid_markers(source, candidate, saved):
                    return candidate

    # Tier 4: Marker-free prose shard translation (packed first, bounded individual fallback).
    try:
        return _shard_repair(source, model, cancel, session)
    except TranslationError:
        # Tier 5: Controlled warm resampling on the intact paragraph breaks out of
        # temperature=0 greedy dead-ends while still enforcing strict _valid_markers.
        for temp in (0.25, 0.4):
            if session.retries >= MAX_RETRIES:
                break
            out, st = _translate_raw(source, model, cancel, session, "marker", temperature=temp)
            if st == "stop" and out:
                candidate = out.strip()
                if _valid_markers(source, candidate, saved):
                    return candidate
        raise


def _chunk_by_markers(lines):
    """Group paragraphs so each call respects marker and line count limits.

    Short-cell lists/tables (average line length < 48 chars) use a tighter line
    cap so small models do not lose blank-line boundaries or hallucinate extra rows.
    """
    avg_len = sum(len(s) for s in lines) / max(1, len(lines))
    max_lines = MAX_SHORT_BATCH_LINES if avg_len < 48 else MAX_BATCH_LINES
    chunks, current, count = [], [], 0
    for line in lines:
        n = len(_MARKER.findall(line))
        if current and (count + n > MAX_BATCH_MARKERS or len(current) >= max_lines):
            chunks.append(current)
            current, count = [line], n
        else:
            current.append(line)
            count += n
    if current:
        chunks.append(current)
    return chunks


_REPAIR_VALUE = re.compile(
    r"⟦[XB]\d+⟧|(?:(?P<comparison><=|>=|[<>=≈≠])[ \t]*)?"
    r"(?P<number>(?:[+-][ \t]*)?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"(?:[ \t]*(?P<unit>⟦X\d+⟧|[%％]|°C|[kMGTμµnm]?(?:Wh?|V(?:Ar?|A)?|Hz|Ω|A|s)(?![a-zA-Z])))?"
)


def _repair_values(text, saved):
    """Preserve signed numbers, exponents, literal inequalities and the unit ID."""
    text = text.replace("−", "-").replace("≤","<=").replace("≥",">=")
    values = Counter()
    for m in _REPAIR_VALUE.finditer(text):
        if m["number"] is None:  # A standalone marker is not a number.
            continue
        num = re.sub(r"[\s,]", "", m["number"]).lower()
        unit = m["unit"] or ""
        if unit.startswith("⟦"):
            index = int(unit[2:-1])
            unit = saved[index].strip() if index < len(saved) else unit
        values[(m["comparison"] or "", num, unit)] += 1
    return values


_NUM_UNIT_SUFFIX = (
    r"(?:st|nd|rd|th|[kMGTμµmn]?(?:Wh?|V(?:A(?:r)?)?|A(?:C)?|Hz|Ω|J|F|H|h|min|s|g|m))?"
)
_ORDINARY_NUMBER = re.compile(
    r"(?<![A-Za-z0-9_])(?<!&)(?<!\d\.)(?P<sign>[+\-−])?"
    r"(?P<value>(?:(?:\d{1,3}(?:(?:,\d{3})|(?:[\u00a0\u202f\ue101]\d{3}))+|\d+)(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)"
    # Accept plural unit spellings in prose (10MWs, 5kVs, 3kWhs) without
    # treating arbitrary trailing letters as a unit. Exact unit/plural suffix
    # still has to match before the boundary check.
    rf"(?P<suffix>(?:{_NUM_UNIT_SUFFIX})s?)?(?![A-Za-z0-9_]|\.\d)"
)
_SMALL_CJK_DIGITS = {
    "1": "一壹", "2": "二两贰", "3": "三叁", "4": "四肆", "5": "五伍",
    "6": "六陆", "7": "七柒", "8": "八捌", "9": "九玖", "10": "十拾",
}
_EN_MAGNITUDE = {
    "hundred": Decimal(100), "thousand": Decimal(1000),
    "million": Decimal(1_000_000), "billion": Decimal(1_000_000_000),
    "trillion": Decimal(1_000_000_000_000),
}
_ZH_MAGNITUDE = (
    ("百万", Decimal(1_000_000)), ("千万", Decimal(10_000_000)),
    ("万", Decimal(10_000)), ("亿", Decimal(100_000_000)),
    ("千", Decimal(1000)), ("百", Decimal(100)),
)

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_SCI_TIMES = re.compile(
    r"(?<![A-Za-z0-9_.])(?P<mant>[+-]?(?:\d+(?:\.\d+)?|\.\d+))\s*"
    r"(?:×|·|\*|\\times|\\cdot)\s*10\s*(?:\^|\*\*)\s*\{?\s*"
    r"(?P<exp>[+-]?\d+)\s*\}?(?![A-Za-z0-9_])"
)
_SCI_POWER = re.compile(
    r"(?<![A-Za-z0-9_.])10\s*(?:\^|\*\*)\s*\{?\s*(?P<exp>[+-]?\d+)\s*\}?(?![A-Za-z0-9_])"
)


def _numeric_plain(text):
    """Normalize notation for numeric comparison without erasing punctuation meaning."""
    raw = _MARKER.sub(" ", text or "")
    # English compact thousands before a currency ("485.655 k USD") and its
    # Chinese rendering ("485.655千美元") denote the same scaled amount.
    raw = re.sub(r"(?<=\d)\s*k\s*(?=(?:USD|EUR|CNY|dollars?|美元|元)\b)", " thousand ", raw, flags=re.I)
    # OCR glues "4p.m."; the 4 is a time value that Chinese legitimately writes
    # as 4点/下午4点, not an invented number.
    raw = re.sub(r"(?<=\d)(?=(?:a\.?m\.?|p\.?m\.?)(?![A-Za-z]))", " ", raw, flags=re.I)
    # Glued subfigure labels: "scenario 2b)" means scenario 2, item b.
    raw = re.sub(r"(?<=\d)(?=[a-z][)）.])", " ", raw)
    # OCR frequently drops spaces between a numeric literal and a short
    # English function word ("atλ = 0.45andλ = 0.80", "from0.0128 to0.2022").
    # Without a boundary the number regex deliberately ignores 0.45and as an
    # alphanumeric identifier, making a faithful translation look invented.
    raw = re.sub(
        r"(?<=\d)(?=(?:and|or|to|than|where|which|while|with|from|per|at|is|are|were|was|as|by|for|of)(?![A-Za-z]))",
        " ", raw, flags=re.I)
    raw = re.sub(
        r"\b(and|or|to|than|from|between|of|at|is|are|was|were|equals?|below|above|under|over)(?=\d)",
        r"\1 ", raw, flags=re.I)
    # An ASCII space between two short digit groups is ambiguous: "表 9 131
    # 母线" means table 9 and 131 buses, not nine thousand one hundred
    # thirty-one. Treat ASCII-space grouping as thousands only with at least
    # two trailing groups; comma and NBSP/thin-space grouping remain explicit.
    raw = re.sub(
        r"(?<!\d)(\d{1,3})( \d{3})(?=\.\d)",
        lambda m: m.group(1) + m.group(2).replace(" ", "\ue101"), raw)
    raw = re.sub(
        r"(?<!\d)(\d{1,3})((?: \d{3}){2,})(?!\d)",
        lambda m: m.group(1) + m.group(2).replace(" ", "\ue101"), raw)
    # Figure/table labels directly glued to a number (Fig.3, Figure2) are
    # references, not decimals or identifiers.
    raw = re.sub(
        r"(?i)\b(Fig(?:ure)?s?|Tab(?:le)?s?|Eq(?:uation)?s?|Sec(?:tion)?s?|Ch(?:apter)?s?)\.?(?=\d)",
        r"\1. ", raw)
    # 1D/2D/3D (also 3-D) and Chinese 一维/二维/三维 are the same dimension.
    raw = re.sub(
        r"(?<![A-Za-z0-9_])(\d{1,2})\s*[-\u2013\u2014]?\s*[dD](?![A-Za-z0-9_])",
        r" \1 ", raw)
    raw = re.sub(
        r"(?<=\d)([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)",
        lambda m: "^" + m.group(1).translate(_SUPERSCRIPTS), raw)
    # Keep a Chinese comma as a clause separator, not a thousands separator.
    raw = raw.replace("，", "\ue100")
    plain = unicodedata.normalize("NFKC", raw).replace("\ue100", "，")
    # Unicode minus is arithmetic; en/em dashes between numbers are ranges
    # ("0.95 – 1.05"), never a negative lower value. Keep other dashes as
    # separators so they cannot be swallowed as a numeric sign.
    plain = plain.replace("−", "-")
    plain = re.sub(r"(?<=\d)\s*[–—]\s*(?=\d)", " to ", plain)
    plain = plain.replace("–", " ").replace("—", " ")
    # ASCII x used between two numbers is ordinary multiplication, not part
    # of an identifier such as PV2. Spacing it keeps both factors visible.
    plain = re.sub(r"(?<=\d)\s*[xX]\s*(?=\d)", " x ", plain)

    def times(match):
        try:
            context = match.string[max(0, match.start() - 32):match.start()].lower()
            if re.search(r"\b(?:matrix|matrices|dimension|dimensions|size|shape|array|vector|tensor|grid|mesh|resolution)\b|矩阵|维度|尺寸|形状|数组|向量|网格|分辨率", context):
                return match.group()
            value = Decimal(match.group("mant")).scaleb(int(match.group("exp")))
            return " " + str(value) + " "
        except (InvalidOperation, ValueError, OverflowError):
            return match.group()

    def power(match):
        try:
            prefix = match.string[max(0, match.start() - 8):match.start()]
            if re.search(r"[xX×·*]\s*$", prefix):
                # Part of an ordinary product / matrix dimension like 3 x 10^2.
                return match.group()
            # scaleb is coefficient × 10^exp; the standalone power 10^n has coefficient 1.
            value = Decimal(1).scaleb(int(match.group("exp")))
            return " " + str(value) + " "
        except (InvalidOperation, ValueError, OverflowError):
            return match.group()

    plain = _SCI_TIMES.sub(times, plain)
    plain = _SCI_POWER.sub(power, plain)
    return plain


def _numeric_occurrences(text):
    """Return normalized numeric text and (value, start, end) occurrences."""
    plain = _numeric_plain(text)
    occurrences = []
    offset = 0
    for line in plain.splitlines(keepends=True):
        leading = re.match(r"^\s*(?:#{1,6}\s*)?\d+(?:\.\d+)*\s*[.)、]\s*(?=\D)", line)
        skip_to = leading.end() if leading else 0
        for match in _ORDINARY_NUMBER.finditer(line):
            if match.start() < skip_to:
                continue
            value_text = match.group("value")
            suffix = (match.group("suffix") or "").lower()
            tail = line[match.end():]
            # Decades and possessive years are prose, not quantitative tokens.
            if suffix == "s" and re.fullmatch(r"(?:19|20)\d\d", value_text):
                continue
            if tail.startswith(("'s", "’s")):
                continue
            raw = ((match.group("sign") or "").replace("−", "-")
                   + re.sub(r"[,\u00a0\u202f \ue101]", "", value_text))
            try:
                value = Decimal(raw).normalize()
            except InvalidOperation:
                continue
            scale_len = 0
            scale = re.match(r"\s*(hundred|thousand|million|billion|trillion)\b", tail, re.I)
            if scale:
                value *= _EN_MAGNITUDE[scale.group(1).lower()]
                scale_len = scale.end()
            else:
                zh_scale = re.match(r"[ \t]*(百万|千万|万|亿|千|百)", tail)
                if zh_scale:
                    # 百分位/百分比 and 千分位 are rates/percentiles, not ×100/×1000.
                    after_space = tail.lstrip(" \t")
                    is_rate_word = after_space.startswith(("百分", "千分", "万分"))
                    # 千伏/千瓦/千米/千克 use 千 as an SI unit prefix rather than
                    # a multiplier: 24千伏安 is 24 kVA, matching source "24 kVA".
                    si_unit_word = bool(re.match(
                        r"千(?:伏|瓦|安|米|克|赫|焦|欧|帕|牛|升)", after_space))
                    if not is_rate_word and not si_unit_word:
                        value *= dict(_ZH_MAGNITUDE)[zh_scale.group(1)]
                        scale_len = zh_scale.end()
            # Include a directly attached percent/permille sign in the span.
            sign_char = line[match.end():match.end() + 1]
            if sign_char in ("%", "‰"):
                scale_len = max(scale_len, 1)
                value /= 100 if sign_char == "%" else 1000
            elif re.match(r"\s*(?:percent|per\s+cent)\b", tail, re.I):
                # "49.3 percent" and "49.3%" are the same normalized fraction.
                value /= 100
            start = offset + (match.start("sign") if match.group("sign") else match.start("value"))
            occurrences.append((value, start, offset + match.end() + scale_len))
        offset += len(line)
    return plain, occurrences


def _numeric_tokens(text):
    """Ordinary numeric literals outside protected placeholders, normalized by value.

    Leading list/heading enumerators such as ``1)`` or ``2.`` are layout
    labels, not quantitative content. Digits embedded in identifiers (CO2,
    PV2, 1990s) are excluded. Grouping spaces/commas and 1.0 vs 1 are treated
    as the same value.
    """
    return Counter(value for value, _, _ in _numeric_occurrences(text)[1])


_EN_LOWER_BEFORE = re.compile(
    r"\b(?:lower|lowest|minimum|min\.?|least|bottom|floor|at\s+least|not\s+less\s+than)\b[^0-9]{0,28}$",
    re.I,
)
_EN_UPPER_BEFORE = re.compile(
    r"\b(?:upper|highest|maximum|max\.?|most|top|ceiling|at\s+most|up\s+to|not\s+more\s+than|no\s+more\s+than)\b[^0-9]{0,28}$",
    re.I,
)
_EN_LOWER_AFTER = re.compile(
    r"^\s*(?:[（(]\s*)?(?:(?:is|are|was|were|represents?|the|as)\s+){0,2}"
    r"(?:lower|minimum|least|floor)(?:\s+(?:bound|limit|value))?\b", re.I,
)
_EN_UPPER_AFTER = re.compile(
    r"^\s*(?:[（(]\s*)?(?:(?:is|are|was|were|represents?|the|as)\s+){0,2}"
    r"(?:upper|maximum|most|ceiling)(?:\s+(?:bound|limit|value))?\b", re.I,
)
_ZH_LOWER_BEFORE = re.compile(
    r"(?:下限|下界|最小值?|最低(?:值)?|至少|不小于|不低于|不少于|下限值)[^0-9]{0,16}$")
_ZH_UPPER_BEFORE = re.compile(
    r"(?:上限|上界|最大值?|最高(?:值)?|至多|最多|不超过|不高于|不大于|上限值)[^0-9]{0,16}$")
_ZH_LOWER_AFTER = re.compile(
    r"^\s*(?:[（(]\s*)?(?:为|是|取|设为|设置为|表示|对应|即)?\s*(?:下限|下界|最小值?|最低值?|下限值)")
_ZH_UPPER_AFTER = re.compile(
    r"^\s*(?:[（(]\s*)?(?:为|是|取|设为|设置为|表示|对应|即)?\s*(?:上限|上界|最大值?|最高值?|上限值)")


def _bound_roles(text, chinese):
    """Extract explicitly labelled lower-bound and upper-bound values in order."""
    plain, occurrences = _numeric_occurrences(text)
    lower, upper = [], []
    for value, start, end in occurrences:
        before = plain[max(0, start - 48):start]
        after = plain[end:end + 32]
        if chinese:
            if "上下限" in before or "上下界" in before:
                continue
            lo, hi = _ZH_LOWER_BEFORE.search(before), _ZH_UPPER_BEFORE.search(before)
            if lo and hi:
                continue
            if lo:
                lower.append(value)
                continue
            if hi:
                upper.append(value)
                continue
            if _ZH_LOWER_AFTER.match(after):
                lower.append(value)
            elif _ZH_UPPER_AFTER.match(after):
                upper.append(value)
        else:
            lo, hi = _EN_LOWER_BEFORE.search(before), _EN_UPPER_BEFORE.search(before)
            if lo and hi:
                continue
            if lo:
                lower.append(value)
                continue
            if hi:
                upper.append(value)
                continue
            if _EN_LOWER_AFTER.match(after):
                lower.append(value)
            elif _EN_UPPER_AFTER.match(after):
                upper.append(value)
    return tuple(lower), tuple(upper)


def _ordered_ranges(text, chinese):
    """Source/target ordered numeric ranges such as 0.95 to 1.05 / 0.95至1.05."""
    plain, occurrences = _numeric_occurrences(text)
    ranges = Counter()
    for (first, start1, end1), (second, start2, end2) in zip(occurrences, occurrences[1:]):
        between = plain[end1:start2]
        matched = False
        if chinese:
            matched = bool(re.fullmatch(
                r"\s*(?:年|个月|月|日|周|天|小时|分钟|秒)?\s*(?:至|到|～|~|-)\s*"
                r"(?:年|个月|月|日|周|天|小时|分钟|秒)?\s*", between))
            if not matched and re.fullmatch(r"\s*(?:和|与)\s*", between):
                before_first = plain[max(0, start1 - 12):start1]
                suffix = plain[end2:end2 + 16]
                matched = ("介于" in before_first or "之间" in suffix or "范围" in before_first)
        else:
            matched = bool(re.fullmatch(r"\s*(?:to|through|up\s+to|-)\s*", between, re.I))
            if not matched and re.fullmatch(r"\s*and\s*", between, re.I):
                matched = bool(re.search(r"\bbetween\s*$", plain[max(0, start1 - 16):start1], re.I))
        if matched:
            ranges[(first, second)] += 1
    return ranges


_MONTH_NUMBERS = {
    "January": 1, "February": 2, "March": 3, "April": 4, "May": 5, "June": 6,
    "July": 7, "August": 8, "September": 9, "October": 10, "November": 11, "December": 12,
}
_NUMBER_WORD_VALUES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
    "ninety": 90, "hundred": 100, "thousand": 1000, "million": 1_000_000,
    "billion": 1_000_000_000, "trillion": 1_000_000_000_000, "dozen": 12,
    "both": 2, "single": 1, "double": 2, "triple": 3, "twice": 2,
    "once": 1, "thrice": 3,
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
    "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20, "thirtieth": 30, "fortieth": 40,
    "fiftieth": 50, "sixtieth": 60, "seventieth": 70, "eightieth": 80,
    "ninetieth": 90, "hundredth": 100, "thousandth": 1000,
}
_SPECIAL_NUMBER_WORDS = {
    "dozen": 12, "both": 2, "single": 1, "double": 2, "triple": 3,
    "twice": 2, "once": 1, "thrice": 3, "unity": 1, "couple": 2, "pair": 2,
}
_ORDINAL_NUMBER_WORDS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
    "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
    "twentieth": 20, "thirtieth": 30, "fortieth": 40, "fiftieth": 50,
    "sixtieth": 60, "seventieth": 70, "eightieth": 80, "ninetieth": 90,
    "hundredth": 100, "thousandth": 1000,
}
_COMPOUND_NUMBER_VALUES = {
    k: v for k, v in _NUMBER_WORD_VALUES.items()
    if k not in _SPECIAL_NUMBER_WORDS and k not in _ORDINAL_NUMBER_WORDS
}
_ROMAN_DIGITS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _roman_value(token):
    total = 0
    previous = 0
    for ch in reversed(token):
        value = _ROMAN_DIGITS[ch]
        total += -value if value < previous else value
        previous = max(previous, value)
    return total
_NUMBER_WORD_KEYS = "|".join(sorted((re.escape(k) for k in _COMPOUND_NUMBER_VALUES), key=len, reverse=True))
_NUMBER_WORD_PHRASE = re.compile(
    rf"(?<![A-Za-z])(?:{_NUMBER_WORD_KEYS})"
    rf"(?:(?:\s*-\s*|\s+)(?:{_NUMBER_WORD_KEYS}))*(?![A-Za-z])", re.I,
)


def _word_number_value(phrase):
    """Parse English cardinal/ordinal compounds: twenty-five, one hundred and two."""
    total = 0
    current = 0
    for token in re.findall(r"[a-z]+", phrase.lower()):
        if token == "and":
            continue
        value = _NUMBER_WORD_VALUES.get(token)
        if value is None:
            return None
        if value < 100:
            current += value
        elif value == 100:
            current = max(1, current) * 100
        else:
            total += max(1, current) * value
            current = 0
    return total + current


def _permitted_added_numbers(source):
    """Numbers a translator may legitimately spell out from words/dates."""
    raw = _MARKER.sub(" ", source or "")
    allowed = Counter()
    # Structural heading numbers may be re-typeset as 第N章 / 十二、... or
    # translated from a Roman numeral into Arabic/Chinese numerals.
    for line in raw.splitlines():
        leading = re.match(r"^\s*(?:#{1,6}\s*)?(\d+(?:\.\d+)*)[.)、]\s*(?=\D)", line)
        if leading:
            heading_number = leading.group(1)
            try:
                allowed[Decimal(heading_number).normalize()] += 1
            except InvalidOperation:
                # Multi-level heading such as 3.1.1.; a target re-typeset as
                # 第3.1.1节 is tokenized by its first decimal component (3.1).
                first_component = re.match(r"\d+(?:\.\d+)?", heading_number)
                if first_component:
                    allowed[Decimal(first_component.group()).normalize()] += 1
        roman_heading = re.match(r"^\s*(?:#{1,6}\s*)?([IVXLCDM]+)[.)]?\s+[A-Z]", line, re.I)
        if roman_heading:
            allowed[Decimal(_roman_value(roman_heading.group(1).upper())).normalize()] += 1
    for roman in re.findall(
            r"(?i)\b(?:sections?|chapters?|parts?|appendi(?:x|ces)|tables?|figures?|eq\.?|equations?|steps?|stages?|phases?)\s+[\(\[]?([IVXLCDM]+)[\)\]]?\b",
            raw):
        allowed[Decimal(_roman_value(roman.upper())).normalize()] += 1
    for roman_range in re.finditer(
            r"(?i)\b(?:sections?|chapters?|parts?|appendi(?:x|ces)|tables?|figures?)\s+"
            r"[\(\[]?([IVXLCDM]+)[\)\]]?\s*(?:–|—|-|to|through|and)\s*[\(\[]?([IVXLCDM]+)[\)\]]?\b",
            raw):
        first = _roman_value(roman_range.group(1).upper())
        last = _roman_value(roman_range.group(2).upper())
        if first and last and first <= last <= 3999:
            for value in range(first, last + 1):
                allowed[Decimal(value).normalize()] += 1
    word_text = raw
    # English fractions: two thirds -> 三分之二 (both numerator and denominator).
    fraction_re = re.compile(
        r"(?i)\b(one|two|three|four|five|six|seven|eight|nine|ten|a|an)\s+"
        r"(halves|half|thirds?|quarters?|fifths?|sixths?|sevenths?|eighths?|ninths?|tenths?|hundredths?)\b")
    numerator_values = {"a": 1, "an": 1, **{k: v for k, v in _NUMBER_WORD_VALUES.items()
                                                if k in {"one", "two", "three", "four", "five", "six", "seven",
                                                         "eight", "nine", "ten"}}}
    denominator_values = {"half": 2, "halves": 2, "third": 3, "thirds": 3,
                          "quarter": 4, "quarters": 4, "fifth": 5, "fifths": 5,
                          "sixth": 6, "sixths": 6, "seventh": 7, "sevenths": 7,
                          "eighth": 8, "eighths": 8, "ninth": 9, "ninths": 9,
                          "tenth": 10, "tenths": 10, "hundredth": 100, "hundredths": 100}
    fraction_spans = []
    for match in fraction_re.finditer(raw):
        numerator = numerator_values[match.group(1).lower()]
        denominator = denominator_values[match.group(2).lower()]
        allowed[Decimal(numerator).normalize()] += 1
        allowed[Decimal(denominator).normalize()] += 1
        fraction_spans.append(match.span())
    if fraction_spans:
        pieces = []
        cursor = 0
        for start, end in fraction_spans:
            pieces.append(raw[cursor:start])
            pieces.append(" ")
            cursor = end
        pieces.append(raw[cursor:])
        word_text = "".join(pieces)
    # Half/quarter-hour idioms may be rendered as 30/15 minutes or 0.5/0.25 hours.
    if re.search(r"(?i)\bhalf[-\s]+(?:an[-\s]+)?hour\b", raw):
        allowed[Decimal(30).normalize()] += 1
        allowed[Decimal("0.5")] += 1
    if re.search(r"(?i)\bquarter[-\s]+(?:of[-\s]+an[-\s]+|an[-\s]+)?hour\b", raw):
        allowed[Decimal(15).normalize()] += 1
        allowed[Decimal("0.25")] += 1
    # twofold / tenfold / two-fold carry the multiplier attached to the word.
    word_text = re.sub(
        r"\b([A-Za-z]+)\s*[- ]?fold\b",
        lambda m: (m.group(1) + " ") if m.group(1).lower() in _NUMBER_WORD_VALUES else m.group(),
        word_text, flags=re.I)
    # "fully/completely compatible" -> 百分之百兼容 is idiomatic, not an asserted 1%.
    if re.search(r"(?i)\b(?:fully|completely|entirely|totally|wholly)\b", raw):
        allowed[Decimal(1).normalize()] += 1
    # "per second / one second" uses second as a time unit, not the ordinal 2.
    word_text = re.sub(
        r"(?i)\b(per|each|every|\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
        r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)\s+seconds?\b",
        lambda m: m.group(1), word_text)
    # "one of the methods" is a pronoun/general reference, not a count of 1.
    word_text = re.sub(r"(?i)\bone\s+of\b", " ", word_text)
    # Hyphenated ordinal compounds (twenty-first) are single numbers.
    ordinal_tens = re.compile(
        r"(?i)\b(twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
        r"\s*-\s*(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth)\b")
    for ordinal_match in list(ordinal_tens.finditer(word_text)):
        value = (_COMPOUND_NUMBER_VALUES[ordinal_match.group(1).lower()]
                 + _ORDINAL_NUMBER_WORDS[ordinal_match.group(2).lower()])
        allowed[Decimal(value).normalize()] += 1
    word_text = ordinal_tens.sub(" ", word_text)
    # Standalone ordinals and lexical multipliers are not additive compounds
    # ("two single-tuned filters" is 2, not 2+1=3).
    for word, value in {**_ORDINAL_NUMBER_WORDS, **_SPECIAL_NUMBER_WORDS}.items():
        n = len(re.findall(rf"\b{re.escape(word)}\b", word_text, re.I))
        if n:
            allowed[Decimal(value).normalize()] += n
    # Essay enumerators: "Thirdly, ..." -> "第三，……" is an ordinal, not a
    # newly invented quantity 3. -ly forms are not matched by \bthird\b above.
    for word, value in {
        "firstly": 1, "secondly": 2, "thirdly": 3, "fourthly": 4, "fifthly": 5,
        "sixthly": 6, "seventhly": 7, "eighthly": 8, "ninthly": 9, "tenthly": 10,
    }.items():
        allowed[Decimal(value).normalize()] += len(re.findall(rf"\b{word}\b", word_text, re.I))
    # Common duration words may legitimately become numeric durations.
    for pattern, value in (
        (r"\bdecades?\b", 10), (r"\bcentur(?:y|ies)\b", 100),
        (r"\bmillenni(?:um|a)\b", 1000), (r"\bfortnights?\b", 14),
        (r"\bweeks?\b", 7), (r"\bpairs?\b", 2), (r"\bdozens?\b", 12),
    ):
        n = len(re.findall(pattern, raw, re.I))
        if n:
            allowed[Decimal(value).normalize()] += n
    for pattern, value in (
        (r"\btri(?:-|\s)?(?:level|stage|layer|tier|phase|polar)\b", 3),
        (r"\bbi(?:-|\s)?(?:level|stage|layer|tier)\b", 2),
        (r"\bquadri(?:-|\s)?(?:level|stage|layer|tier)\b", 4),
    ):
        n = len(re.findall(pattern, raw, re.I))
        if n:
            allowed[Decimal(value).normalize()] += n
    for word, value in _MONTH_NUMBERS.items():
        if word == "May":
            n = 0
            for month in re.finditer(r"\bMay\b", raw):
                before = raw[max(0, month.start() - 20):month.start()].lower()
                after = raw[month.end():].lower()
                is_date = bool(
                    re.search(r"\b(?:in|on|during|since|from|by|until|before|after|early|late|mid|of|the|this|that|a|an|our|their|its)\s*$", before)
                    or re.match(r"\s*(?:\d|was\b|is\b|will\b|has\b|had\b)", after))
                if is_date:
                    n += 1
        else:
            n = len(re.findall(rf"\b{word}\b", raw))
        if n:
            allowed[Decimal(value).normalize()] += n
    phrase_text = re.sub(
        r"\b(hundred|thousand|million|billion|trillion)\s+and\s+", r"\1 ", word_text, flags=re.I)
    for phrase in _NUMBER_WORD_PHRASE.finditer(phrase_text):
        value = _word_number_value(phrase.group())
        if value is not None:
            tail = phrase_text[phrase.end():phrase.end() + 24]
            if re.match(r"\s*(?:%|percent\b|per\s*cent\b)", tail, re.I):
                value = Decimal(value) / 100
            elif re.match(r"\s*(?:‰|per\s*mille\b|per\s*mil\b)", tail, re.I):
                value = Decimal(value) / 1000
            allowed[Decimal(value).normalize()] += 1
    # 1990s -> 20世纪90年代, 2020s -> 21世纪20年代.
    for year in re.findall(r"(?<![0-9])((?:19|20)\d\d)s\b", raw):
        allowed[Decimal(int(year[:2]) + 1)] += 1
        allowed[Decimal(int(year[2:]))] += 1
    return allowed


def _shared_scope_number_allowances(source):
    """Extra copies when one source value explicitly scopes coordinated items.

    English says "population size and maximum generations of 100" once; Chinese
    often distributes the same stated value as "种群规模为100、最大迭代次数为100".
    Counts are exact per item but the value appears twice in the target. Allow
    one extra occurrence per coordinated top-level "and" in the descriptor
    immediately before "of <value>". Values in parentheses (e.g. c1 and c2)
    and serial "..., and other parameter of X" conjunctions do not qualify.
    """
    raw = _MARKER.sub(" ", source or "")
    allowed = Counter()
    number = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    for match in re.finditer(r"(?i)\bof\s+(" + number + r")\b", raw):
        # "crossover and mutation probability of 0.8 and 0.01, respectively"
        # assigns different values; it is not one value scoping both items.
        if re.match(r"\s*(?:and|or)\s+[+-]?(?:\d|\.\d)", raw[match.end():match.end() + 24], re.I):
            continue
        before = raw[max(0, match.start() - 180):match.start()]
        # Stay inside this sentence/clause and this comma-delimited descriptor.
        before = re.split(r"[.;!?\n。；！？]", before)[-1]
        before = before.rsplit(",", 1)[-1]
        # Parenthesized lists are not top-level descriptors sharing the value.
        before = re.sub(r"\([^()]*\)", " ", before)
        before = re.sub(r"^\s*(?:and|or|as well as)\b", " ", before, flags=re.I)
        if len(before) > 110 or not re.search(r"[A-Za-z]{3,}", before):
            continue
        shared = len(re.findall(r"\b(?:and|or)\b", before, re.I))
        if not shared:
            continue
        try:
            value = Decimal(match.group(1).replace(",", "")).normalize()
        except InvalidOperation:
            continue
        allowed[value] += min(shared, 3)
    return allowed


_ZH_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ZH_NUMERAL_RUN = re.compile(
    r"(负)?([零〇一二两三四五六七八九十百千万亿]+(?:点[零〇一二两三四五六七八九]+)?)")
_ZH_MEASURE_AFTER = frozenset(
    "个只台套项组条种类次轮批次位名人本张幅份例枚件辆架艘颗粒层次级倍成折年月日天周"
    "吨克米升瓦伏安欧度牛焦元角相维分秒厘毫微纳皮节章篇卷部"
)
# Single-character numerals before these are unambiguous asserted counts.
# 次/级/元/角/相/维/分/节/章... may belong to technical terms (二次规划,
# 三级、二元、三相、二维、百分比、章节), so context alone must not flag them.
_ZH_STRICT_MEASURE_AFTER = _ZH_MEASURE_AFTER - frozenset("级角相维节章篇卷部")
# These units assert a count even without "共有/增加了" nearby (五分钟, 五次,
# 三层, 五元). Technical naming compounds are exempted explicitly below.
_ZH_FORCE_ASSERT_MEASURE = ("分钟", "次", "层", "元")


def _zh_lexical_measure(plain, end, ch, after):
    """Known naming compounds that look like number+measure but are not counts."""
    if ch == "二" and after.startswith("次") and re.match(
            r"(?:规划|函数|型|项|谐波|侧|调频|约束|锥|多项式|方程|曲线|代价|目标|优化)",
            plain[end + 1:end + 10]):
        return True
    if ch == "三" and after.startswith("相"):
        return True
    return False
_ZH_QTY_CONTEXT = re.compile(
    r"(?:共有?|另有?|还有?|只剩?|仅剩?|剩余?|约有?|大约|至少|至多|超过?|达到?|共计|总共|"
    r"合计|一共|包括|包含|需要|耗时|用了|使用了?|采用|增加了?|增长了?|减少了?|降低了?|"
    r"下降了?|提高了?|上升了?|升至|降至|增至|减至|设为|取为?|分为?|分成|称为|第|每|"
    r"占|含|等于|约为?|有|为|是|达|附录|表|图|章节?)[^。；，,.;:]{0,3}$")
_ZH_ASSERT_CONTEXT = re.compile(
    r"(?:共有|另有|另加|还有|只剩|仅剩|剩余|约有|大约|至少|至多|超过|达到|共计|总共|"
    r"合计|一共|包括|包含|需要|耗时|用了|使用了?|采用|增加了?|增长了?|减少了?|降低了?|"
    r"下降了?|提高了?|上升了?|升至|降至|增至|减至|设为|取为|分为|分成|称为|等于|约为|"
    r"增幅|降幅)[^。；，,.;:]{0,3}$")
_ZH_LEXICAL_RUNS = frozenset({
    "一一", "一二", "一两", "三一", "千万", "万万", "万分", "百万方", "千千万万", "十万火急",
})
_ZH_NUMERIC_IDIOMS = (
    "十有八九", "三番五次", "三番两次", "三心二意", "三言两语", "三头六臂", "三教九流",
    "四面八方", "四通八达", "五湖四海", "五颜六色", "五花八门", "五光十色", "五体投地",
    "七上八下", "七嘴八舌", "七零八落", "七拼八凑", "乱七八糟", "八面玲珑", "九牛一毛",
    "九死一生", "十全十美", "十万火急", "千方百计", "千辛万苦", "千变万化", "成千上万",
    "万紫千红", "一清二楚", "一干二净", "一五一十", "一分为二", "独一无二", "举一反三",
    "接二连三", "低三下四", "丢三落四", "朝三暮四", "颠三倒四", "横七竖八",
)


def _parse_zh_integer(token):
    if not token:
        return None
    if all(ch in _ZH_DIGITS for ch in token):
        # Digit strings such as 二零二五 (year) are positional, not 2+0+2+5.
        return int("".join(str(_ZH_DIGITS[ch]) for ch in token))
    total = 0
    section = 0
    number = 0
    for ch in token:
        if ch in _ZH_DIGITS:
            number = _ZH_DIGITS[ch]
        elif ch in "十百千":
            unit = {"十": 10, "百": 100, "千": 1000}[ch]
            if number == 0:
                number = 1
            section += number * unit
            number = 0
        elif ch == "万":
            section += number
            total += (section or 1) * 10_000
            section = 0
            number = 0
        elif ch == "亿":
            amount = section + number
            if amount:
                total = (total + amount) * 100_000_000
            elif total:
                total *= 100_000_000
            else:
                total = 100_000_000
            section = 0
            number = 0
    return total + section + number


def _parse_zh_number(token):
    negative = token.startswith("负")
    if negative:
        token = token[1:]
    if not token:
        return None
    if "点" in token:
        integer_part, fraction_part = token.split("点", 1)
        if not integer_part or not fraction_part or any(ch not in _ZH_DIGITS for ch in fraction_part):
            return None
        integer_value = _parse_zh_integer(integer_part)
        if integer_value is None:
            return None
        value = Decimal(str(integer_value) + "." + "".join(str(_ZH_DIGITS[ch]) for ch in fraction_part))
    else:
        integer_value = _parse_zh_integer(token)
        if integer_value is None:
            return None
        value = Decimal(integer_value)
    return (-value if negative else value).normalize()


def _chinese_numeric_counts(text):
    """Return (all parsed, quantity-capable, asserted-quantity) Chinese numerals."""
    plain = _numeric_plain(text)
    all_counts = Counter()
    quantity_counts = Counter()
    asserted_counts = Counter()
    scan_plain = plain
    for idiom in _ZH_NUMERIC_IDIOMS:
        if idiom in scan_plain:
            scan_plain = scan_plain.replace(idiom, "\u3000" * len(idiom))
    for match in _ZH_NUMERAL_RUN.finditer(scan_plain):
        raw_token = match.group()
        token = match.group(2)
        start, end = match.start(), match.end()
        si_prefix_stripped = False
        # 第九十五百分位 / 九十五个百分点 = the number 95 plus the rate-word
        # 百分位/百分点, not 9500. Detach that trailing unit from the numeral.
        trailing_rate = plain[end:end + 5]
        if (len(token) > 1 and token[-1] in "百千"
                and trailing_rate.startswith(("分位", "分比", "分数", "分点", "分之", "分率", "个百分点"))):
            token = token[:-1]
            raw_token = raw_token[:-1]
            end -= 1
        # 十一千瓦 = 11 kW, 三千米 = 3 km: the trailing 千 is an SI prefix
        # attached to the unit, not a numeric ×1000 magnitude.
        if (len(token) > 1 and token[-1] == "千"
                and plain[end:end + 2].startswith((
                    "瓦", "伏", "米", "克", "赫", "焦", "安", "欧", "卡", "字节", "比特",
                    "帕", "升", "乏", "牛", "库", "西门", "瓦时", "伏安"))):
            token = token[:-1]
            raw_token = raw_token[:-1]
            end -= 1
            si_prefix_stripped = True
        if raw_token.startswith("负") and token == "负":
            continue
        value = _parse_zh_number(raw_token)
        if value is None:
            continue
        # A unit character directly after Arabic digits (1700万, 15亿, 95百分位)
        # belongs to that Arabic number/rate word, already handled above.
        if start and (plain[start - 1].isdigit() or plain[start - 1] == "."):
            continue
        # "485.655 千美元" / "45.247 千美元": the scale word with optional
        # spacing belongs to the preceding Arabic number (already multiplied
        # in _numeric_occurrences) and is not an invented quantity 1000.
        if (token in {"千", "百", "万", "亿", "千万", "百万"}
                and re.search(r"\d(?:\.\d+)?\s*$", plain[max(0, start - 24):start])):
            continue
        before = plain[max(0, start - 12):start]
        after = plain[end:end + 2]
        rate_prefix = re.search(r"(百分之|千分之|万分之)$", before)
        if rate_prefix and re.search(r"负(?:百分之|千分之|万分之)$", before):
            value = -value
        if rate_prefix:
            value /= {"百分之": 100, "千分之": 1000, "万分之": 10000}[rate_prefix.group(1)]
        all_counts[value] += 1
        if len(token) >= 2:
            if token in _ZH_LEXICAL_RUNS or (before and before[-1] in "数几上成"):
                continue
            quantity_counts[value] += 1
            asserted_counts[value] += 1
            continue
        ch = token
        if before and before[-1] in "数几上成":
            continue
        if ch == "这":
            continue
        # 十分/百分位/千分位/万分... are lexical/rate words, not exact counts.
        if ch in "十百千万" and after.startswith("分") and not after.startswith("分钟"):
            continue
        context = bool(_ZH_QTY_CONTEXT.search(before)) or bool(
            before and before[-1] in "第共另余剩超过约有含占每") or bool(rate_prefix)
        followed_measure = bool(
            (after and after[0] in _ZH_MEASURE_AFTER)
            or (si_prefix_stripped and plain[end + 1:end + 2] in _ZH_MEASURE_AFTER))
        heading_number = bool(
            re.search(r"(?:^|\n)\s*(?:#{1,6}\s*)?$", plain[:start])
            and re.match(r"[ \t、.．:：)）-]", plain[end:end + 1]))
        asserted_context = (bool(_ZH_ASSERT_CONTEXT.search(before)) or bool(rate_prefix)
                            or bool(re.search(r"分之$", before))
                            or before.rstrip().endswith(("第", "附录", "表", "图", "章", "节")))
        structural_assert = before.rstrip().endswith(("第", "附录", "表", "图", "章", "节"))
        fraction_context = after.startswith("分之")
        if ch in "一两":
            # 一种/一个/另一个/两者 are often articles or pronouns rather than
            # an asserted count; single 两 before a classifier is numeric.
            if ch == "两" and followed_measure and not before.endswith(("者", "全", "边", "旁", "侧")):
                quantity_counts[value] += 1
                strict_measure = bool(
                    after and after[0] in _ZH_STRICT_MEASURE_AFTER
                    or si_prefix_stripped and plain[end + 1:end + 2] in _ZH_STRICT_MEASURE_AFTER)
                force_measure = bool(after.startswith(_ZH_FORCE_ASSERT_MEASURE))
                if not _zh_lexical_measure(plain, end, ch, after) and (
                        ((asserted_context or fraction_context) and strict_measure)
                        or force_measure):
                    asserted_counts[value] += 1
            continue
        if ch in "零〇":
            if context and (followed_measure or after[:1] in "%％‰" or rate_prefix):
                quantity_counts[value] += 1
                if asserted_context:
                    asserted_counts[value] += 1
            continue
        if followed_measure or after[:1] in "%％‰" or context or heading_number:
            quantity_counts[value] += 1
            strict_measure = bool(
                (after and after[0] in _ZH_STRICT_MEASURE_AFTER)
                or (si_prefix_stripped and plain[end + 1:end + 2] in _ZH_STRICT_MEASURE_AFTER))
            force_measure = bool(after.startswith(_ZH_FORCE_ASSERT_MEASURE))
            if not _zh_lexical_measure(plain, end, ch, after) and (
                    heading_number or fraction_context or structural_assert or rate_prefix
                    or (asserted_context and (strict_measure or after[:1] in "%％‰"))
                    or force_measure):
                asserted_counts[value] += 1
    return all_counts, quantity_counts, asserted_counts


def _identifier_digit_allowances(source, target):
    """Allow item0 -> 项0, but not an invented 2 from a source identifier PV2."""
    raw = _MARKER.sub(" ", source or "")
    source_digits = Counter()
    for digits in re.findall(r"[A-Za-z]+(\d+(?:\.\d+)?)", raw):
        try:
            source_digits[Decimal(digits).normalize()] += 1
        except InvalidOperation:
            pass
    if not source_digits:
        return Counter()
    plain, occurrences = _numeric_occurrences(target)
    excluded_before = frozenset("了有共加少多增减降升高低约达至到为是占含余剩仅需使用耗每")
    allowed = Counter()
    for value, start, end in occurrences:
        if value not in source_digits or allowed[value] >= source_digits[value]:
            continue
        before = plain[start - 1] if start > 0 else ""
        after = plain[end:end + 1]
        is_cjk_before = bool(before) and "\u4e00" <= before <= "\u9fff"
        is_cjk_after = bool(after) and "\u4e00" <= after <= "\u9fff"
        if (is_cjk_before and before not in excluded_before and not is_cjk_after
                and after not in {"%", "％", "‰"}):
            allowed[value] += 1
    return allowed


def _joined_standard_number_allowances(source, target):
    """Match a spaced standard number to its unhyphenated joined rendering.

    "EN 50,549" -> "EN50549" is a notation change, not a missing quantity.
    Only a prefix attached to the same digits in source and target qualifies.
    """
    raw = _MARKER.sub(" ", source or "")
    allowed = Counter()
    pattern = re.compile(
        r"(?<![A-Za-z0-9])(?P<prefix>[A-Z]{2,}[A-Za-z0-9-]*)[ \t]+"
        r"(?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\b")
    for match in pattern.finditer(raw):
        digits = match.group("number").replace(",", "")
        prefix = match.group("prefix")
        if re.search(r"(?<![A-Za-z0-9])" + re.escape(prefix + digits) + r"(?!\d)", target):
            try:
                allowed[Decimal(digits).normalize()] += 1
            except InvalidOperation:
                pass
    return allowed


_EN_RISE_DIRECTION = re.compile(
    r"\b(?:increas(?:e|es|ed|ing|ement|ements)|ris(?:e|es|en|ing)|rose|"
    r"grow(?:s|ing|th)?|grew|grown|raise[sd]?|raising|elevat(?:e[sd]?|ing)|"
    r"improv(?:e[sd]?|ing|ement|ements)|enhanc(?:e[sd]?|ing|ement)|"
    r"expand(?:s|ed|ing|ion)?|climb(?:s|ed|ing)?|surge[sd]?|surging|"
    r"boost(?:s|ed|ing)?|soar(?:s|ed|ing)?|rocket(?:s|ed|ing)?|skyrocket(?:s|ed|ing)?|"
    r"doubl(?:e[sd]?|ing)|tripl(?:e[sd]?|ing)|quadrupl(?:e[sd]?|ing)|"
    r"rebound(?:s|ed|ing)?|ascend(?:s|ed|ing)?|upward|higher|greater|larger)\b", re.I,
)
_EN_FALL_DIRECTION = re.compile(
    r"\b(?:decreas(?:e|es|ed|ing|ement)|reduc(?:e|es|ed|ing|tion|tions)|"
    r"declin(?:e|es|ed|ing)|drop(?:s|ped|ping)?|fall(?:s|en|ing)?|fell|"
    r"lower(?:s|ed|ing)?|diminish(?:es|ed|ing)?|shrink(?:s|ing)?|shrank|shrunk|"
    r"cut(?:s|ting)?|shorten(?:s|ed|ing)?|narrow(?:s|ed|ing)?|curtail(?:s|ed|ing)?|"
    r"slash(?:es|ed|ing)?|halv(?:e[sd]?|ing)|plummet(?:s|ed|ing)?|plung(?:e[sd]?|ing)|"
    r"tumbl(?:e[sd]?|ing)|slump(?:s|ed|ing)?|crater(?:s|ed|ing)?|"
    r"downturn|downward|less|smaller)\b", re.I,
)
_ZH_RISE_DIRECTION = re.compile(
    r"增[加大长高至到]|提升|提高|升高|上升|上涨|上调|增至|升至|涨至|高出|增强|"
    r"提高了|提升了|增加了|增长了|增大到|升高到|高于|超过|多于|大于|翻倍|翻番|"
    r"暴涨|激增|飙升|回升|反弹"
)
_ZH_FALL_DIRECTION = re.compile(
    r"降低|减少|减小|下降|下调|下跌|减弱|减缓|减至|减到|降至|降到|削减|缩短|"
    r"缩小|缩减|降低了|减少了|下降到|降低到|减少到|低于|少于|小于|不足|减半|"
    r"腰斩|缩水|下滑|回落|跌至|跌到|暴跌|骤降|锐减|降幅|跌幅"
)
_DIR_CLAUSE_BREAK = re.compile(r"[.!?;,:，。；：！？、\n]+")
_EN_DIR_CONTINUATION = re.compile(
    r"^\s*(?:reaching|reach(?:es|ed)?|to|at|ending|end(?:s|ed)?|down\s+to|up\s+to|"
    r"giving|leaving|resulting(?:\s+in)?|which\s+(?:reaches|gives|leaves|results)|"
    r"thereby|thus|from)\b", re.I,
)
_ZH_DIR_CONTINUATION = re.compile(
    r"^\s*(?:达到|达|至|到|为|约为|仅|只剩|变为|变成|从而|使得|使其|降至|降为)"
)
_EN_NUMERIC_LABEL_BEFORE = re.compile(
    r"(?i)\b(?:generator|machine|alternator|bus|node|unit|module|plant|inverter|converter|"
    r"cases?|scenarios?|sections?|chapters?|eq(?:uation)?s?\.?|fig(?:ure)?s?\.?|tables?|"
    r"steps?|stages?|phases?|rounds?|types?|levels?|days?|periods?|modes?|methods?|algorithms?|"
    r"schemes?|items?|points?|set|class)\s*$")
_ZH_NUMERIC_LABEL_BEFORE = re.compile(
    r"(?:发电机|机组|母线|节点|单元|模块|厂站|逆变器|换流器|案例|情形|工况|方案|第|"
    r"图|表|方程|式|阶段|步骤|轮|类型|等级|方法|算法|集合|类别)\s*$")


def _direction_signature(text, chinese):
    """Associate each numeric value with the nearest rising/falling cue in its clause."""
    signature = Counter()
    parts = re.split(r"([.!?;,:，。；：！？、\n]+)", text or "")
    previous_sign = None
    for index in range(0, len(parts), 2):
        clause = parts[index]
        delimiter = parts[index + 1] if index + 1 < len(parts) else ""
        # Carry direction over a comma/colon into a continuation clause, but
        # never across the sentence-ending delimiter before this clause.
        previous_delimiter = parts[index - 1] if index >= 2 else ""
        if re.search(r"[.!?。！？\n]", previous_delimiter):
            previous_sign = None
        if not clause.strip():
            continue
        plain, occurrences = _numeric_occurrences(clause)
        if not occurrences:
            continue
        if chinese:
            searchable = plain
            rise_re, fall_re = _ZH_RISE_DIRECTION, _ZH_FALL_DIRECTION
        else:
            searchable = plain.lower()
            rise_re, fall_re = _EN_RISE_DIRECTION, _EN_FALL_DIRECTION
        cues = [(m.start(), 1) for m in rise_re.finditer(searchable)]
        cues += [(m.start(), -1) for m in fall_re.finditer(searchable)]
        if not cues:
            continuation = (_ZH_DIR_CONTINUATION if chinese else _EN_DIR_CONTINUATION).match(plain)
            if previous_sign is not None and continuation:
                for value, _, _ in occurrences:
                    signature[(previous_sign, value)] += 1
            continue
        cues.sort()
        last_sign = None
        for value, start, end in occurrences:
            # Per-unit voltage levels are thresholds/bounds, not amounts that
            # rise or fall. Words such as "curtailed" or "exceeds" near a
            # 1 p.u. limit describe control/boundary behaviour, not a numeric
            # change of the limit itself.
            if re.match(r"\s*(?:p\.?\s*u\.?|pu)(?![A-Za-z])", plain[end:end + 12], re.I):
                continue
            # Parenthesized numbers such as (22), (8a), （12） are equation,
            # constraint or section references. Nearby "adds constraint (22)"
            # or "omit (22)" is not a quantitative rise/fall of value 22.
            before_label = plain[max(0, start - 1):start]
            after_label = plain[end:end + 5]
            if (before_label in "(（"
                    and re.match(r"(?:[a-z]?|[ivx]+)?[)）]", after_label, re.I)):
                continue
            # "generator 1", "case 1", "第7.5.1节", "图12" identify objects,
            # not quantities that rise or fall with nearby prose.
            before_text = plain[max(0, start - 32):start]
            if ((_ZH_NUMERIC_LABEL_BEFORE if chinese else _EN_NUMERIC_LABEL_BEFORE)
                    .search(before_text)):
                continue
            preceding = [cue for cue in cues if cue[0] <= start]
            if preceding:
                sign = preceding[-1][1]
            else:
                following = [cue for cue in cues if cue[0] > start]
                if not following:
                    continue
                sign = following[0][1]
            signature[(sign, value)] += 1
            last_sign = sign
        if last_sign is not None:
            previous_sign = last_sign
    return signature


def _numeric_values_ok(source, target, saved):
    """Every ordinary source number must survive with the same magnitude.

    Arabic and Chinese numerals are compared by parsed value. A translator may
    spell out a date/number word or re-typeset a structural heading number;
    unrelated additional numerals in either script are rejected. Formulas,
    percentages and citations remain protected placeholders checked by marker
    validation instead.
    """
    expected = _numeric_tokens(source)
    actual_arabic = _numeric_tokens(target)
    actual_chinese_all, actual_chinese_qty, actual_chinese_asserted = _chinese_numeric_counts(target)
    permitted = _permitted_added_numbers(source)
    permitted.update(_identifier_digit_allowances(source, target))
    permitted.update(_shared_scope_number_allowances(source))
    joined_standards = _joined_standard_number_allowances(source, target)
    for value, count in expected.items():
        available = actual_arabic[value] + actual_chinese_qty[value] + joined_standards[value]
        # Single 一/两 before a classifier can be lexical, but still satisfies
        # an explicit source quantity of one/two (一种方法, 两台设备).
        if available < count and value in (Decimal(1), Decimal(2)):
            available += actual_chinese_all[value]
        if available < count:
            return False
    # Invented extra Arabic numbers follow the legacy allowance rules.
    extra_arabic = actual_arabic - expected
    for value, count in extra_arabic.items():
        if count > permitted[value]:
            return False
    # Only Chinese numerals in an explicit quantity/assertion frame may reject
    # as invented. Bare measure-looking technical terms (三相, 二次规划, 两种,
    # 两端, 二进制) are lexical and must not be treated as new numbers.
    for value, count in actual_chinese_asserted.items():
        if count > expected[value] + permitted[value]:
            return False
    # Explicit English phase counts must agree with a Chinese phase quantity.
    # "single-phase inverter" -> "三相逆变器" is a changed specification.
    phase_words = {"single": 1, "two": 2, "double": 2, "three": 3, "four": 4,
                   "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                   "ten": 10, "twelve": 12}
    source_phases = {phase_words[m.group(1).lower()] for m in re.finditer(
        r"(?i)\b(single|two|double|three|four|five|six|seven|eight|nine|ten|twelve)[-\s]+phase\b",
        _MARKER.sub(" ", source or ""))}
    if len(source_phases) == 1:
        expected_phase = next(iter(source_phases))
        chinese_phases = {"单": 1, "一": 1, "两": 2, "双": 2, "二": 2, "三": 3, "四": 4,
                          "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "十二": 12}
        found_phases = {chinese_phases[m.group(1)] for m in re.finditer(
            r"(十二|十|单|一|两|双|二|三|四|五|六|七|八|九)\s*相", _MARKER.sub(" ", target))}
        if found_phases and expected_phase not in found_phases:
            return False
    source_ranges = _ordered_ranges(source, chinese=False)
    target_ranges = _ordered_ranges(target, chinese=True)
    for (low, high), count in source_ranges.items():
        if low < high and target_ranges[(high, low)] >= count:
            # Endpoints were explicitly written in reverse order.
            return False
    src_lower, src_upper = _bound_roles(source, chinese=False)
    if src_lower and src_upper:
        dst_lower, dst_upper = _bound_roles(target, chinese=True)
        if (dst_lower and dst_upper
                and len(dst_lower) == len(src_lower) and len(dst_upper) == len(src_upper)
                and (Counter(dst_lower) != Counter(src_lower)
                     or Counter(dst_upper) != Counter(src_upper))):
            return False
        if len(src_lower) == len(src_upper) == 1:
            low, high = src_lower[0], src_upper[0]
            if low < high and target_ranges[(high, low)]:
                return False
    # Direction cues are reliable for a compact quantitative statement, not
    # for a long multi-clause discussion where "growth", "lower bound" or an
    # object label can sit in a different clause from the number it modifies.
    # Magnitude/count checks above always apply; direction is an extra guard
    # only for short, numerically sparse statements.
    plain_source = _MARKER.sub("", source or "")
    source_directions = (_direction_signature(source, chinese=False)
                         if len(plain_source) <= 600 and sum(expected.values()) <= 8
                         else Counter())
    if source_directions:
        target_directions = _direction_signature(target, chinese=True)
        for (sign, value), source_same in source_directions.items():
            target_same = target_directions[(sign, value)]
            target_opposite = target_directions[(-sign, value)]
            source_opposite = source_directions[(-sign, value)]
            # Some of this value's occurrences moved from one direction to the
            # opposite; a value legitimately used both ways is still allowed.
            if target_same < source_same and target_opposite > source_opposite:
                return False
    return True


_CLAUSE_BREAK = re.compile(
    r"[，。；：！？;!?]|(?<!\d)[,:.]|[,:.](?!\d)|并且|而且|且|但是|然而|因此|因而|从而|所以"
)
_NEGATION = re.compile(
    r"不(?!同|仅|但|论|变)|未(?!来|知)|没有|并非|禁止|失稳|失去(?:了)?稳定|无(?:法|需|须|任何)"
)
_RISING = re.compile(r"增[加大长高]|提升|提高|升高|上升|上调")
_FALLING = re.compile(r"降低|减少|下降|减小|下调|下跌|减[弱缓]")


def _repair_clauses(text):
    """Separate claims even when a Chinese translation joins sentences."""
    parts = []
    for part in _CLAUSE_BREAK.split(_MARKER.sub(" ", text)):
        han = "".join(re.findall(r"[\u4e00-\u9fff]", part))
        if not han or han in {"同时", "此外", "例如", "相反", "也就是说"}:
            continue
        parts.append((han, bool(re.search("[a-zA-Z]", part))))
    return parts


def _compatible_claim(old, new, has_leak, *, single=False):
    # Check negation and direction before rewarding similar wording. Comparing
    # against the whole paragraph would allow one subject to satisfy two claims.
    if bool(_NEGATION.search(old)) != bool(_NEGATION.search(new)):
        return False
    if ((_RISING.search(old) and _FALLING.search(new)) or
            (_FALLING.search(old) and _RISING.search(new))):
        return False
    if "稳定" in old and not re.search("稳定|平稳", new):
        return False
    # A wholly mistranslated sentence may need to be rewritten from scratch.
    # Reserve the wording check for claims that also have neighbours to lose.
    if (single and has_leak) or len(old) < (5 if has_leak else 3):
        return True
    # The untouched clause may be paraphrased ("保持稳定" -> "维持稳定").
    # Match in order, preserving repeated characters rather than just a set.
    similarity = SequenceMatcher(None, old, new).ratio()
    # Leaked drafts often paraphrase the leaked phrase when it is repaired
    # ("dynamic response very fast" -> "具有非常快动态特性的服务"). Allow a
    # slightly lower lexical overlap for that mixed-language clause; polarity,
    # negation, abbreviation and dropped-claim checks above still apply.
    return similarity >= (0.40 if has_leak else 0.64)


def _kept_chinese_phrases(draft, text):
    """Allow dropped commas only if Chinese spans survive in order without reuse."""
    han = "".join(re.findall(r"[\u4e00-\u9fff]", text))
    offset = 0
    for phrase in re.findall(r"[\u4e00-\u9fff]+", draft):
        start = han.find(phrase, offset)
        if start < 0:
            return False
        offset = start + len(phrase)
    return True


def _safe_sentence_repair(source, draft, text, saved):
    if _repair_values(source, saved) != _repair_values(text, saved):
        return False
    # Keep unmasked technical abbreviations which the first pass preserved.
    def abbreviations(s):
        return Counter(re.findall(r"(?<![a-zA-Z0-9])[A-Z]{2,}(?![a-zA-Z0-9])",_MARKER.sub(" ",s)))
    if (abbreviations(source) & abbreviations(draft)) - abbreviations(text):
        return False
    before = _repair_clauses(draft)
    after = _repair_clauses(text)
    if before and len(_NEGATION.findall(draft)) != len(_NEGATION.findall(text)):
        return False
    src_count = len(_split_en(source))
    # Accept a comma/conjunction instead of a full stop only if the draft and
    # the replacement both contain enough distinct clauses to back the merge.
    if len(_split_zh(text)) < src_count and min(len(before), len(after)) < src_count:
        return False
    if len(after) < len(before) and _kept_chinese_phrases(draft, text):
        # A time qualifier can become part of the main sentence.
        return _compatible_claim("".join(p for p, _ in before), "".join(p for p, _ in after), True)
    remaining = iter(after)
    for old, has_leak in before:
        # A standalone leaked term or an isolated connector carries no
        # independent claim. Do not make it consume a full candidate clause.
        if len(old) < 2 and has_leak:
            continue
        if not any(_compatible_claim(old, new, has_leak, single=len(before) == 1)
                   for new, _ in remaining):
            return False
    return True


def _repair_english_sentence(source, target, model, cancel, session):
    """One attempt per offending sentence (or short paragraph when boundaries shifted)."""
    import glossary as gl

    def leaks(text):
        return gl.find_untranslated_english_words(
            _MARKER.sub(" ", text), min_len=3, include_short=True,
            source=_MARKER.sub(" ", source))

    initial_missed = leaks(target)
    if not initial_missed:
        return target
    if not re.search(r"[\u4e00-\u9fff]", target):
        # The detector already checked for prose and excluded code/metadata.
        # Retry an intact English sentence containing math only when echoed
        # verbatim. Marker validation remains mandatory on the new candidate.
        if len(target) > 500 or not re.search(r"[.?!]$", target):
            return target
        markers = _MARKER.findall(target)
        if markers:
            # Stay conservative for notation lists, multiple markers, model
            # names and quantities. A single inline equation is unambiguous.
            idx = int(markers[0][2:-1])
            if (len(markers) != 1 or target.strip() != source.strip()
                    or idx >= len(session.saved) or _role(session.saved[idx]) != "math"):
                return target
    attempted = set()

    def _try_retranslate_span(en_span, zh_span, missed_words, *, allow_misaligned=False):
        words_in_source = all(
            re.search(r"(?<![A-Za-z])" + re.escape(w) + r"(?![A-Za-z])", en_span, re.I)
            for w in missed_words
        )
        misaligned = bool(missed_words) and not words_in_source
        if (
            not missed_words
            or getattr(session, "word_retries", 0) >= MAX_WORD_RETRIES
            or not _valid_markers(en_span, zh_span, session.saved)
            or (misaligned and not allow_misaligned)
        ):
            return None
        key = (" ".join(en_span.split()), tuple(missed_words))
        if key in attempted:
            return None
        attempted.add(key)
        session.word_retries = getattr(session, "word_retries", 0) + 1
        note = (
            "Translate this sentence into Simplified Chinese. Translate these words in context: "
            + ", ".join(missed_words)
            + ". Keep all placeholders, numbers and punctuation."
        )
        new, status = _translate_raw(
            en_span, model, cancel, session, "untranslated",
            temperature=0.25, system_note=note, charge=False,
        )
        if status == "stop" and new:
            text = gl.normalize_zh_ordinals(gl.to_simplified_chinese(new.strip()))
            safe_ok = _safe_sentence_repair(en_span, zh_span, text, session.saved)
            if misaligned and allow_misaligned:
                # The draft sentence clearly does not belong to its aligned
                # source sentence (it even contains words absent from it).
                # Accept only a source-anchored, numeric/marker-safe replacement.
                safe_ok = _numeric_values_ok(en_span, text, session.saved)
            if (
                "\n\n" not in text
                and _valid_markers(en_span, text, session.saved)
                and not leaks(text)
                and re.search(r"[\u4e00-\u9fff]", text)
                and _salvage_coverage_ok(en_span, text)
                and safe_ok
            ):
                zh_core = zh_span.rstrip()
                if zh_core.endswith(("。", "！", "？")) and not text.endswith(("。", "！", "？", ".", "!", "?")):
                    text += zh_core[-1]
                return text
        return None

    left, right = _split_en(source), _split_zh(target)
    if len(left) == len(right):
        output = []
        for (en, _), (zh, space) in zip(left, right):
            fixed = _try_retranslate_span(en, zh, leaks(zh), allow_misaligned=True)
            output.append((fixed if fixed is not None else zh) + space)
        candidate = "".join(output)
        return candidate if _valid_markers(source, candidate, session.saved) else target

    # Sentence count changed (e.g. a colon split 1 English sentence into 2 Chinese sentences).
    # First attempt marker-pinned monotonic pairing; fall back to one bounded paragraph retry.
    paired = _pair_sentences(
        [(s, _MARKER.findall(s)) for s, _ in left],
        [(s + sp, _MARKER.findall(s)) for s, sp in right],
    )
    candidate = target
    if paired and all(la for (_, la), _ in paired):
        output = []
        for (en_grp, _), (zh_grp, _) in paired:
            trail_ws = zh_grp[len(zh_grp.rstrip()):]
            zh_core = zh_grp.rstrip()
            fixed = _try_retranslate_span(en_grp, zh_core, leaks(zh_core), allow_misaligned=True)
            output.append((fixed + trail_ws) if fixed is not None else zh_grp)
        joined = "".join(output)
        if _valid_markers(source, joined, session.saved):
            candidate = joined

    rem_missed = leaks(candidate)
    if rem_missed and not attempted and len(source) <= 1600:
        fixed_para = _try_retranslate_span(source, candidate, rem_missed, allow_misaligned=True)
        if fixed_para is not None and _valid_markers(source, fixed_para, session.saved):
            return fixed_para
    return candidate


_OBVIOUS_CAPITALIZED_LEAKS = re.compile(
    r"(?<![A-Za-z])(?:Link|Links|Services?|Grid-Forming|Grid-Following|"
    r"Connection|Establishing|Both|Sides|Power|Voltage|Current|Control)(?![A-Za-z])")


def _remaining_leak_words(source, target):
    import glossary as gl
    plain_target = _MARKER.sub(" ", target)
    plain_source = _MARKER.sub(" ", source)
    missed = gl.find_untranslated_english_words(
        plain_target, min_len=3, include_short=True, source=plain_source)
    # The normal detector ignores most Title-Case words to avoid names. These
    # ordinary technical words are nevertheless clear untranslated leftovers.
    for word in _OBVIOUS_CAPITALIZED_LEAKS.findall(plain_target):
        if word not in missed and word.lower() not in gl._ALLOWED_EN_WORDS:
            missed.append(word)
    return missed


def _retry_leaking_line(source, current, model, cancel, session):
    """Source-anchored warm retry for a line that still contains English leftovers."""
    import glossary as _glossary
    def attempt(segment, missed_words):
        plain_source = _MARKER.sub(" ", segment)
        def normalize_terms(text):
            if re.search(r"(?i)\blinks?\b", plain_source):
                text = re.sub(r"(?<![A-Za-z])[Ll]inks?(?![A-Za-z])", "链路", text)
            if re.search(r"(?i)\bgrid[- ]forming\b", plain_source):
                text = re.sub(r"(?i)(?<![A-Za-z])Grid[- ]Forming(?![A-Za-z])", "构网型", text)
            if re.search(r"(?i)\bgrid[- ]following\b", plain_source):
                text = re.sub(r"(?i)(?<![A-Za-z])Grid[- ]Following(?![A-Za-z])", "跟网型", text)
            return text
        for temperature in (0.25, 0.4, 0.6):
            if getattr(session, "word_retries", 0) >= MAX_WORD_RETRIES:
                break
            session.word_retries = getattr(session, "word_retries", 0) + 1
            note = (
                "Translate the entire segment into fluent Simplified Chinese. Translate every ordinary "
                "English word from the source, including words the previous draft left untranslated: "
                + ", ".join(dict.fromkeys(missed_words))
                + ". Do not copy English phrases or Title-Case words such as Link or Grid-Forming. "
                  "Keep every ⟦X…⟧ placeholder exactly once, in a valid position, and preserve all numbers, citations and punctuation."
            )
            new, status = _translate_raw(
                segment, model, cancel, session, "untranslated",
                temperature=temperature, system_note=note, charge=False,
            )
            if status != "stop" or not new:
                continue
            text = _glossary.normalize_zh_ordinals(_glossary.to_simplified_chinese(new.strip()))
            text = normalize_terms(text)
            if "\n\n" in text or _remaining_leak_words(segment, text):
                continue
            if not _valid_markers(segment, text, session.saved):
                continue
            if not _numeric_values_ok(segment, text, session.saved):
                continue
            if not re.search(r"[\u4e00-\u9fff]", text):
                continue
            words = len(_EN_PROSE_WORD.findall(_MARKER.sub(" ", segment)))
            if words >= 8 and not _salvage_coverage_ok(segment, text):
                continue
            if words < 8 and not _short_coverage_ok(segment, text):
                continue
            return text
        return None

    # Prefer sentence-local retries: a corrupted draft often means its whole
    # paragraph is malformed, while one short source sentence can be replaced
    # against the original without relying on similarity to that bad draft.
    left, right = _split_en(source), _split_zh(current)
    if len(left) == len(right):
        output, changed = [], False
        for (en_span, _), (zh_span, space) in zip(left, right):
            missed_words = _remaining_leak_words(en_span, zh_span)
            if not missed_words:
                output.append(zh_span + space)
                continue
            fixed = attempt(en_span, missed_words)
            if fixed is None:
                output.append(zh_span + space)
            else:
                output.append(fixed + space)
                changed = True
        candidate = "".join(output)
        if changed and not _remaining_leak_words(source, candidate) and _valid_markers(source, candidate, session.saved):
            return candidate

    missed = _remaining_leak_words(source, current)
    if not missed:
        return None
    return attempt(source, missed)


def _retry_english_heading(source, target, model, cancel, session):
    """All-caps/numbered headings are sometimes echoed in English by the model."""
    src = _MARKER.sub("", source or "").strip()
    tgt = _MARKER.sub("", target or "").strip()
    if not src or not tgt:
        return None
    heading = bool(re.match(r"^#{1,6}\s+\S", src)
                   or re.fullmatch(r"\*\*[^*\n]{2,140}\*\*", src))
    if not heading or re.search(r"[\u4e00-\u9fff]", tgt):
        return None
    # Pure short acronym/brand headings (ORCID, or configured labels) stay as terms.
    # Ordinary section titles contain at least one longer English word.
    if not re.search(r"[A-Za-z]{7,}", src):
        return None
    note = ("Translate this section heading into Simplified Chinese. Keep its Markdown heading/bold "
            "marks, numbering, punctuation and established abbreviations. Do not leave the heading in English. "
            "Return only the translated heading.")
    new, status = _translate_raw(
        source, model, cancel, session, "untranslated",
        temperature=0.0, system_note=note, charge=False)
    if status != "stop" or not new:
        return None
    candidate = new.strip()
    if not re.search(r"[\u4e00-\u9fff]", _MARKER.sub("", candidate)):
        return None
    if not _valid_markers(source, candidate, session.saved):
        return None
    if not _numeric_values_ok(source, candidate, session.saved):
        return None
    return candidate


def _review_locator(source):
    """Plain-text excerpt used to locate a retained-original review block."""
    locator = html.unescape(_MARKER.sub(" ", source or ""))
    locator = re.sub(r"<[^>]+>", " ", locator)
    locator = re.sub(r"[*_`#>|]+", " ", locator)
    locator = re.sub(r"\s+", " ", locator).strip()
    if not locator:
        locator = re.sub(r"\s+", " ", source or "").strip()
    return locator[:360]


_EN_PROSE_WORD = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]{2,}(?![A-Za-z0-9_])")
_EN_PROSE_FUNCTION = frozenset({
    "the", "and", "of", "to", "in", "is", "are", "for", "with", "that", "this",
    "on", "by", "from", "as", "be", "or", "an", "at", "which", "it", "its",
    "can", "has", "have", "was", "were", "their", "they", "we", "these", "not",
})


def _large_untranslated_english(text):
    """A line/block that still reads as an untranslated English paragraph."""
    plain = _MARKER.sub(" ", text or "")
    if re.search(r"[\u4e00-\u9fff]", plain):
        return False
    words = _EN_PROSE_WORD.findall(plain)
    common = sum(1 for w in words if w.lower() in _EN_PROSE_FUNCTION)
    return len(words) >= 20 or (len(words) >= 10 and common >= 3)


_EN_PROSE_VERB = re.compile(
    r"\b(?:is|are|was|were|has|have|had|can|could|will|would|should|does|do|"
    r"examines?|presents?|discusses?|explores?|provides?|includes?|describes?|"
    r"shows?|reviews?|summari[sz]es?|proposes?|evaluates?|assesses?|focuses?|"
    r"highlights?|demonstrates?|introduces?|considers?|uses?|employs?|compares?|"
    r"determines?|investigates?|reports?|finds?|calculates?|derives?|outlines?|remains?)\b", re.I,
)
_EN_TITLE_BLOCK = re.compile(
    r"^(?:[0-9]+(?:\.[0-9]+)*[.)]?\s+)?"
    r"[A-Z][A-Za-z0-9-]*(?:[ ,:–—-]+[A-Z][A-Za-z0-9-]*){1,7}[:.]?$"
)


def _worth_english_retry(text):
    """A full English sentence or a Title Case heading left untranslated."""
    if _large_untranslated_english(text):
        return True
    plain = _MARKER.sub(" ", text or "")
    if re.search(r"[\u4e00-\u9fff]", plain):
        return False
    words = _EN_PROSE_WORD.findall(plain)
    if len(words) >= 3 and _EN_PROSE_VERB.search(plain):
        return True
    stripped = plain.strip()
    return bool(2 <= len(words) <= 12 and _EN_TITLE_BLOCK.fullmatch(stripped))


def _salvage_segments(source):
    """Split a large English block on sentence boundaries into small safe calls."""
    sents = _split_en(source)
    if len(sents) <= 1:
        return [(source, "")]
    groups, cur, count, chars = [], [], 0, 0
    for sent, sep in sents:
        n = len(_MARKER.findall(sent))
        if cur and (count + n > SALVAGE_MAX_MARKERS or chars + len(sent) > SALVAGE_MAX_CHARS):
            groups.append(cur)
            cur, count, chars = [], 0, 0
        cur.append((sent, sep))
        count += n
        chars += len(sent)
    if cur:
        groups.append(cur)
    if len(groups) <= 1:
        return [(source, "")]
    return [("".join(sent + sep for sent, sep in group[:-1]) + group[-1][0], group[-1][1])
            for group in groups]


def _salvage_call(source, temperature, model, cancel, session):
    """One re-translation of a bounded English segment, then full revalidation."""
    import glossary as _glossary
    markers = _MARKER.findall(source)
    to_local, to_global = {}, {}
    send = source
    if markers and max(int(m[2:-1]) for m in markers) >= MAX_BATCH_MARKERS:
        for m in markers:
            if m not in to_local:
                local = f"⟦X{len(to_local)}⟧"
                to_local[m] = local
                to_global[local] = m
        send = _MARKER.sub(lambda m: to_local[m.group()], source)
    note = (
        "Translate the entire paragraph into Simplified Chinese. Translate every English sentence; "
        "do not copy English prose into the answer. Preserve every placeholder ⟦X0⟧ exactly, along "
        "with numbers, units, formulas, punctuation and Markdown."
    )
    new, status = _translate_raw(
        send, model, cancel, session, "untranslated",
        temperature=temperature, system_note=note, charge=False,
    )
    if status != "stop" or not new:
        return None
    text = new.strip()
    if to_global:
        text = _MARKER.sub(lambda m: to_global.get(m.group(), m.group()), text)
    if not _salvage_markers_ok(source, text, session.saved):
        return None
    if not _numeric_values_ok(source, text, session.saved):
        return None
    if not _salvage_coverage_ok(source, text):
        return None
    if _large_untranslated_english(text):
        return None
    cleaned = _glossary.normalize_zh_ordinals(_glossary.to_simplified_chinese(text))
    refined = _glossary.refine_translation(
        source, cleaned, session.saved,
        electrical=getattr(session, "electrical_rules", True),
        term_fixes=getattr(session, "term_fixes", ()))
    rules = getattr(session, "corrections", ())
    if rules:
        def reveal(match):
            pos = int(match[0][2:-1])
            value = session.saved[pos] if pos < len(session.saved) else ""
            if value in session.abbreviations or (
                len(value) > 2 and value.endswith("s") and value[:-1] in session.abbreviations
            ):
                return value
            return match[0]
        en, zh = _split_en(source), _split_zh(refined)
        if len(en) == len(zh):
            refined = "".join(disciplines.correct(_MARKER.sub(reveal, src), dst, rules) + sep
                              for (src, _), (dst, sep) in zip(en, zh))
        else:
            refined = disciplines.correct(_MARKER.sub(reveal, source), refined, rules)
    final = refined if _MARKER.findall(refined) == _MARKER.findall(cleaned) else cleaned
    if (_large_untranslated_english(final) or not _salvage_markers_ok(source, final, session.saved)
            or not _numeric_values_ok(source, final, session.saved)
            or not _salvage_coverage_ok(source, final)):
        return None
    return final


def _salvage_units(text):
    """Sentence units; split one giant semicolon list into bounded clauses."""
    units = _split_en(text)
    if len(units) > 1 or ";" not in text:
        return units
    parts = re.split(r"(;\s*)", text)
    grouped = []
    for pos in range(0, len(parts), 2):
        content = parts[pos]
        sep = parts[pos + 1] if pos + 1 < len(parts) else ""
        if content or sep:
            grouped.append((content, sep))
    return grouped if len(grouped) > 1 else units


def _salvage_recursive(text, trail, model, cancel, session, depth=0):
    """Retry one bounded segment, then split it on sentence boundaries if needed."""
    for temperature in (0.25, 0.4):
        if getattr(session, "leak_retries", 0) >= MAX_LEAK_RETRIES:
            return None
        session.leak_retries = getattr(session, "leak_retries", 0) + 1
        try:
            fixed = _salvage_call(text, temperature, model, cancel, session)
        except _NeedsReview:
            fixed = None
        if fixed is not None:
            return fixed + trail
    units = _salvage_units(text)
    if depth >= 3 or len(units) <= 1:
        return None
    mid = len(units) // 2
    left_units, right_units = units[:mid], units[mid:]
    left_text = "".join(sent + sep for sent, sep in left_units[:-1]) + left_units[-1][0]
    left_trail = left_units[-1][1]
    right_text = "".join(sent + sep for sent, sep in right_units[:-1]) + right_units[-1][0]
    left = _salvage_recursive(left_text, left_trail, model, cancel, session, depth + 1)
    if left is None:
        return None
    right = _salvage_recursive(right_text, trail, model, cancel, session, depth + 1)
    return None if right is None else left + right


def _retry_large_english(source, model, cancel, session):
    """Send a large untranslated English block back to the model, then revalidate.

    Large blocks are split on sentence boundaries so the 1.8B model can keep
    every placeholder. This is a bounded salvage path after the normal
    marker/structure checks failed or the model echoed English prose. It never
    accepts a candidate whose placeholder values do not match its source.
    """
    if not _worth_english_retry(source):
        return None
    session._last_large_failed = []
    segments = _salvage_segments(source)
    output = []
    failures = []
    reason = "该句自动补译后仍无法保留行内公式或数字，已保留原文。"
    for text, trail in segments:
        fixed = _salvage_recursive(text, trail, model, cancel, session)
        if fixed is not None:
            output.append(fixed)
            continue
        # One sentence that still fails must not discard independently valid
        # translations of its neighbours. Recover sentence by sentence and
        # leave only the failed sentence(s) as visibly retained source.
        units = _salvage_units(text)
        if len(units) <= 1:
            output.append(text + trail)
            failures.append(text + trail)
            continue
        units[-1] = (units[-1][0], units[-1][1] + trail)
        for sent, sep in units:
            piece = _salvage_recursive(sent, sep, model, cancel, session)
            # A single stubborn sentence gets fresh bounded warm resampling.
            # The recursive pass discards its whole right half when only the
            # final sentence failed, so retry that sentence alone instead of
            # permanently leaving it in English after a transient bad sample.
            for _ in range(2):
                if piece is not None or getattr(session, "leak_retries", 0) >= MAX_LEAK_RETRIES:
                    break
                piece = _salvage_recursive(sent, sep, model, cancel, session)
            if piece is not None:
                output.append(piece)
            else:
                output.append(sent + sep)
                failures.append(sent + sep)
    # Determine whether any successful translated piece was collected. Failed
    # pieces are raw English/marker text; translated pieces always contain CJK.
    if failures and not any(re.search(r"[\u4e00-\u9fff]", piece) for piece in output):
        return None
    final = "".join(output)
    if not _salvage_markers_ok(source, final, session.saved):
        return None
    if not _numeric_values_ok(source, final, session.saved):
        return None
    session._last_large_failed = [(piece, reason) for piece in failures]
    return final


def _batch(lines, model, cancel, session, retry_reason=None):
    """Translate lines; a block that still fails content checks keeps its source."""
    _check(cancel)
    try:
        return _batch_checked(lines, model, cancel, session, retry_reason)
    except _NeedsReview:
        if not getattr(session, "allow_review", True):
            raise
        session.review_blocks = getattr(session, "review_blocks", 0) + len(lines)
        return [None] * len(lines)


def _batch_checked(lines, model, cancel, session, retry_reason=None):
    _check(cancel)
    if len(lines) > 1 and retry_reason is None:
        chunks = _chunk_by_markers(lines)
        if len(chunks) > 1:
            out = []
            for chunk in chunks:
                out.extend(_batch(chunk, model, cancel, session))
            return out
    text = "\n\n".join(lines)

    def smaller(reason=retry_reason):
        if len(lines) > 1:
            # Once a small sub-batch (2..4 lines) has already failed structure
            # alignment, translate lines individually instead of burning extra
            # retries on intermediate binary splits.
            if reason == "structure" and retry_reason == "structure" and len(lines) <= 4:
                return [_batch([ln], model, cancel, session, reason)[0] for ln in lines]
            mid = len(lines)//2
            return _batch(lines[:mid], model, cancel, session, reason) + _batch(lines[mid:], model, cancel, session, reason)
        left, join, right = _cut(text)
        if not left or not right:
            raise _NeedsReview("译文片段过长，已保留原文。")
        a = _batch([left], model, cancel, session, reason)[0]
        b = _batch([right], model, cancel, session, reason)[0]
        return [None if a is None or b is None else a + join + b]

    if len(text) > 9000:
        return smaller()
    if not _LETTER.search(_MARKER.sub("", text)):
        return lines
    draft = session.preview
    previous = draft.prefix if draft else ""
    held = draft.repairing if draft else False

    # Re-index high marker IDs locally to ⟦X0⟧..⟦Xk⟧ per call so the model never
    # has to track large sequential numbers like ⟦X78⟧ across chunks.
    markers = _MARKER.findall(text)
    need_remap = bool(markers) and max(int(m[2:-1]) for m in markers) >= MAX_BATCH_MARKERS
    if need_remap:
        to_local, to_global = {}, {}
        for m in markers:
            if m not in to_local:
                local = f"⟦X{len(to_local)}⟧"
                to_local[m] = local
                to_global[local] = m
        send_text = _MARKER.sub(lambda m: to_local[m.group()], text)
    else:
        send_text = text

    if draft and need_remap:
        draft.remap = to_global
    try:
        output, status = _translate_raw(send_text, model, cancel, session, retry_reason)
    finally:
        if draft:
            draft.remap = None
    if status == "too_long":
        return smaller()
    if status == "length":
        return smaller("length")
    if need_remap:
        output = _MARKER.sub(lambda m: to_global.get(m.group(), m.group()), output)

    translated = _align(lines,output)
    if not any(translated):
        # When remaining retry budget cannot afford splitting every line, try one
        # controlled warm resample of a small block before falling back to splits.
        if 2 <= len(lines) <= 6 and session.retries < MAX_RETRIES and session.retries + len(lines) > MAX_RETRIES:
            w_out, w_st = _translate_raw(send_text, model, cancel, session, "structure", temperature=0.25)
            if w_st == "stop" and w_out:
                if need_remap:
                    w_out = _MARKER.sub(lambda m: to_global.get(m.group(), m.group()), w_out)
                w_aligned = _align(lines, w_out)
                if any(w_aligned):
                    output, translated = w_out, w_aligned
        if not any(translated):
            return smaller("structure")
    import glossary as _glossary
    result = []
    while len(result) < len(lines):
        pos=len(result)
        source,target=lines[pos],translated[pos]
        if target is None:
            end=pos+1
            while end<len(lines) and translated[end] is None:
                end+=1
            if draft:
                draft.show(output, repair=True)
            result.extend(_batch(lines[pos:end],model,cancel,session,"structure"))
            continue
        heading_target = _retry_english_heading(source, target, model, cancel, session)
        if heading_target is not None:
            target = heading_target
        try:
            if not _valid_markers(source,target,session.saved):
                relaxed_rescue = bool(
                    re.search(r"[\u4e00-\u9fff]", target)
                    and _relaxed_order_safe(source, target, session.saved)
                )
                if relaxed_rescue:
                    # The model produced a complete Chinese translation with
                    # every placeholder value present, only in a different
                    # order. Burning eight warm retries cannot improve marker
                    # order; keep this candidate and let word-level cleanup run.
                    pass
                elif not _MARKER.search(source):
                    if session.retries < MAX_RETRIES:
                        re_out, re_st = _translate_raw(source, model, cancel, session, "marker", temperature=0.25)
                        if re_st == "stop" and re_out and _valid_markers(source, re_out.strip(), session.saved):
                            target = re_out.strip()
                        else:
                            raise _NeedsReview("模型返回了原文中没有的公式标记，已保留原文。")
                    else:
                        raise _NeedsReview("模型返回了原文中没有的公式标记，已保留原文。")
                else:
                    if draft:
                        # Keep the whole provisional paragraph visible while the
                        # existing validator repairs individual formula boundaries.
                        draft.show(output, repair=True)
                    target = _repair_line(source,target,model,cancel,session,retry_reason,len(lines)>1)
                    if not _valid_markers(source,target,session.saved):
                        raise _NeedsReview("补译后仍无法确认公式完整性，已保留原文。")
            if not _numeric_values_ok(source, target, session.saved):
                raise _NeedsReview("译文数字与原文不一致，已保留原文。")
            source_words = len(_EN_PROSE_WORD.findall(_MARKER.sub(" ", source)))
            source_plain = _MARKER.sub(" ", source).strip()
            sentence_like = bool(re.search(r"[.!?。！？][\"'”’)\]}]*$", source_plain))
            reference_like = bool(re.match(r"^\[\d+\]", source_plain))
            leading_marker = re.match(r"^\s*⟦([XB])(\d+)⟧", source or "")
            if leading_marker and int(leading_marker.group(2)) < len(session.saved):
                reference_like = bool(re.fullmatch(
                    r"\s*\[\d+\]\s*", session.saved[int(leading_marker.group(2))] or ""))
            if source_words >= 8:
                if not _salvage_coverage_ok(source, target):
                    raise _NeedsReview("译文明显过短或不是中文，可能严重漏译，已保留原文。")
            elif (source_words >= 2 or (sentence_like and source_words >= 1 and not reference_like)) and not _short_coverage_ok(source, target):
                target_plain_now = html.unescape(_MARKER.sub(" ", target)).strip()
                if not _unchanged_technical_label(source_plain, target_plain_now):
                    raise _NeedsReview("短文本译文过短、空泛、漏译或不是中文，已保留原文。")
            # Lightweight post-translation cleanup & leak recovery:
            # 1. Normalize stray Traditional Chinese characters & ordinal fragments (`第 ith` -> `第 $i$ 个`).
            # 2. If ordinary English words (`configuration`, `acquisition`, `autocorrelations`, etc.)
            #    leaked into Chinese prose, trigger targeted single-sentence (or line) warm re-translation.
            cleaned_target = _glossary.normalize_zh_ordinals(_glossary.to_simplified_chinese(target.strip()))
            if retry_reason != "untranslated":
                cleaned_target = _repair_english_sentence(source, cleaned_target, model, cancel, session)
            refined = _glossary.refine_translation(
                source, cleaned_target, session.saved,
                electrical=getattr(session, "electrical_rules", True),
                term_fixes=getattr(session, "term_fixes", ()))
            rules = getattr(session, "corrections", ())
            if rules:
                # Let the matcher see only protected subject abbreviations (including
                # plural -s forms and shared metrics). Formulae and program fragments
                # stay opaque even when they contain the same English text as a rule.
                def reveal(match):
                    pos = int(match[0][2:-1])
                    value = session.saved[pos] if pos < len(session.saved) else ""
                    if value in session.abbreviations or (
                        len(value) > 2 and value.endswith("s") and value[:-1] in session.abbreviations
                    ):
                        return value
                    return match[0]
                en, zh = _split_en(source), _split_zh(refined)
                if len(en) == len(zh):
                    refined = "".join(disciplines.correct(_MARKER.sub(reveal, src), dst, rules) + sep
                                      for (src, _), (dst, sep) in zip(en, zh))
                else:
                    refined = disciplines.correct(_MARKER.sub(reveal, source), refined, rules)
            final_target = refined if _MARKER.findall(refined)==_MARKER.findall(cleaned_target) else cleaned_target
            remaining_leaks = _remaining_leak_words(source, final_target)
            # Whole-line replacement is reserved for severely corrupted drafts.
            # A single leaked word in otherwise sound prose must still pass the
            # draft-vs-replacement claim/polarity safety checks above.
            if len({word.lower() for word in remaining_leaks}) >= 3:
                fixed_line = _retry_leaking_line(source, final_target, model, cancel, session)
                if fixed_line is not None:
                    final_target = fixed_line
            result.append(final_target)
        except _NeedsReview as exc:
            # Only this line falls back to its untouched source; other lines in
            # the same page remain translated. No page-level error is raised.
            if not getattr(session, "allow_review", True):
                raise
            session.review_blocks = getattr(session, "review_blocks", 0) + 1
            # Remember which retained block failed and why. The preview locator
            # uses this plain-text excerpt; it deliberately excludes protected
            # formulas/citations and markdown decoration.
            session.last_review_items.append(
                {"reason": str(exc), "locator": _review_locator(source)})
            result.append(None)
            continue
    if draft:
        # Recover from a bad marker without leaving the repair calls appended.
        draft.prefix=previous
        draft.repairing=held
        draft.show("\n\n".join(src if dst is None else dst for src, dst in zip(lines, result, strict=True)), commit=True)
    return result


_ALLCAPS_WORDS = frozenset({
    "ALL", "AND", "ANY", "ARE", "AREA", "AVG", "BASE", "BEST", "BOTH", "BUS",
    "BUT", "CAN", "CAP", "CASE", "CELL", "CITY", "CODE", "CORE", "COST", "DATA",
    "DATE", "DAY", "DAYS", "DONE", "EACH", "EDIT", "ELSE", "END", "EVEN", "FACT",
    "FAIL", "FILE", "FLAG", "FLAT", "FLOW", "FOR", "FORM", "FREE", "FROM", "FUEL",
    "FULL", "GAIN", "GAP", "GOOD", "GRID", "HALF", "HAS", "HAVE", "HEAT", "HERE",
    "HIDE", "HIGH", "HOUR", "INFO", "INTO", "ITEM", "JUST", "KEY", "KNEE", "LAST",
    "LESS", "LIFE", "LINE", "LINK", "LIST", "LOAD", "LOSS", "LOW", "MAIN", "MANY",
    "MAP", "MARK", "MASS", "MAX", "MAY", "MEAN", "MIN", "MODE", "MORE", "MOST",
    "MUCH", "MUST", "NAME", "NEAR", "NEW", "NEXT", "NODE", "NONE", "NOT", "NOTE",
    "OFF", "OLD", "ONE", "ONLY", "OPEN", "OR", "OUT", "OVER", "PAGE", "PART",
    "PASS", "PEAK", "PER", "PLAN", "POOR", "PURE", "RANK", "RATE", "REAL", "REF",
    "RULE", "RUN", "SAME", "SAVE", "SEED", "SEND", "SET", "SHOW", "SIGN", "SITE",
    "SIZE", "SOME", "STEP", "STOP", "SUCH", "SUM", "TASK", "TEMP", "TEN", "TERM",
    "TEST", "TEXT", "THAN", "THAT", "THE", "THEM", "THEN", "THEY", "THIS", "TIME",
    "TOP", "TRUE", "TWO", "TYPE", "UNIT", "USER", "VERY", "VIA", "VIEW", "WAIT",
    "WAS", "WEEK", "WERE", "WHAT", "WHEN", "WILL", "WIND", "WITH", "WORK", "YEAR",
    "YES", "ZERO", "ZONE", "NO", "IN", "ON", "AT", "TO", "OF", "BY", "AS", "IS",
    "IT", "BE", "DO", "GO", "IF", "SO", "UP", "US", "WE", "HE", "ME", "MY", "AN",
    "TOTAL", "FALSE", "TABLE", "NOTES", "UNITS", "COSTS", "YEARS", "HOURS",
    "MONTH", "CLASS", "GROUP", "COUNT", "ORDER", "PHASE", "STATE", "BLOCK",
    "NODES", "BUSES", "LINES", "FIRST", "OTHER", "MODEL", "INPUT", "VALUE",
    "ERROR", "SCORE", "INDEX", "STAGE", "LEVEL", "LAYER", "POWER", "PRICE",
    "SHARE", "RATIO", "RANGE", "LIMIT", "BOUND", "SCALE", "DEPTH", "WIDTH",
    "SLOPE", "DELTA", "ALPHA", "GAMMA", "SIGMA", "THETA", "OMEGA", "GRANT",
    "TITLE", "SOLAR", "FINAL", "START",
})
_TABLE_ACRONYM = re.compile(
    r"^(?:[A-Za-z]"
    r"|[a-z]{1,2}[A-Z]{2,}[A-Za-z0-9/\-_]*"
    r"|[A-Z]{2,}[a-z]+[A-Za-z0-9/\-_]*"
    r"|[A-Z][a-z]{1,6}[A-Z][A-Za-z0-9/\-_]*"
    r"|[A-Z][a-z]{1,5}\d+[A-Za-z0-9/\-_]*"
    r"|[A-Z]{2,8}"
    r"|[A-Z]{2,}[0-9/\-_][A-Za-z0-9/\-_]*"
    r"|[0-9]+[A-Za-z]{1,3})$"
)
_PSEUDOCODE_CONTROL_ONLY = re.compile(
    r"^\s*(?:\d{1,3}\s*[:.]\s*)?(?:end(?:\s+(?:for|if|while|function|procedure|loop|switch))?|else|do|repeat|begin)\s*$",
    re.IGNORECASE,
)
_ML_TABLE_CUE_RE = re.compile(
    r"\b(?:XGBoost|LightGBM|LGBM|CatBoost|PatchTST|DLinear|NLinear|TimesNet|"
    r"Informer|Autoformer|FEDformer|BiLSTM|LSTM|GRU|GCN|GNN|CNN|ResNet|MLP|SVR|ARIMA|"
    r"NMAE|nMAE|NRMSE|nRMSE|RMSE|MAPE|SMAPE|MAE|d_model|batch_size|dropout|learning[_\s]rate)\b",
    re.IGNORECASE,
)
_ML_KEEP_MODELS = frozenset({
    "transformer", "transformers", "ridge", "lasso",
    "informer", "autoformer", "fedformer", "prophet", "elasticnet",
})


_TIME_CELL_VAL_RE = re.compile(
    r"^(?:t\s*=\s*)?\d+(?:\.\d+)?(?:\s*[~–—-]\s*\d+(?:\.\d+)?)?\s*(?:ms|μs|µs|us|ns|s|sec|min|h|hr)$",
    re.IGNORECASE,
)


def _is_table_cell(pieces, i, saved):
    if i <= 0 or i + 1 >= len(pieces):
        return False
    prev_m, next_m = pieces[i - 1], pieces[i + 1]
    if not (prev_m.startswith("⟦B") and next_m.startswith("⟦B")):
        return False
    p_tag = saved[int(prev_m[2:-1])].lower()
    n_tag = saved[int(next_m[2:-1])].lower()
    return p_tag.startswith(("<td", "<th")) and n_tag.startswith(("</td", "</th"))


def _row_has_time_units(pieces, i, saved):
    """True when sibling cells in the same HTML `<tr>` carry time-unit values (e.g. `0s`, `2s`, `58.8s`)."""
    # Walk backward to `<tr`, forward to `</tr>` (bounded to avoid scanning huge tables).
    start = i
    while start > 0 and i - start < 40:
        tok = pieces[start]
        if tok.startswith("⟦B") and saved[int(tok[2:-1])].lower().startswith("<tr"):
            break
        start -= 1
    end = i
    while end < len(pieces) - 1 and end - i < 40:
        tok = pieces[end]
        if tok.startswith("⟦B") and saved[int(tok[2:-1])].lower().startswith("</tr"):
            break
        end += 1
    for j in range(start, end + 1):
        if j == i:
            continue
        raw = pieces[j].strip()
        if not raw:
            continue
        # Re-expand inline X markers (e.g. `0s` -> `0⟦X1⟧`) inside sibling cells!
        if "⟦X" in raw:
            raw = _MARKER.sub(lambda m: saved[int(m.group()[2:-1])], raw).strip()
        if _TIME_CELL_VAL_RE.fullmatch(raw):
            return True
    return False


def _markdown_time_header(pieces, i, saved):
    """Only look at siblings of a pipe-delimited row, never the next line."""
    a = b = i
    while a >= 2 and pieces[a-1] == "|":
        a -= 2
    while b + 2 < len(pieces) and pieces[b+1] == "|":
        b += 2
    for j in range(a, b+1, 2):
        if j != i:
            cell = _MARKER.sub(lambda m: saved[int(m[0][2:-1])], pieces[j]).strip(" \t*_")
            if _TIME_CELL_VAL_RE.fullmatch(cell):
                return True
    return False


def _table_has_ml_context(pieces, i, saved):
    """True when the enclosing HTML `<table>` contains ML baseline/metric cues."""
    start = i
    while start > 0 and i - start < 240:
        tok = pieces[start]
        if tok.startswith("⟦B") and saved[int(tok[2:-1])].lower().startswith("<table"):
            break
        start -= 1
    end = i
    while end < len(pieces) - 1 and end - i < 240:
        tok = pieces[end]
        if tok.startswith("⟦B") and saved[int(tok[2:-1])].lower().startswith("</table"):
            break
        end += 1
    for j in range(start, end + 1):
        raw = pieces[j].strip()
        if not raw or raw.startswith("⟦B"):
            continue
        if "⟦X" in raw:
            raw = _MARKER.sub(lambda m: saved[int(m.group()[2:-1])], raw)
        if _ML_TABLE_CUE_RE.search(raw):
            return True
    return False


_AFFILIATION_RE = re.compile(
    r"\b(?:University|Universit[äa]t|Institute|Institution|Department|School|College|"
    r"Laboratory|Laboratories|Centre|Center|Faculty|Academy|Hospital|Corporation|"
    r"Inc\.|Ltd\.|GmbH|Research (?:Center|Centre|Institute))\b"
)
_BYLINE_SENTINEL_RE = re.compile("\ue000B(\\d+)\ue001")


def _merge_ocr_fragments(markdown):
    """Rejoin a paragraph that OCR split in the middle of an English sentence.

    A layout extractor can emit ``... between the AC and DC`` as one paragraph
    and ``domain. The terminals ...`` as the next. The first fragment looks
    like a complete translation unit but ends mid-sentence. Merge only plain
    prose fragments with an unpunctuated long first part and a lowercase
    continuation; headings, code, tables, formulas and images stay untouched.
    """
    tokens = re.split(r"(\r?\n[ \t]*\r?\n)", markdown)
    parts, seps = tokens[::2], tokens[1::2]
    if len(parts) < 2:
        return markdown
    tail_words = {
        "a", "an", "the", "and", "or", "but", "nor", "yet", "so", "of", "to", "in",
        "on", "at", "by", "for", "from", "with", "without", "into", "onto", "upon",
        "between", "among", "through", "during", "before", "after", "under", "over",
        "above", "below", "about", "against", "via", "as", "than", "that", "which",
        "who", "whom", "whose", "where", "when", "while", "whereas", "because",
        "although", "though", "if", "unless", "until", "including", "such", "this",
        "these", "those", "its", "their", "his", "her", "our", "your", "is", "are",
        "was", "were", "be", "been", "being", "has", "have", "had", "do", "does",
        "did", "can", "could", "may", "might", "must", "shall", "should", "will",
        "would", "not", "no", "very", "more", "most", "less", "least",
    }
    complement_heads = {"and", "or", "nor", "of", "the", "a", "an", "to", "for",
                        "between", "with", "without", "including", "in", "on", "under", "over"}

    def incomplete_tail(prev):
        if re.search(r"[.!?。！？:：;；][\"'”’)\]}]*$", prev):
            return False
        words = re.findall(r"[A-Za-z][A-Za-z0-9'’–-]*", prev)
        if not words:
            return False
        last, low = words[-1], words[-1].lower()
        if low in tail_words:
            return True
        # A coordination waiting for its second noun phrase, e.g. "... the AC and DC".
        if (len(words) >= 2 and re.fullmatch(r"[A-Z][A-Z0-9/–-]{1,}", last)
                and words[-2].lower() in complement_heads):
            return True
        # OCR may also break immediately after a comma in a continuing sentence.
        return bool(prev.rstrip().endswith((",", "，", "、")) and len(words) >= 6)

    merged = []
    changed = False
    for i, part in enumerate(parts):
        sep = seps[i] if i < len(seps) else ""
        if merged:
            prev, nxt = merged[-1][0].rstrip(), part.lstrip()
            if (
                len(prev) >= 80
                and re.match(r"[a-z]", nxt)
                and len(re.findall(r"[A-Za-z]{2,}", prev)) >= 8
                and incomplete_tail(prev)
                and not re.match(r"^\s*[-*+•]\s", prev)
                and not prev.lstrip().startswith("|") and not nxt.lstrip().startswith("|")
                and "⟦B" not in prev[-2000:] and "⟦B" not in nxt[:400]
                and not re.search(r"(?:\x60\x60\x60|~~~|</?(?:pre|code|table|div)\b|!\[|^#)", prev[-2000:])
                and not re.search(r"(?:\x60\x60\x60|~~~|</?(?:pre|code|table|div)\b|!\[|^#|\$\$)", nxt[:400])
            ):
                merged[-1] = (prev + " " + nxt, sep)
                changed = True
                continue
        merged.append((part, sep))
    return "".join(text + sep for text, sep in merged) if changed else markdown


def _fix_ocr_terms(masked_markdown):
    """Apply OCR spelling repairs only to plain prose lines.

    Code/formula/HTML spans are already placeholders here. Markdown headings,
    tables, blockquotes, list markers and protected block markers are skipped
    so titles and code stay byte-for-byte untouched.
    """
    out = []
    for line in masked_markdown.splitlines(keepends=True):
        core = line.lstrip()
        if re.match(r"(?:#{1,6}(?:\s|$)|\||>|[-*+]\s|\d+[.)]\s|⟦B\d+⟧)", core):
            out.append(line)
            continue
        out.append(re.sub(
            r"\bmater(\s+problem\b)",
            lambda m: ("Master" if m.group(0)[0].isupper() else "master") + m.group(1),
            line, flags=re.I,
        ))
    return "".join(out)


def _protect_author_bylines(markdown, saved, *, first_page=True):
    """Keep the personal-name byline right below the page title in its original form.

    The first paragraph after the top-level title is author names (sometimes
    followed in the same paragraph by an affiliation). It is stored as a
    protected block so the small model never transliterates personal names;
    affiliation text after the first institution cue is still translated.
    """
    if not first_page:
        return markdown
    m = re.search(r"(?m)^#[ \t]+[^\r\n]+\r?\n", markdown[:3000])
    if not m:
        return markdown
    front = markdown[:m.start()].strip()
    if len(front) > 120 or re.search(r"[.!?。！？]\s", front):
        return markdown
    pos, n = m.end(), len(markdown)
    while pos < n and markdown[pos] in "\r\n":
        pos += 1
    gap = re.search(r"\r?\n[ \t]*\r?\n", markdown[pos:])
    end = pos + gap.start() if gap else n
    para = markdown[pos:end]
    if not para.strip() or len(para) > 4000:
        return markdown
    # A subheading immediately following the title is structure, never a
    # byline: e.g. "# Paper title\n\n## Case Study" must still be translated.
    if re.match(r"\s*(?:#{1,6}(?:\s|$)|\||>|[-*+]\s|\d+[.)]\s|\x60{3}|<|\$\$)", para):
        return markdown
    if re.match(r"(?i)\s*(?:abstract|summary|keywords|index terms|received|accepted|"
                r"published|citation|doi|©|copyright)\b", para):
        return markdown
    aff = _AFFILIATION_RE.search(para)
    boundary = aff.start() if aff else len(para)
    # Some publishers flatten the byline and affiliations into one paragraph;
    # the last author's superscript is then immediately followed by a second
    # affiliation superscript, e.g. "$^{1,3,\dagger}$ $^{1}$ Siemens ...".
    double = re.search(
        r"\$\^\{[^}\r\n]+\}\$[ \t]*(?P<aff>\$\^\{[^}\r\n]+\}\$)[ \t]*(?=[A-Z])", para)
    if double:
        boundary = min(boundary, double.start("aff"))
    name_part = para[:boundary]
    span = name_part.rstrip()
    # Require several Latin letters and word-shaped names; an affiliation-only
    # paragraph has an empty name_part and is left for normal translation.
    if len(span) < 5 or len(re.findall(r"[A-Za-zÀ-ÿ]{2,}", span)) < 2:
        return markdown
    if re.search(r"https?://|@|<\w", span):
        return markdown
    plain_names = re.sub(r"\$[^$\n]*\$", " ", span)
    words = re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’.-]+", plain_names)
    capitalized = [w for w in words if w[0].isupper()]
    if len(capitalized) < 2 or len(capitalized) / max(1, len(words)) < 0.6:
        return markdown
    membership = {
        "ieee", "member", "members", "senior", "life", "fellow", "student",
        "graduate", "author", "authors", "corresponding", "editor", "academic",
    }
    particles = {
        "and", "et", "van", "von", "der", "den", "de", "del", "della", "da",
        "di", "du", "la", "le", "el", "al", "bin", "ibn", "dos", "das", "zu", "zur",
    }
    ordinary_lower = [w for w in words if w[0].islower()
                      and w.lower() not in membership | particles]
    if ordinary_lower:
        return markdown
    named = [w for w in capitalized if w.lower().strip(".") not in membership]
    if len(named) < 2:
        return markdown
    has_list_shape = bool(re.search(r"[,，·]|\band\b|\$\^\{|\\mathrm|\\text", span)
                          or re.search(r"\b(?:Member|Fellow|IEEE)\b", span))
    if not has_list_shape and len(words) != 2:
        return markdown
    # Use a private sentinel until after _PROTECTED.sub; an already-formed
    # ⟦B0⟧ would itself be re-stashed as a protected block and never restored.
    marker = f"\ue000B{len(saved)}\ue001"
    saved.append(span)
    trail = name_part[len(span):]
    return markdown[:pos] + marker + trail + para[len(name_part):] + markdown[end:]


_PUBLISHER_METADATA_RE = re.compile(
    r"(?i)^(?:Manuscript\s+(?:received|revised|accepted|published)\b|"
    r"(?:Received|Revised|Accepted|Published)\s+\d{1,2}\s+[A-Z][a-z]+\s+\d{4}\b|"
    r"(?:Date|Dates)\s+of\s+(?:publication|current version)\b|"
    r"This work was supported\b|Paper\s+(?:no\.?|number)\b|"
    r"Digital Object Identifier\b|©|Copyright\b|"
    r"Correspond(?:ence|ing author)\s*:|E-?mails?\s*:|"
    r".*\b(?:is|are)\s+with\s+(?:the\s+)?(?:Department|School|Faculty|Institute|Centre|Center|College)\b)"
)
_SYMBOL_ASSIGNMENT_RE = re.compile(
    r"^\s*%?[A-Za-z][A-Za-z0-9_]*\s*=\s*%?[A-Za-z][A-Za-z0-9_]*\s*[,;]?\s*$")


def _keep_metadata_or_name_line(content, keep_labels=()):
    """Lines intentionally kept verbatim (not translation failures).

    Publisher history/contact/footnote metadata and compact software/proper
    name lists should not spend model retries or raise review notices.
    """
    plain = _MARKER.sub(" ", content or "").strip(" \t*_")
    if not plain:
        return False
    label_text = re.sub(r"\s+", " ", plain).strip().casefold()
    if any(label_text == re.sub(r"\s+", " ", label).strip().casefold() for label in keep_labels):
        return True
    if re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", plain):
        # Contact/author footnote lines (sometimes split from "e-mail:").
        return True
    if _PUBLISHER_METADATA_RE.match(plain):
        return True
    if _SYMBOL_ASSIGNMENT_RE.fullmatch(plain):
        return True
    letters = re.findall(r"[A-Za-z]{2,}", plain)
    # Compact name/software lists such as "MATLAB, GAMS" or an all-caps author
    # line with initials and "AND": no ordinary lowercase prose words.
    if (len(letters) >= 2 and not re.search(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])", plain)
            and re.fullmatch(r"[A-Za-z0-9 .,&()/+-]+", plain)
            and "," in plain):
        return True
    # Only explicit universal brand/acronym labels stay verbatim here.
    # Discipline-owned labels such as "IEEE 123-bus", "DROOP CONTROL" or
    # "ResNet-50" must come from the current profile's keep_labels above.
    if (len(plain) <= 60 and re.fullmatch(r"[A-Za-z0-9()./&+\- ]+", plain)
            and re.search(r"[A-Z]{2,}", plain)):
        if plain.strip(" .").upper() in {"ORCID", "IEEE", "DOI"}:
            return True
    return False


def _translate_body(markdown, cancel, session):
    _check(cancel)
    saved = []
    code_boundaries = set()
    private_markers = set()
    separated_names = set()

    def stash(m):
        kind = "B" if m["block"] else "X"
        saved.append(m.group())
        marker=f"⟦{kind}{len(saved)-1}⟧"
        # Restore the source word boundary in e.g. "MV Oberrhein" after
        # a Chinese translation has removed spaces around the marker.
        if (kind=="X" and re.fullmatch(r"[A-Z][a-zA-Z]{1,11}", m.group())
                and re.match(r"[ \t]+[A-Za-z]",m.string[m.end():m.end()+32])):
            separated_names.add(marker)
        if m["program"]:
            code_boundaries.add(marker)
        if m["inline_code"]:
            private_markers.add(marker)
        return marker

    markdown = _protect_author_bylines(
        markdown, saved, first_page=(getattr(session, "page_number", 1) == 1))
    subject = getattr(session, "discipline", disciplines.DEFAULT)
    electrical = getattr(session, "electrical_rules", True)
    ml_tables = getattr(session, "corrections_enabled", True) and subject in (disciplines.DEFAULT, "computer")
    import glossary as _glossary
    masked = _PROTECTED_BY_SUBJECT[subject].sub(stash, markdown)
    masked = _BYLINE_SENTINEL_RE.sub(lambda m: f"⟦B{m.group(1)}⟧", masked)
    # Run OCR repairs only after code, formulas, HTML, protected labels and
    # author sentinels are opaque placeholders. Preserve original separators.
    masked = _merge_ocr_fragments(masked)
    masked = _fix_ocr_terms(masked)
    # Repair words split by an OCR line-wrap hyphen BEFORE `_BOUNDARY.split`
    # (code/formula spans are already masked as placeholders, which contain no
    # hyphen, so they stay verbatim; a blank line still separates paragraphs).
    masked = _glossary.clean_broken_hyphens(masked)
    pieces = _BOUNDARY.split(masked)
    lines, indexes = [], []
    for i in range(0, len(pieces), 2):
        line = pieces[i]
        # Undo a stray OCR paragraph indent only for standalone prose.
        # Keep nested list continuations and explicit code untouched.
        if (line.startswith(("    ","\t")) and (not i or pieces[i-1] in ("\n","\r\n","\r"))
                and re.fullmatch(r"[ \t]+[A-Za-z]+(?: +[A-Za-z]+){3}[^<>\x60=]*[.!?][ \t]*",line)
                and not re.search(r"(?m)^[ \t]*(?:[-*+•]|\d+[.)])\s", "".join(pieces[max(0,i-4):i]))):
            line=pieces[i]=line.lstrip(" \t")
        content = line[_PREFIX.match(line).end():].rstrip()
        # A connector cut off between a loader name and its argument is
        # unambiguous here. Avoid sending a stranded ", with" as a paragraph.
        if i and pieces[i-1] in code_boundaries and content==", with":
            following=next((s for s in pieces[i+1:i+7] if s.strip()),None)
            if following in code_boundaries:
                pieces[i]=line.replace(content,"，其中",1)
                continue
        # Keep standalone units in table columns verbatim.
        if re.fullmatch(r"(?:[kMGTμµnm]?(?:Wh?|V(?:A|Ar|ar)?h?|A|Hz|Ω|J|F|H|g|m|s)|%|°C|p\.u\.|USD|EUR|CNY)(?:/[a-zA-Z]+)?",content):
            continue
        # Keep standalone pseudocode control-flow closing/branch lines verbatim so small
        # models never collapse consecutive `19: end for` .. `22: end for` lines.
        if _PSEUDOCODE_CONTROL_ONLY.fullmatch(content):
            continue
        # Disambiguate standalone table row/column header `Times` when sibling cells
        # in the same `<tr>` contain timestamp/duration units (e.g. `0s`, `2s`, `58.8s`).
        heading = content.strip("*_")
        if heading.lower() in ("times", "time") and (
                (_is_table_cell(pieces, i, saved) and _row_has_time_units(pieces, i, saved))
                or _markdown_time_header(pieces,i,saved)):
            pieces[i] = line.replace(heading, "时间", 1)
            continue
        if ml_tables and _is_table_cell(pieces, i, saved) and content.casefold() == "assessment accuracy":
            pieces[i] = line.replace(content, "评估精度", 1)
            continue
        if ml_tables and _is_table_cell(pieces, i, saved) and content.casefold() in _ML_KEEP_MODELS and _table_has_ml_context(pieces, i, saved):
            continue
        if _is_table_cell(pieces, i, saved) and (
            content == "Ours" or (ml_tables and content == "Proposed" and _table_has_ml_context(pieces, i, saved))
        ):
            pieces[i] = line.replace(content, "本文方法", 1)
            continue
        # Keep standalone acronyms/single-letter symbols inside HTML table cells verbatim
        # (e.g. `ACF`, `ANN`, `nMAE`, `PSO`, `R`), preventing glossary-table hallucination/merging.
        if _is_table_cell(pieces, i, saved) and _TABLE_ACRONYM.fullmatch(content) and content.upper() not in _ALLCAPS_WORDS:
            continue
        if _keep_metadata_or_name_line(content, getattr(session, "keep_labels", ())):
            continue
        if _glossary.looks_like_reference_entry(_MARKER.sub(" ", content)):
            continue
        if _LETTER.search(_MARKER.sub("", content)):
            lines.append(content)
            indexes.append(i)
    if not lines:
        return _MARKER.sub(lambda m: saved[int(m[0][2:-1])], "".join(pieces))
    cleaned_lines = [_glossary.clean_broken_hyphens(line) for line in lines]
    # Deduplicate repeated short marker-free lines (e.g. duplicate headings like
    # "Abbreviations", repeated axis labels, or repeated table cells) so the model
    # never collapses identical lines and triggers structure-mismatch retries.
    unique_lines, line_map, seen_short = [], [], {}
    for line in cleaned_lines:
        if len(line) <= 120 and not _MARKER.search(line):
            pos = seen_short.get(line)
            if pos is None:
                pos = len(unique_lines)
                seen_short[line] = pos
                unique_lines.append(line)
            line_map.append(pos)
        else:
            line_map.append(len(unique_lines))
            unique_lines.append(line)
    session.prepare(cancel)
    session.saved = saved
    session.private_markers = private_markers
    if session.preview:
        session.preview.saved=saved
    review_mark = len(getattr(session, "last_review_items", ()))
    translated_unique = _batch(unique_lines, session.model, cancel, session)
    # Candidate failures inside retries are only potential review locations.
    # Keep details only for blocks that truly remain untranslated in the final
    # page; a later bounded rescue must not leave a stale "failed" banner item.
    candidate_items = list(getattr(session, "last_review_items", ())[review_mark:])
    if hasattr(session, "last_review_items"):
        del session.last_review_items[review_mark:]
    pending_reasons = {}
    for item in candidate_items:
        pending_reasons.setdefault(item.get("locator", ""), deque()).append(
            item.get("reason") or "译文未通过自动校验，已保留原文。")
    recorded_review_positions = set()

    def record_final_review(pos, raw_source, reason=None):
        if pos in recorded_review_positions:
            return
        recorded_review_positions.add(pos)
        locator = _review_locator(raw_source)
        if reason is None:
            queue = pending_reasons.get(locator)
            reason = queue.popleft() if queue else "译文未通过自动校验，已保留原文。"
        session.last_review_items.append({"reason": reason, "locator": locator})
        if not hasattr(session, "_fallback_texts"):
            session._fallback_texts = []
        session._fallback_texts.append(_MARKER.sub(
            lambda m: session.saved[int(m[0][2:-1])]
            if int(m[0][2:-1]) < len(session.saved) else m[0], raw_source))

    recovered = {}
    for i, raw_source, pos in zip(indexes, lines, line_map, strict=True):
        target = translated_unique[pos]
        if target is None or _large_untranslated_english(target):
            if pos not in recovered:
                was_fallback = target is None
                recovery_mark = len(getattr(session, "last_review_items", ()))
                recovered[pos] = _retry_large_english(raw_source, session.model, cancel, session)
                partial_failures = list(getattr(session, "_last_large_failed", ()) or ())
                session._last_large_failed = []
                if hasattr(session, "last_review_items"):
                    del session.last_review_items[recovery_mark:]
                if recovered[pos] is not None:
                    if partial_failures:
                        # Keep valid sentences translated; only failed sentences
                        # remain retained source and count toward review.
                        added = max(0, len(partial_failures) - (1 if was_fallback else 0))
                        session.review_blocks = getattr(session, "review_blocks", 0) + added
                        for failed_text, failed_reason in partial_failures:
                            restored_failed = _MARKER.sub(
                                lambda m: saved[int(m[0][2:-1])], failed_text)
                            session.last_review_items.append({
                                "reason": failed_reason,
                                "locator": _review_locator(failed_text),
                            })
                            session._fallback_texts.append(restored_failed)
                    elif was_fallback:
                        # Only a block that actually incremented review_blocks may
                        # clear one notice. A rescued English echo was never a
                        # fallback and must not decrement another block's notice.
                        session.review_blocks = max(0, getattr(session, "review_blocks", 0) - 1)
                elif target is not None:
                    # The model returned English prose instead of a translation
                    # and the bounded retry could not rescue it: keep it visible
                    # as "retained original, please review" like any fallback.
                    # Persist the actual source block, not the model's altered
                    # English echo, so the notice is literally true.
                    session.review_blocks = getattr(session, "review_blocks", 0) + 1
                    target = raw_source
            if recovered[pos] is not None:
                target = recovered[pos]
                translated_unique[pos] = target
            elif target is not None and _large_untranslated_english(target):
                # Repeated source lines share `pos`; every occurrence of a
                # failed English echo must persist the untouched source.
                target = raw_source
                record_final_review(pos, raw_source, "译文仍包含大段英文，已保留原文。")
        if target is None:
            # Automatic validation could not guarantee this block. Leave its
            # original text (including every formula/code span) untouched.
            record_final_review(pos, raw_source)
            continue
        if electrical and _is_table_cell(pieces,i,saved):
            cost = re.fullmatch(r"(Power|Energy) cost\s+(⟦X\d+⟧)\s*\((⟦X\d+⟧)\)",raw_source,re.I)
            point = re.fullmatch(r"(⟦X\d+⟧)\s+at\s+(⟦X\d+⟧)\s*=\s*(⟦X\d+⟧)",raw_source)
            if cost:
                unit = saved[int(cost[3][2:-1])]
                if re.fullmatch(r"(?:USD|EUR|CNY)/[kMG]?W",unit) and cost[1].lower()=="power":
                    target=f"单位功率成本 {cost[2]}（{cost[3]}）"
                elif re.fullmatch(r"(?:USD|EUR|CNY)/[kMG]?Wh",unit) and cost[1].lower()=="energy":
                    target=f"单位能量容量成本 {cost[2]}（{cost[3]}）"
            elif point and saved[int(point[2][2:-1])] in ("DoD","SOC","SoC"):
                target=f"{point[1]} 在 {point[2]} = {point[3]} 时"
        pieces[i] = pieces[i].replace(raw_source, target, 1)
    _check(cancel)
    def restore(m):
        span = saved[int(m.group()[2:-1])]
        if m.group() in separated_names and re.match("[A-Za-z]",m.string[m.end():m.end()+1]):
            return span+" "
        # If the model removed the space between two inline equations,
        # do not accidentally form a Markdown display-math delimiter.
        following = _MARKER.match(m.string,m.end())
        if following:
            after = saved[int(following.group()[2:-1])]
            if (span.startswith("$") and span.endswith("$") and not span.startswith("$$") and after.startswith("$")
                    or re.fullmatch(r"[A-Z]+\([\d, ]+\)",span) and re.match("[A-Z]",after)):
                return span+" "
        return span
    return _MARKER.sub(restore, "".join(pieces))


class TranslationSession:
    """Settings are frozen at submission; reference scopes never cross documents."""

    def __init__(self, metrics=None, *, settings=None):
        if settings is None:
            import settings_store
            settings = settings_store.get()
        self.discipline = settings.get("discipline", disciplines.DEFAULT)
        saved = settings.get("profiles", {}).get(self.discipline, {})
        profile = disciplines.profile_values(self.discipline, saved)
        self.base_prompt = profile["prompt"] if "profiles" in settings else settings.get("prompt") or profile["prompt"]
        self.corrections_enabled = profile["enabled"]
        # Per-discipline, UI-editable literal labels and completion rules.
        # Universal publisher metadata/name handling stays in code; these are
        # the subject-owned additions and never bleed into another preset.
        self.keep_labels = disciplines.parse_keep_labels(profile.get("keep_labels", ""))
        self.term_fixes = disciplines.parse_term_fixes(profile.get("term_fixes", ""))
        self.electrical_rules = self.discipline == disciplines.DEFAULT and self.corrections_enabled
        extra_abbrs = ("HV/MV", "MV/LV", "HV/LV") if self.discipline == disciplines.DEFAULT else ()
        self.abbreviations = frozenset(
            ["RMSE", "MAE", *extra_abbrs, *disciplines.PROFILES[self.discipline].abbreviations.split()]
        )
        self._rules = profile["rules"] if self.corrections_enabled else ""
        self.corrections = self._active_rules(self.base_prompt)
        self.prompt = self.base_prompt
        self.skip_references = bool(settings.get("skip_references", True))
        self.metrics = metrics
        self.retry_reason = None
        self.on_preview = None
        self.preview = None
        self.model = None
        # Real page ordinal set by the translation job; direct callers are
        # treated as the first page. Author bylines are only protected on page 1.
        self.page_number = 1
        self.saved = []
        self.private_markers = set()
        self.retries = 0
        self.allow_review = True
        self.review_blocks = 0
        self.leak_retries = 0
        self.word_retries = 0
        self.reserve = PROMPT_RESERVE
        self.last_warnings = []
        self.last_notices = []
        self.last_review_items = []
        self._fallback_texts = []
        self.new_document()

    def _active_rules(self, prompt):
        if not self._rules:
            return ()
        from glossary import parse_prompt_glossary
        return disciplines.parse_rules(self._rules, preset=disciplines.PROFILES[self.discipline].rules,
                                       terms=parse_prompt_glossary(prompt))

    def charge_retry(self, reason):
        if self.retries>=MAX_RETRIES:
            label={"structure":"段落结构","marker":"行内标记","transport":"连接","length":"输出截断","untranslated":"漏译词校验"}
            if reason == "transport":
                raise TranslationError("本机翻译连接中断，请检查引擎后重试。")
            raise _NeedsReview(f"{label.get(reason,'译文')}未通过自动检查，已保留原文。")
        self.retries+=1

    def new_document(self):
        self.in_references = False
        self.fence = None
        if self.prompt != self.base_prompt:
            self.prompt = self.base_prompt
            self.corrections = self._active_rules(self.prompt)
            self.model = None
            self.reserve = PROMPT_RESERVE

    def set_document_glossary(self, pages, *, csv_path=None, pdf_path=None):
        """Inject per-paper Nomenclature/inline/domain glossary merged with custom CSV into prompt."""
        import glossary as _glossary
        addendum = _glossary.build_paper_glossary_block(
            pages, self.base_prompt, csv_path=csv_path, pdf_path=pdf_path, discipline=self.discipline
        )
        new_prompt = self.base_prompt + addendum if addendum else self.base_prompt
        if new_prompt != self.prompt:
            self.prompt = new_prompt
            self.corrections = self._active_rules(self.prompt)
            self.model = None
            self.reserve = PROMPT_RESERVE

    def prepare(self, cancel):
        if self.model is not None:
            return
        model = probe(cancel)
        if self.prompt != SYSTEM_PROMPT:
            self.reserve = max(PROMPT_RESERVE, _token_count(self.prompt, cancel) + 192)
            if CONTEXT - self.reserve < 768:
                raise TranslationError("翻译提示词过长，剩余上下文不足，请缩短提示词再翻译。")
        self.model = model

    def _sections(self, markdown):
        yield from sections(self, markdown)

    def observe(self, markdown):
        """Recover heading state from cached pages or a single page's predecessors."""
        for _ in self._sections(markdown):
            pass

    def translate(self, markdown, cancel):
        _check(cancel)
        import glossary as _glossary
        self.retries = 0
        self.review_blocks = 0
        self.leak_retries = 0
        self.word_retries = 0
        self.last_warnings = []
        self.last_notices = []
        self.last_review_items = []
        output = []
        self.preview = _Preview(self.on_preview) if self.on_preview else None
        scope = _active_session.set(self)
        try:
            for keep, text in self._sections(markdown):
                _check(cancel)
                translated = text if keep else _translate_body(text, cancel, self)
                if not keep:
                    translated = _glossary.finish_translation_terms(translated)
                    warning_text = translated
                    for fallback in getattr(self, "_fallback_texts", ()):
                        if fallback:
                            warning_text = warning_text.replace(fallback, " ")
                    for label in getattr(self, "keep_labels", ()):
                        if label:
                            warning_text = warning_text.replace(label, " ")
                    for w in _glossary.find_untranslated_english_words(warning_text, min_len=3, include_short=True, source=text):
                        if w not in self.last_warnings:
                            self.last_warnings.append(w)
                output.append(translated)
            if self.review_blocks:
                self.last_notices.append(
                    f"有 {self.review_blocks} 处未能通过自动校验，已保留原文，请核对后重译。")
            return "".join(output)
        finally:
            self.preview = None
            self.saved = []
            self.private_markers = set()
            _active_session.reset(scope)


def translate(markdown: str, cancel: threading.Event) -> str:
    """The loopback text-only API uses an independent settings snapshot per call."""
    return TranslationSession().translate(markdown, cancel)
