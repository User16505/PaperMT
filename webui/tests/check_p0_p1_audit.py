"""Regressions for the P0/P1 follow-up audit.

No model or live user database is touched: database cases use a temporary data
directory. Covers inline-math ReDoS/coverage, joined-page review metadata and UI
contracts, numeric false positives, leak-detector false positives, export term
overreach and relaxed marker ordering.
"""
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
os.environ["PAPERMT_LLAMA_DIR"] = str(Path(TMP.name) / "llama")

import glossary as gl
import disciplines
import layout_postprocess as lp
import library as lib
import translate_client as tc
import translations as tr
ELEC_LABELS = disciplines.parse_keep_labels(disciplines.PROFILES["electrical"].keep_labels)
ELEC_FIXES = disciplines.parse_term_fixes(disciplines.PROFILES["electrical"].term_fixes)


def spans(src):
    saved = []

    def stash(match):
        saved.append(match.group())
        return f"\u0000{len(saved) - 1}\u0000"

    tc._PROTECTED.sub(stash, src)
    return saved


# ---------------------------------------------------------------------------
# 1. Inline-math ReDoS and real formula coverage.
# ---------------------------------------------------------------------------
for commands in (8, 14, 30, 100, 300):
    malformed = "$ " + " ".join(["\\alpha"] * commands)
    started = time.perf_counter()
    assert spans(malformed) == []
    elapsed = time.perf_counter() - started
    assert elapsed < 0.25, (commands, elapsed)

real_formulas = [
    r"$k_{p,\mathrm{PLL}} + \frac{k_{i,\mathrm{PLL}}}{s}$",
    r"$ \mathbf{P}_{\mathbf{B}_{\mathrm{ch}},\mathrm{t}} \in R^{n_b} $",
    r"$iter \geq \max$",
    r"$(l \leq max_l)$",
    r"$eps = 10^{-6}$",
    r"$L_{C}^{max}(scen) > T_{th\_M8.1}$",
    r"$iter < 10$",
    r"$ \frac{\frac{\frac{\frac{x}{y}}{z}}{w}}{v} $",
    r"$x_{i,\mathrm{ref}} = \sum_{j=1}^{N} y_{j,\mathrm{base}}$",
]
for formula in real_formulas:
    with_currency = "Cost is $5 and value " + formula + " per unit $10."
    assert spans(with_currency) == [formula], (formula, spans(with_currency))

# Currency and compact formulas keep their previous behavior.
assert spans("The system costs $5 per unit and the budget is $10 in total.") == []
assert spans("It costs $5 and $x=1$ in total.") == ["$x=1$"]
capital_spans = spans("Capital cost is $5/MWh today and $12/kW later.")
assert not any("$" in span for span in capital_spans), capital_spans
for compact in ("$P_{i,t}^{\\mathrm{DER,avail}}$", "$5/MWh$", "$1.25\\%$", "$ x $", "$a + b$"):
    assert spans("Value " + compact + " end.") == [compact], compact
print("PASS inline math is linear and protects nested/Long-variable formulas")


# ---------------------------------------------------------------------------
# 2. Joined pages keep their own warnings/notices; UI has separate actions.
# ---------------------------------------------------------------------------
assert lib.DATA == Path(TMP.name).resolve()
lib.init()
tr.init()
with lib.db() as c:
    c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('JP','joined.pdf',2,'done','pdf')")
    for n, md in ((1, "The first page ends with"), (2, "the joined clause. This page also has its own text.")):
        c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('JP',?,?,1,1)", (n, md))
    c.execute("INSERT INTO translations(doc,number,source_revision,revision,md,seconds) VALUES('JP',1,1,1,?,1)",
              ("第一页结尾为",))
    c.execute("INSERT INTO translations(doc,number,source_revision,revision,md,seconds) VALUES('JP',2,1,1,?,1)",
              ("合并进来的短句。本页还有自己的完整译文。",))
    c.execute("INSERT INTO translation_joins(doc,number,left_rev,right_rev,fragment) VALUES('JP',1,1,1,'the joined clause.')")
    c.execute("INSERT INTO translation_notes VALUES('JP',2,?)", (json.dumps({
        "warnings": ["configuration"],
        "notices": ["有1处未能通过自动校验，已保留原文，请核对后重译。"],
    }, ensure_ascii=False),))

