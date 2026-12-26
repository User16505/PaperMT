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
    # Warm-retry anti-collision guards: even when secondary/quadratic/binary is
    # present in the source, an unmotivated frequency count ('二次' for '两次')
    # or currency amount ('二元') must still be rejected.
    ("In the secondary distribution network, the switching test ⟦X0⟧ was performed.",
     "在二次配电网中，开关测试 ⟦X0⟧ 执行了二次。"),
    ("For the secondary winding ⟦X0⟧, the tap adjustment ⟦X1⟧ was performed.",
     "对于次级绕组 ⟦X0⟧，分接调整 ⟦X1⟧ 执行了二次。"),
    ("For the secondary winding ⟦X0⟧, the protection test was conducted.",
     "对于次级绕组 ⟦X0⟧，进行了二次保护试验。"),
    ("In the secondary substation, the device was tested three times.",
     "在次级变电站中，该装置进行了二次测试。"),
    ("In quadratic programming, the solver converged.",
     "在二次规划中，求解器重复了二次迭代。"),
    ("In the secondary distribution network, the operation ⟦X0⟧ is performed twice.",
     "在二次配电网中，开关操作 ⟦X0⟧ 在两次故障后执行了二次。"),
    ("The binary decision model reduces electricity price.",
     "该布尔决策模型使电价降低了二元。"),
    ("The binary variable ⟦X0⟧ minimizes operating cost.",
     "该布尔变量 ⟦X0⟧ 节省了二元成本。"),
    ("The distribution network operates normally.",
     "该二次配电网正常运行。"),
    ("The siting flag ⟦X0⟧ indicates converter placement.",
     "二元标记 ⟦X0⟧ 表示换流器位置。"),
    # Pure source-anchored enforcement: old unconditional compounds without any
    # matching English root or acronym in source must now be rejected.
    ("The model uses mathematical optimization.", "该模型采用二次规划。"),
    ("The system adopts optimal control and constraints.", "系统采用二次控制与二次约束。"),
    ("The framework optimizes parameters and cathode design.", "该框架使用二元变量和三元材料。"),
    ("The model adopts classification.", "该模型采用二分类。"),
    # Non-'四元' senses of quaternary ('季铵', '四级结构', '第四纪') and non-'二次'
    # senses of secondary ('次要目标') must not unlock '四元' / '二次'.
    ("Quaternary ammonium salts are used as catalysts.", "采用四元铵盐作为催化剂。"),
    ("Quaternary ammonium salts reduce operating cost.", "季铵盐使运行成本降低了四元。"),
    ("The protein exhibits a quaternary structure.", "该蛋白呈现四元结构。"),
    ("During the Quaternary, sea levels changed.", "在第四纪期间，价格降低了四元。"),
    ("The secondary objective is cost reduction, while the filter suppresses noise.",
     "次要目标是降低成本，而二次滤波器抑制噪声。"),
    ("The secondary winding is grounded. The filter suppresses harmonics.",
     "次级绕组接地。二次滤波器抑制谐波。"),
    # Round-2 review: semicolon clauses, ', and' compound clauses, and merged
    # comma sentences must never leak a root's budget across clauses (whether
    # 'secondary' was rendered as '次级' or omitted altogether).
    ("The secondary winding is grounded; the filter suppresses harmonics.",
     "次级绕组接地；二次滤波器抑制谐波。"),
    ("The secondary winding is grounded; the filter suppresses harmonics.",
     "绕组接地；二次滤波器抑制谐波。"),
    ("The secondary winding is grounded, and the filter suppresses harmonics.",
     "次级绕组接地，二次滤波器抑制谐波。"),
    ("The secondary winding is grounded, and the filter suppresses harmonics.",
     "绕组接地，二次滤波器抑制谐波。"),
    ("The secondary winding is grounded, and filters suppress harmonics.",
     "绕组接地，二次滤波器抑制谐波。"),
    ("The secondary winding is grounded, while harmonic filters suppress noise.",
     "绕组接地，而二次滤波器抑制噪声。"),
    ("Although the secondary winding is grounded, filters suppress harmonics.",
     "虽然绕组接地，但二次滤波器抑制谐波。"),
    ("The secondary winding is grounded. The filter suppresses harmonics.",
     "次级绕组接地，二次滤波器抑制谐波。"),
    ("The secondary winding is grounded. The filter suppresses harmonics.",
     "绕组接地，二次滤波器抑制谐波。"),
    ("The secondary winding is grounded. The filter suppresses harmonics.",
     "绕组接地并且二次滤波器抑制谐波。"),
    # Round-2 review: strict acronym scope (QPSK/BPSK grant 0 '四元'/'二元';
    # MIQCP has only 1 Q and cannot authorize 2 '二次'; QP cannot authorize '二次滤波器').
    ("The model uses QPSK modulation.", "该模型采用四元数调制。"),
    ("The model uses BPSK modulation.", "该模型使用二元交叉熵作为调制。"),
    ("The model is solved as an MIQCP.", "该模型作为混合整数二次约束二次规划求解。"),
    ("The subproblem is solved as a QP, and the filter suppresses noise.",
     "该子问题按凸问题求解，二次滤波器抑制噪声。"),
    ("The battery pack uses NMC cells.", "电池包采用三元多项式。"),
    # Acronyms are kept verbatim by default and can expand to many concepts;
    # they grant no numeric-lexical budget of their own.
    ("The subproblem is solved as a QCQP.", "该子问题作为二次约束二次规划求解。"),
    ("The model is solved as an MIQCP.", "该模型作为混合整数二次约束规划求解。"),
    ("The battery pack uses NMC811 cells.", "该电池包采用三元锂电芯。"),
    ("The controller solves an MIQP and an LQR problem.",
     "控制器求解混合整数二次规划与线性二次型调节器问题。"),
    ("The controller is designed by LQG.", "控制器采用线性二次高斯控制。"),
    # Round-3 review: non-numeric synonyms ('双变量', '双模', '二值') consume or
    # scope their own root budget and must not lend budget to an invented term;
    # 'quadratic' vs 'secondary' enforce distinct semantic head families; and
    # unpunctuated multi-clause collapses without conjunctions fail closed.
    ("The model uses bivariate regression.", "模型采用双变量回归，并引入二元变量。"),
    ("The filter is a dual-mode filter.", "该滤波器是双模滤波器，并额外使用二元约束。"),
    ("The model uses binary variables.", "模型采用二值变量，并额外使用二元约束。"),
    ("The filter suppresses harmonics and reduces quadratic loss.",
     "滤波器抑制谐波并降低二次滤波器。"),
    ("The quadratic loss is minimized by the controller.", "二次回路抑制噪声。"),
    ("The quadratic error is bounded.", "二次测量系统有效。"),
    ("The quadratic cost is optimized.", "二次设备正常运行。"),
    ("The quadratic penalty is bounded.", "二次系统保持稳定。"),
    ("The quadratic loss is bounded.", "二次控制器已完成整定。"),
    ("The quadratic loss is minimized by the controller.", "二次控制器使损失最小。"),
    ("The secondary winding reduces loss.", "绕组满足二次规划约束。"),
    ("The secondary winding is grounded. The filter suppresses harmonics.",
     "绕组接地二次滤波器抑制谐波。"),
    ("In the secondary winding, sampling was repeated.",
     "在次级绕组中，共计二次采样。"),
]:
    assert not tc._numeric_values_ok(source, target, ["$S_1$", "$T_1$"]), (source, target)
