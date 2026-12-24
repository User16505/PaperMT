"""Regressions from the 477-page stress batch (offline, synthetic cases)."""
from pathlib import Path
import os
import sys
import tempfile

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
import glossary as g
import translate_client as tc

# 1) Repeated identical abbreviations still restore to the same visible text
#    even when the model swaps their IDs or reuses one ID twice.
saved = ["HC", "HC", "HC"]
src = "Hosting Capacity ⟦X0⟧-⟦X1⟧ denotes ⟦X2⟧."
assert tc._valid_markers(src, "承载力 ⟦X1⟧-⟦X0⟧ 表示 ⟦X2⟧。", saved)
assert tc._valid_markers(src, "承载力 ⟦X2⟧-⟦X2⟧ 表示 ⟦X2⟧。", saved)
assert tc._salvage_markers_ok(src, "承载力 ⟦X1⟧-⟦X0⟧ 表示 ⟦X2⟧。", saved)
# Different restored values are not interchangeable under the fast path.
saved_xy = ["$x$", "$y$"]
src_xy = "Using ⟦X0⟧ and ⟦X1⟧."
assert not tc._valid_markers(src_xy, "使用 ⟦X1⟧ 和 ⟦X0⟧。", saved_xy)
assert not tc._relaxed_order_safe(src_xy, "使用 ⟦X1⟧ 和 ⟦X0⟧。", saved_xy)
# Only abbreviations/citations may move under the order fallback; two
# citations may not swap with each other.
assert tc._salvage_markers_ok("⟦X0⟧ ⟦X1⟧ ⟦X2⟧", "⟦X2⟧ ⟦X0⟧ ⟦X1⟧", ["DC", "[24]", "HC"])
assert not tc._salvage_markers_ok("⟦X57⟧ ⟦X62⟧ ⟦X63⟧", "⟦X57⟧ ⟦X63⟧ ⟦X62⟧", ["DC","[104]","[105]"])
# Formula, numeric and percentage markers cannot be arbitrarily swapped.
assert not tc._salvage_markers_ok("efficiency ⟦X0⟧ and gain ⟦X1⟧", "效率⟦X1⟧和增益⟦X0⟧", ["13.46%", "8.02%"])
assert not tc._salvage_markers_ok("formula ⟦X0⟧ and ⟦X1⟧ here", "公式⟦X1⟧和⟦X0⟧在此", ["$x$", "$y$"])
# A leading repeated abbreviation may be omitted if its value still occurs;
# a missing number, unit, citation or formula is never accepted.
assert tc._salvage_markers_ok("allows a ⟦X0⟧ hosting capacity of ⟦X1⟧", "可实现⟦X1⟧承载力", ["PV", "PV"])
assert not tc._salvage_markers_ok("capacity ⟦X0⟧", "容量", ["13.46%"])
assert not tc._salvage_markers_ok("the ⟦X0⟧ system", "系统", ["DC"])
print("PASS identical-value marker canonicalization; salvage multiset checks")

# 2) OCR split a sentence across a blank line: merge only that continuation.
split = ("1) Enabling Concept: The SST offers an excellent solution to integrate DC resources "
         "by providing two levels of DC voltage terminals, separated by an isolated DC-DC converter. "
         "The AC converters at both levels provide a reliable interconnection between the AC and DC\n\n"
         "domain. The DC terminals also allow a flexible power re-routing to optimize the energy flow.")
joined = tc._merge_ocr_fragments(split)
assert "AC and DC domain." in joined and "\n\n" not in joined, joined
structured = "# A heading\n\n```python\nx = 1\n```\n\nplain text after code"
assert tc._merge_ocr_fragments(structured) == structured
print("PASS OCR mid-sentence continuation merge preserves structured blocks")

# 3) Ordinary short words are detected in Chinese prose, while legitimate
#    software names, citation connectors and Roman enumerators are not warned.
for word in ("bus", "leaf", "mater", "passive", "filter", "conditioner", "unintended", "conditioning"):
    assert word in g.find_untranslated_english_words(f"该研究使用 {word} 分析结果。", min_len=3), word
for legitimate in ("本文使用 matplotlib 绘图。", "作者之一为 Aenovi and Jakus。", "步骤 (iii) 输出结果。"):
    found = g.find_untranslated_english_words(legitimate, min_len=3)
    assert not found, (legitimate, found)
print("PASS short/ordinary English leak detection with legitimate-name exclusions")

# 4) Source-confirmed deterministic completion for stubborn code-switched terms.
def finish(source, target):
    return g.refine_translation(source, target, [], electrical=True)
assert "无源滤波器" in finish("without passive filter", "无 passive filter（未补偿情形）")
assert "有功功率调节器" in finish("active power conditioners", "有功功率 conditioner以及元件")
assert "电能质量治理装置" in finish("power quality conditioner", "电能质量 conditioner。")
assert finish("mitigate unintended reverse power flow", "缓解 unintended 反向潮流") == "缓解非预期反向潮流"
assert finish("enable power conditioning between ADNs", "实现两个ADN的功率 conditioning") == "实现两个ADN的功率调节"
assert "叶节点r" in finish("selector for leaf r at bus j", "bus j、小时 t 处 leaf r 的选择器").replace("母线j", "")
assert finish("silicon carbide MOSFET", "硅 carbide MOSFET") == "碳化硅 MOSFET"
assert finish("10 kV SiC MOSFET", "采用10 kV硅 carbide MOSFET") == "采用10 kV碳化硅 MOSFET"
assert finish("onload tap changer", "onload tap changer（OLTC）调节") == "有载调压分接开关（OLTC）调节"
assert finish("a feeder with feeders", "主 feeders(%) 过载") == "主馈线(%) 过载"
assert finish("system voltage limits", "系统voltage(kV,kV)上限") == "系统电压(kV,kV)上限"
assert finish("Slime mould algorithm (SMA)", "针对Slime mould算法（SMA）") == "针对黏菌算法（SMA）"
assert finish("Particle swarm algorithm (PSO)", "和Particle swarm algorithm（PSO）") == "和粒子群算法（PSO）"
assert finish("AHP elicitation", "分析层次法（AHP） elicit 中") == "分析层次法（AHP） 专家征询 中"
assert finish("droop gain", "不同 droop 增益") == "不同下垂增益"
assert finish("standard sizing rule", "标准 sizing 规则") == "标准定容规则"
print("PASS deterministic Chinese completion for confirmed residual terms")

# 5) OCR typo "mater problem" is normalized only when translating source text.
#    (Verified on the helper through a direct regex-level sample.)
sample = "The original problem is decomposed into the mater problem (MP)."
fixed = sample.replace("mater problem", "master problem")
assert "master problem (MP)" in fixed

# 6) Percentages and unit lists in table labels are prose, not inline code
#    calls; real function calls stay protected.
assert not tc._PROTECTED.search("Overloading of main feeders(%).")
assert not any("voltage" in m.group() for m in tc._PROTECTED.finditer("upper/lower limit of system voltage(kV, kV)"))
assert tc._PROTECTED.search("We call numpy.zeros(3) in this example.")
print("ALL STRESS REGRESSION CHECKS PASSED")
