"""Regression checks for the glossary / discipline-preset audit fixes.

Offline only: no model, OCR, or real user data directory is touched.
Run with PADDLE_WORKBENCH_DATA pointing to a temporary directory (the script
also forces one before importing project modules).
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
_TMP = tempfile.TemporaryDirectory(prefix="papermt-audit-fix-")
os.environ["PADDLE_WORKBENCH_DATA"] = _TMP.name

import glossary as g  # noqa: E402
import disciplines as ds  # noqa: E402
import translate_client as tc  # noqa: E402
import settings_store as prefs  # noqa: E402

assert prefs.DATA == Path(_TMP.name).resolve()


def test_csv_encodings_and_headers():
    text = "source,target\nbus,公交车\nnetwork,网络\n"
    expected = [("bus", "公交车"), ("network", "网络")]
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "glossary.csv"
        for enc in ("utf-8", "utf-8-sig", "gbk", "gb18030", "utf-16", "utf-16-le", "utf-16-be"):
            p.write_bytes(text.encode(enc))
            assert g.load_csv_glossary(p) == expected, enc
        # Invalid / broken files degrade instead of raising.
        for raw in (b"\xff\xfe\x00\x00bad", b"\xff\xff\xff\xff", b"bus,\x00\x00",
                    'source,target\n"bus,公交车\n'.encode("utf-8")):
            p.write_bytes(raw)
            assert isinstance(g.load_csv_glossary(p), list), raw
        p.write_bytes(b"\xff\xfe\x00\x00bad")
        assert g.load_csv_glossary(p) == []
        # Header after leading blank/comment lines and header synonyms.
        for header in ("英文术语,中文术语", "原文术语,译文", "source,target", "term,translation",
                       "英文,中文", "原词,译名"):
            p.write_text("# 注释行\n\n" + header + "\nbus,公交车\n", "utf-8-sig")
            assert g.load_csv_glossary(p) == [("bus", "公交车")], header
        # A real first row must not be mistaken for a header.
        p.write_text("bus,公交车\nnetwork,网络\n", "utf-8")
        assert g.load_csv_glossary(p) == expected
        # GBK CSV through the real merge path (electrical keeps glossary.csv).
        p.write_bytes(text.encode("gbk"))
        block = g.build_paper_glossary_block(
            ["The bus is long and the network is stable."], "CUSTOM PROMPT",
            csv_path=p, discipline="electrical")
        assert "bus = 公交车" in block and "network = 网络" in block, block
    print("PASS CSV utf-8/gbk/utf-16 decoding, graceful degradation, header detection, merge path")


def test_t2s_coverage_and_protection():
    src = "這是什麼？雖然如此，計劃、雜誌、眼淚、嚇人。當、歲、盡、儘、嗎、裏、繫、鍾"
    want = "这是什么？虽然如此，计划、杂志、眼泪、吓人。当、岁、尽、尽、吗、里、系、钟"
    assert g.to_simplified_chinese(src) == want, g.to_simplified_chinese(src)
    # Code, inline math and References remain untouched.
    protected = "代碼 `當` 與 $當$ 和 $$雖然$$ 不變。\n\n## References\n[1] 當 雖然 計劃。"
    out = g.to_simplified_chinese(protected)
    assert "`當`" in out and "$當$" in out and "$$雖然$$" in out
    assert "[1] 當 雖然 計劃。" in out
    assert "代码" in out and "与" in out and "不变" in out
    # Table stays consistent: every token is a 2-char pair with no duplicate key.
    tokens = g._TRAD_TO_SIMP_TOKENS.split()
    assert all(len(t) == 2 for t in tokens)
    by_key = {}
    for t in tokens:
        if t[0] != t[1]:
            assert by_key.setdefault(t[0], t[1]) == t[1], t
    assert len(by_key) > 1000
    for a, b in (("當", "当"), ("雖", "虽"), ("麼", "么"), ("嗎", "吗"), ("歲", "岁"),
                 ("盡", "尽"), ("裏", "里"), ("繫", "系"), ("鍾", "钟")):
        assert g._T2S_TABLE.get(ord(a)) == ord(b), (a, b)
    print("PASS T2S high-frequency coverage, code/math/References protection, table consistency")


def test_retained_names_not_flagged():
    names = ["matplotlib", "networkx", "tesseract", "tensorrt", "onnxruntime",
             "seaborn", "gplearn", "opendss"]
    sentence = "本文使用 " + "、".join(names) + " 进行实验。"
    assert g.find_untranslated_english_words(sentence) == [], g.find_untranslated_english_words(sentence)
    for name in names:
        assert name in g._ALLOWED_EN_WORDS, name
    # Genuine leaks are still detected.
    assert g.find_untranslated_english_words("本节对参数 sensitivity 进行了系统评估。") == ["sensitivity"]
    assert g.find_untranslated_english_words("对于每个参数 configuration，系统重新计算导纳。") == ["configuration"]
    assert g.find_untranslated_english_words(
        "因为没有公开数据集报告小时级光伏预测误差的单一典型 autocorrelations 数值，"
        "本节对参数 sensitivity 进行了系统评估。") == ["autocorrelations", "sensitivity"]

    calls = []

    def fake_request(path, payload, cancel, timeout=90):
        if path == "/tokenize":
            return {"tokens": list(payload["content"])}
        assert path == "/v1/chat/completions", path
        calls.append(payload["messages"][1]["content"])
        if "matplotlib" in payload["messages"][1]["content"]:
            reply = "我们使用 matplotlib 绘图。"
        else:
            reply = "我们评估 sensitivity。"
        return {"choices": [{"message": {"content": reply}, "finish_reason": "stop"}]}

    session = tc.TranslationSession(settings={"discipline": "electrical", "profiles": {}})
    session.model = "fake"
    with patch.object(tc, "_request", fake_request):
        kept = session.translate("We use matplotlib for plotting.", threading.Event())
    assert kept == "我们使用 matplotlib 绘图。", kept
    assert session.retries == 0 and session.last_warnings == [] and len(calls) == 1, (
        session.retries, session.last_warnings, calls)

    calls.clear()
    leaked = tc.TranslationSession(settings={"discipline": "electrical", "profiles": {}})
    leaked.model = "fake"
    with patch.object(tc, "_request", fake_request):
        result = leaked.translate("We evaluate the sensitivity.", threading.Event())
    assert result == "我们评估 sensitivity。", result
    assert "sensitivity" in leaked.last_warnings and leaked.word_retries >= 1, (
        leaked.last_warnings, leaked.word_retries)
    print("PASS retained software names no longer warned/retried; real leaks still detected")


def test_broken_hyphens():
    assert g.clean_broken_hyphens("minimises hosting-capacity short-\nfall and opti-\nmisation") == \
        "minimises hosting-capacity shortfall and optimisation"
    assert g.clean_broken_hyphens(
        "uses depth-\nof-discharge and two-\nlevel quasi-\nstatic lead-\nacid storage") == \
        "uses depth-of-discharge and two-level quasi-static lead-acid storage"
    for left, right in (("rule", "based"), ("risk", "averse"), ("event", "triggered"),
                        ("inverter", "based"), ("physics", "informed"), ("agent", "based"),
                        ("simulation", "based"), ("market", "driven"), ("feature", "based")):
        want = f"{left}-{right}"
        for hyph in ("-", "\u2010", "\u2011"):
            got = g.clean_broken_hyphens(f"{left}{hyph}\n{right} method")
            assert got == f"{want} method", (left, right, hyph, got)
    # Unicode hyphen variants are repaired / normalized like ASCII "-".
    assert g.clean_broken_hyphens("opti\u2010\nmisation and short\u2011fall") == "optimisation and shortfall"
    assert g.clean_broken_hyphens("multi\u2010objective") == "multi-objective"
    assert g.clean_broken_hyphens("a\u2011b") == "a-b"
    assert g.clean_broken_hyphens("no hyphen here") == "no hyphen here"
    assert g.clean_broken_hyphens("") == ""
    print("PASS line-wrap compounds kept; broken words merged; Unicode hyphens handled")


def test_ordinals():
    assert g.normalize_zh_ordinals("在$t$-th个时段内") == "在第 $t$ 个时段内"
    assert g.normalize_zh_ordinals("在 $t$-th 个时段") == "在第 $t$ 个时段"
    assert g.normalize_zh_ordinals("在$t$-th时段、第$i$-th母线及第$k$-th个节点，在 ⟦X2⟧-th 阶段运行。") == \
        "在第 $t$ 时段、第 $i$ 个母线及第 $k$ 个节点，在第 ⟦X2⟧ 阶段运行。"
    assert g.normalize_zh_ordinals("第 $t$-th 个时段") == "第 $t$ 个时段"
    assert g.normalize_zh_ordinals("第 $t$-th个时段") == "第 $t$ 个时段"
    assert g.normalize_zh_ordinals("$t$-th 个时段") == "第 $t$ 个时段"
    assert g.normalize_zh_ordinals("$t$-th 时段") == "第 $t$ 时段"
    assert "个个" not in g.normalize_zh_ordinals("在$t$-th个时段内在$t$-th个节点")
    print("PASS ordinal classifier duplication fixed; stage nouns unchanged")


def test_corrections():
    rules = ds.parse_rules("memory bus | 内存母线 | 内存总线")
    assert ds.correct(
        "The memory bus and the memory bus controller share bandwidth.",
        "内存总线与内存母线控制器共享带宽。", rules,
    ) == "内存总线与内存总线控制器共享带宽。"
    bus = ds.parse_rules("bus | 巴士 | 公交车")
    assert ds.correct("The bus is here. The bus is late.", "公交车在这里，巴士晚点了。", bus) == \
        "公交车在这里，公交车晚点了。"
    assert ds.correct("The bus is here.", "巴士在这里。", bus) == "公交车在这里。"
    # Word boundary safety: "business" must not trigger the bus rule.
    assert ds.correct("The business is here.", "巴士在这里。", bus) == "巴士在这里。"
    # Ambiguous duplicates / overlaps still skipped.
    overlap = ds.parse_rules("bus | 母线 | 总线\nnode | 母线 | 节点")
    assert ds.correct("bus and node", "母线", overlap) == "母线"
    assert ds.correct("bus", "母线和母线", overlap) == "母线和母线"
    # A wrong fragment that is inside an already-correct translation is protected.
    frag = ds.parse_rules("bus | 总线 | 内存总线")
    assert ds.correct("The bus.", "内存总线。", frag) == "内存总线。"
    # No cascading: rule results are not fed to another rule.
    chain = ds.parse_rules("bus | 巴士 | 公交车\ncoach | 公交车 | 长途客车")
    assert ds.correct("The bus is here.", "巴士在这里。", chain) == "公交车在这里。"
    print("PASS corrections apply when the right term also occurs; overlap/cascade guards kept")


def test_parse_rules_dedupe_and_conflicts():
    two = ds.parse_rules("SoC | 电池 | 荷电状态\nSOC | 电池 | 芯片")
    assert len(two) == 2
    assert two[0][0].search("SoC") and not two[0][0].search("SOC")
    assert two[1][0].search("SOC") and not two[1][0].search("SoC")
    # Case-insensitive terms still deduplicate regardless of case.
    for bad in ("bus | 母线 | 线路\nBus | 母线 | 公交线路", "bus | 母线 | 线路\nbus | 母线 | 线路"):
        try:
            ds.parse_rules(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    # Same (term, wrong) with different right must fail at parse time, not cancel silently.
    try:
        ds.parse_rules("bus | 母线 | 线路\nbus | 母线 | 其他")
    except ValueError as exc:
        assert "冲突" in str(exc), str(exc)
    else:
        raise AssertionError("conflicting right translations were accepted")
    # Existing validation cases still rejected.
    for bad in ("bus | wrong", "bus | 母线 | $x$", "bus | 母线 | 线路\nbus | 母线 | 其他"):
        try:
            ds.parse_rules(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(bad)
    ok = ds.parse_rules("bus | 母线 | 总线\nnode | 母线 | 节点")
    assert ds.correct("bus and node", "母线", ok) == "母线"
    assert ds.correct("bus", "母线和母线", ok) == "母线和母线"
    # 100-rule limit boundary.
    hundred = "\n".join(f"term{i} | 误译{i} | 正确{i}" for i in range(100))
    assert len(ds.parse_rules(hundred)) == 100
    try:
        ds.parse_rules(hundred + "\nterm100 | 误译100 | 正确100")
    except ValueError:
        pass
    else:
        raise AssertionError("101 rules accepted")
    print("PASS parse_rules case-aware dedupe, conflict rejection, limits")


if __name__ == "__main__":
    try:
        test_csv_encodings_and_headers()
        test_t2s_coverage_and_protection()
        test_retained_names_not_flagged()
        test_broken_hyphens()
        test_ordinals()
        test_corrections()
        test_parse_rules_dedupe_and_conflicts()
        print("ALL AUDIT FIX GLOSSARY CHECKS PASSED")
    finally:
        _TMP.cleanup()