for source, target in [
    ("The model uses quadratic programming.", "该模型采用二次规划。"),
    ("The quadratic filter is used for nonlinear systems.", "二次滤波器用于非线性系统。"),
    ("The quadratic low-pass filter suppresses noise.", "二次低通滤波器抑制噪声。"),
    ("The linear quadratic state-feedback controller is tuned.", "整定线性二次状态反馈控制器。"),
    ("The quadratic performance index is minimized.", "最小化二次性能指标。"),
    ("The linear quadratic Gaussian controller is designed by standard methods.",
     "采用标准方法设计线性二次高斯控制器。"),
    ("The linear quadratic Gaussian control law is derived.", "推导线性二次高斯控制律。"),
    ("The linear quadratic optimal controller is tuned.", "整定线性二次最优控制器。"),
    ("The linear quadratic regulator minimizes the cost.", "线性二次调节器使成本最小。"),
    ("The linear quadratic controller is tuned.", "整定线性二次控制器。"),
    ("The subproblem is solved as a QCQP.", "该子问题作为 QCQP 求解。"),
    ("The controller solves an MIQP and an LQR problem.", "控制器求解 MIQP 与 LQR 问题。"),
    ("The secondary winding is grounded. Quadratic losses are minimized by the controller.",
     "二次绕组接地而二次损失由控制器最小化。"),
    ("The secondary winding is grounded. Quadratic losses are minimized by the controller.",
     "二次绕组接地且二次损失由控制器最小化。"),
    ("The model uses bivariate regression.", "模型采用双变量回归。"),
    ("The model uses bivariate regression.", "模型采用二元回归。"),
    ("The filter is a dual-mode filter.", "该滤波器是双模滤波器。"),
    ("The model uses binary variables.", "模型采用二值变量。"),
    ("The link uses QPSK and BPSK modulation.", "链路采用四相相移键控与二进制相移键控调制。"),
    ("This is a convex quadratic constraint and quadratic programming model.", "这是一个凸二次约束二次规划模型。"),
    ("The converter adopts modular control.", "变流器采用三相模块化控制。"),
    ("It converged within five minutes.", "它在五分钟内收敛。"),
    ("The experiment was repeated three times.", "该实验重复了三次。"),
    ("The three-phase inverter operates normally.", "该三相逆变器正常运行。"),
    ("The model is binary and the network is two-dimensional.", "该模型为二进制，网络为二维。"),
    ("It is a binary variable.", "这是一个二元变量。"),
    ("The formulation introduces binary variables.", "该模型引入了二元变量。"),
    ("It uses a ternary lithium battery.", "它采用三元锂电池。"),
    ("It is a one-variable quadratic equation.", "它是一元二次方程。"),
    ("The unit provides primary frequency regulation.", "该机组提供一次调频。"),
    ("The converter suppresses the third harmonic.", "变流器抑制三次谐波。"),
    # Real Electrical Engineering & power-system optimization terms anchored by source roots:
    ("Hybrid AC/DC Secondary Distribution Systems With Enhanced Hosting Capacity",
     "具备增强承载能力的混合 AC/DC 二次配电网系统"),
    ("The converter is connected to the secondary winding of the LFT in the secondary distribution substation.",
     "换流器接入英国二次配电变电站内 LFT 的二次绕组。"),
    ("In the secondary distribution network, the switching operation ⟦X0⟧ is performed twice.",
     "在二次配电网中，开关操作 ⟦X0⟧ 执行两次。"),
    ("These are convex quadratic/⟦X0⟧-representable inequalities with a quadratic penalty and quadratic capacity constraints.",
     "这些均为带二次惩罚机制与二次容量约束的凸二次/⟦X0⟧-可表示不等式。"),
    ("The binary ⟦X0⟧ and binary siting variables ⟦X1⟧ act as a binary indicator.",
     "二元 ⟦X0⟧ 与二元选址变量 ⟦X1⟧ 作为二元指示标记。"),
    ("Insufficient damping occurs in a duality fashion, showing the *duality* between inverters.",
     "阻尼不足以二元方式出现，体现了逆变器之间的*二元*关系。"),
    # Review items 1-6 + Round-2 coordination ('&', 'as well as', '/', 5+ items):
    ("The attitude is represented by a quaternion.", "姿态用四元数表示。"),
    ("Rotations are parameterized by unit quaternions.", "旋转由单位四元数参数化。"),
    ("The device adopts a quaternary alloy.", "该器件采用四元合金。"),
    ("The model adopts binary classification.", "该模型采用二分类。"),
    ("The solver applies bisection search on a bipartite graph.", "求解器在二分图上采用二分搜索。"),
    ("The meter records secondary current and voltage.", "仪表记录二次电流和二次电压。"),
    ("The meter records secondary voltage & current.", "仪表记录二次电压与二次电流。"),
    ("The meter records secondary voltage &amp; current.", "仪表记录二次电压与二次电流。"),
    ("The meter records secondary voltage as well as current.", "仪表记录二次电压以及二次电流。"),
    ("The meter records secondary current/voltage.", "仪表记录二次电流/二次电压。"),
    ("We minimize quadratic loss/error.", "我们最小化二次损失/二次误差。"),
    ("We evaluate quadratic loss, error, approximation, penalty and regularizer.",
     "我们评估二次损失、二次误差、二次近似、二次惩罚和二次正则化。"),
    ("The filter suppresses harmonics in the secondary distribution network.",
     "在二次配电网中，滤波器抑制谐波。"),
    ("In quadratic programming, the secondary winding is grounded.",
     "在二次规划中，次级绕组接地。"),
    ("Measurements include secondary winding, current and voltage.", "测量包括二次绕组、二次电流和二次电压。"),
    ("Measurements include secondary winding, reactive current, and bus voltage.",
     "测量包括二次绕组、二次无功电流和二次母线电压。"),
    ("We minimize quadratic loss and error.", "我们最小化二次损失和二次误差。"),
    ("The formulation contains binary variables and constraints.", "该模型包含二元变量和二元约束。"),
    ("The secondary measurement system monitors secondary disturbance, secondary fault and secondary sampling.",
     "二次测量系统监测二次扰动、二次故障与二次采样。"),
    ("Transformer secondaries are delta-connected and error quadratics are bounded.",
     "变压器二次绕组采用三角形接法，且二次误差有界。"),
    ("Cubic spline interpolation and tertiary frequency control are enabled.",
     "启用了三次样条插值与三次调频。"),
]:
    assert tc._numeric_values_ok(source, target, ["SOC", "$x_{i,k}$"]), (source, target)
