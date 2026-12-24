"""Page 9 regression: valid duration fronting and non-fatal original-text fallback."""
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

import library as lib
import translate_client as tr
import translations as trs

assert lib.DATA == Path(TMP.name).resolve()
lib.init()
trs.init()

# ---------------------------------------------------------------------------
# 1) "the LP dispatch subproblem is solved over 8760 h" -> Chinese fronts the
#    duration "在 8760 h 时段内求解 LP 调度子问题". " h" is a unit and "over"
#    is a duration modifier; this natural move must not be treated as a swap.
# ---------------------------------------------------------------------------
src = ("Within each generation, each candidate chromosome is decoded, the ⟦X0⟧ dispatch "
       "subproblem is solved over 8760⟦X1⟧, the ⟦X2⟧ power flow is run for all time steps.")
saved = ["LP", " h", "BFS"]
assert tr._role("LP") == "abbreviation" and tr._role(" h") == "unit"
casual = ("在每个周期内，每个候选染色体都会被解码，在8760⟦X1⟧时段内求解⟦X0⟧调度子问题，"
          "对所有时间步长运行⟦X2⟧功率流。")
polished = ("在每个世代内，对每一个候选染色体进行解码，在8760⟦X1⟧时间段内求解⟦X0⟧调度子问题，"
            "对所有时间步长运行⟦X2⟧功率潮流。")
assert tr._valid_markers(src, casual, saved)
assert tr._valid_markers(src, polished, saved)
# The stricter direction checks stay in force for genuinely reversed claims.
assert not tr._valid_markers("The gain of DER is ⟦X0⟧ is ⟦X1⟧.", "⟦X1⟧ 是 ⟦X0⟧ 的增益。", ["DER", "12.5%"])
assert not tr._valid_markers("⟦X0⟧ exceeds ⟦X1⟧.", "⟦X1⟧超过⟦X0⟧。", ["AC", "DC"])
print("PASS duration/unit fronting accepted while reversed claims stay rejected")

# ---------------------------------------------------------------------------
# 1b) Real page-15/16 retry patterns that are valid Chinese restructurings:
#     - a condition percentage fronted before the reported result percentage
#     - "below 0.10% HC gain" -> "HC 增益低于 0.10%"
#     - "(A) ... and (B) ... 分别为 ..." in a respectively construction
# ---------------------------------------------------------------------------
pct_src = ("Consistent with this, the stress test shows that the relative ⟦X0⟧ gain grows as the "
           "network margins tighten (from ⟦X1⟧ in the baseline regime to ⟦X2⟧ under ⟦X3⟧ proportional "
           "load-and-⟦X4⟧ growth).")
pct_tgt = ("与此一致的是，压力测试表明，相对⟦X0⟧增益随网络边际的收紧而增大"
           "（从基线状态下的⟦X1⟧增至⟦X3⟧比例负荷与⟦X4⟧增长下的⟦X2⟧）。")
pct_saved = ["HC", "1.30%", "1.71%", "50%", "DER"]
assert tr._valid_markers(pct_src, pct_tgt, pct_saved)
# Without the "under ... growth" fronting cue, reversing two percentages stays invalid.
assert not tr._valid_markers("From ⟦X0⟧ to ⟦X1⟧.", "从⟦X1⟧到⟦X0⟧。", ["1.30%", "1.25%"])

measure_src = ("Third, ⟦X0⟧ enhancement on ⟦X1⟧ Oberrhein is a distributed planning problem. "
               "The best single-unit solution achieves below ⟦X2⟧ ⟦X3⟧ gain, which confirms that the "
               "binding constraints are spread across the feeder network and cannot be resolved by one installation.")
measure_tgt = ("第三，在⟦X1⟧ 上奥弗赖因进行的⟦X0⟧增强属于分布式规划问题。最优单单元方案实现的⟦X3⟧增益低于⟦X2⟧，"
               "这证实约束条件分布于馈线网络中，无法通过单个装置解决。")