meta = tr.fetch("JP", 2)
assert meta["md"].startswith("合并进来的短句") and meta["joined_into"] == 1, meta
assert meta["warnings"] == ["configuration"] and meta["notices"], meta
assert meta["empty"] is False, meta
summary = tr.fetch("JP", 2, summary=True)
assert summary["md"] is None and summary["joined_into"] == 1 and summary["empty"] is False
assert summary["warnings"] == ["configuration"] and summary["notices"]
with lib.db() as c:
    c.execute("UPDATE translations SET md='' WHERE doc='JP' AND number=2")
summary = tr.fetch("JP", 2, summary=True)
assert summary["joined_into"] == 1 and summary["empty"] is True, summary

html = (WEB / "static" / "index.html").read_text("utf-8")
js = (WEB / "static" / "translation.js").read_text("utf-8")
app_js = (WEB / "static" / "app.js").read_text("utf-8")
for marker in ('id="joinNotice"', 'id="checkNotice"', 'id="reviewWord"', 'id="reviewPrev"',
               'id="reviewCheck"', 'id="reviewDetails"', 'id="reviewDetailsPanel"',
               'id="joinClose"', 'id="checkClose"'):
    assert marker in html, marker
assert "const text=(active?.empty?'本页译文已全部合并到第 ':'本页部分译文已合并到第 ')+joined+' 页'" in js
assert "本页首句已并入" not in js and "本页整页译文已并入" not in js
assert "dismissedReview.add" in js and "paintReviewDetails(notes,notices,reviewItems)" in js
assert "reviewDetailsKey=reviewDetailsKey===key?'':key" in js
assert "$('reviewWord').onclick=ui(locateReviewWord)" in js
assert "$('reviewCheck').onclick=ui(locateReviewNotice)" in js
assert "$('joinClose').onclick" in js and "$('checkClose').onclick" in js
assert "highlightPreviewBlock" in js and "paper-locate" in js
assert "if(!paper.childElementCount||editor.value)await render()" not in js
assert "if(active.joined_into){ui(()=>select(id,active.joined_into,true))();return}" not in js
assert "a.empty=!!r.empty" in js and "a.empty=!!response.empty" in app_js
print("PASS joined-page metadata and dual review actions")

# A page beginning with a parenthetical figure reference is prose, not a caption.
prev_tail = ("... long-standing technologies like Line Frequency Transformers (LFTs), "
             "as illustrated in")
next_head = ("Fig. 1a, need rethinking and additional enhancement. The LFT is based on "
             "passive copper windings.")
stitched = lp.extract_cross_page_continuation(prev_tail, next_head, translating=True)
assert stitched is not None, "Fig. 1a, need... must continue the unfinished sentence"
assert stitched[1] == "Fig. 1a, need rethinking and additional enhancement.", stitched[1]
assert stitched[0].endswith("as illustrated in Fig. 1a, need rethinking and additional enhancement.")
assert lp.extract_cross_page_continuation(prev_tail, "Fig. 1a. Redundant caption text.", translating=True) is None
assert lp.extract_cross_page_continuation(prev_tail, "## II. Proposed method", translating=True) is None
print("PASS Fig. 1a parenthetical reference continues prose while captions/headings stay separate")

# A run-in enumerated subheading ("2) Applications: ...") is prose, and the
# next page may place several figures/captions before its lowercase continuation.
prev_runin = ("2) Applications: With the black-start capability, the SSTs can "
              "significantly improve the resilience of ADNs. If energy")
next_floats = (
    '<div style="text-align: center;"><img src="fig8.png"/></div>\n\n'
    'Fig. 8. SST enabling MVDC and LVDC applications.\n\n'
    'Fig. 7. SST enabling black-start of ADNs.\n\n'
    'storage systems are implemented, the SST can use them to form the grid during a network outage.'
)
res_runin = lp.extract_cross_page_continuation(prev_runin, next_floats, translating=True)
assert res_runin is not None
assert res_runin[1].startswith("storage systems are implemented"), res_runin[1]
assert "fig8.png" not in res_runin[0] and "fig8.png" in res_runin[2]
assert "storage systems are implemented" not in res_runin[2]
# Actual captions/list items remain protected from accidental joining.
assert lp._is_md_float_block("Fig. 8. SST enabling MVDC applications.") is True
assert lp._is_plain_md_para("2) Applications: With the black-start capability, the SSTs improve resilience.") is True
assert lp._is_plain_md_para("- A short bullet item with no terminal punctuation") is False
print("PASS run-in enumerated prose crosses leading figure floats into lowercase continuation")


