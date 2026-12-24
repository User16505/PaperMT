"""Regression checks for the six validation/persistence risks (offline)."""
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
import translate_client as tc

# ---------------------------------------------------------------------------
# 1) Ordinary digits outside protected markers must survive translation.
# ---------------------------------------------------------------------------
assert tc._numeric_values_ok("The gain is 12.5 points for 1,200 devices.", "增益为12.5点，涉及1200台设备。", [])
assert not tc._numeric_values_ok("The gain is 12.5 points for 1,200 devices.", "增益为13.5点，涉及1200台设备。", [])
assert not tc._numeric_values_ok("The measured efficiency is 18.75%.", "测得效率为19.75%。", [])
assert tc._numeric_values_ok("The measured efficiency is 18.75%.", "测得效率为18.75%。", [])
assert tc._numeric_values_ok("A 3-phase feeder with 18 units.", "三相馈线，共18台。", [])
assert not tc._numeric_values_ok("A 3-phase feeder with 18 units.", "三相馈线，共17台。", [])
assert tc._numeric_values_ok("1) First step uses 25 units.", "第一步使用25台。", [])
assert tc._numeric_values_ok("CO2 and PV2 data cover 10 MW.", "CO2和PV2数据覆盖10 MW。", [])
assert tc._numeric_values_ok("Sales exceeded 17 million units and 1.5 billion yuan.", "销量超过1700万辆，金额超过15亿元。", [])
assert not tc._numeric_values_ok("Sales exceeded 17 million units.", "销量超过1800万辆。", [])
assert not tc._numeric_values_ok("The final efficiency is 42.", "最终效率为43。", [])
assert tc._numeric_values_ok("The final efficiency is 42.", "最终效率为42。", [])
assert tc._numeric_values_ok("It reaches the 50th harmonic order at 12.47kV.", "达到第50阶谐波，电压为12.47kV。", [])
assert not tc._numeric_values_ok("It reaches the 50th harmonic order at 12.47kV.", "达到第60阶谐波，电压为12.47kV。", [])
assert not tc._numeric_values_ok("The tolerance is -1.5 mm.", "公差为+1.5 mm。", [])
assert tc._numeric_values_ok("The measured values span 10.5 to 150.0 rad/s.", "测量值范围为10.5至150.0 rad/s。", [])
assert tc._numeric_values_ok("The 1990s and 2020s are discussed.", "讨论了20世纪90年代和21世纪20年代。", [])
# Scientific notation: Unicode minus, evaluated decimals, caret/braces and
# superscript exponents all normalize to the same numeric value.
assert tc._numeric_values_ok("The value is -1.25e−6 A.", "该值为-1.25e−6 A。", [])
assert tc._numeric_values_ok("The value is 1.25e-3 A.", "该值为0.00125 A。", [])
assert not tc._numeric_values_ok("The value is 1.25e-3 A.", "该值为1.25e-2 A。", [])
assert tc._numeric_values_ok("The rate is 1.5 × 10^{-3} s^-1.", "速率为0.0015 s^-1。", [])
assert tc._numeric_values_ok("The rate is 1.5 × 10⁻³.", "速率为0.0015。", [])
assert not tc._numeric_values_ok("The rate is 1.5 × 10⁻³.", "速率为0.015。", [])
assert tc._numeric_values_ok("The power is 2.5e+3 W.", "功率为2500 W。", [])
assert not tc._numeric_values_ok("The power is 2.5e+3 W.", "功率为2.5e+2 W。", [])
# A standalone power of ten has coefficient one, not ten.
assert tc._numeric_values_ok("The rate is 10^-3 s-1.", "速率为0.001 s-1。", [])
assert tc._numeric_values_ok("The rate is 10^3.", "速率为1000。", [])
assert not tc._numeric_values_ok("The rate is 10^3.", "速率为10000。", [])
# Ordinary multiplication / matrix dimensions are not scientific notation.
assert tc._numeric_values_ok("The matrix has 2 x 10 size.", "矩阵大小为2×10。", [])
assert tc._numeric_values_ok("The matrix has 4 × 6 elements.", "矩阵有4×6个元素。", [])
assert tc._numeric_values_ok("The area is 2 × 10 × 3 units.", "面积为2×10×3个单位。", [])
assert tc._numeric_values_ok("The sum is 2 × 10 + 3.", "和为2×10+3。", [])
assert not tc._numeric_values_ok("The sum is 2 × 10 + 3.", "和为23。", [])
# English compound number words are parsed as whole values, not split parts.
assert tc._numeric_values_ok("There are twenty-five units.", "共有25台。", [])
assert tc._numeric_values_ok("There are thirty-seven units.", "共有37台。", [])
assert not tc._numeric_values_ok("There are twenty-five units.", "共有37台。", [])
assert tc._numeric_values_ok("One hundred and twenty-three samples were used.", "使用了123个样本。", [])
assert not tc._numeric_values_ok("One hundred and twenty-three samples were used.", "使用了124个样本。", [])
assert tc._numeric_values_ok("Two thousand three hundred and forty-five units.", "共有2345台。", [])
assert tc._numeric_values_ok("The first and second cases.", "第1和第2种情况。", [])
assert tc._numeric_values_ok("The twenty-first experiment.", "第21次实验。", [])
# Figure/table numbers glued to the label or dot are still real numbers.
assert tc._numeric_values_ok("The results are shown in Fig.3.", "结果如图3所示。", [])
assert tc._numeric_values_ok("The results are shown in Figure3.", "结果如图3所示。", [])
assert tc._numeric_values_ok("The results are shown in Fig.3 for 6 cases.", "结果如图3所示，涵盖6种情况。", [])
assert not tc._numeric_values_ok("The results are shown in Fig.3 for 6 cases.", "结果如图3所示，涵盖7种情况。", [])
# ASCII x matrix dimensions must not be folded as scientific notation, even
# when the translation normalizes x to × or carries matrix context.
assert tc._numeric_values_ok("The matrix size is 3 x 10^2.", "矩阵尺寸为3 x 10^2。", [])
assert tc._numeric_values_ok("The matrix size is 3 x 10^2.", "矩阵尺寸为3×10^2。", [])
assert not tc._numeric_values_ok("The matrix size is 3 x 10^2.", "矩阵尺寸为300。", [])
assert tc._numeric_values_ok("The matrix has 2x10 dimensions.", "矩阵尺寸为2x10。", [])
# Explicit lower/upper labels and ordered ranges cannot trade endpoints.
bounds_en = "The lower limit is 0.95 p.u. and the upper limit is 1.05 p.u."
assert tc._numeric_values_ok(bounds_en, "下限为0.95 p.u.，上限为1.05 p.u。", [])
assert not tc._numeric_values_ok(bounds_en, "下限为1.05 p.u.，上限为0.95 p.u。", [])
range_en = "The voltage ranges from 0.95 to 1.05 p.u."
assert tc._numeric_values_ok(range_en, "电压范围为0.95至1.05 p.u。", [])
assert not tc._numeric_values_ok(range_en, "电压范围为1.05至0.95 p.u。", [])
assert not tc._numeric_values_ok("A range between 0.95 and 1.05 p.u.", "1.05和0.95 p.u之间。", [])
# Normal paraphrases/ranges stay accepted even without literal 下限/上限 labels.
assert tc._numeric_values_ok(bounds_en, "电压应保持在0.95至1.05之间。", [])
assert not tc._numeric_values_ok(bounds_en, "电压应保持在1.05至0.95之间。", [])
# Invented additional numbers are rejected; date/number-word spellouts are not.
assert not tc._numeric_values_ok("The efficiency is 42%.", "效率为42%，其中测试了5组。", [])
assert tc._numeric_values_ok("It was completed in April 2025.", "该工作于2025年4月完成。", [])
assert tc._numeric_values_ok("The work took five days in 2025.", "该工作于2025年耗时5天。", [])
assert not tc._numeric_values_ok("The work took five days in 2025.", "该工作于2025年耗时9天。", [])
# A Chinese comma separates clauses/items; it is not an ASCII thousands comma.
assert tc._numeric_values_ok("The sample counts were 100, 200, and 300 units.", "样本数量分别为100，200和300个单位。", [])
assert not tc._numeric_values_ok("The sample counts were 100, 200, and 300 units.", "样本数量分别为100，999和300个单位。", [])
assert tc._numeric_values_ok("The measured values were 12, 345, and 678.", "测量值分别为12，345和678。", [])
assert tc._numeric_values_ok("中国，123个样本", "中国，123个样本", [])
# Direction of numeric change must not be flipped while values stay identical.
assert tc._numeric_values_ok("The efficiency increased from 80% to 90%.", "效率从80%提高到90%。", [])
assert not tc._numeric_values_ok("The efficiency increased from 80% to 90%.", "效率从80%下降到90%。", [])
assert tc._numeric_values_ok("The cost decreased from 90% to 80%.", "成本从90%降至80%。", [])
assert not tc._numeric_values_ok("The cost decreased from 90% to 80%.", "成本从90%升至80%。", [])
assert tc._numeric_values_ok("The demand grew by 25% after the upgrade.", "升级后需求增长了25%。", [])
assert not tc._numeric_values_ok("The demand grew by 25% after the upgrade.", "升级后需求下降了25%。", [])
assert tc._numeric_values_ok("Losses were reduced by 15%.", "损耗降低了15%。", [])
assert not tc._numeric_values_ok("Losses were reduced by 15%.", "损耗提高了15%。", [])
assert tc._numeric_values_ok("The time was shortened by 30%.", "时间缩短了30%。", [])
assert not tc._numeric_values_ok("The time was shortened by 30%.", "时间增加了30%。", [])
assert tc._numeric_values_ok("The output rose from 10 to 20.", "产量从10增至20。", [])
assert not tc._numeric_values_ok("The output rose from 10 to 20.", "产量从10降至20。", [])
mixed_direction = "The cost increased by 20%, while emissions decreased by 15%."
assert tc._numeric_values_ok(mixed_direction, "成本增加20%，而排放减少15%。", [])
assert not tc._numeric_values_ok(mixed_direction, "成本减少20%，而排放增加15%。", [])
assert not tc._numeric_values_ok(mixed_direction, "成本增加20%，而排放增加15%。", [])
assert not tc._numeric_values_ok("The cost fell by 20% to $10.", "成本上升了20%，达到10美元。", [])
assert tc._numeric_values_ok("Voltage is ⟦X0⟧ at ⟦X1⟧.", "电压为⟦X1⟧，位于⟦X0⟧。", ["12.5 kV", "20.1 km"])

