"""Regressions for the post-audit P0/P1/P2 report.

Covers protected term-fix safety, independent-table merging, fronting/salvage
fallbacks, Chinese quantity blind spots, short technical labels, manual-edit
note refresh, preview rerender and the small-shard return-to-formula rule.
"""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
os.environ["PAPERMT_LLAMA_DIR"] = str(Path(TMP.name) / "llama")

import app
import disciplines as ds
import glossary as gl
import layout_postprocess as lp
import library as lib
import settings_store as prefs
import task_stats
import translate_client as tc
import translations as tr

lib.init()
tr.init()
task_stats.init()

# ---------------------------------------------------------------------------
# P0.1 term fixes: boundaries, no cascade, source gated, never after restore.
# ---------------------------------------------------------------------------
elec = ds.parse_term_fixes(ds.PROFILES["electrical"].term_fixes)
assert ds.apply_term_fixes("The drooping rotor recovered.", "drooping 转子已恢复。", elec) == "drooping 转子已恢复。"
assert ds.apply_term_fixes("The rotor droop gain.", "转子 droop 增益。", elec) == "转子下垂增益。"
custom = ds.parse_term_fixes("slack bus | 平衡 | 平衡节点\ndroop | droop | 下垂")
assert ds.apply_term_fixes("Improve slack bus voltage.", "改善平衡节点电压。", custom) == "改善平衡节点电压。"
assert ds.apply_term_fixes("Improve slack bus voltage.", "改善平衡母线电压。", custom) == "改善平衡节点母线电压。"
# A source trigger is mandatory; unrelated Chinese containing the wrong literal
# must not be rewritten as a brand name.
assert ds.apply_term_fixes("The voltage is in amperes and volts.", "以安培和伏特为单位。", elec) == "以安培和伏特为单位。"
assert gl.refine_translation("The voltage is in amperes and volts.", "以安培和伏特为单位。",
                             [], electrical=False, term_fixes=elec) == "以安培和伏特为单位。"
# Term fixes run while formulas/code/images are still placeholders. A complete
# page after restoration must never be scanned again.
protected = ("公式 $k_{\\mathrm{droop}}$ 和 $V_{\\mathrm{slack}}$，代码 `droop_control(slack_bus=0)`，"
             "参考文献 [27] 讨论 inertial and droop responses 与 silicon-carbide-based devices，"
             "图片 data:image/png;base64,ZG9vcHNsYWNrZHJvb3A=，正常文字“以安培和伏特为单位”。")
assert gl.finish_translation_terms(protected, elec) == protected
assert gl.finish_translation_terms("如 Refs. [21] 所述。", elec) == "如 参考文献[21] 所述。"
src = "The droop gain is denoted by the formula."
raw = "其中 ⟦X0⟧ 是 droop 增益对应的 ⟦X1⟧。"
saved = [r"$k_{\mathrm{droop}}$", r"$V_{\mathrm{slack}}$"]
refined = gl.refine_translation(src, raw, saved, electrical=False, term_fixes=elec)
assert refined == "其中 ⟦X0⟧ 是下垂增益对应的 ⟦X1⟧。"
restored = tc._MARKER.sub(lambda m: saved[int(m.group()[2:-1])], refined)
assert r"$k_{\mathrm{droop}}$" in restored and r"$V_{\mathrm{slack}}$" in restored
print("PASS protected term fixes are source-gated, bounded, non-cascading and never touch restored content")

# ---------------------------------------------------------------------------
# P0.2 only 2-column symbol tables split by a category label may be merged.
# ---------------------------------------------------------------------------
def table2(x):
    return f"<table><tr><td>{x}A</td><td>{x}B</td></tr></table>"

def table3(x):
    return f"<table><tr><td>{x}A</td><td>{x}B</td><td>{x}C</td></tr></table>"

def labeled(table, label):
    return f"{table}\n\n<div style=\"text-align: center;\">{label}</div>"