# ---------------------------------------------------------------------------
# 3. Numeric validation accepts legitimate academic conventions.
# ---------------------------------------------------------------------------
valid_numeric = [
    ("A 3D network model.", "三维网络模型。"),
    ("A 3-D network model.", "3D网络模型。"),
    ("A 3D network model.", "3-D网络模型。"),
    ("Measurements were taken at half-hour intervals.", "以30分钟间隔进行测量。"),
    ("Measurements were taken at half-hour intervals.", "以0.5小时间隔进行测量。"),
    ("Measurements were taken at quarter-hour intervals.", "以15分钟间隔进行测量。"),
    ("Measurements were taken at quarter-hour intervals.", "以0.25小时间隔进行测量。"),
    ("The capacity is twofold.", "容量为2倍。"),
    ("The gain is tenfold.", "增幅为10倍。"),
    ("This happens once per cycle.", "每个周期发生1次。"),
    ("This happens thrice per cycle.", "每个周期发生3次。"),
    ("The system is fully compatible.", "系统百分之百兼容。"),
    ("The system is completely compatible.", "系统百分之百兼容。"),
    ("The result is entirely reliable.", "结果百分之百可靠。"),
    ("The outcome happens nine times out of ten.", "结果十有八九如此。"),
    ("Such incidents happened frequently.", "此类事故三番五次发生。"),
    ("The summation ratio is assumed as unity for low-order harmonics.",
     "低阶谐波的叠加比假定为1。"),
    ("Two single-tuned filter designs are considered.",
     "考虑了两种单调谐滤波器设计。"),
    ("Over the past decade, installations increased rapidly.", "过去十年间，安装量迅速增加。"),
    ("An 11 kW PV system is connected.", "接入了一个十一千瓦的光伏系统。"),
    ("The motor is rated 5 kW.", "电机额定功率为五千瓦。"),
    ("The cable is 3 km long.", "电缆长三千米。"),
    ("The mass is 2 kg.", "质量为两千克。"),
    ("The authors proposed a tri-level ESS planning framework.",
     "作者提出了三级ESS规划框架。"),
    ("The last three Sections VIII–X highlight challenges.",
     "最后三个第八至第十部分重点阐述挑战。"),
    ("This two-stage process is practical.", "将这一两阶段过程纳入流程是实用的。"),
    ("It was developed with Trinity College in Dublin.", "由都柏林三一学院合作开发。"),
    ("The improvement is nearly twelvefold.", "实现了近十二倍的提升。"),
    ("Current-injection equations and approximations yield convex quadratically constrained quadratic programming subproblems.",
     "利用电流注入方程与近似方法得到凸二次约束二次规划子问题。"),
    ("The model uses quadratic programming.", "该模型采用二次规划。"),
    ("The controller requires quadratic programming.", "控制器需要二次规划。"),
    ("The converter adopts modular control.", "变流器采用三相模块化控制。"),
]
for source, target in valid_numeric:
    assert tc._numeric_values_ok(source, target, []), (source, target)
for source, target in [
    ("A 3D network model.", "四维网络模型。"),
    ("Measurements were taken at half-hour intervals.", "以45分钟间隔进行测量。"),
    ("The capacity is twofold.", "容量为3倍。"),
    ("The system is fully compatible.", "系统百分之五十兼容。"),
    ("An 11 kW PV system is connected.", "接入了一个十二千瓦的光伏系统。"),
    ("The last three Sections VIII–X highlight challenges.", "最后三个第七至第十部分重点阐述挑战。"),
]:
    assert not tc._numeric_values_ok(source, target, []), (source, target)
# Multi-level heading with a trailing dot (#### 3.1.1. ...) must never crash
# Decimal; a Chinese re-typeset may keep the first decimal component 3.1.
heading_src = "#### 3.1.1. Modeling of the line, capacitor banks, and hybrid loads"
assert tc._numeric_values_ok(heading_src, "#### 第3.1.1节 线路、电容器组和混合负荷建模", [])
assert tc._permitted_added_numbers(heading_src)[tc.Decimal("3.1").normalize()] >= 1
for tricky in ("1.2.3.4. Title", "### 9.8.7. Deep heading", "12.34.56. Conclusion"):
    tc._permitted_added_numbers(tricky)

# Regression for the second failed group retry (pages 5, 8 and 9): these
# previously good Chinese paragraphs must remain numeric-valid.
unity_src = ("where the summation ratio is assumed as unity for low-order harmonics "
             "and as 0.5 for higher-order harmonics.")
