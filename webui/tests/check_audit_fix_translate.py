"""Regressions for the translation-pipeline audit fixes (no model, no real data).

Covers:
1. HTML tag placeholders never span newlines and only match real tag syntax.
2. Inline `$...$` math no longer swallows currency amounts or whole paragraphs,
   while real formulas (including `$ x $`, `$100$ EUR/yr`, `$5/MWh$`) stay opaque.
3. `_valid_markers` rejects value/abbreviation reversals but still permits the
   legitimate fronting covered by check_marker_recovery.py.
4. `1990s/1980s/2000s` are not treated as seconds, real units still are.
5. OCR line-wrap hyphen words are repaired before paragraph splitting, without
   touching fenced code or merging across blank lines.
"""
from pathlib import Path
import os
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

_tmp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = _tmp.name
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import translate_client as tr


def spans(src):
    saved = []

    def stash(m):
        saved.append(m.group())
        return f"\x00{len(saved) - 1}\x00"

    tr._PROTECTED.sub(stash, src)
    return saved


class Fixes(unittest.TestCase):
    def render(self, src, reply=None):
        calls = []

        def request(path, payload, cancel, timeout=90):
            if path == "/v1/models":
                return {"data": [{"id": "fake"}]}
            if path == "/tokenize":
                return {"tokens": [1]}
            self.assertEqual(path, "/v1/chat/completions")
            user = payload["messages"][1]["content"]
            calls.append(user)
            out = user if reply is None else reply(user)
            return {"choices": [{"finish_reason": "stop", "message": {"content": out}}]}

        session = tr.TranslationSession(settings={})
        with patch.object(tr, "_request", request):
            output = session.translate(src, threading.Event())
        return output, calls, session

    # 1) HTML tag protection must stay on one line and require tag syntax.
    def test_html_tags_do_not_swallow_inequalities(self):
        src = ("We require x<y for all cases.\n\nThe voltage limit is above the "
               "threshold > 1.05 p.u. and this whole paragraph matters.")
        out, calls, session = self.render(src)
        joined = "\n".join(calls)
        self.assertIn("voltage limit is above the threshold > 1.05", joined)
        self.assertIn("this whole paragraph matters", joined)
        self.assertEqual(out, src)
        self.assertNotIn("\n", "\n".join(spans(src)))
        # Same-line inequality with words in between is not an HTML tag either.
        out2, calls2, _ = self.render("For a<b and c>d, the flow is positive.")
        self.assertIn("and c>d", "\n".join(calls2))
        self.assertEqual(out2, "For a<b and c>d, the flow is positive.")

        for tag in ('<td class="x">', '<div style="color: red">', '<span data-x="1">',
                    '<th colspan="2">', '</sup>', '</td>', '<br/>', '<br />', '<sup>'):
            with self.subTest(tag=tag):
                self.assertIn(tag, [m.group() for m in tr._PROTECTED.finditer(tag)])
        whole = '<div style="color: red">text</div>'
        self.assertEqual(tr._PROTECTED.sub(lambda m: "M", whole), "MtextM")

    # 2) Currency amounts must not pair into a fake `$...$` formula.
    def test_currency_is_not_inline_math(self):
        self.assertEqual(spans("The system costs $5 per unit and the budget is $10 in total."), [])
        self.assertEqual(spans("The cost is $5.\n\nThe budget rises to $10 next year."), [])
        saved = spans("Capital cost is $5/MWh today. The next paragraph reports $12/kW later.")
        self.assertFalse(any("$5" in s for s in saved), saved)
        self.assertFalse(any("$12" in s for s in saved), saved)
        for src, word in [
            ("The system costs $5 per unit and the budget is $10 in total.", "budget is $10"),
            ("The cost is $5.\n\nThe budget rises to $10 next year.", "budget rises to $10"),
            ("Capital cost is $5/MWh today. The next paragraph reports $12/kW later.",
             "next paragraph reports $12/"),
        ]:
            with self.subTest(src=src):
                out, calls, _ = self.render(src)
                self.assertIn(word, "\n".join(calls))
                self.assertEqual(out, src)
        # A currency amount followed by a real formula must keep the formula intact.
        self.assertEqual(spans("It costs $5 and $x=1$ in total."), ["$x=1$"])

    def test_real_inline_math_is_still_protected(self):
        formulas = [
            r"$P_{i,t}^{\mathrm{DER,avail}}$",
            "$x=1$",
            "$ x $",
            "$100$ EUR/yr",
            r"$1.25\%$",
            "$5/MWh$",
            r"$\alpha \leq \beta$",
            "$a + b$",
        ]
        for formula in formulas:
            with self.subTest(formula=formula):
                self.assertEqual(spans("Value " + formula + " end."), [formula])
        # Escaped dollars and display math keep their previous behaviour.
        self.assertEqual(spans(r"Price \$5 and \$10."), [r"\$", r"\$"])
        out, calls, _ = self.render("$$\nx = \\alpha y\n$$\n\nAfter text.")
        self.assertEqual(out, "$$\nx = \\alpha y\n$$\n\nAfter text.")
        self.assertEqual(calls, ["After text."])

    # 3) Value / abbreviation swaps in _valid_markers.
    def test_marker_swaps_are_rejected(self):
        false_cases = [
            ("The gain of ⟦X0⟧ is ⟦X1⟧.", "⟦X1⟧ 是 ⟦X0⟧ 的增益。", ["DER", "12.5%"]),
            ("The gain of ⟦X0⟧ is ⟦X1⟧.", "⟦X1⟧ 是 ⟦X0⟧ 的增益。", ["DER", "[1]"]),
            ("The gain of ⟦X0⟧ is ⟦X1⟧.", "⟦X1⟧ 是 ⟦X0⟧ 的增益。", ["DER", "$x$"]),
            ("The gain of ⟦X0⟧ is ⟦X1⟧.", "⟦X1⟧ 是 ⟦X0⟧ 的增益。", ["DER", " MW"]),
            ("⟦X0⟧ exceeds ⟦X1⟧.", "⟦X1⟧超过⟦X0⟧。", ["AC", "DC"]),
            ("⟦X0⟧ exceeds ⟦X1⟧.", "⟦X1⟧超过⟦X0⟧。", ["$5$", "$i$"]),
            ("The cost is ⟦X0⟧ with a gain of ⟦X1⟧.", "成本为⟦X1⟧时增益为⟦X0⟧。",
             ["$100$ EUR/yr", "1.25%"]),
            ("The cost is ⟦X0⟧ with a gain of ⟦X1⟧.", "成本为⟦X1⟧时增益为⟦X0⟧。",
             ["$100$ EUR/yr", "$x=1$"]),
        ]
        for src, tgt, saved in false_cases:
            with self.subTest(src=src, saved=saved):
                self.assertFalse(tr._valid_markers(src, tgt, saved))

    def test_legitimate_fronting_still_passes(self):
        # Existing check_marker_recovery.py cases that rely on real direction cues.
        src16 = "Fig. 16. Output current of inverters in ⟦X0⟧ and ⟦X1⟧ at operating point ⟦X2⟧ and ⟦X3⟧."
        saved16 = ["$REGC_1$", "$REGC_2$", "$B_1$", "$B_2$"]
        self.assertTrue(tr._valid_markers(
            src16, "图 16. 运行点 ⟦X2⟧ 和 ⟦X3⟧ 下 ⟦X0⟧ 和 ⟦X1⟧ 逆变器的输出电流。", saved16))
        src_a = "Three constraints require discussion: C8 and C9 (full ⟦X0⟧ power flow via ⟦X1⟧)."
        self.assertTrue(tr._valid_markers(
            src_a, "另有两项约束需要讨论：C8 以及 C9（通过⟦X1⟧实现全⟦X0⟧功率潮流）。", ["AC", "BFS"]))
        self.assertTrue(tr._valid_markers(
            src_a, "另有两项约束需要讨论：C8 以及 C9（通过⟦X1⟧实现全⟦X0⟧功率潮流）。",
            ["$P_{ac}$", "$P_{bfs}$"]))
        src_b = ("The dispatched injection ⟦X0⟧ enters the nodal power balance for the ⟦X1⟧ power flow, "
                 "together with the load and ⟦X2⟧ net power:")
        tgt_b = "调度注入量 ⟦X0⟧ 与负荷及 ⟦X2⟧ 净功率一同进入 ⟦X1⟧ 功率流的节点功率平衡："
        self.assertTrue(tr._valid_markers(
            src_b, tgt_b, [r"$P_{i,t}^{\mathrm{DER,disp}}$", "BFS", "BESS"]))
        src_c = "Constraint C9 enforces the full ⟦X0⟧ power flow through the backward-forward sweep (⟦X1⟧):"
        self.assertTrue(tr._valid_markers(
            src_c, "约束 C9 通过前推回代法（⟦X1⟧）强制实现全部 ⟦X0⟧ 功率流：", ["AC", "BFS"]))
        # cost/math and constraint/index fronting in the existing recovery tests.
        self.assertTrue(tr._valid_markers(
            "It reaches ⟦X0⟧ at ⟦X1⟧.", "成本为⟦X1⟧时达到⟦X0⟧。", ["$a=b$", "$100$ EUR/yr"]))
        self.assertTrue(tr._valid_markers(
            "The thermal limit ⟦X0⟧ applies at each ⟦X1⟧.",
            "每个⟦X1⟧都需满足热约束⟦X0⟧。", [r"$P \leq P_0$", r"$t \in T$"]))
        self.assertTrue(tr._valid_markers(
            "Over ⟦X0⟧ variables for ⟦X1⟧ Oberrhein ⟦X2⟧.",
            "针对⟦X1⟧ Oberrhein 涉及⟦X0⟧ 个变量 ⟦X2⟧。",
            [r"$ 3.86 \times 10^{6} $", "MV", "[11]"]))
        self.assertTrue(tr._valid_markers(
            "Reaching a ⟦X0⟧ gain at ⟦X1⟧, compared with ⟦X2⟧ at ⟦X3⟧.",
            "在⟦X1⟧下实现⟦X0⟧增益，相比之下在⟦X3⟧下为⟦X2⟧。",
            ["1.30%", "$ 1072 \\times 10^{3} $ EUR/yr", "1.25%", "$ 3250 \\times 10^{3} $ EUR/yr"]))

    # 4) Decade plurals are not seconds; real units remain protected.
    def test_decades_are_not_seconds(self):
        self.assertEqual(spans("The 1990s, 1980s and 2000s saw growth."), [])
        self.assertEqual(spans("The 1990S saw growth."), [])
        src = "The 1990s saw rapid growth."
        out, calls, session = self.render(src, lambda _u: "20世纪90年代见证了快速增长。")
        self.assertEqual(out, "20世纪90年代见证了快速增长。")
        self.assertEqual(len(calls), 1)
        self.assertEqual(session.retries, 0)
        for text, unit in [("0s", "s"), ("2s", "s"), ("58.8s", "s"), ("10 ms", " ms"),
                           ("5 kWh", " kWh"), ("5 MW", " MW"), ("3 mA", " mA"),
                           ("2 μs", " μs"), ("7 ns", " ns")]:
            with self.subTest(unit=text):
                self.assertEqual(spans("Value " + text + " end."), [unit])

    # 5) Line-wrap hyphens are repaired before splitting; code/math stay masked.
    def test_line_wrap_hyphens_repaired_before_split(self):
        src = "The opti-\nmisation of the rule-\nbased controller is robust."
        out, calls, _ = self.render(src)
        joined = "\n".join(calls)
        self.assertRegex(joined, r"optimi[sz]ation")
        self.assertRegex(joined, r"rule-?based")
        self.assertNotIn("opti-", joined)
        self.assertNotIn("rule-\n", joined)
        self.assertRegex(out, r"^The optimi[sz]ation of the rule-?based controller is robust\.$")
        # Fenced code is masked before the cleanup and must not be altered/sent.
        code = "```\nvalue = opti-\nmisation()\n```\n\nAfter text."
        out, calls, _ = self.render(code)
        joined = "\n".join(calls)
        self.assertNotIn("opti-", joined)
        self.assertEqual(calls, ["After text."])
        self.assertEqual(out, code)
        # A blank line is a paragraph boundary and must not be merged.
        out, calls, _ = self.render("well-\n\nknown result.")
        joined = "\n".join(calls)
        self.assertNotIn("well-known", joined)
        self.assertNotIn("wellknown", joined)
        self.assertIn("well-", joined)
        self.assertIn("known result.", joined)


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        _tmp.cleanup()
