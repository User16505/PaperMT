"""Paired acceptance/rejection checks for PaperMT's translation validators."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys
import threading
import unittest

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib")]
import glossary as gl
import translate_client as tc


class ValidationBoundaries(unittest.TestCase):
    def test_temporal_and_reversed_roles(self):
        source = "Expected value of ⟦X0⟧ when ⟦X1⟧ disconnect."
        for values in (["SOC", "EVs"], ["$x$", "$t$"]):
            for check in (tc._valid_markers, tc._salvage_markers_ok):
                self.assertTrue(check(source, "⟦X1⟧断开时的⟦X0⟧期望值。", values))
                self.assertTrue(check(source, "当⟦X1⟧断开，⟦X0⟧的期望值。", values))
                self.assertFalse(check(source, "⟦X1⟧为时间⟦X0⟧。", values))
                self.assertFalse(check(source, "⟦X1⟧为时刻⟦X0⟧。", values))
                self.assertTrue(check(source.replace("when", "before"), "⟦X1⟧断开前的⟦X0⟧期望值。", values))
                self.assertFalse(check(source.replace("when", "before"), "⟦X1⟧断开后的⟦X0⟧期望值。", values))

    def test_abbreviations_cannot_reverse_a_claim(self):
        values = ["AC", "DC"]
        check = tc._salvage_markers_ok
        self.assertTrue(check("Both ⟦X0⟧ and ⟦X1⟧.", "⟦X1⟧和⟦X0⟧均可。", values))
        self.assertFalse(check("From ⟦X0⟧ to ⟦X1⟧.", "从⟦X1⟧到⟦X0⟧。", values))
        self.assertFalse(check("⟦X0⟧ exceeds ⟦X1⟧.", "⟦X1⟧超过⟦X0⟧。", values))
        self.assertTrue(check("⟦X0⟧ exceeds ⟦X1⟧.", "⟦X1⟧小于⟦X0⟧。", values))
        self.assertFalse(check("First ⟦X0⟧;second ⟦X1⟧.", "第一⟦X1⟧；第二⟦X0⟧。", values))
        self.assertFalse(check("First ⟦X0⟧;second ⟦X1⟧.", "第一；第二⟦X0⟧和⟦X1⟧。", values))
        self.assertFalse(check("Use ⟦X0⟧. For ⟦X1⟧ now.", "对于⟦X1⟧的⟦X0⟧。", values))
        self.assertFalse(check("Use ⟦X0⟧ and ⟦X1⟧.", "使用⟦X1⟧。另用⟦X0⟧。", values))

    def test_preserve_units_and_repeated_terms(self):
        for unit in ("MW", "MVA", "MV", "MVAR", "kV", " MVAR", "USD"):
            self.assertFalse(tc._salvage_markers_ok(
                "5⟦X0⟧ and 6⟦X1⟧", "5⟦X0⟧和6", [unit, unit]), unit)
        for sep in (". Next ", "; ", "；", ";"):
            self.assertFalse(tc._salvage_markers_ok("Use ⟦X0⟧" + sep + "store ⟦X1⟧.",
                                                    "使用。储存⟦X1⟧。", ["SOC", "SOC"]))
        self.assertTrue(tc._salvage_markers_ok("a ⟦X0⟧ hosting capacity of ⟦X1⟧",
                                                "⟦X1⟧承载力", ["PV", "PV"]))
        self.assertFalse(tc._salvage_markers_ok("Use ⟦X0⟧ and ⟦X1⟧.", "用⟦X1⟧与⟦X1⟧。", ["$x$", "$y$"]))

    def test_comparator_and_fronted_operands(self):
        for s, good, bad, values in (
            ("below ⟦X0⟧ ⟦X1⟧ gain", "⟦X1⟧增益低于⟦X0⟧", "⟦X1⟧增益高于⟦X0⟧", ["1%", "HC"]),
            ("⟦X0⟧ higher than the ⟦X1⟧ penetration", "比⟦X1⟧渗透率高⟦X0⟧",
             "比⟦X1⟧渗透率低⟦X0⟧", ["18.55%", "PV"]),
            ("⟦X0⟧ higher than the ⟦X1⟧ penetration", "比原网络允许的⟦X1⟧渗透率高出⟦X0⟧",
             "比原网络允许的⟦X1⟧渗透率低出⟦X0⟧", ["18.55%", "PV"]),
            ("deviation of ⟦X0⟧ relative to the reference value of 17.34⟦X1⟧",
             "与参考值17.34⟦X1⟧相比存在⟦X0⟧的偏差", "17.34⟦X1⟧大于⟦X0⟧", ["+15.5 %", " MW"]),
            ("adds ⟦X0⟧ at an annualised cost of ⟦X1⟧", "以年度化成本⟦X1⟧增加⟦X0⟧",
             "成本⟦X1⟧超过⟦X0⟧", ["$x$", "$100$ EUR/yr"]),
            ("power ⟦X0⟧ at ⟦X1⟧", "在⟦X1⟧时的功率⟦X0⟧", "⟦X1⟧超过⟦X0⟧", [" MVAR", "$t$"]),
            ("inertia ⟦X0⟧ on base ⟦X1⟧", "以⟦X1⟧为基准、惯量为⟦X0⟧",
             "⟦X1⟧为⟦X0⟧", ["$H$", "$S$"]),
        ):
            self.assertTrue(tc._salvage_markers_ok(s, good, values), s)
            self.assertFalse(tc._salvage_markers_ok(s, bad, values), s)

    def test_type_number_equivalence_is_local(self):
        src = "The EVs belong to type I. Controllable EVs of types II and III deliver 3.0368⟦X0⟧."
        zh = "车辆属于第一类。第二类与第三类可控车辆输出3.0368⟦X0⟧。"
        self.assertTrue(tc._numeric_values_ok(src, zh, ["MW"]))
        self.assertTrue(tc._numeric_values_ok(src, zh.replace("第二类与第三类", "II型和III型"), ["MW"]))
        self.assertTrue(tc._numeric_values_ok(src, zh.replace("第二类与第三类", "第二、三类"), ["MW"]))
        self.assertFalse(tc._numeric_values_ok(src, zh.replace("第一类", "第二类").replace(
            "第二类与第三类", "第一类与第三类"), ["MW"]))
        for bad in (zh.replace("三", "四"), zh.replace("二", "一"), zh.replace("3.0368", "3.0369"),
                    zh.replace("三", "二"), zh.replace("与第三类", ""), zh + "另有2台。", zh + "增长三倍。"):
            self.assertFalse(tc._numeric_values_ok(src, bad, ["MW"]), bad)
        self.assertFalse(tc._numeric_values_ok("Types II and III.", "第二类与第四类。", []))

    def test_compact_labels(self):
        for src, good, bad in (
            ("With QVSC", "含QVSC", "不含QVSC"),
            ("Without QVSC", "无QVSC", "含QVSC"),
            ("With ⟦X0⟧", "含⟦X0⟧", "无⟦X0⟧"),
            ("TABLE XII", "表 XII", "表 XI"),
            ("No NR", "无NR", "包含NR"),
            ("Total PVHC (⟦X0⟧)", "总PVHC (⟦X0⟧)", "无PVHC (⟦X0⟧)"),
            ("MHC of PVG/⟦X0⟧", "PVG的MHC/⟦X0⟧", "PVG的MHCC/⟦X0⟧"),
            ("The ⟦X0⟧ of ⟦X1⟧", "⟦X1⟧ 的 ⟦X0⟧", "⟦X0⟧ 的 ⟦X1⟧"),
            ("KS p-value", "KS p值", "KS"),
        ):
            self.assertTrue(tc._short_coverage_ok(src, good), src)
            self.assertFalse(tc._short_coverage_ok(src, bad), src)
        self.assertTrue(tc._short_coverage_ok("MHC of PVG/⟦X0⟧", "PVG/⟦X0⟧的承载力"))
        for s in ("Active Power (MW)", "Voltage Magnitude (pu)", "POWER (MW)", "This Is Ordinary English"):
            self.assertFalse(tc._unchanged_technical_label(s, s), s)
        for s in ("SNR (dB)", "VD (pu)", "OpenDSS.", "RMS< CCTref"):
            self.assertTrue(tc._unchanged_technical_label(s, s), s)

    def test_heading_coverage_uses_complete_acronyms(self):
        src = "**D. Impact of SOPs on the MHC of PVG**"
        self.assertTrue(tc._salvage_coverage_ok(src, "**D. SOPs 对 PVG MHC 的影响**"))
        self.assertFalse(tc._salvage_coverage_ok(src, "**D. XSOPs 对 XPVG XMHC 的影响**"))
        self.assertFalse(tc._salvage_coverage_ok("PV PV PV PV of the on the", "PV 的影响"))

    def test_isolation_inside_multisentence_paragraph(self):
        a = "Use ⟦X0⟧;⟦X1⟧ is the ⟦X2⟧ of ⟦X3⟧. Measure ⟦X4⟧."
        b = "使用⟦X0⟧。；⟦X1⟧是⟦X3⟧的。测量⟦X4⟧。"
        session = tc.TranslationSession(settings={})
        session.saved = ["$x$", "$z$", "SOC", "EV", "$y$"]
        with patch.object(tc, "_translate_raw", return_value=("⟦X1⟧是⟦X3⟧的 SOC。", "stop")) as raw:
            out = tc._repair_line(a, b, None, None, session, None, True)
        self.assertEqual(raw.call_count, 1)
        self.assertEqual(raw.call_args.args[0], "⟦X1⟧ is the SOC of ⟦X3⟧.")
        self.assertEqual(out, "使用⟦X0⟧；⟦X1⟧是⟦X3⟧的 ⟦X2⟧。测量⟦X4⟧。")
        self.assertEqual(len(tc._split_semicolon_clauses("RMS &lt; CCTref;next")), 2)
        self.assertTrue(tc._unsafe_for_shard_repair("the network integrated with ⟦X0⟧."))
        self.assertTrue(tc._unsafe_for_shard_repair("⟦X0⟧ of the charging station at ⟦X1⟧."))

    def test_one_confirmed_expansion_only(self):
        session = SimpleNamespace(saved=["EVs"], prompt="EV = EV (electric vehicle)", electrical_rules=True)
        recover = lambda s: tc._recover_expanded_abbreviation(
            "The network integrated with ⟦X0⟧.", s, "⟦X0⟧", "EVs", session)
        self.assertEqual(recover("与电动汽车集成的配电网。"), "与⟦X0⟧集成的配电网。")
        for bad in ("配电网。", "电动汽车聚合器。", "电动汽车和电动汽车。", "电动汽车（EV）。"):
            self.assertIsNone(recover(bad))
        session.electrical_rules = False
        self.assertIsNone(recover("与电动汽车集成的配电网。"))

    def test_no_bare_index_cleanup_outside_its_bus(self):
        src = "From bus ⟦X0⟧ to bus ⟦X1⟧, use ⟦X2⟧."
        zh = "从 i ⟦X0⟧ 母线到 i ⟦X1⟧ 母线，保留 Q ⟦X2⟧ 节点。"
        self.assertEqual(gl.refine_translation(src, zh, ["$i$", "$j$", "$s$"]),
                         "从 ⟦X0⟧ 母线到 ⟦X1⟧ 母线，保留 Q ⟦X2⟧ 节点。")

    def test_index_is_not_a_count(self):
        zh = "为⟦X0⟧个⟦X1⟧的状态"
        self.assertEqual(gl.refine_translation("state of ⟦X0⟧-th ⟦X1⟧", zh, ["$k$", "EV"]),
                         "为第 ⟦X0⟧ 个 ⟦X1⟧的状态")
        self.assertEqual(gl.refine_translation("state of ⟦X0⟧ ⟦X1⟧", zh, ["$k$", "EVs"]), zh)

    def test_pipeline(self):
        session = tc.TranslationSession(settings={})
        session.model = "fake"
        with patch.object(tc, "_translate_raw", side_effect=AssertionError("label was sent to model")):
            self.assertEqual(session.translate("<div>TABLE XII</div>", threading.Event()), "<div>表 XII</div>")
            self.assertEqual(session.translate("<table><tr><td>Total PVHC (MW)</td></tr></table>",
                                               threading.Event()), "<table><tr><td>总 PVHC (MW)</td></tr></table>")
        with patch.object(tc, "_translate_raw", return_value=("无⟦X0⟧", "stop")):
            self.assertEqual(session.translate("With PV", threading.Event()), "With PV")
            self.assertEqual(session.review_blocks, 1)


if __name__ == "__main__":
    unittest.main()