# Normal validation: a Chinese reply with a changed number must fall back to
# the actual source and leave a review notice.
src_bad = "The gain is 12.5 points across 20 modules."
sess = tc.TranslationSession(settings={})
sess.model = "fake"
with patch.object(tc, "_translate_raw", return_value=("增益为13.5点，共20个模块。", "stop")):
    out = sess.translate(src_bad, threading.Event())
assert out == src_bad, out
assert sess.review_blocks == 1 and sess.last_notices, (sess.review_blocks, sess.last_notices)

# First-pass translation: a tiny Chinese summary must not replace a long source.
src_summary = (
    "The proposed operational planning framework evaluates annual hosting capacity by coupling "
    "detailed network feasibility constraints with stochastic renewable generation and demand "
    "profiles, and it reports voltage, thermal loading, harmonic distortion and energy losses."
)
sess2 = tc.TranslationSession(settings={})
sess2.model = "fake"
with patch.object(tc, "_translate_raw", return_value=("这是译文。", "stop")):
    out = sess2.translate(src_summary, threading.Event())
assert out == src_summary, out[:200]
assert sess2.review_blocks >= 1 and sess2.last_notices, (sess2.review_blocks, sess2.last_notices)

# Same first pass: a complete-looking non-Chinese response (Latin/French or
# Japanese/Korean script) is not accepted as a Chinese translation.
assert not tc._salvage_coverage_ok(src_summary, "This is a short English-only summary of the method.")
assert not tc._salvage_coverage_ok(
    src_summary, "本方法评估网络约束并报告电压结果これは日本語の要約であり中国語ではありません")