unity_tgt = "其中低阶谐波的叠加比假定为1，高阶谐波则假定为0.5。"
assert tc._numeric_values_ok(unity_src, unity_tgt, [])
two_src = ("On the other hand, two single-tuned filter designs are considered. "
           "The HC level is nil and incapable of hosting any PV penetration.")
two_tgt = ("另一方面，考虑了两种单调谐滤波器设计。HC水平为零，无法承载任何PV渗透。")
assert tc._numeric_values_ok(two_src, two_tgt, [])
decade_src = ("The maximum penetration level is conventionally determined from bus voltage rms limits. "
              "Over the past decade, installations of PV-based DG units have increased rapidly.")
decade_tgt = ("最大渗透率传统上由母线电压有效值限值确定。过去十年间，PV型DG装置的安装量迅速增加。")
assert tc._numeric_values_ok(decade_src, decade_tgt, [])
# Plural unit in scanned prose: 10MWs is ten megawatts, not an identifier or
# twenty-something. It must remain 10, and a changed target value is rejected.
plural_unit_src = "Offshore wind turbines in the 10MWs range need larger transformers."
plural_unit_tgt = "10兆瓦级海上风力涡轮机需要更大的变压器。"
assert tc._numeric_values_ok(plural_unit_src, plural_unit_tgt, [])
assert not tc._numeric_values_ok(plural_unit_src, "20兆瓦级海上风力涡轮机需要更大的变压器。", [])
# "A second method" is the ordinal second, not the time unit "a second".
ordinal_src = "A second method integrates advanced protection technologies."
ordinal_tgt = "第二种方法整合了先进保护技术。"
assert tc._numeric_values_ok(ordinal_src, ordinal_tgt, [])
assert not tc._numeric_values_ok(ordinal_src, "第二种方法整合了先进保护技术，另有六组实验。", [])
# Spelled-out source percentages normalize like the translated % sign.
assert tc._numeric_values_ok("operating cost fell by 49.3 percent.", "运行成本下降了49.3%。", [])
assert not tc._numeric_values_ok("operating cost fell by 49.3 percent.", "运行成本下降了49.4%。", [])
# Chinese SI-prefixed units are units (24 kVA), not magnitude multipliers.
assert tc._numeric_values_ok("rated 100 A, 24 kilovoltamperes (kVA), and 19.2 kilowatts (kW).",
                              "额定100 A、24千伏安（kVA）和19.2千瓦（kW）。", [])
# OCR spaces around a heading enumerator do not make it a content number.
assert tc._numeric_values_ok("2 ) AGGREGATED MODELLING", "2) 聚合建模", [])
# Malformed compound identifier WF1&4 must not invent a bare numeric 4.
assert tc._numeric_tokens("buses 7 (WF1), 16 (WF4) and WF1&4") == tc._numeric_tokens("7号、16号和 WF1 与 WF4")
# Per-unit limits are thresholds, not quantities that rise/fall because nearby
# prose says "curtails" or "exceeds".
assert tc._numeric_values_ok(
    "When voltage is between 1 pu and 1.02 pu, generation is curtailed; it exceeds 1 pu in another zone.",
    "电压处于1 pu至1.02 pu之间时限发电；另一区域电压超过1 pu。", [])
# Parenthesized equation/constraint numbers are labels, not quantities that
# increase because the prose says "adds constraints (22)". Counts still match.
assert tc._numeric_values_ok(
    "This paper adds cost ceiling constraints (22) to the MP, modifying (8a).",
    "本文在MP中增加了成本上限约束（22），修改了（8a）。", [])
assert not tc._numeric_values_ok(
    "This paper adds cost ceiling constraints (22) to the MP, modifying (8a).",
    "本文在MP中增加了成本上限约束（23），修改了（8a）。", [])
# One source value scoping two coordinated properties may be distributed to
# each property in Chinese, e.g. "种群规模为100、最大迭代次数为100".
# Only the shared 100 gets two extras; values paired with "respectively" or
# unrelated duplicated numbers remain strict.
_shared_src = ("GA with the population size and the maximum generations of 100, the crossover and mutation "
               "probability of 0.8 and 0.01, respectively were used. PSO with the population size and the "
               "maximum iteration of 100, acceleration factor ( c1 and c2 ) of 2, and the inertia weight "
               "( max and min ) of 0.4 and 0.9, respectively were used.")
_shared_tgt = ("GA采用了种群规模为100、最大迭代次数为100的设定，交叉概率和变异概率分别为0.8和0.01。"
               "PSO采用了种群规模为100、最大迭代次数为100的设定，加速因子（c1和c2）为2，"
               "惯量权重（max和min）分别为0.4和0.9。")
