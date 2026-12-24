"""Large untranslated English blocks are retried and re-validated (offline)."""
from pathlib import Path
import os
import re
import sys
import tempfile
import threading
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
import translate_client as tr

SOURCE = (
    "First, the framework produces credible capacity values because annual dispatch optimisation "
    "is coupled with full-network feasibility checks over 8760 h; on a benchmark that already "
    "starts with ample headroom, such as the MV Oberrhein case, the practical gains are necessarily "
    "modest and should be interpreted with care. This long paragraph continues with additional "
    "discussion of planning outcomes, computational performance, engineering assumptions, and policy "
    "implications so that it is clearly a substantial block of prose rather than a short label, "
    "an abbreviation list, a table row, or a single technical name. The method uses $x$ in its "
    "formulation and the remaining sentences are ordinary English that must be translated into "
    "Chinese by the local model before the page can be considered complete."
)
assert len(SOURCE) > 500
CHINESE = (
    "这是一整段已经完整翻译的中文段落：系统在8760 h的全年调度优化中结合全网络可行性检查，评估了不同场景下的可信容量；"
    "当基准案例本身已经具有充足裕量时，实际提升幅度自然较为有限，应当谨慎解释这些结果。"
    "该段还讨论了规划结果、计算性能、工程假设与政策含义，其中保留⟦X0⟧、⟦X1⟧ Oberrhein与公式⟦X2⟧，"
    "所有句子均完整译出，不再包含大段英文。"
)


def run(mode):
    session = tr.TranslationSession(settings={})
    requests = []

    def request(path, payload, cancel, timeout=90):
        if path == "/v1/models":
            return {"data": [{"id": "test"}]}
        if path == "/tokenize":
            return {"tokens": [1]}
        assert path == "/v1/chat/completions"
        system, user = payload["messages"][0]["content"], payload["messages"][1]["content"]
        retry_note = "entire paragraph" in system
        requests.append((session.retry_reason, retry_note, user))
        if retry_note:
            text = CHINESE if mode in ("salvage", "echo") else user
        elif mode == "salvage":
            # Every normal attempt loses formula multiplicity and cannot be saved.
            text = "错误⟦X0⟧⟦X0⟧"
        else:
            # Model echoes the English source, which passes marker order but stays English.
            text = user
        return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}

    with patch.object(tr, "_request", request):
        out = session.translate(SOURCE, threading.Event())
    return out, session, requests


# 1) Normal validation fails -> fallback would keep English -> fresh retry returns
#    valid Chinese -> placeholders still match -> the block is rescued cleanly.
out, session, requests = run("salvage")
assert "这是一整段已经完整翻译的中文段落" in out, out[:200]
assert "dispatch optimisation" not in out and "⟦" not in out
assert "$x$" in out
assert session.review_blocks == 0, session.review_blocks
assert session.last_notices == [], session.last_notices
assert session.leak_retries == 1, session.leak_retries
assert any(note and reason == "untranslated" for reason, note, _ in requests)

# 2) Model echoes a large English paragraph verbatim; normal validation passes
#    markers, but the final large-English check sends it back and accepts only
#    the revalidated Chinese candidate.
out, session, requests = run("echo")
expected = CHINESE.replace("⟦X0⟧", " h").replace("⟦X1⟧", "MV").replace("⟦X2⟧", "$x$")
assert out.strip() == expected, out
assert session.review_blocks == 0 and session.last_notices == []
assert session.leak_retries == 1
assert sum(1 for _, note, _ in requests if note) == 1

# 3) Retry is bounded and still refuses bad candidates: keeps original English,
#    keeps the non-fatal notice, and never raises a page-level error.
out, session, requests = run("fail")
assert "First, the framework produces credible capacity values" in out
assert "$x$" in out and "⟦" not in out
assert session.last_notices and "保留原文" in session.last_notices[0]
assert 2 <= session.leak_retries <= tr.MAX_LEAK_RETRIES
assert sum(1 for _, note, _ in requests if note) == session.leak_retries

# 3b) Short English sentences and Title Case headings left by a fallback also
#     qualify for a bounded retry, while short abbreviations do not.
assert tr._worth_english_retry("Section 4 examines various techniques for enhancing DER hosting capacity.")
assert tr._worth_english_retry("Hosting Capacity")
assert tr._worth_english_retry("2. Hosting Capacity")
assert not tr._worth_english_retry("MILP")
assert not tr._worth_english_retry("PV and BESS")

# 4) A very large single English line with many markers is split into bounded
#    sentence chunks; each chunk must preserve and revalidate its own markers.
bounds = " ".join(f"Section {i} studies factor $x_{{{i}}}$ under load." for i in range(12))
long_source = ("This long untranslated discussion covers many technical aspects. " + bounds +
               " These sentences together form one large English block that needs translation.")
assert len(long_source) > tr.SALVAGE_MAX_CHARS or len(re.findall(r"\$x_", long_source)) > tr.SALVAGE_MAX_MARKERS

def chunked_run():
    session = tr.TranslationSession(settings={})
    requests = []
    def request(path, payload, cancel, timeout=90):
        if path == "/v1/models":
            return {"data": [{"id": "test"}]}
        if path == "/tokenize":
            return {"tokens": [1]}
        system, user = payload["messages"][0]["content"], payload["messages"][1]["content"]
        note = "entire paragraph" in system
        requests.append((note, user))
        if note:
            # Translate each bounded chunk while preserving its local markers.
            text = user.replace("This long untranslated discussion covers many technical aspects.",
                                "这段长讨论涵盖许多技术方面。")
            text = text.replace("These sentences together form one large English block that needs translation.",
                                "这些句子共同构成一个需要翻译的大段英文。")
            text = re.sub(r"Section (\d+) studies factor (⟦X\d+⟧) under load\.",
                          r"第\1节研究了负荷下的系数\2。", text)
            text = re.sub(r"⟦X", "⟦X", text)
        else:
            # First pass echoes English (valid marker order but untranslated).
            text = user
        return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    with patch.object(tr, "_request", request):
        out = session.translate(long_source, threading.Event())
    return out, session, requests

out, session, requests = chunked_run()
notes = [u for is_note, u in requests if is_note]
assert len(notes) > 1, len(notes)
assert "这段长讨论涵盖许多技术方面" in out and "大段英文" in out, out[:300]
for i in range(12):
    assert f"$x_{{{i}}}$" in out, (i, out[:300])
assert "⟦" not in out and "untranslated discussion" not in out
assert session.last_notices == [] and session.leak_retries == len(notes)
print("ALL LARGE-ENGLISH SALVAGE RETRY CHECKS PASSED")
