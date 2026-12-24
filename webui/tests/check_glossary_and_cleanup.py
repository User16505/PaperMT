"""Offline verification for P2 broken-hyphen cleanup, auto-glossary + CSV merge,
prompt upgrade, and post-translation untranslated-word detection.
"""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
import glossary as g
import translate_client as tr


def test_broken_hyphen_cleanup():
    # Line-wrap broken words merged; legitimate compound prefixes preserved.
    assert g.clean_broken_hyphens("minimises hosting-capacity short-\nfall and opti-\nmisation") == \
        "minimises hosting-capacity shortfall and optimisation"
    assert g.clean_broken_hyphens("uses depth-\nof-discharge and two-\nlevel quasi-\nstatic lead-\nacid storage") == \
        "uses depth-of-discharge and two-level quasi-static lead-acid storage"
    # Inline residual OCR broken hyphens merged; normal compounds untouched.
    sample = (
        "This short-fall planning ex-ercise with re-spect to sele-tion and segre-gated encoding "
        "uses two-level, lead-acid, medium-voltage, co-optimisation, re-evaluated, post-processing, "
        "non-dominated, and depth-of-discharge models."
    )
    cleaned = g.clean_broken_hyphens(sample)
    for good in ("shortfall", "exercise", "respect", "selection", "segregated"):
        assert good in cleaned, cleaned
    for keep in ("two-level", "lead-acid", "medium-voltage", "co-optimisation",
                 "re-evaluated", "post-processing", "non-dominated", "depth-of-discharge"):
        assert keep in cleaned, cleaned
    print("PASS broken-hyphen repair preserves genuine compound hyphens")


