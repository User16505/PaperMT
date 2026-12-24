"""No network: exercise paragraph alignment, bounded retries and protected spans."""
from pathlib import Path
import re
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import translate_client as tr


class Recovery(unittest.TestCase):
    def render(self,src,answer):
        self.requests=[]
        self.temps=[]
        self.s=tr.TranslationSession(settings={})
        def request(path,payload,cancel,timeout=90):
            if path=="/v1/models":return {"data":[{"id":"test"}]}
            if path=="/tokenize":return {"tokens":[1]}
            self.assertEqual(path,"/v1/chat/completions")
            system=payload["messages"][0]["content"]
            self.assertTrue(system==tr.SYSTEM_PROMPT or system.startswith(tr.SYSTEM_PROMPT+"\n"))
            user=payload["messages"][1]["content"]
            self.requests.append((self.s.retry_reason,user))
            self.temps.append(payload.get("temperature", 0.0))
            text=answer(user,len(self.requests))
            return {"choices":[{"message":{"content":text},"finish_reason":"stop"}]}
        with patch.object(tr,"_request",request):
            return self.s.translate(src,threading.Event())

    def test_model_notation_and_parameter_set_do_not_break_the_sentence(self):
        source="Under AR(1) PV-forecast noise, 97–100% of cases.\n\nUse the parameter set, then ARIMA(1, 2, 3)."
        self.assertEqual(self.render(source,lambda s,n:s),source)
        self.assertGreaterEqual(len(self.requests),1)
        self.assertEqual(self.requests[0][1].count("\n\n"),1)
        self.assertIn("parameter set,",self.requests[0][1])
        self.assertNotIn("AR(1)",self.requests[0][1])
        self.assertNotIn("97",self.requests[0][1])

    def test_local_repair_and_qualifier_move(self):
        src=r"The thermal limit $P \leq P_0$ applies at each $t \in T$."
        result=self.render(src,lambda s,n:"每个⟦X1⟨]都需满足热约束⟦X0⟧。")
        self.assertEqual(result,r"每个$t \in T$都需满足热约束$P \leq P_0$。")
        self.assertEqual(len(self.requests),1)

    def test_price_and_unit_stay_together(self):
        src="It reaches $a=b$ at $100$ EUR/yr."
        result=self.render(src,lambda s,n:"成本为⟦X1⟧时达到⟦X0⟧。")
        self.assertEqual(result,"成本为$100$ EUR/yr时达到$a=b$。")
        self.assertEqual(len(self.requests),1)

    def test_plain_percentage_and_cost_qualifier_move(self):
        src=(r"Reaching a 1.30% gain at $ 1072 \times 10^{3} $ EUR/yr, "
             r"compared with 1.25% at $ 3250 \times 10^{3} $ EUR/yr.")
        result=self.render(src,lambda s,n:"在⟦X1⟧下实现⟦X0⟧增益，相比之下在⟦X3⟧下为⟦X2⟧。")
        self.assertEqual(result,r"在$ 1072 \times 10^{3} $ EUR/yr下实现1.30%增益，相比之下在$ 3250 \times 10^{3} $ EUR/yr下为1.25%。")
        self.assertEqual(len(self.requests),1)
        # Never allow two plain percentages or a percentage and a citation to swap.
        self.assertFalse(tr._valid_markers("From ⟦X0⟧ to ⟦X1⟧.","从⟦X1⟧到⟦X0⟧。",["1.30%","1.25%"]))
        self.assertFalse(tr._valid_markers("Gain ⟦X0⟧ in ⟦X1⟧.","⟦X1⟧中增益⟦X0⟧。",["1.30%","[1]"]))

    def test_chinese_math_modifier_and_condition_fronting(self):
        # Quantifier fronting: "$P = 0$ for all $i, t$" -> "对所有 $i, t$ 均有 $P = 0$"
        src1 = r"We have $P = 0$ for all $i, t$. This ensures $f_1 = \overline{\alpha}$ at $\alpha = 0$."
        res1 = self.render(src1, lambda s, n: "对所有⟦X1⟧均有⟦X0⟧。这确保在⟦X3⟧时⟦X2⟧成立。")
        self.assertEqual(res1, r"对所有$i, t$均有$P = 0$。这确保在$\alpha = 0$时$f_1 = \overline{\alpha}$成立。")
        self.assertEqual(len(self.requests), 1)
        # Post-modifier fronting: "extreme $\alpha$ values near the upper bound $\overline{a}$"
        src2 = r"Non-convergence occurred for extreme $\alpha$ values near the upper bound $\overline{a}$."
        res2 = self.render(src2, lambda s, n: "非收敛发生在接近上限⟦X1⟧附近的极端⟦X0⟧值处。")
        self.assertEqual(res2, r"非收敛发生在接近上限$\overline{a}$附近的极端$\alpha$值处。")
        self.assertEqual(len(self.requests), 1)
        # Quantifier fronting past a citation: "passed to solver [45] for each $t \in T$."
        src3 = r"Injected power is passed to the solver [45] for each $t \in \mathcal{T}$."
        res3 = self.render(src3, lambda s, n: "注入功率传递给每个⟦X1⟧的求解器⟦X0⟧。")
        self.assertEqual(res3, r"注入功率传递给每个$t \in \mathcal{T}$的求解器[45]。")
        self.assertEqual(len(self.requests), 1)
        # Post-modifier with citation fronting past math: "figures of $\eta$ for stacks [5,46]."
        src3b = r"Recent demonstrations report higher figures of $\eta^{rt} \approx 0.70$ for optimised stacks [5,46]."
        res3b = self.render(src3b, lambda s, n: "近期示范报告了优化堆叠⟦X1⟧的更高⟦X0⟧值。")
        self.assertEqual(res3b, r"近期示范报告了优化堆叠[5,46]的更高$\eta^{rt} \approx 0.70$值。")
        self.assertEqual(len(self.requests), 1)
        # `et al. [36].` must stay within one English sentence when splitting.
        self.assertEqual(len(tr._split_en("Drawn from Mongird et al. ⟦X0⟧. Next sentence.")), 2)
        # Abbreviation-abbreviation and unit-math fronting ("BESS ... under DER", "$Z$ for 20 kV").
        src4 = r"Impedance $Z$ for a 20 kV unit isolates BESS sizing under a fixed DER pattern."
        res4 = self.render(src4, lambda s, n: "对于20⟦X1⟧单元的阻抗⟦X0⟧隔离了在固定⟦X3⟧模式下⟦X2⟧定容。")
        self.assertEqual(res4, r"对于20 kV单元的阻抗$Z$隔离了在固定DER模式下BESS定容。")
        self.assertEqual(len(self.requests), 1)
        # Dense pages chunk at MAX_BATCH_MARKERS with local IDs (preventing counter drift).
        dense = "\n\n".join(f"Para {i} has $x_{i}$ and $y_{i}$." for i in range(15))
        self.assertEqual(self.render(dense, lambda s, n: s), dense)
        self.assertGreater(len(self.requests), 1)
        self.assertTrue(all("⟦X20⟧" not in u for _, u in self.requests))
        # Bare coordinate swap without fronting cue must still fail.
        self.assertFalse(tr._valid_markers("Apply ⟦X0⟧ to ⟦X1⟧.", "将⟦X1⟧应用于⟦X0⟧。", ["$x$", "$y$"]))
        self.assertFalse(tr._valid_markers("Compare ⟦X0⟧ with ⟦X1⟧.", "将⟦X1⟧与⟦X0⟧比较。", ["$x$", "$y$"]))

    def test_inverted_closing_bracket_and_consecutive_ids(self):
        src="Rates $x$ $y$ and $z$."
        result=self.render(src,lambda s,n:"比率⟦X0⟦⟦X1⟩和⟦X2⟦。")
        self.assertEqual(result,"比率$x$ $y$和$z$。")
        self.assertEqual(len(self.requests),1)
        self.assertFalse(tr._valid_markers("⟦X0⟧ ⟦X1⟧",tr._BROKEN_CLOSE.sub(r"⟦X\1⟧","⟦X0⟦X1⟧"),["$x$","$y$"]))

    def test_duplicate_missing_unknown_or_swapped_id(self):
        for bad in ("结果⟦X0⟧和⟦X0⟧","结果⟦X1⟧","结果⟦X0⟧和⟦X5⟧","结果⟦X1⟧和⟦X0⟧","结果⟦X0⟧和⟦X1⟧⟦"):
            with self.subTest(bad=bad):
                # When literal unmask also fails (mock returns shards without $x$/$y$),
                # recovery falls through cleanly to packed shard interleaving.
                result=self.render("Use $x$ and $y$ now",lambda s,n:bad if n==1 else "使用\n\n以及\n\n现在")
                self.assertEqual(result,"使用 $x$ 以及 $y$ 现在")
                self.assertEqual(self.requests[-1], ("marker","Use\n\nand\n\nnow"))

    def test_targeted_and_full_literal_unmask_recovery(self):
        # Page 8 pattern: model drops opaque ⟦X1⟧ ("MV") while keeping $3.86$ and [11].
        src = r"Over $ 3.86 \times 10^{6} $ variables for MV Oberrhein [11]."
        def answer(s, n):
            if n == 1:
                return "针对 Oberrhein 涉及 ⟦X0⟧ 个变量 ⟦X2⟧。"
            self.assertIn("MV Oberrhein", s)
            self.assertIn("⟦X0⟧", s)
            return "针对 MV Oberrhein 涉及 ⟦X0⟧ 个变量 ⟦X2⟧。"
        out = self.render(src, answer)
        self.assertEqual(out, r"针对 MV Oberrhein 涉及 $ 3.86 \times 10^{6} $ 个变量 [11]。")
        self.assertEqual(len(self.requests), 2)

        # Full unmask handles harmless whitespace normalization inside $ ... $ losslessly.
        src2 = r"Value $ a + b $ equals $ c $."
        def answer2(s, n):
            if n == 1:
                return "值坏了。"
            self.assertEqual(s, src2)
            return "值 $a+b$ 等于 $c$。"
        out2 = self.render(src2, answer2)
        self.assertEqual(out2, r"值 $ a + b $ 等于 $ c $。")

    def test_sentence_split_and_abbreviation_dots(self):
        # 1 English sentence split into 2 Chinese sentences with valid fronting.
        src = "See Fig. 1 for $a$ at $b$."
        out = self.render(src, lambda s, n: "参见图 1。在⟦X1⟧时为⟦X0⟧。")
        self.assertEqual(out, "参见图 1。在$b$时为$a$。")
        self.assertEqual(len(self.requests), 1)
        # Sentence-level isolation preserves already-valid sentences inside a paragraph.
        para = "First $x$ works. Second $y$ breaks."
        def answer(s, n):
            if n == 1:
                return "第一句⟦X0⟧正常。第二句坏了。"
            if s == "Second $y$ breaks.":
                return "第二句$y$坏了。"
            return "无法修复"
        self.assertEqual(self.render(para, answer), "第一句$x$正常。第二句$y$坏了。")

    def test_percentage_comparison_does_not_permit_generic_swaps(self):
        for pct in (r"$ 1.30\% $", "1.30%"):
            saved=[pct,"$a=3.6$"]
            src="HC gain ⟦X0⟧ over ⟦X1⟧"
            tgt="相对于 ⟦X1⟧的 HC 增益为 ⟦X0⟧"
            self.assertTrue(tr._valid_markers(src,tgt,saved))
            self.assertFalse(tr._valid_markers(src,"⟦X1⟧大于⟦X0⟧",saved))
            self.assertFalse(tr._valid_markers("X ⟦X0⟧ Y ⟦X1⟧",tgt,saved))
        self.assertFalse(tr._valid_markers("HC gain ⟦X0⟧ over ⟦X1⟧","相对于 ⟦X1⟧的 HC 增益为 ⟦X0⟧",["$x$","$y$"]))
        self.assertEqual(tr._role("DERs"),"abbreviation")
        self.assertEqual(tr._role("DoD"),"abbreviation")

    def test_inline_abbreviations_and_notation_spacing(self):
        src="AR(1) PV forecasts, LP and DoD on MV Oberrhein."
        self.assertEqual(self.render(src,lambda s,n:s.replace("⟧ ","⟧")),src)
        self.assertNotIn("DoD",self.requests[0][1])
        self.assertNotIn("LP",self.requests[0][1])

    def test_cross_sentence_move_is_not_allowed(self):
        self.assertFalse(tr._valid_markers("Use ⟦X0⟧. Now pay ⟦X1⟧.","支付⟦X1⟧。值为⟦X0⟧。",["$x$","$1$ EUR/yr"]))
        self.assertFalse(tr._valid_markers("Pay ⟦X0⟧ and ⟦X1⟧.","支付⟦X1⟧和⟦X0⟧。",["$2$ EUR/yr","$1$ EUR/yr"]))

    def test_retry_only_broken_paragraph(self):
        src="First $x$.\n\nThen $y$.\n\nLast $z$."
        def answer(s,n):
            if n==1:return "首段⟦X0⟧。\n\n中段。\n\n末段⟦X2⟧。"
            self.assertEqual(s,"Then ⟦X1⟧.")
            return "中段⟦X1⟧。"
        self.assertEqual(self.render(src,answer),"首段$x$。\n\n中段$y$。\n\n末段$z$。")
        self.assertEqual(len(self.requests),2)

    def test_anchor_and_single_newline(self):
        src="First $x$.\n\nInterlude.\n\nLast $y$."
        self.assertEqual(self.render(src,lambda s,n:s.replace("\n\n","\n")),src)
        self.assertEqual(len(self.requests),1)
        self.assertEqual(self.render(src,lambda s,n:s.replace("Interlude.\n\n","") if n==1 else s),src)
        self.assertEqual(self.requests[1:],[("structure","Interlude.")])

    def test_budget_shared_across_recursive_repairs(self):
        src="\n\n".join("Paragraph "+str(i) for i in range(33))
        # Exhausting the automatic-repair budget no longer fails the page:
        # unresolved paragraphs keep their exact original text and the rest of
        # the task continues with a non-fatal notice.
        self.assertEqual(self.render(src,lambda s,n:s.replace("\n"," ")),src)
        # Per-line fallback continues with normal (uncharged) calls for other
        # chunks, but charged repair retries stay within the shared budget.
        self.assertLessEqual(sum(1 for reason, _ in self.requests if reason),tr.MAX_RETRIES)
        self.assertLessEqual(len(self.requests),tr.MAX_RETRIES+5)
        self.assertTrue(self.s.last_notices)
        self.assertEqual(self.s.saved,[])
        self.assertIsNone(tr._active_session.get())

    def test_marker_recovery_bounded_shard_fallback_and_cap(self):
        # Small paragraph whose packed "\n\n" merges falls back to bounded per-shard recovery.
        def answer(s, n):
            if "\n\n" in s or "⟦" in s or "$" in s:
                return "合并了一段"
            return {"Before": "之前", "and": "和", "after.": "之后。"}[s]
        self.assertEqual(self.render("Before $x$ and $y$ after.", answer), "之前 $x$ 和 $y$ 之后。")
        # Too many shards to fit inside remaining MAX_RETRIES keeps the original
        # paragraph instead of exploding or aborting the page.
        many = " ".join(f"w{i} $x_{i}$" for i in range(9)) + " end."
        self.assertEqual(self.render(many, lambda s, n: "合并了一段"), many)
        self.assertTrue(self.s.last_notices)
        self.assertLessEqual(len(self.requests), tr.MAX_RETRIES + 1)

    def test_tier5_warm_rescue_breaks_greedy_marker_dead_end(self):
        # Simulate a dense paragraph whose temp=0 passes (including shard repair) fail,
        # but the Tier 5 warm resample (temperature > 0) recovers all markers cleanly.
        many = " ".join(f"item{i} $v_{i}$" for i in range(8)) + " done."
        seen_temps = []

        def req(path, payload, cancel, timeout=90):
            if path == "/v1/models":
                return {"data": [{"id": "fake"}]}
            if path == "/tokenize":
                return {"tokens": list(payload["content"])}
            temp = payload.get("temperature", 0.0)
            seen_temps.append(temp)
            user = payload["messages"][1]["content"]
            if temp > 0:
                # Warm sample succeeds with all markers preserved cleanly.
                out = user.replace("item", "项").replace("done.", "完成。")
            else:
                # Greedy temp=0 keeps failing both masked and packed shard paths.
                out = "合并了一段"
            return {"choices": [{"finish_reason": "stop", "message": {"content": out}}]}

        s = tr.TranslationSession(settings={"prompt": tr.SYSTEM_PROMPT, "skip_references": True})
        with patch.object(tr, "_request", req):
            res = s.translate(many, threading.Event())
        self.assertIn("$v_0$", res)
        self.assertIn("$v_7$", res)
        self.assertIn("完成。", res)
        self.assertTrue(any(t > 0 for t in seen_temps), seen_temps)

    def test_stray_marker_and_small_structure_unwind_recover(self):
        # 1. Stray hallucinated marker on markerless prose recovers via one warm retry.
        def stray(s, n):
            return "意外⟦X9⟧标记" if n == 1 else "正常中文译文。"
        self.assertEqual(self.render("Plain prose line.", stray), "正常中文译文。")
        self.assertEqual(self.temps, [0.0, 0.25])

        # 2. Stubborn 4-line sub-batch inside structure retry unwinds directly to 1-line
        #    calls instead of wasting intermediate 2-line retries (6 retries total vs 8).
        src = "\n\n".join(f"Line {i}" for i in range(8))
        def merge_first_half(s, n):
            if "\n\n" in s and "Line 0" in s:
                return "merged"
            return "\n\n".join("译" + p for p in s.split("\n\n"))
        res = self.render(src, merge_first_half)
        self.assertEqual(res, "\n\n".join(f"译Line {i}" for i in range(8)))
        two_line_calls = [u for _r, u in self.requests if u.count("\n\n") == 1]
        self.assertEqual(two_line_calls, [])
        self.assertEqual(len(self.requests), 7)  # 1 initial + 1 (first 4) + 4 (1-line) + 1 (second 4)

    def test_coordinated_at_clause_fronting_allowed_but_coord_swap_rejected(self):
        # IEEE Fig. 16 & Fig. 17 pattern: "in REGC1 and REGC2 at operating point B1 and B2"
        # -> "运行点 B1 和 B2 下 REGC1 和 REGC2 的..." or "在运行点 B1 和 B2 下，REGC1 和 REGC2..."
        src16 = "Fig. 16. Output current of inverters in ⟦X0⟧ and ⟦X1⟧ at operating point ⟦X2⟧ and ⟦X3⟧."
        saved = ["$REGC_1$", "$REGC_2$", "$B_1$", "$B_2$"]
        self.assertTrue(tr._valid_markers(src16, "图 16. 运行点 ⟦X2⟧ 和 ⟦X3⟧ 下 ⟦X0⟧ 和 ⟦X1⟧ 逆变器的输出电流。", saved))
        self.assertTrue(tr._valid_markers(src16, "图 16. 在运行点 ⟦X2⟧ 和 ⟦X3⟧ 下，⟦X0⟧ 和 ⟦X1⟧ 逆变器的输出电流。", saved))
        # Must STILL reject swapping coordinated operands (REGC1 <-> REGC2 or B1 <-> B2)!
        self.assertFalse(tr._valid_markers(src16, "图 16. 运行点 ⟦X3⟧ 和 ⟦X2⟧ 下 ⟦X0⟧ 和 ⟦X1⟧ 逆变器的输出电流。", saved))
        self.assertFalse(tr._valid_markers(src16, "图 16. 运行点 ⟦X2⟧ 和 ⟦X3⟧ 下 ⟦X1⟧ 和 ⟦X0⟧ 逆变器的输出电流。", saved))

    def test_dual_abbreviation_and_via_together_with_fronting(self):
        # Mixed-case abbreviations (SoC, SoH, DoD) must classify as "abbreviation", not "code".
        for abbr in ("SoC", "SoCs", "SoH", "DoD", "BFS", "BESS", "HV/MV", "V2G"):
            self.assertEqual(tr._role(abbr), "abbreviation")
        self.assertEqual(tr._role("True"), "code")
        # Page 7 dual-abbreviation inversions ("full AC power flow via BFS", "for the BFS power flow, together with ... BESS").
        src_a = "Three constraints require discussion: C8 and C9 (full ⟦X0⟧ power flow via ⟦X1⟧)."
        self.assertTrue(tr._valid_markers(src_a, "另有两项约束需要讨论：C8 以及 C9（通过⟦X1⟧实现全⟦X0⟧功率潮流）。", ["AC", "BFS"]))
        self.assertTrue(tr._valid_markers(src_a, "另有两项约束需要讨论：C8 以及 C9（通过⟦X1⟧实现全⟦X0⟧功率潮流）。", ["$P_{ac}$", "$P_{bfs}$"]))
        src_b = "The dispatched injection ⟦X0⟧ enters the nodal power balance for the ⟦X1⟧ power flow, together with the load and ⟦X2⟧ net power:"
        tgt_b = "调度注入量 ⟦X0⟧ 与负荷及 ⟦X2⟧ 净功率一同进入 ⟦X1⟧ 功率流的节点功率平衡："
        self.assertTrue(tr._valid_markers(src_b, tgt_b, [r"$P_{i,t}^{\mathrm{DER,disp}}$", "BFS", "BESS"]))
        self.assertTrue(tr._valid_markers(src_b, tgt_b, [r"$P_{i,t}^{\mathrm{DER,disp}}$", "$F_1$", "$F_2$"]))
        src_c = "Constraint C9 enforces the full ⟦X0⟧ power flow through the backward-forward sweep (⟦X1⟧):"
        self.assertTrue(tr._valid_markers(src_c, "约束 C9 通过前推回代法（⟦X1⟧）强制实现全部 ⟦X0⟧ 功率流：", ["AC", "BFS"]))
        # Bare coordinate swaps between two abbreviations ("AC and DC" -> "DC 和 AC") must still fail.
        self.assertFalse(tr._valid_markers("Compare ⟦X0⟧ and ⟦X1⟧.", "比较⟦X1⟧和⟦X0⟧。", ["AC", "DC"]))


if __name__=="__main__":
    unittest.main()