print("PASS Chinese quantities five minutes/five times/three layers/yuan are enforced with named technical exceptions")

# ---------------------------------------------------------------------------
# P1.5 HTML entities, hyphenated technical labels and joined EN standard nos.
# ---------------------------------------------------------------------------
assert tc._review_locator("PSO &amp;") == "PSO &"
assert tc._review_locator("RMS&lt; CCTref") == "RMS< CCTref"
assert tc._unchanged_technical_label("PSO &", "PSO &")
assert tc._unchanged_technical_label("RMS< CCTref", "RMS< CCTref")
assert tc._unchanged_technical_label("VSI (FVSI, L-index)", "VSI (FVSI, L-index)")
assert tc._unchanged_technical_label("VD (pu)", "VD (pu)")
assert tc._unchanged_technical_label("SNR (dB)", "SNR (dB)")
assert not tc._unchanged_technical_label("Voltage (pu)", "Voltage (pu)")
assert not tc._unchanged_technical_label("Good.", "Good.")
assert not tc._unchanged_technical_label("This is English prose.", "This is English prose.")
assert tc._short_coverage_ok("MHC of PVG/⟦X0⟧", "PVG的MHC/⟦X0⟧")
assert tc._salvage_coverage_ok("**D. Impact of SOPs on the MHC of PVG**", "**D. SOPs 对 PVG MHC 的影响**")
assert not tc._salvage_coverage_ok("**D. Impact of SOPs on the MHC of PVG**", "**D. Impact of SOPs on the MHC of PVG**")
assert tc._join_translated_trail("从母线流向节点的无功功率。", "; ") == "从母线流向节点的无功功率；"
# Page 3 marker-fronting + co-sentence abbreviation reorder + ordinal/bus cleanup:
p3_saved = [
    "$P_{c,k,t}$", "$k$", "EV", "$m$", "$t$",
    "$SOC_{k,t}$", "SOC", "$k$", "EV", "$t$",
    "$SOC_{\\mathrm{exp}}$", "SOC", "EVs",
]
p3_src = (
    "where ⟦X0⟧ is the charging power of the ⟦X1⟧-th ⟦X2⟧ of type ⟦X3⟧ at time ⟦X4⟧; "
    "⟦X5⟧ is the ⟦X6⟧ of the ⟦X7⟧-th ⟦X8⟧ of type I at time ⟦X9⟧; "
    "⟦X10⟧ is the expected value of ⟦X11⟧ when ⟦X12⟧ plug out from the power distribution network."
)
p3_tgt = (
    "其中，⟦X0⟧ 为时间 ⟦X4⟧ 时类型 ⟦X3⟧ 的 ⟦X1⟧-th ⟦X2⟧ 的充电功率；"
    "⟦X5⟧ 为时间 ⟦X9⟧ 时类型 I 的 ⟦X7⟧-th ⟦X8⟧ 的 ⟦X6⟧；"
    "⟦X10⟧ 为 ⟦X12⟧ 从配电网拔出时的 ⟦X11⟧ 期望值。"
)
assert tc._valid_markers(p3_src, p3_tgt, p3_saved)
# Even if an abbreviation pair reorders without a `when` cue in the same sentence,
# validly fronted math pairs in earlier semicolon clauses must not veto salvage.
p3_src_abbr = p3_src.replace("expected value of ⟦X11⟧ when ⟦X12⟧ plug out", "expected value for ⟦X11⟧ — ⟦X12⟧")
p3_tgt_abbr = p3_tgt.replace("为 ⟦X12⟧ 从配电网拔出时的 ⟦X11⟧ 期望值", "为 ⟦X12⟧ — ⟦X11⟧ 期望值")
assert tc._salvage_markers_ok(p3_src_abbr, p3_tgt_abbr, p3_saved)
# Unmotivated math-vs-math swaps must still be rejected by both validators.
bad_math_swap = p3_tgt.replace("其中，⟦X0⟧ 为时间 ⟦X4⟧", "其中，⟦X4⟧ 为时间 ⟦X0⟧")
assert not tc._valid_markers(p3_src, bad_math_swap, p3_saved)
assert not tc._salvage_markers_ok(p3_src, bad_math_swap, p3_saved)
assert tc._unsafe_for_shard_repair("power ⟦X0⟧ of the ⟦X1⟧-th ⟦X2⟧ at time ⟦X3⟧")
assert not tc._unsafe_for_shard_repair("The voltage is ⟦X0⟧ and the current is ⟦X1⟧.")
import glossary as _gl_check
assert _gl_check.normalize_zh_ordinals("类型 III 的 ⟦X1⟧-th ⟦X2⟧ 的放电功率；⟦X0⟧ 为 ⟦X1⟧-th ⟦X2⟧ 在接入时的初始 SOC。") == (
    "类型 III 的第 ⟦X1⟧ 个 ⟦X2⟧ 的放电功率；⟦X0⟧ 为第 ⟦X1⟧ 个 ⟦X2⟧ 在接入时的初始 SOC。"
)
assert _gl_check.normalize_zh_ordinals("类型 III 的 $k$-th EV 的放电功率。") == "类型 III 的第 $k$ 个 EV 的放电功率。"
assert _gl_check.normalize_zh_ordinals("前句中文。\n\nThe $k$-th EV is connected to bus 5.") == (
    "前句中文。\n\nThe $k$-th EV is connected to bus 5."
)
assert _gl_check.refine_translation(
    "active power flowing from bus ⟦X0⟧ to bus ⟦X1⟧ at bus ⟦X0⟧",
    "在 i ⟦X0⟧ 母线处从 i ⟦X0⟧ 母线流向 i ⟦X1⟧ 母线的有功功率",
    ["$i$", "$j$"],
) == "在 ⟦X0⟧ 母线处从 ⟦X0⟧ 母线流向 ⟦X1⟧ 母线的有功功率"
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
ui_js = (WEB / "static" / "app.js").read_text("utf-8")
assert "const needsRender=pane!=='preview'||!paper.childElementCount;" in js
assert "if(!paper.childElementCount||editor.value)await render()" not in js
assert "active?.empty?'本页译文已全部合并到第 ':'本页部分译文已合并到第 '" in js
assert ".paper-block,.paper>div" in js
assert "const phraseHit=(text,part)=>{" in js
assert "const captions=blocks.filter(captionBlock);" in js
assert "variants.push(replacement.replace(' ','').replace('$1',match[1]));" in js
assert "a.revision>1?(zhView?'翻译用时 ':'识别用时 ')" in ui_js
assert "pane==='code'?'已保存':label+duration(a.seconds||0)" in ui_js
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