_shared_allow = tc._shared_scope_number_allowances(_shared_src)
assert len(_shared_allow) == 1 and next(iter(_shared_allow)) == 100 and _shared_allow[next(iter(_shared_allow))] == 2
assert tc._numeric_values_ok(_shared_src, _shared_tgt, [])
assert not tc._numeric_values_ok(_shared_src, _shared_tgt.replace("最大迭代次数为100", "最大迭代次数为101"), [])
assert not tc._numeric_values_ok(_shared_src, _shared_tgt.replace("交叉概率和变异概率分别为0.8和0.01", "交叉概率为0.8、变异概率为0.8"), [])
assert not tc._numeric_values_ok("The voltage is 100 V.", "电压为100 V，另测得100 V，再测得100 V。", [])
assert tc._shared_scope_number_allowances("We used voltage, current, and the inertia weight of 0.9.") == {}
# OCR spacing/format ambiguities from the group04 audit: glued numbers and
# function words, ordinal enumerators, compact k-USD, table/bus juxtaposition,
# times, subfigure IDs, thousand-separated Chinese and range dashes.
assert tc._numeric_tokens("atλ = 0.45andλ = 0.80") == tc._numeric_tokens("在λ = 0.45和λ = 0.80时")
assert tc._numeric_values_ok("Thirdly, two parameter matrices are derived.", "第三，导出两个参数矩阵。", [])
assert tc._numeric_values_ok("investment cost of 485.655 k USD", "投资成本为485.655千美元。", [])
assert tc._numeric_values_ok("investment cost below 45.247 k USD", "投资成本低于45.247 千美元。", [])
assert tc._numeric_tokens("表 9 131 母线系统") == tc._numeric_tokens("Table 9 Hosting capacity in the 131-bus system")
assert tc._numeric_tokens("from 8 a.m. to 4p.m.") == tc._numeric_tokens("从8点至下午4点")
assert tc._numeric_values_ok("Fig. 13. Comparative analysis a) scenario 2b) scenario 3.",
                              "图13. 对比分析 a) 场景2 b) 场景3。", [])
assert tc._numeric_values_ok("Range A Service Voltage (0.95 –1.050 per unit (p.u.))",
                              "范围A 供电电压（0.95～1.05标幺值（p.u.））", [])
assert tc._numeric_values_ok("generator 1 and the error grows", "发电机1且误差增大", [])
assert tc._numeric_tokens("1 000 000 samples") == tc._numeric_tokens("1000000个样本")
assert tc._numeric_tokens("表 10 131 母线") == tc._numeric_tokens("Table 10 in the 131-bus system")
assert tc._numeric_values_ok("The efficiency increased from 80% to 90%.", "效率从80%下降到90%。", []) is False
# Placeholder reorder rules: explicit factor/citation fronting is legitimate;
# unknown/missing placeholders and value swaps remain rejected.
assert tc._valid_markers(
    "The load-damping coefficient ⟦X0⟧ is brought to the base ⟦X1⟧ by the factor ⟦X2⟧.",
    "负载阻尼系数⟦X0⟧通过因子⟦X2⟧转换为基础⟦X1⟧。", [r"$D$", r"$S$", r"$P/S$"])
assert tc._valid_markers("The first stage is 59.5⟦X0⟧ at NPCC ⟦X1⟧.",
                         "第一阶段在 NPCC ⟦X1⟧ 中为59.5⟦X0⟧。", [" Hz", "[41]"])