assert not tc._salvage_coverage_ok(
    src_summary, "본 방법은 네트워크 제약을 평가하고 전압 결과를 보고합니다")
for non_chinese in (
    "This is a short English-only summary of the proposed planning framework.",
    "Ceci est un court résumé français de la méthode proposée pour le réseau.",
):
    sess3 = tc.TranslationSession(settings={})
    sess3.model = "fake"
    with patch.object(tc, "_translate_raw", return_value=(non_chinese, "stop")):
        out = sess3.translate(src_summary, threading.Event())
    assert out == src_summary, out[:200]
    assert sess3.review_blocks >= 1 and sess3.last_notices

# Short sentences cannot be replaced by "OK", punctuation-only ellipses, etc.
for short_src in ("The results are significant.", "It works."):
    for placeholder in ("OK", "OK。", "……", "..."):
        short_sess = tc.TranslationSession(settings={})
        short_sess.model = "fake"
        with patch.object(tc, "_translate_raw", return_value=(placeholder, "stop")):
            out = short_sess.translate(short_src, threading.Event())
        assert out == short_src, (short_src, placeholder, out)
        assert short_sess.review_blocks >= 1 and short_sess.last_notices
for short_src, good in (("The results are significant.", "结果显著。"), ("It works.", "运行正常。")):
    short_sess = tc.TranslationSession(settings={})
    short_sess.model = "fake"
    with patch.object(tc, "_translate_raw", return_value=(good, "stop")):
        out = short_sess.translate(short_src, threading.Event())
    assert out == good and not short_sess.last_notices, (out, short_sess.last_notices)