# ---------------------------------------------------------------------------
# Engineering follow-ups: symmetric cross-page normalization, single-page
# reparse scope, per-page _fallback_texts reset, <pre> preview safety,
# continuous clean=true HTML export, and malformed config resilience.
# ---------------------------------------------------------------------------
# 1) Cross-page continuation where pulled sentence underwent math/refeq normalization.
with lib.db() as c:
    c.execute("INSERT INTO docs(id,name,kind,size,pages,created,status) VALUES('JOIN_NORM','jn.pdf','pdf',1,2,0,'done')")
    c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('JOIN_NORM',1,'The voltage offset is given in',1,0)")
    c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('JOIN_NORM',2,'Eq. refeq:post_v where $x&#x27;_d$ and $\\post$ apply. Second sentence.',1,0)")

seen_pages = []
def echo_zh(self_sess, md_in, cancel_ev):
    seen_pages.append(md_in)
    return "已译：" + md_in

with patch.object(tc.TranslationSession, "translate", echo_zh):
    tr.start(token="JOIN_NORM")
    tr._job.thread.join(5)
assert tr._job.status == "done" and tr._job.done == 2, (tr._job.status, tr._job.error)
assert len(seen_pages) == 2
assert "Eq. (post_v)" in seen_pages[0] and "$x'_d$" in seen_pages[0] and r"\mathrm{post}" in seen_pages[0]
assert seen_pages[1] == "Second sentence.", seen_pages