assert tc._valid_markers("The gain of ⟦X0⟧ is ⟦X1⟧.", "⟦X1⟧ 是 ⟦X0⟧ 的增益。", ["DER", "12.5%"]) is False
assert len(tc._salvage_units("first clause; second clause; third clause")) == 3
# Residual ordinary words and formula identifiers are cleaned/allowed.
assert gl.refine_translation("a predetermined uncertainty region", "一个预先定义的 uncertainty区域", [], electrical=False) == "一个预先定义的不确定性区域"
assert gl.refine_translation("the adaptive epsilon constraint", "自适应 epsilon约束", [], electrical=False) == "自适应ε约束"
assert gl.find_untranslated_english_words("其中 r 和 rand 为随机数。", min_len=3, include_short=True, source="where r and rand are random numbers") == []
# No persisted warning/detail list is truncated at 24 entries or 16 items.
assert "warnings[:24]" not in (WEB / "translations.py").read_text("utf-8")
assert "review_items[:16]" not in (WEB / "translations.py").read_text("utf-8")
# Vision OCR broke the probability operator's grouping. Repair that known
# scanned artifact once, for both display and translation; keep other math.
_raw_prob = r"\mathbb{P\{\bullet\}"
_good_prob = r"\mathbb{P}\{\bullet\}"
assert _raw_prob != _good_prob and _good_prob == r"\mathbb{P}" + r"\{" + r"\bullet" + r"\}"
assert lp.normalize_extracted_math("概率为 $"+_raw_prob+"$。仅此处修复。") == "概率为 $"+_good_prob+"$。仅此处修复。"
_other_math = r"$\mathbb{P}\left\{\sum_{s\in\mathcal{S}}x_s\right\}$"
assert lp.normalize_extracted_math(_other_math) == _other_math
assert lp.normalize_front_matter_layout("概率为 $"+_raw_prob+"$。") == "概率为 $"+_good_prob+"$。"
print("PASS dimensions, time/fold words, fully-percent idiom and numeric idioms")


# ---------------------------------------------------------------------------
# 4. Leak detector ignores units, accented-name fragments and HTML entities.
# ---------------------------------------------------------------------------
for target in (
    "每 15 min 在 1500 rpm 下采样。",
    "采样率 1200 rpm，精度 20 ppm，角速度 5 rad/s。",
    "Thévenin等效电路用于分析Škrlec等人提出的模型。",
    "采用 von Neumann 方法和 van der Waals 修正。",
    "电压范围&amp;电流范围&nbsp;均有定义。",
):
    assert gl.find_untranslated_english_words(target, min_len=3, include_short=True, source="") == [], target
assert gl.find_untranslated_english_words("该 configuration 尚未翻译。", min_len=3,
                                            include_short=True, source="") == ["configuration"]
assert gl.find_untranslated_english_words("该 acquisition 尚未翻译。", min_len=3,
                                            include_short=True, source="") == ["acquisition"]
# Amperesand is a scanned company name, not the phrase "Amperes and".
brand_src = "Amperesand - NTU Singapore: Amperesand is the first spin-off company. Amperesand was funded."
brand_tgt = "安培和 - 新加坡南洋理工大学：安培和是首家分拆公司。安培和获得了资助。"
brand_refined = gl.refine_translation(brand_src, brand_tgt, [], electrical=False, term_fixes=ELEC_FIXES)
assert brand_refined.count("Amperesand") == 3 and "安培和" not in brand_refined, brand_refined
assert tc._short_coverage_ok("GE and Wolfspeed", "GE 与 Wolfspeed")
assert not tc._short_coverage_ok("GE and Wolfspeed", "...")
# Publisher metadata and compact name/software lists are deliberately verbatim.
for keep in ("Manuscript received January 27, 2022; revised April 6, 2022.",
             "Received 31 July 2024; revised 4 November 2024; accepted 16 March 2025.",
             "This work was supported in part by the National Natural Science Foundation.",
             "Correspondence: author@example.org", "MATLAB, GAMS", "%cutin= %cutout",
             "IEEE 123-bus", "HBO-GFM (CHSA)", "R (pu.)", "No NR"):
    assert tc._keep_metadata_or_name_line(keep, ELEC_LABELS), keep