# Short text without terminal punctuation follows the same rule; unchanged
# title-like labels remain allowed.
for plain_short in ("Voltage stability analysis", "Power flow calculation"):
    for placeholder in ("OK", "……", "..."):
        plain_sess = tc.TranslationSession(settings={})
        plain_sess.model = "fake"
        with patch.object(tc, "_translate_raw", return_value=(placeholder, "stop")):
            out = plain_sess.translate(plain_short, threading.Event())
        assert out == plain_short, (plain_short, placeholder, out)
        assert plain_sess.review_blocks >= 1 and plain_sess.last_notices
plain_sess = tc.TranslationSession(settings={})
plain_sess.model = "fake"
with patch.object(tc, "_translate_raw", return_value=("电压稳定性分析", "stop")):
    out = plain_sess.translate("Voltage stability analysis", threading.Event())
assert out == "电压稳定性分析" and not plain_sess.last_notices, (out, plain_sess.last_notices)

# Salvage path: a longer complete Chinese candidate with one changed number
# is rejected even when its markers and length are otherwise plausible.
long_num = (
    "The proposed planning framework evaluates five representative scenarios over 8760 h and "
    "reports the annual energy savings together with the voltage and loading improvements."
)
tampered = (
    "所提出的规划框架评估了五个代表性场景，在8760 h内运行，并报告年度节能情况以及电压和负载率的改善；"
    "同时比较了不同运行策略、设备容量与网络约束对最终结果的影响，内容完整、句子连贯，但把原文的8760改成了另一个数。"
).replace("8760", "9999")
assert tc._salvage_coverage_ok(long_num, tampered)
assert not tc._numeric_values_ok(long_num, tampered, [])
with patch.object(tc, "_translate_raw", return_value=(tampered, "stop")):
    assert tc._salvage_call(long_num, 0.25, "fake", threading.Event(), sess) is None
print("PASS ordinary numbers are validated in normal and salvage paths")

# ---------------------------------------------------------------------------
# 2) A notice claiming original text was retained must actually save source.
# ---------------------------------------------------------------------------
original = (
    "The original paragraph explains that the measured efficiency remains forty percent "
    "across all tested modules during steady-state operation and should be reviewed manually."
)
altered_echo = (
    "The rewritten paragraph claims that the measured efficiency reaches ninety percent "
    "across all tested modules during steady-state operation and should be reviewed manually."
)
session = tc.TranslationSession(settings={})

def echo_batch(lines, model, cancel, session, retry_reason=None):
    return [altered_echo]  # non-fallback English output, but altered from the source

with patch.object(tc, "_batch", echo_batch), patch.object(tc, "_retry_large_english", return_value=None):
    saved_out = tc._translate_body(original, threading.Event(), session)
assert saved_out == original and altered_echo not in saved_out, saved_out
assert session.review_blocks == 1
print("PASS retained-original notice persists the actual source, not an altered echo")

# ---------------------------------------------------------------------------
# 3) Abbreviations may not trade places across sentence boundaries.
# ---------------------------------------------------------------------------
assert not tc._salvage_markers_ok(
    "First sentence reports ⟦X0⟧. Second sentence reports ⟦X1⟧.",
    "第一句报告⟦X1⟧。第二句报告⟦X0⟧。", ["HC", "PV"])
# Even when two English sentences are merged into one Chinese sentence, the
# markers belonging to each original sentence must stay in their own block.
assert not tc._salvage_markers_ok(
    "First sentence reports ⟦X0⟧. Second sentence reports ⟦X1⟧.",
    "第一句与第二句合并后分别报告了⟦X1⟧和⟦X0⟧。", ["HC", "PV"])
assert tc._salvage_markers_ok(
    "The same sentence reports ⟦X0⟧ and ⟦X1⟧ together.",
    "同一句同时报告⟦X1⟧和⟦X0⟧。", ["HC", "PV"])
print("PASS abbreviation/citation order fallback is limited to the same sentence")