def test_auto_glossary_and_csv_merge():
    pages = [
        (
            "Active distribution networks (ADNs) adopt battery energy storage systems (BESS) "
            "to enhance hosting capacity (HC). Solver robustness uses hypervolume (HV). "
            "HC and HV are evaluated over multiple seeds."
        ),
        (
            "<table><thead><tr><th colspan='2'>Nomenclature</th></tr></thead>"
            "<tbody>"
            "<tr><td>HC Hosting capacity</td><td>HV Hypervolume performance indicator</td></tr>"
            "<tr><td>VRFB Vanadium redox flow battery</td><td>DoD Depth of discharge</td></tr>"
            "<tr><td>CustomX Custom experimental metric</td><td>O&amp; M Operation and maintenance</td></tr>"
            "</tbody></table>"
        ),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        csv_file = Path(tmp) / "glossary.csv"
        csv_file.write_text(
            "source,target\n"
            "campaign,实验系列\n"
            "CustomX,自定义实验指标\n",
            encoding="utf-8-sig",
        )
        block = g.build_paper_glossary_block(pages, tr.SYSTEM_PROMPT, csv_path=csv_file)
    assert "HC (Hosting capacity) = HC（承载力）" in block, block
    assert "HV (Hypervolume performance indicator) = HV（超体积性能指标）" in block, block
    assert "VRFB (Vanadium redox flow battery) = VRFB（全钒液流电池）" in block, block
    assert "CustomX = 自定义实验指标" in block, block
    assert "campaign = 实验系列" in block, block
    # Empty pages with no CSV returns empty string (does not mutate custom prompts!).
    assert g.build_paper_glossary_block(["Simple text without acronyms."], "CUSTOM") == ""
    print("PASS Nomenclature + inline (ABBR) extraction and CSV glossary merge")


def test_untranslated_word_detector():
    zh_good = (
        "在 MV Oberrhein 基准网络中，使用 pandapower（`create_cigre_network_mv`）与 $C_{\\mathrm{BESS}}^{\\mathrm{ann}}$ "
        "进行前推回代法潮流计算，并通过拉丁超立方抽样评估（autocorrelation）对结果的影响。"
        "\n\n## References\n[1] European Central Bank monetary policy strategy."
    )
    assert g.find_untranslated_english_words(zh_good) == []

    zh_bad = (
        "因为没有公开数据集报告小时级光伏预测误差的单一典型 autocorrelations 数值，"
        "本节对参数 sensitivity 进行了系统评估。"
    )
    leaked = g.find_untranslated_english_words(zh_bad)
    assert leaked == ["autocorrelations", "sensitivity"], leaked
    print("PASS post-translation untranslated English word detection")


def test_session_integration_hyphen_glossary_and_retry():
    captured_prompts = []
    captured_inputs = []
    attempt_count = [0]

    def fake_req(path, payload, cancel, timeout=0):
        if path == "/v1/models":
            return {"data": [{"id": "fake"}]}
        if path == "/tokenize":
            return {"tokens": list(payload["content"])}
        prompt, usr = [m["content"] for m in payload["messages"]]
        captured_prompts.append(prompt)
        captured_inputs.append(usr)
        attempt_count[0] += 1
        # Simulate model leaving `autocorrelations` untranslated on first pass, fixing on retry!
        if "autocorrelations" in usr and attempt_count[0] == 1:
            out = "本节评估小时级光伏预测误差的 autocorrelations 影响。"
        elif "shortfall" in usr:
            out = "最小化承载力缺口并评估自相关影响。"
        else:
            out = "本节评估小时级光伏预测误差的自相关影响。"
        return {"choices": [{"message": {"content": out}, "finish_reason": "stop"}]}

    session = tr.TranslationSession(settings={"prompt": "", "skip_references": True})
    session.set_document_glossary([
        "Hosting capacity (HC) and hypervolume (HV) are key metrics."
    ])
    with patch.object(tr, "_request", fake_req):
        out1 = session.translate("This minimises hosting-capacity short-fall and autocorrelations.", threading.Event())
    assert "HC (Hosting capacity) = HC（承载力）" in captured_prompts[0]
    assert "shortfall" in captured_inputs[0] and "short-fall" not in captured_inputs[0]
    assert "autocorrelations" not in out1 and "缺口" in out1 or "自相关" in out1
    assert session.last_warnings == []
    print("PASS TranslationSession end-to-end hyphen cleanup, glossary injection, and leak retry")


def test_p2_t2s_ordinals_leak_and_table_times():
    # 1. Traditional -> Simplified Chinese (skips code, math, tags, URLs, References).
    zh_trad = (
        "大步外推會放大高階非線性項的影響，同時保持 `影響` 與 $PM_{s}$ 不變。\n\n"
        "## References\n[1] 電力系統影響分析。"
    )
    zh_simp = g.to_simplified_chinese(zh_trad)
    assert "大步外推会放大高阶非线性项的影响，同时保持 `影響` 與 $PM_{s}$ 不變。" not in zh_simp  # 與/變 outside code/math converted!
    assert "大步外推会放大高阶非线性项的影响，同时保持 `影響` 与 $PM_{s}$ 不变。" in zh_simp, zh_simp
    assert "[1] 電力系統影響分析。" in zh_simp, zh_simp  # References preserved!

    # 2. Ordinal leak cleanup (`第 ith REGC` -> `第 $i$ 个 REGC`).
    assert g.normalize_zh_ordinals("其中 $Y_i$ 表示第 ith REGC 与虚拟 PCC 之间的导纳。") == \
        "其中 $Y_i$ 表示第 $i$ 个 REGC 与虚拟 PCC 之间的导纳。"

    # 3. Bare `<` earlier on the page MUST NOT blind `find_untranslated_english_words`!
    p16_like = (
        "**> 标题 <**\n\n"
        "对于每个参数configuration，系统重新计算导纳。\n\n"
        "在异质参数configurations下，得到最优分配。\n\n"
        "对于在线参数 acquisition，DMS/ADMS 提供拓扑结构。\n\n"
        "<table><tr><td>ok</td></tr></table>"
    )
    leaks = g.find_untranslated_english_words(p16_like)
    assert leaks == ["configuration", "configurations", "acquisition"], leaks

    # 4. Recurring built-in domain terms automatically injected into paper glossary block.
    ieee_sample = [
        "We analyze multi-infeed power electronics dominated distribution networks (MiPEDNs) "
        "with grid following inverters and Bode plots of impedance ratio. "
        "The grid following inverter phase margin and multi-infeed Bode plots determine stability. "
        "Phase margin sensitivity guides coordination."
    ]
    gblock = g.build_paper_glossary_block(ieee_sample, base_prompt="CUSTOM PROMPT")
    assert "grid following inverter = 跟网型逆变器" in gblock, gblock
    assert "Bode plot = 伯德图" in gblock, gblock
    assert "multi-infeed = 多馈入" in gblock, gblock
    assert "phase margin = 相位裕度" in gblock, gblock

    # 5. Table `Times` with sibling `0s / 2s / 58.8s` -> `时间` directly; single-sentence leak retry;
    #    `IEEE` stays visible (not masked as `⟦X...⟧`)!
    seen_inputs = []
    calls = [0]

    def fake_req(path, payload, cancel, timeout=0):
        if path == "/v1/models":
            return {"data": [{"id": "fake"}]}
        if path == "/tokenize":
            return {"tokens": list(payload["content"])}
        usr = payload["messages"][1]["content"]
        seen_inputs.append(usr)
        calls[0] += 1
        if "For each parameter configuration." in usr and calls[0] == 1:
            # First pass: sentence 1 leaks `configuration`, sentence 2 has Traditional `影響`!
            return {"choices": [{"message": {"content": "对于每个参数 configuration。高阶项的影響很小。"}, "finish_reason": "stop"}]}
        if usr.strip() == "For each parameter configuration.":
            # Targeted single-sentence retry!
            return {"choices": [{"message": {"content": "对于每个参数配置。"}, "finish_reason": "stop"}]}
        if "IEEE 9-node" in usr:
            return {"choices": [{"message": {"content": "IEEE 9节点系统中的分配方案"}, "finish_reason": "stop"}]}
        return {"choices": [{"message": {"content": "阶段"}, "finish_reason": "stop"}]}

    session = tr.TranslationSession(settings={"prompt": "", "skip_references": True})
    with patch.object(tr, "_request", fake_req):
        out_para = session.translate(
            "For each parameter configuration. Higher-order effects are small.",
            threading.Event(),
        )
        assert "configuration" not in out_para and "配置" in out_para, out_para
        assert "影响" in out_para and "影響" not in out_para, out_para
        # Verify single-sentence retry targeted ONLY sentence 1!
        assert any(u.strip() == "For each parameter configuration." for u in seen_inputs), seen_inputs

        out_tbl = session.translate(
            "<table><tr><td>Stage</td><td>Normal</td></tr>"
            "<tr><td colspan='2'>Times</td><td>0s</td><td>2s</td><td>58.8s</td></tr></table>",
            threading.Event(),
        )
        assert "<td colspan='2'>时间</td>" in out_tbl and "次数" not in out_tbl, out_tbl

        seen_inputs.clear()
        out_ieee = session.translate("Allocations in IEEE 9-node MiPEDN", threading.Event())
        assert any("IEEE" in u and "⟦X" not in u for u in seen_inputs), seen_inputs
        assert "IEEE 9节点" in out_ieee
    print("PASS P2 T2S, ordinals, bare-< leak detection, domain glossary, single-sentence retry, Times->时间, and IEEE unmasked")


if __name__ == "__main__":
    test_broken_hyphen_cleanup()
    test_auto_glossary_and_csv_merge()
    test_untranslated_word_detector()
    test_session_integration_hyphen_glossary_and_retry()
    test_p2_t2s_ordinals_leak_and_table_times()
    print("ALL P2 GLOSSARY AND CLEANUP CHECKS PASSED")