assert not tc._keep_metadata_or_name_line("RESULT AND DISCUSSION")
assert not tc._keep_metadata_or_name_line("Good.")
assert not tc._keep_metadata_or_name_line("Line 0")
assert not tc._keep_metadata_or_name_line("II. MODELING OF THREE-TERMINAL SOP WITH EVA")
assert not tc._keep_metadata_or_name_line("PROPOSED SURROGATE-BASED FRAMEWORK")
assert not tc._keep_metadata_or_name_line("B. FACTS")
assert gl.find_untranslated_english_words("变换到 abc 坐标系后。", min_len=2, include_short=True, source="") == []
assert gl.refine_translation("droop control reduces voltage deviation", "droop控制可减小电压偏差", [], electrical=True) == "下垂控制可减小电压偏差"
assert gl.refine_translation("as reference [15] reports", "如ref. [15]所报告", [], electrical=False) == "如参考文献[15]所报告"
assert gl.finish_translation_terms("模型采用简化系统。ref. [15]用于验证，Refs. [21]、[22]给出了对照。") == "模型采用简化系统。参考文献[15]用于验证，参考文献[21]、[22]给出了对照。"
assert tc._short_coverage_ok("Without QVSC", "无QVSC")
assert tc._short_coverage_ok("With QVSC", "含QVSC")
assert not tc._short_coverage_ok("Without QVSC", "Without QVSC")
assert tc._keep_metadata_or_name_line("RF (5-fold CV)", ELEC_LABELS) and tc._keep_metadata_or_name_line("DNN (5-fold CV)", ELEC_LABELS)
# Bibliographies must be recognized even when OCR dropped the References heading.
for ref in ("T. Dragičević, J. C. Vasquez, “Advanced LVDC architectures,” IEEE Electric. Mag., vol. 2, no. 1, pp. 54–65, Mar. 2014, doi: 10.1109/MELE.2013.2297033.",
            "Z. Quan and Y. Li, “Systems and methods for direct current power distribution,” U.S. Patent 12,034,377 B.2, Jul. 9, 2024.",
            "[12] A. Author, “A cited paper,” IEEE Trans. Power Systems, vol. 33, pp. 1–9, 2020."):
    assert gl.looks_like_reference_entry(ref), ref
    assert gl.find_untranslated_english_words(ref, min_len=3, include_short=True, source=ref) == [], ref
assert not gl.looks_like_reference_entry("The proposed method reduces the annual operating cost in distribution networks.")
service_src = "The SST offers static features and can provide services with very fast dynamics."
service_refined = gl.refine_translation(service_src, "SST可提供静态特性，并提供动态响应极快的 services。", [], electrical=True)
assert "services" not in service_refined and service_refined.endswith("服务。"), service_refined
carbide_refined = gl.refine_translation("The prototype uses 3.3 kV silicon carbide semiconductors.",
                                         "该原型使用3.3kV硅 carbide半导体。", [], electrical=False, term_fixes=ELEC_FIXES)
assert carbide_refined == "该原型使用3.3kV碳化硅半导体。", carbide_refined
for text, unit in [("Every 15 min at 1500 rpm.", " min"), ("Rate 1200 rpm.", " rpm"),
                   ("Dose 20 ppm.", " ppm"), ("Hold 5 sec and 3 h.", " sec"),
                   ("Angle 2 rad and 3 bar.", " rad")]:
    saved = spans(text)
    assert any(unit in span for span in saved), (text, unit, saved)
print("PASS unit/Unicode-name/entity leak detector exclusions")

# Residual-English warm retry works at sentence level and normalizes a
# stubborn Title-Case Link when the source actually contains "Link".
leak_session = tc.TranslationSession(settings={})
leak_session.model = "fake"
leak_session.saved = ["DC"]
with patch.object(tc, "_translate_raw", return_value=("此外，提供完善的服务。", "stop")):
    fixed = tc._retry_leaking_line(
        "Furthermore, services are offered.", "此外，提供 services。", "fake", threading.Event(), leak_session)
assert fixed == "此外，提供完善的服务。", fixed
leak_session.word_retries = 0
with patch.object(tc, "_translate_raw", return_value=("保持 ⟦X0⟧-Link。", "stop")):
    fixed_link = tc._retry_leaking_line(
        "Maintain the ⟦X0⟧-Link to both sides.", "保持 ⟦X0⟧-Link。", "fake", threading.Event(), leak_session)
assert fixed_link == "保持 ⟦X0⟧-链路。", fixed_link
print("PASS residual-English sentence retry and leftover Link normalization")

# Publisher extraction order: a leading full nomenclature table moves after
# Keywords exactly once; a trailing heading and DOI lines move before it.
leading_table = ("<table><tr><td>$x$</td><td>Description of x</td></tr></table>\n\n"
                 "# Paper title\n\nAbstract text.\n\nIndex Terms—demo.\n\nNOMENCLATURE\n\n"
                 "Sets\n\npartial duplicate prose\n\nManuscript received January 1, 2022.")
normalized = lp.normalize_front_matter_layout(leading_table)
assert normalized.startswith("# Paper title")
assert normalized.count("<table>") == 1 and "partial duplicate prose" not in normalized
assert normalized.index("## 符号说明") < normalized.index("<table>") < normalized.index("Manuscript received")
nomenclature_tail = ("# Paper title\n\nAbstract.\n\nManuscript received January 1, 2022.\n\n"
                     "<table><tr><td>$x$</td><td>Description</td></tr></table>\n\n"
                     "Digital Object Identifier 10.1/example\n\n## NOMENCLATURE")