# 2) Reparse copy queues number=None so both the replacement page and any
#    remaining uncached pages complete instead of freezing a partial document.
with lib.db() as c:
    c.execute("INSERT INTO docs(id,name,kind,size,pages,created,status) VALUES('PART_PDF','part.pdf','pdf',10,10,0,'cancelled')")
    for pg in (1, 2, 3):
        c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('PART_PDF',?,?,1,0)", (pg, f"Page {pg}."))
(lib.LIB / "PART_PDF").mkdir(parents=True, exist_ok=True)
(lib.LIB / "PART_PDF" / "original.pdf").write_bytes((WEB / "PaperMT-Sample.pdf").read_bytes())

enqueued = []
with (patch.object(app, "reparse_copy", return_value={"id": "PART_COPY", "name": "part-重新解析.pdf", "kind": "pdf", "pages": 10, "done": 2, "status": "ready", "error": ""}),
      patch.object(app.work, "enqueue", side_effect=lambda tok, *, stats=None, number=None: enqueued.append((tok, number))),
      patch.object(tr, "start", return_value={"id": "j1", "status": "running", "ids": ["PART_COPY"]})):
    app.translate(app.TranslateTarget(token="PART_PDF", number=2, reparse=True))
assert enqueued == [("PART_COPY", None)], enqueued