for caption in ("Table 4 Summary of constraints.", "TABLE III Performance comparisons.",
                "Fig. 7 Convergence curves.", "Case 1: baseline configuration."):
    original = labeled(table2("a"), caption) + "\n\n" + table2("b")
    normalized = lp.normalize_front_matter_layout(original)
    assert normalized.count("<table") == 2 and normalized.count("<thead") <= original.count("<thead")
    assert "colspan=\"2\"" not in normalized
# Different column counts never splice, even with a short generic label.
for original in (labeled(table2("a"), "Results") + "\n\n" + table3("b"),
                 labeled(table3("a"), "Results") + "\n\n" + table2("b")):
    out = lp.normalize_front_matter_layout(original)
    assert out.count("<table") == 2 and "colspan=\"2\"" not in out
# A genuine three-part nomenclature continuation keeps merging all parts.
parts = [table2("sets"), table2("params"), table2("vars"), table2("notes")]
original = parts[0] + "\n\n"
for label, part in zip(("Sets", "Parameters", "Variables"), parts[1:]):
    original += f"<div style=\"text-align: center;\">{label}</div>\n\n{part}\n\n"
out = lp.normalize_front_matter_layout(original)
assert out.count("<table") == 1 and out.count("</table>") == 1
assert all(x in out for x in ("Sets", "Parameters", "Variables", "setsA", "paramsA", "varsA", "notesA"))
print("PASS only genuine multi-part two-column symbol tables are gathered; independent data tables stay separate")

# ---------------------------------------------------------------------------
# P1.3 during/期间 fronting, sentence-level partial rescue and warning de-dupe.
# ---------------------------------------------------------------------------
assert tc._valid_markers(
    "A converter able to sustain ⟦X0⟧ during ⟦X1⟧ delivers kinetic energy.",
    "能够在⟦X1⟧期间维持⟦X0⟧的变流器可提供动能。", [r"$P$", r"$\tau$"])
assert "during" in tc._SRC_MODIFIER.pattern and "throughout" in tc._SRC_MODIFIER.pattern
assert "期间" in tc._TGT_COND_MID.pattern and "维持" in tc._TGT_MOD_MID.pattern

fake = SimpleNamespace(saved=[], leak_retries=0, retries=0)

def fake_salvage(text, trail, model, cancel, session, depth=0):
    if "Second" in text:
        return None
    if "First" in text:
        return "第一句已有可靠译文。" + trail
    if "Third" in text:
        return "第三句已有可靠译文。" + trail
    return None

with patch.object(tc, "_salvage_recursive", side_effect=fake_salvage):
    mixed = tc._retry_large_english("First sentence is clear. Second sentence is difficult. Third sentence is clear.",
                                    None, None, fake)
assert mixed is not None and "第一句已有可靠译文" in mixed and "第三句已有可靠译文" in mixed
assert "Second sentence is difficult." in mixed and "第二句" not in mixed
assert len(fake._last_large_failed) == 1 and "Second sentence is difficult." in fake._last_large_failed[0][0]

# A transient single-sentence failure is retried alone and can recover, so a
# previously partial fallback no longer leaves the last sentence in English.
retry_counts = Counter()
def flaky_salvage(text, trail, model, cancel, session, depth=0):
    if "First" in text and "Second" in text:
        return None
    if "First" in text:
        return "第一句已经翻译。" + trail
    if "Second" in text:
        retry_counts["second"] += 1
        if retry_counts["second"] < 3:
            return None
        return "第二句经单独重试也已翻译。" + trail
    return None

with patch.object(tc, "_salvage_recursive", side_effect=flaky_salvage):
    recovered_sentence = tc._retry_large_english("First sentence is clear. Second sentence is stubborn.",
                                                  None, None, fake)
assert recovered_sentence is not None and "第二句经单独重试也已翻译" in recovered_sentence
assert "Second sentence is stubborn." not in recovered_sentence and not fake._last_large_failed
assert retry_counts["second"] == 3

session = tc.TranslationSession(settings={})
def fake_body(text, cancel, current):
    fallback = "where is the retained original sentence"
    current._fallback_texts.append(fallback)
    current.last_review_items.append({"reason": "保留原文", "locator": fallback})
    current.review_blocks = 1
    return "这是已经翻好的中文。 " + fallback