reordered = lp.normalize_front_matter_layout(nomenclature_tail)
assert reordered.index("Digital Object Identifier") < reordered.index("## NOMENCLATURE") < reordered.index("<table>")
split_table = ("<table><tr><td>$a$</td><td>A</td></tr></table>\n\n"
               '<div style="text-align: center;">Continuous Variables</div>\n\n'
               "<table><tr><td>$b$</td><td>B</td></tr></table>")
gathered = lp.normalize_front_matter_layout(split_table)
assert gathered.count("<table") == 1 and gathered.count("</table>") == 1
assert '<td colspan="2"' in gathered and "Continuous Variables" in gathered and "</table>\n\n<div" not in gathered
print("PASS front-matter table gathering and nomenclature heading/DOI ordering")

# Section headings echoed in English are retried with an explicit Chinese
# heading instruction, then normalized to domain terminology.
assert gl.refine_translation("**B. FACTS**", "**B. FACTS**", [], electrical=False, term_fixes=ELEC_FIXES) == "**B. 柔性交流输电系统（FACTS）**"
assert gl.refine_translation("## NOMENCLATURE", "## 命名法", [], electrical=False) == "## 术语表"
assert gl.refine_translation("## 3 ) CASCADED CONTROLLERS", "## 3 ) 阶梯式控制器", [], electrical=False, term_fixes=ELEC_FIXES) == "## 3 ) 级联控制器"
assert gl.refine_translation("## 2 ) PI-BASED CONTROLLERS", "## 2 ) PI 型控制器", [], electrical=False, term_fixes=ELEC_FIXES) == "## 2 ) 基于PI的控制器"
assert gl.refine_translation("## III. PROPOSED SURROGATE-BASED FRAMEWORK", "## III. 拟议的替代性框架", [], electrical=False, term_fixes=ELEC_FIXES) == "## III. 所提出的基于代理模型的框架"
assert gl.refine_translation("**D. RESULTS OF INTEGRATED DGS AND ESSS**", "**D. 综合DGS与ESSS的结果**", [], electrical=False, term_fixes=ELEC_FIXES) == "**D. 分布式电源与储能系统集成的结果**"
heading_session = tc.TranslationSession(settings={})
heading_session.model = "fake"
heading_session.saved = []
with patch.object(tc, "_translate_raw", return_value=("## 1 ) 下垂控制", "stop")) as retried:
    assert tc._retry_english_heading("## 1 ) DROOP CONTROL", "## 1 ) DROOP CONTROL", "fake", threading.Event(), heading_session) == "## 1 ) 下垂控制"
    assert retried.call_count == 1
assert tc._retry_english_heading("## 1 ) 下垂控制", "## 1 ) 下垂控制", "fake", threading.Event(), heading_session) is None
assert tc._retry_english_heading("**B. FACTS**", "**B. FACTS**", "fake", threading.Event(), heading_session) is None
assert gl.refine_translation("**B. FACTS**", "**B. FACTS**", [], electrical=False, term_fixes=ELEC_FIXES) == "**B. 柔性交流输电系统（FACTS）**"
print("PASS echoed English section headings retried and normalized to Chinese terminology")


# ---------------------------------------------------------------------------
# 5. Electrical term correction and marker-order relaxation.
# ---------------------------------------------------------------------------
source = "When a fault occurs at the feeder outlet, the export inverter trips."
target = "当馈线出口发生故障时，外送逆变器跳闸。"
assert gl.refine_translation(source, target, [], electrical=True) == target
translated = gl.refine_translation("The network export limit is 5 MW.", "网络出口限制为5 MW。", [], electrical=True)
assert "外送功率限制" in translated, translated

saved = ["HC", "PV", "$x=1$"]
src_mixed = "Improving ⟦X0⟧ with ⟦X1⟧ is discussed. Another sentence uses ⟦X2⟧."
tgt_mixed = "讨论了用⟦X1⟧提升⟦X0⟧。另一句使用⟦X2⟧。"
assert tc._relaxed_order_safe(src_mixed, tgt_mixed, saved)
saved_bad = ["HC", "$x=1$", "$y=2$"]
assert not tc._relaxed_order_safe(
    "First ⟦X0⟧ uses ⟦X1⟧. Next uses ⟦X2⟧.", "先用⟦X1⟧再用⟦X0⟧。接着用⟦X2⟧。", saved_bad)
print("PASS export hardware wording and safe marker-order relaxation")
print("ALL P0/P1 AUDIT REGRESSION CHECKS PASSED")