# 3) _fallback_texts resets between pages and respects word boundaries.
multi_sess = tc.TranslationSession(settings={})
def fake_p1(text, cancel, current):
    current._fallback_texts.append("load")
    current.review_blocks = 1
    current.last_review_items.append({"reason": "r", "locator": "load"})
    return "load\n\n系统发生 overloaded 现象。"
def fake_p2(text, cancel, current):
    return "该逆变器在峰值 load 下运行。"
with patch.object(tc, "_translate_body", side_effect=fake_p1):
    multi_sess.translate("load\n\nThe system is overloaded.", threading.Event())
assert "overloaded" in multi_sess.last_warnings and "load" not in multi_sess.last_warnings, multi_sess.last_warnings
with patch.object(tc, "_translate_body", side_effect=fake_p2):
    multi_sess.translate("The inverter operates under peak load.", threading.Event())
assert "load" in multi_sess.last_warnings, multi_sess.last_warnings

# 4) Malformed disk profile strings fall back cleanly instead of throwing 500.
bad_sess = tc.TranslationSession(settings={
    "discipline": "electrical",
    "profiles": {"electrical": {"keep_labels": "Bad.*Label", "term_fixes": "broken_line", "rules": "broken_rule", "enabled": True}},
})
assert bad_sess.keep_labels == ds.parse_keep_labels(ds.PROFILES["electrical"].keep_labels)
assert bad_sess.term_fixes == ds.parse_term_fixes(ds.PROFILES["electrical"].term_fixes)

# 5) <pre> blocks in render.js bypass md.renderInline; clean=true omits "---" page breaks.
render_js = (WEB / "static" / "render.js").read_text("utf-8")
assert r"if (/^\s*<pre(?=[>\s])/i.test(raw)) return raw;" in render_js
from fastapi.testclient import TestClient
with TestClient(app.app, base_url="http://127.0.0.1:8918") as http_client:
    raw_md = http_client.get("/api/docs/JOIN_NORM/markdown?version=zh").text
    clean_md = http_client.get("/api/docs/JOIN_NORM/markdown?version=zh&clean=true").text
assert "\n\n---\n\n" in raw_md and "\n\n---\n\n" not in clean_md
print("PASS symmetric cross-page normalization, single-page reparse scope, _fallback_texts reset, <pre> safety and config resilience")

print("ALL POST-AUDIT P0/P1/P2 REGRESSION CHECKS PASSED")
TMP.cleanup()