assert tr._valid_markers(measure_src, measure_tgt, ["HC", "MV", "0.10%", "HC"])
assert not tr._valid_markers("The system achieves ⟦X0⟧ ⟦X1⟧ gain.", "⟦X1⟧增益⟦X0⟧。", ["0.10%", "HC"])

resp_src = ("At the knee point under the Base scenario, it reaches ⟦X0⟧ (⟦X1⟧ gain ⟦X2⟧ over ⟦X3⟧) at ⟦X4⟧, "
            "compared with ⟦X5⟧ for VRFB ( ⟦X6⟧) and ⟦X7⟧ for PbA ( ⟦X8⟧).")
resp_tgt = ("在基准情景下的拐点处，其在⟦X4⟧时达到⟦X0⟧（⟦X1⟧增益⟦X2⟧相较于⟦X3⟧），相比之下，"
            "VRFB的⟦X5⟧与PbA的⟦X7⟧则分别为⟦X6⟧和⟦X8⟧。")
resp_saved = [r"$\alpha_{\text{eff}}^{*}=3.717$", "HC", r"$1.30\%$", r"$\alpha_{\text{base}}=3.669$",
              r"$1072\times10^{3}$ EUR/yr", r"$3250\times10^{3}$ EUR/yr", r"$1.25\%$",
              r"$1410\times10^{3}$ EUR/yr", r"$1.18\%$"]
assert tr._valid_markers(resp_src, resp_tgt, resp_saved)
# The same kind of swap without the respectively construction is still rejected.
assert not tr._valid_markers("Cost is ⟦X0⟧, compared with ⟦X1⟧ for VRFB and ⟦X2⟧ for PbA.",
                             "成本为⟦X1⟧，而PbA为⟦X2⟧和VRFB的⟦X0⟧。", resp_saved[4:8])
print("PASS condition-percent, measure and respectively fronting accepted; unmotivated swaps rejected")

# Real page-9/page-14 patterns from the Temporal-Surrogate and energies papers:
# comparative "higher X than Y" -> "比 Y 更高的 X", attribution moved to the
# sentence start, and a post-modifier "X concerning specific Y" -> "与 Y 相关的 X".
comp_src = ("For this larger real-world system, the results show that the SLR methods can achieve "
            "higher operational ⟦X0⟧ than the ⟦X1⟧ at certain ⟦X2⟧ buses, as well as a greater total ⟦X3⟧ overall.")
comp_tgt = ("对于这一较大的真实世界系统，结果表明，在特定的⟦X2⟧节点上，SLR方法能够实现比⟦X1⟧更高的运行⟦X0⟧，"
            "同时整体总⟦X3⟧也更大。")
assert tr._valid_markers(comp_src, comp_tgt, ["HC", "MILP", "PV", "HC"])
attr_src = ("Decreasing harmonic voltage can lead to a ⟦X0⟧ improvement in ⟦X1⟧ "
            "according to the author of ⟦X2⟧.")
attr_tgt = "根据⟦X2⟧的作者所述，降低谐波电压可带来⟦X1⟧方面的⟦X0⟧改善。"
assert tr._valid_markers(attr_src, attr_tgt, ["12%", "HC", "[93]"])
mod_src = "A suitable ⟦X0⟧ quantification method is selected to assess the ⟦X1⟧ concerning that specific ⟦X2⟧."
mod_tgt = "随后选择合适的⟦X0⟧量化方法，以评估与特定⟦X2⟧相关的⟦X1⟧。"
assert tr._valid_markers(mod_src, mod_tgt, ["HC", "HC", "DER"])
print("PASS comparative, attribution and concerning-modifier fronting accepted")