with patch.object(tc, "_translate_body", side_effect=fake_body):
    out = session.translate("A sufficiently long English paragraph is here.", threading.Event())
assert "where is the retained original sentence" in out
assert session.review_blocks == 1 and len(session.last_notices) == 1
assert session.last_warnings == [], session.last_warnings
print("PASS during/期间 fronting, sentence-level partial recovery and exclusion of retained blocks from leak warnings")

# ---------------------------------------------------------------------------
# P1.4 restored strict Chinese measure words with explicit lexical exceptions.
# ---------------------------------------------------------------------------
for source, target in [
    ("The optimization converged quickly.", "该优化在五分钟内快速收敛。"),
    ("The experiment was repeated.", "该实验重复进行了五次。"),
    ("The experiment was repeated twice.", "该实验重复进行了五次。"),
    ("The single-phase inverter operates normally.", "该三相逆变器正常运行。"),
    ("The device was tested three times.", "该装置进行了五次测试。"),
]:
    assert not tc._numeric_values_ok(source, target, []), (source, target)
for source, target in [
    ("The model uses quadratic programming.", "该模型采用二次规划。"),
    ("This is a convex quadratic constraint and quadratic programming model.", "这是一个凸二次约束二次规划模型。"),
    ("The converter adopts modular control.", "变流器采用三相模块化控制。"),
    ("It converged within five minutes.", "它在五分钟内收敛。"),
    ("The experiment was repeated three times.", "该实验重复了三次。"),
    ("The three-phase inverter operates normally.", "该三相逆变器正常运行。"),
    ("The model is binary and the network is two-dimensional.", "该模型为二进制，网络为二维。"),
]:
    assert tc._numeric_values_ok(source, target, []), (source, target)
print("PASS Chinese quantities five minutes/five times/three layers/yuan are enforced with named technical exceptions")

# ---------------------------------------------------------------------------
# P1.5 HTML entities, hyphenated technical labels and joined EN standard nos.
# ---------------------------------------------------------------------------
assert tc._review_locator("PSO &amp;") == "PSO &"
assert tc._review_locator("RMS&lt; CCTref") == "RMS< CCTref"
assert tc._unchanged_technical_label("PSO &", "PSO &")
assert tc._unchanged_technical_label("RMS< CCTref", "RMS< CCTref")
assert tc._unchanged_technical_label("VSI (FVSI, L-index)", "VSI (FVSI, L-index)")
assert not tc._unchanged_technical_label("Good.", "Good.")
assert not tc._unchanged_technical_label("This is English prose.", "This is English prose.")
assert tc._numeric_values_ok("The prototype complies with EN 50,549.", "该样机符合EN50549。", [])
assert not tc._numeric_values_ok("The prototype complies with EN 50,549.", "该样机符合EN50550。", [])
print("PASS HTML entities decode, technical short labels remain valid and EN 50,549 agrees with EN50549")