# ---------------------------------------------------------------------------
# 4) OCR repairs run on masked prose only; code, formulas and titles survive.
# ---------------------------------------------------------------------------
code_source = (
    "# Solving the mater problem in code\n\n"
    "The mater problem is solved by the proposed method in plain prose.\n\n"
    "```python\nnote = 'mater problem'\nprint(note)\n```\n\n"
    "Inline `mater problem` and formula $\\text{mater problem}$ stay verbatim.\n\n"
    "$$\n\\text{mater problem} = 1\n$$\n"
)
seen = []
def identity_batch(lines, model, cancel, session, retry_reason=None):
    seen.extend(lines)
    return list(lines)

session = tc.TranslationSession(settings={})
with patch.object(tc, "_batch", identity_batch), patch.object(tc, "_retry_large_english", return_value=None):
    out = tc._translate_body(code_source, threading.Event(), session)
assert "# Solving the mater problem in code" in out
assert "note = 'mater problem'" in out and "Inline `mater problem`" in out
assert "$\\text{mater problem}$" in out and "\\text{mater problem} = 1" in out
assert any("The master problem is solved" in line for line in seen), seen
assert not any("Solving the master problem" in line for line in seen), seen
assert tc._fix_ocr_terms("# mater problem\n| mater problem |\nThe mater problem.\n") == \
    "# mater problem\n| mater problem |\nThe master problem.\n"
# Masked block markers are never joined into neighbouring prose.
block_text = (
    "The long preceding paragraph supplies several ordinary words and ends before the ⟦B0⟧\n\n"
    "lowercase continuation from the document."
)
assert tc._merge_ocr_fragments(block_text) == block_text
saved_byline = []
case_page = "# Paper Title\n\n## Case Study\n\nThis section evaluates the proposed controller.\n"
assert tc._protect_author_bylines(case_page, saved_byline) == case_page and saved_byline == []
case_seen = []
def case_batch(lines, model, cancel, session, retry_reason=None):
    case_seen.extend(lines)
    return list(lines)
session = tc.TranslationSession(settings={})
with patch.object(tc, "_batch", case_batch), patch.object(tc, "_retry_large_english", return_value=None):
    tc._translate_body(case_page, threading.Event(), session)
assert any("Case Study" in line for line in case_seen) and any("Paper Title" in line for line in case_seen), case_seen
print("PASS masking-first OCR repair protects code, formulas, tables and headings")

# ---------------------------------------------------------------------------
# 5) Rescue budgets are moderately larger but still finite.
# ---------------------------------------------------------------------------
assert tc.MAX_LEAK_RETRIES == 40 and tc.MAX_WORD_RETRIES == 16
print("PASS salvage and word-repair budgets raised moderately")

# ---------------------------------------------------------------------------
# 6) Manual editing keeps pending notices and re-evaluates warnings.
# ---------------------------------------------------------------------------
import library as lib
import translations as trs
lib.init()
trs.init()
with lib.db() as c:
    c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('ED','edit.pdf',1,'done','pdf')")
    c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('ED',1,?,1,1)",
              ("The configuration and acquisition must be checked.",))
    c.execute("INSERT INTO translations(doc,number,source_revision,revision,md,seconds) VALUES('ED',1,1,1,?,1)",
              ("配置 configuration 与 acquisition 需要检查。",))
    c.execute("INSERT INTO translation_notes VALUES('ED',1,?)", (json.dumps({
        "warnings": ["configuration", "acquisition"],
        "notices": ["有 1 处未能通过自动校验，已保留原文，请核对后重译。"],
    }, ensure_ascii=False),))

assert trs.save("ED", 1, 1, "配置 configuration 与采集需要检查。") == {"revision": 2}
got = trs.fetch("ED", 1)
assert got["warnings"] == ["configuration"], got
assert got["notices"] == ["有 1 处未能通过自动校验，已保留原文，请核对后重译。"], got
assert trs.save("ED", 1, 2, "配置与采集需要检查。") == {"revision": 3}
got = trs.fetch("ED", 1)
assert got.get("warnings", []) == [], got
assert got["notices"] == ["有 1 处未能通过自动校验，已保留原文，请核对后重译。"], got
# The endpoint returns the persisted notes with the new revision, and the
# frontend applies them instead of optimistically blanking the review banner.
app_source = (WEB / "app.py").read_text("utf-8")
js_source = (WEB / "static" / "app.js").read_text("utf-8")
assert '"notices": notes.get("notices", [])' in app_source
assert "a.warnings=[];a.notices=[]" not in js_source
assert "if('warnings' in response)" in js_source
print("PASS manual edits preserve pending notices and only refresh warning state")
print("ALL SIX-RISK REGRESSION CHECKS PASSED")
