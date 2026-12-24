"""Regression checks for the five translation quality risks (offline)."""
from pathlib import Path
import os
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
import paper_sections as ps
import translate_client as tc

# ---------------------------------------------------------------------------
# 1) A wrapped body word "reference." must not enter the bibliography state.
# ---------------------------------------------------------------------------
assert ps._section("reference.") is None
assert ps._section("references.") is None
assert ps._section("## References\n") is True
page = (
    "The spatial allocation follows the annual OPF reference.\n\n"
    "reference.\n\n"
    "## C. Spatial and hourly harmonic behavior\n\n"
    "The displayed day is selected from the annual maximum THD.\n"
)
state = SimpleNamespace(skip_references=True, in_references=False, fence=None)
chunks = list(ps.sections(state, page))
assert not state.in_references, "body word entered bibliography state"
assert chunks and all(not keep for keep, _ in chunks), chunks
assert "Spatial and hourly" in "".join(text for _, text in chunks)
print("PASS wrapped 'reference.' no longer misclassifies following body as bibliography")

# ---------------------------------------------------------------------------
# 2) Salvage formula/numeric markers may not be arbitrarily reordered.
# ---------------------------------------------------------------------------
assert tc._salvage_markers_ok(
    "⟦X0⟧ ⟦X1⟧ ⟦X2⟧", "⟦X2⟧ ⟦X0⟧ ⟦X1⟧", ["DC", "[24]", "HC"])
assert not tc._salvage_markers_ok(
    "efficiency ⟦X0⟧ and gain ⟦X1⟧", "效率⟦X1⟧和增益⟦X0⟧", ["13.46%", "8.02%"])
assert not tc._salvage_markers_ok(
    "formula ⟦X0⟧ and ⟦X1⟧ here", "公式⟦X1⟧和⟦X0⟧在此", ["$x$", "$y$"])
assert not tc._salvage_markers_ok(
    "formula ⟦X0⟧ and ⟦X1⟧ here", "公式⟦X0⟧在此", ["$x$", "$y$"])
# A missing repeated abbreviation is tolerated only when the same value occurs.
assert tc._salvage_markers_ok(
    "allows a ⟦X0⟧ hosting capacity of ⟦X1⟧", "可实现⟦X1⟧承载力", ["PV", "PV"])
assert not tc._salvage_markers_ok(
    "capacity ⟦X0⟧ and efficiency ⟦X1⟧", "效率⟦X1⟧提升", ["13.46%", "8.02%"])
# A fronted instrumental phrase with a decimal value is accepted by its own
# grammatical cues ("by the 24.9/4.16 kV transformer" -> "通过…变压器与…").
saved_unit = ["x"] * 14 + ["MV", " kV"]
assert tc._valid_markers(
    "decoupled from the ⟦X14⟧ GFM candidate buses by the 24.9/4.16 ⟦X15⟧ transformer.",
    "该母线通过24.9/4.16⟦X15⟧变压器与⟦X14⟧ GFM候选母线电气隔离。", saved_unit)
print("PASS salvage allows only safe abbreviation/citation order changes; numbers/formulas stay strict")

# ---------------------------------------------------------------------------
# 3) A severely shortened retry is rejected, leaving the original for review.
# ---------------------------------------------------------------------------
long_source = (
    "The framework evaluates the annual operational hosting capacity by coupling a detailed "
    "network feasibility model with stochastic resource profiles, and it reports how each "
    "control strategy changes voltage, loading, harmonic distortion, and total energy losses."
)
assert not tc._salvage_coverage_ok(long_source, "这是译文。")
assert tc._salvage_coverage_ok(long_source, "该框架通过将详细的网络可行性模型与随机资源曲线相结合，评估全年运行承载力，并报告每种控制策略如何改变电压、负载率、谐波畸变和总能量损耗。" * 2)

short_session = tc.TranslationSession(settings={})
short_session.saved = []
with patch.object(tc, "_translate_raw", return_value=("这是译文。", "stop")):
    assert tc._salvage_call(long_source, 0.25, "fake", threading.Event(), short_session) is None
print("PASS severely shortened salvage candidates are rejected by coverage validation")

# ---------------------------------------------------------------------------
# 4) Rescuing a model's English echo must not clear another block's notice.
# ---------------------------------------------------------------------------
first = "This first block failed validation and must remain available for manual review."
second = (
    "This second paragraph is a long English echo that contains enough ordinary words to "
    "trigger the large English recovery path and should be fully translated by the retry."
)
md = first + "\n\n" + second
session = tc.TranslationSession(settings={})

def fake_batch(lines, model, cancel, session, retry_reason=None):
    assert len(lines) == 2, lines
    session.review_blocks += 1  # first line fell back; second was an English echo
    return [None, lines[1]]

def fake_retry(source, model, cancel, session):
    if source.startswith("This second"):
        return "这一段是对第二段的完整中文重译，内容已经恢复为中文并保留了全部原意。"
    return None

with patch.object(tc, "_batch", fake_batch), patch.object(tc, "_retry_large_english", fake_retry):
    result = tc._translate_body(md, threading.Event(), session)
assert "这一段是对第二段的完整中文重译" in result and first in result, result
assert session.review_blocks == 1, session.review_blocks
print("PASS English-echo rescue never decrements an unrelated fallback notice")

# ---------------------------------------------------------------------------
# 5) OCR merge and author protection stay narrow and preserve page structure.
# ---------------------------------------------------------------------------
not_continuation = (
    "The proposed analysis compares every operating condition and validates the final result using the collected dataset\n\n"
    "meanwhile the next paragraph starts independently with lowercase OCR text."
)
assert tc._merge_ocr_fragments(not_continuation) == not_continuation
real_continuation = (
    "The converters at both voltage levels provide a reliable interconnection between the AC and DC\r\n\r\n"
    "domain. The terminals also allow flexible power re-routing.\r\n\r\n"
    "```python\r\nvalue = 1\r\n\r\nvalue += 1\r\n```\r\n\r\n"
    "plain text after code"
)
merged = tc._merge_ocr_fragments(real_continuation)
assert "between the AC and DC domain." in merged
assert "value = 1\r\n\r\nvalue += 1" in merged and "plain text after code" in merged

saved = []
prose = "# Results\n\nThis Study Presents A Complete Analysis Of The Data.\n\nMore body text."
assert tc._protect_author_bylines(prose, saved) == prose and saved == []
saved = []
author_page = ("# A Paper Title\n\nAlice Smith, Member, IEEE, Bob Jones, Fellow, IEEE\n\n"
               "Abstract—Body text follows here.")
assert "Alice Smith, Member, IEEE" not in tc._protect_author_bylines(author_page, saved)
assert saved == ["Alice Smith, Member, IEEE, Bob Jones, Fellow, IEEE"], saved
saved = []
assert tc._protect_author_bylines("# A Title\n\nAlice Smith\n\nBody.", saved, first_page=False) == "# A Title\n\nAlice Smith\n\nBody."
assert saved == []
print("PASS OCR merge and first-page author protection avoid body misclassification")
print("ALL FIVE-RISK REGRESSION CHECKS PASSED")