# ---------------------------------------------------------------------------
# P1.6 manual save refreshes warnings with discipline keep_labels and clears
# obsolete retained-original review items.
# ---------------------------------------------------------------------------
with lib.db() as c:
    for token in ("AUDIT_NOTICE", "AUDIT_OPEN", "AUDIT_LABELS"):
        c.execute("INSERT INTO docs(id,name,kind,size,pages,created,status,elapsed,active,error,sample) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (token, token + ".pdf", "pdf", 1, 1, 0, "done", 0, 1, None, 0))
        c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES(?,?,?,?,?)",
                  (token, 1, "Source placeholder. Top-5 accuracy.", 1, 0))
    c.execute("INSERT INTO translations VALUES('AUDIT_NOTICE',1,1,1,?,1)", ("The converter must sustain power during transient conditions.",))
    c.execute("INSERT INTO translation_disciplines VALUES('AUDIT_NOTICE',1,'electrical')")
    c.execute("INSERT INTO translation_notes VALUES('AUDIT_NOTICE',1,?)", (json.dumps({
        "warnings": ["must", "sustain"], "notices": ["有 1 处未能通过自动校验，已保留原文，请核对后重译。"],
        "review_items": [{"reason": "保留原文", "locator": "The converter must sustain power during transient conditions."}]}, ensure_ascii=False),))
    c.execute("INSERT INTO translations VALUES('AUDIT_OPEN',1,1,1,?,1)", ("The converter must sustain power during transient conditions.",))
    c.execute("INSERT INTO translation_disciplines VALUES('AUDIT_OPEN',1,'electrical')")
    c.execute("INSERT INTO translation_notes VALUES('AUDIT_OPEN',1,?)", (json.dumps({
        "warnings": [], "notices": ["有 1 处未能通过自动校验，已保留原文，请核对后重译。"],
        "review_items": [{"reason": "保留原文", "locator": "The converter must sustain power during transient conditions."}]}, ensure_ascii=False),))
    c.execute("INSERT INTO translations VALUES('AUDIT_LABELS',1,1,1,?,1)", ("模型采用Top-5 accuracy指标。",))
    c.execute("INSERT INTO translation_disciplines VALUES('AUDIT_LABELS',1,'computer')")

tr.save("AUDIT_NOTICE", 1, 1, "转换器必须在暂态期间维持功率。")
with lib.db() as c:
    assert c.execute("SELECT notes FROM translation_notes WHERE doc='AUDIT_NOTICE'").fetchone() is None
tr.save("AUDIT_OPEN", 1, 1, "The converter must sustain power during transient conditions。")
with lib.db() as c:
    surviving = json.loads(c.execute("SELECT notes FROM translation_notes WHERE doc='AUDIT_OPEN'").fetchone()[0])
    assert len(surviving["review_items"]) == 1 and len(surviving["notices"]) == 1
tr.save("AUDIT_LABELS", 1, 1, "模型采用Top-5 accuracy指标。")
with lib.db() as c:
    assert c.execute("SELECT notes FROM translation_notes WHERE doc='AUDIT_LABELS'").fetchone() is None
print("PASS manual saves remove translated review notices and apply the page discipline's keep_labels to warnings")

# ---------------------------------------------------------------------------
# P2.7/P2.8 UI contract and Q: small-shard rescue still returns to formulas.
# ---------------------------------------------------------------------------
js = (WEB / "static" / "translation.js").read_text("utf-8")
assert "const needsRender=pane!=='preview'||!paper.childElementCount;" in js
assert "if(!paper.childElementCount||editor.value)await render()" not in js
assert "active?.empty?'本页译文已全部合并到第 ':'本页部分译文已合并到第 '" in js
py = (WEB / "translate_client.py").read_text("utf-8")
assert "max_indiv = min(5, max(0, remaining - 1)) if len(natural) >= 4 else min(6, remaining)" in py
assert "if 1 < len(natural) <= max_indiv:" in py
assert "Tier 5: Controlled warm resampling on the intact paragraph" in py
# Runtime proof: seven tiny markerless prose shards exceed max_indiv. Only the
# packed call may run; the separate shard path must refuse and let Tier5 retry
# the intact formula-bearing paragraph.
shard_source = "one ⟦X0⟧ two ⟦X1⟧ three ⟦X2⟧ four ⟦X3⟧ five ⟦X4⟧ six ⟦X5⟧ seven"
shard_session = SimpleNamespace(saved=["$a$", "$b$", "$c$", "$d$", "$e$", "$f$"], retries=0)
with patch.object(tc, "_translate_raw", return_value=(None, "stop")) as fake_model:
    try:
        tc._shard_repair(shard_source, None, None, shard_session)
    except tc._NeedsReview as exc:
        assert "合并补译" in str(exc)
    else:
        raise AssertionError("too many tiny shards should fall back to Tier5")
    assert fake_model.call_count == 1
print("PASS preview does not rerun MathJax, fully absorbed wording is distinct, and too-many tiny shards return to intact-formula retry")
print("ALL POST-AUDIT P0/P1/P2 REGRESSION CHECKS PASSED")
TMP.cleanup()
