"""Quality-normalisation checks from real distribution-network papers (offline)."""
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

def fix(src, dst):
    return g.refine_translation(src, dst, [], electrical=True)

# "export" in a distribution network is power delivered to the grid, not trade.
assert fix("The DNSP computes dynamic export limits for prosumers.",
           "DNSP 为产消者计算动态出口限制。") == "DNSP 为产消者计算动态外送功率限制。"
assert fix("It incurs expected export power and export limits.",
           "这带来预期出口功率和出口限值。") == "这带来预期外送功率和外送功率限值。"
assert fix("Prosumers export power to the grid and import power at other times.",
           "产消者向电网出口电力，并在其他时段从电网进口电力。") == "产消者向电网外送电力，并在其他时段从电网输入电力。"
# Without the English source term this is never touched (e.g. a real trade export).
assert fix("The report discusses trade exports.", "报告讨论了出口限制。") == "报告讨论了出口限制。"

# "unleased" CES capacity is capacity not rented, not capacity un-released/unopened.
assert fix("DNSP calculates the charging power of the unleased capacity of the CES.",
           "DNSP 计算未释放的 CES 容量充电功率。") == "DNSP 计算未出租的 CES 容量充电功率。"
assert fix("Similar to the unleased portion, the SOC is updated.",
           "与 CES 未开放部分类似，SOC 会被更新。") == "与 CES 未出租部分类似，SOC 会被更新。"
assert fix("No such source word here.", "设备未开放。") == "设备未开放。"

# Power-network congestion is blocking/congestion, not traffic jam wording.
assert fix("The OPF formulation considers OV and line congestion constraints.",
           "该 OPF 公式考虑了过压和线路拥堵约束。") == "该 OPF 公式考虑了过压和线路阻塞约束。"
assert fix("Traffic congestion in the city.", "城市交通拥堵。") == "城市交通拥堵。"

# The small model occasionally leaves the domain term in English.
assert fix("At each time t, prosumer h updates the SOC of its leased CES portion.",
           "在每个时间 t，由 prosumer h 更新其租赁 CES 部分的 SOC。") == "在每个时间 t，由 产消者 h 更新其租赁 CES 部分的 SOC。"
assert fix("Prosumers can manage their assets.", "prosumers 可以管理其资产。").startswith("产消者 可以")

# An untranslated English paragraph that happens to contain a semicolon must
# still be reported as a suspected omission (it is prose, not source code).
english_para = (
    "The results support three main points. First, the framework produces credible values "
    "because annual dispatch optimisation is coupled with full-network feasibility checks; "
    "on a benchmark that already starts with ample headroom, the gains are necessarily modest.")
flagged = g.find_untranslated_english_words(english_para)
assert "framework" in flagged and "headroom" in flagged, flagged
print("PASS prose with semicolons is still detected as untranslated English")

# Personal names in the author byline are protected verbatim, while the
# affiliation text after them is still handed to the translator.
saved = []
ieee = ("# Temporal Surrogate Lagrangian Decomposition\n\n"
        "Jingtao Qin, Member, IEEE, Hongbo Sun, Senior Member, IEEE, Nanpeng Yu, Senior Member, IEEE\n\n"
        "Abstract—The increasing penetration of distributed energy resources.\n")
protected = tc._protect_author_bylines(ieee, saved)
assert saved == ["Jingtao Qin, Member, IEEE, Hongbo Sun, Senior Member, IEEE, Nanpeng Yu, Senior Member, IEEE"], saved
protected = tc._BYLINE_SENTINEL_RE.sub(lambda m: f"⟦B{m.group(1)}⟧", protected)
assert protected.startswith("# Temporal Surrogate Lagrangian Decomposition\n\n⟦B0⟧\n\nAbstract"), protected

saved = []
mdpi = ("# Advances in Hosting Capacity Assessment\n\n"
        "Naveed Ali Brohi $^{1,*,\\dagger}$, Gokul Thirunavukkarasu $^{1,*,\\dagger}$ and Saad Mekhilef $^{1,3,\\dagger}$ "
        "$^{1}$ Siemens Swinburne Energy Transition Hub, School of Engineering, Australia\n")
protected = tc._protect_author_bylines(mdpi, saved)
assert saved == ["Naveed Ali Brohi $^{1,*,\\dagger}$, Gokul Thirunavukkarasu $^{1,*,\\dagger}$ and Saad Mekhilef $^{1,3,\\dagger}$"], saved
protected = tc._BYLINE_SENTINEL_RE.sub(lambda m: f"⟦B{m.group(1)}⟧", protected)
assert "⟦B0⟧ $^{1}$ Siemens Swinburne Energy Transition Hub" in protected, protected

saved = []
springer = ("# Non-Firm Grid Connections\n\n"
            "Manuel Romeo Monterde $^{1}$ · Erik F. Alvarez $^{1,2}$ · Orlando Valarezo $^{1}$\n\n"
            "Accepted: 11 June 2025\n")
protected = tc._protect_author_bylines(springer, saved)
assert saved == ["Manuel Romeo Monterde $^{1}$ · Erik F. Alvarez $^{1,2}$ · Orlando Valarezo $^{1}$"], saved

saved = []
plain_abstract = "# A Title\n\nThis paper presents a novel method for planning networks.\n"
assert tc._protect_author_bylines(plain_abstract, saved) == plain_abstract and saved == []

# The author block remains English in the final translated page.
byline = "Jingtao Qin, Member, IEEE, Hongbo Sun, Senior Member, IEEE"
page = f"# A Translated Title\n\n{byline}\n\nAbstract—This is the abstract text to translate into Chinese."
session = tc.TranslationSession(settings={})
import threading
from unittest.mock import patch
def request(path, payload, cancel, timeout=90):
    if path == "/v1/models": return {"data": [{"id": "test"}]}
    if path == "/tokenize": return {"tokens": [1]}
    system, user = payload["messages"][0]["content"], payload["messages"][1]["content"]
    if "entire paragraph" in system:
        return {"choices": [{"message": {"content": user.replace("This is the abstract text to translate into Chinese.",
                                                                  "这是需要翻译成中文的摘要正文。")}, "finish_reason": "stop"}]}
    if user.strip() == "A Translated Title":
        return {"choices": [{"message": {"content": "一个翻译后的标题"}, "finish_reason": "stop"}]}
    if user.startswith("Abstract"):
        return {"choices": [{"message": {"content": "摘要——这是需要翻译成中文的摘要正文。"}, "finish_reason": "stop"}]}
    return {"choices": [{"message": {"content": user}, "finish_reason": "stop"}]}
with patch.object(tc, "_request", request):
    out = session.translate(page, threading.Event())
assert byline in out, out
assert "摘要" in out and "这是需要翻译成中文的摘要正文" in out, out
print("PASS author bylines protected verbatim while surrounding body text still translates")
print("ALL TRANSLATION QUALITY-RULE CHECKS PASSED")