def render(source, answer):
    session = tr.TranslationSession(settings={})
    requests = []
    def request(path, payload, cancel, timeout=90):
        if path == "/v1/models":
            return {"data": [{"id": "test"}]}
        if path == "/tokenize":
            return {"tokens": [1]}
        assert path == "/v1/chat/completions"
        user = payload["messages"][1]["content"]
        requests.append((session.retry_reason, payload.get("temperature", 0.0), user))
        text = answer(user, len(requests))
        return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
    with patch.object(tr, "_request", request):
        out = session.translate(source, threading.Event())
    return out, session, requests


# ---------------------------------------------------------------------------
# 2) Only the paragraph that cannot be validated keeps its original text.
#    Neighbouring paragraphs on the same page are still translated and the
#    whole call completes normally (no TranslationError / page failure).
# ---------------------------------------------------------------------------
mixed = "Good $x$.\n\nBad $y$ and $z$.\n\nAlso good $w$."

def answer(user, n):
    # The middle paragraph always comes back with an unusable marker layout.
    out = []
    for line in user.split("\n\n"):
        if ("Bad" in line or "$y$" in line or "$z$" in line
                or "⟦X1⟧" in line or "⟦X2⟧" in line):
            out.append("坏⟦X1⟧⟦X1⟧了")
        else:
            out.append(line.replace("Also good", "也好").replace("Good", "好"))
    return "\n\n".join(out)

out, session, requests = render(mixed, answer)
parts = out.split("\n\n")
assert parts == ["好 $x$.", "Bad $y$ and $z$.", "也好 $w$."], parts
assert session.review_blocks == 1, session.review_blocks
assert session.last_notices and "保留原文" in session.last_notices[0], session.last_notices
assert len(requests) <= tr.MAX_RETRIES + 1, len(requests)
assert tr._active_session.get() is None and session.saved == []
# It is a warning/notice, not a fatal job error; the fallback text keeps all formulas.
assert "Bad $y$ and $z$." in out and "⟦" not in out
print("PASS unresolved paragraph keeps source while neighbours translate; no page error")

# ---------------------------------------------------------------------------
# 3) A rejected model output during automatic validation also falls back
#    instead of raising. (Model transport/service errors remain real errors.)
# ---------------------------------------------------------------------------
source = "The model uses plain text only."
out, session, requests = render(source, lambda user, n: "")
assert out == source and session.last_notices, (out, session.last_notices)
# Empty content is rejected inside _translate_raw and then falls back safely.
print("PASS invalid model completion degrades to original text without aborting")

# ---------------------------------------------------------------------------
# 4) Notices are persisted alongside untranslated-word warnings; old list-only
#    notes remain readable.
# ---------------------------------------------------------------------------
with lib.db() as c:
    c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('NOTE','note.pdf',1,'done','pdf')")
    c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('NOTE',1,'Text $x$.',1,1)")

class _FakeClient:
    last_warnings = ["configuration"]
    last_notices = ["有 1 处未能通过自动校验，已保留原文，请核对后重译。"]
    def translate(self, source, stop):
        return "文本 $x$。"

job = object.__new__(trs._Job)
job.client = _FakeClient()
job.stop = threading.Event()
job.metrics = None
job.discipline = "electrical"
assert trs._Job._translate_page(job, "Text $x$.", ("NOTE", 1, 1, 0), None, None)
got = trs.fetch("NOTE", 1)
assert got["md"] == "文本 $x$。", got
assert got["warnings"] == ["configuration"], got
assert got["notices"] == ["有 1 处未能通过自动校验，已保留原文，请核对后重译。"], got
with lib.db() as c:
    c.execute("UPDATE translation_notes SET notes=? WHERE doc='NOTE' AND number=1",
              (json.dumps(["legacy", "words"]),))
got = trs.fetch("NOTE", 1)
assert got["warnings"] == ["legacy", "words"] and "notices" not in got, got
print("PASS translation notes keep warnings/notices and stay backward compatible")
print("ALL TRANSLATION REVIEW-FALLBACK CHECKS PASSED")
