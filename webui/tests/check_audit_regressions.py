"""End-to-end regression suite for all 9 audit bugs across exports, stitching, translation, and UI."""
from __future__ import annotations

import atexit
import base64
import io
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import types
import zipfile

from PIL import Image

WEB = Path(__file__).resolve().parents[1]
_TMP = tempfile.TemporaryDirectory()
atexit.register(_TMP.cleanup)
os.environ["PADDLE_WORKBENCH_DATA"] = _TMP.name
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]

from docx import Document
from fastapi.testclient import TestClient

import app
import layout_postprocess as lp
import library as lib
import markdown_export as me
import task_stats
import translation_api
import translations as tr
import word_export as we


def _wait_tr(expected="done"):
    deadline = time.monotonic() + 5.0
    while tr.busy() and time.monotonic() < deadline:
        time.sleep(0.02)
    with lib.db() as c:
        st = tr.snapshot(c, lib.describe(conn=c))
    assert st and st["status"] == expected, st
    return st


def test_1_word_and_html_export_cleanups():
    """Word (.docx) and Offline HTML (`?clean=true`) must run the full export cleanup pipeline."""
    header = "**> 请将此行替换为您的手稿编号（双击此处编辑） <**"
    pages = [
        f"{header}\n\n# 论文标题\n\n<table><tr><td>I_{{REGC1}}/A</td><td>107</td></tr></table>\n\n"
        "综合来看，这种多馈入系统中的谐波稳定性分析不仅取决于总容量，而且直接",
        f"{header}\n\n影響第 ith REGC 的电流分配与相角裕度。\n\n"
        "<table><tr><td>kp</td><td>ki</td><td>I</td><td>Acc</td></tr><tr><td colspan='4'>案例1：控制参数</td></tr>"
        "<tr><td>0.8</td><td>1</td><td>203A</td><td>99.8%</td></tr></table>\n\n"
        '<div style="text-align: center;">案例2：滤波参数变化</div>\n\n'
        "<table><tr><td colspan='3'>案例2. 参数间变化</td></tr><tr><td>1.0</td><td>1</td><td>258A</td></tr></table>",
        f"{header}\n\n第三页正文结束。",
    ]
    docx_bytes = we.build_docx_pages(pages, "IEEE测试")
    doc = Document(io.BytesIO(docx_bytes))
    para_txt = "\n".join(p.text for p in doc.paragraphs)
    tbl_txt = "\n".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    full_txt = para_txt + "\n" + tbl_txt
    assert "手稿编号" not in full_txt, full_txt
    assert "I_{REGC1}" not in full_txt, full_txt
    assert "影響" not in full_txt and "影响" in full_txt, full_txt
    assert "第 ith" not in full_txt and "个 REGC" in full_txt, full_txt
    assert len(doc.tables) == 2, f"Expected Table V + merged Table X = 2 tables, got {len(doc.tables)}"
    assert "参数间变化" not in tbl_txt and "案例2：滤波参数变化" in tbl_txt, tbl_txt

    # Verify HTTP `/markdown?clean=true` (used by Offline HTML export) vs raw `/markdown`.
    lib.init()
    tr.init()
    task_stats.init()
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute(
            "INSERT INTO docs(id,name,pages,status,kind) VALUES('H1','Paper-v1.2.pdf',3,'done','pdf')"
        )
        for idx, md in enumerate(pages, 1):
            c.execute("INSERT INTO results(doc,number,md,revision) VALUES('H1',?,?,1)", (idx, md))
            c.execute("INSERT INTO translations VALUES('H1',?,1,1,?,1.0)", (idx, md))

    with TestClient(app.app, base_url="http://127.0.0.1:8918") as http:
        raw_res = http.get("/api/docs/H1/markdown?version=zh")
        assert raw_res.status_code == 200 and "手稿编号" in raw_res.text
        clean_res = http.get("/api/docs/H1/markdown?version=zh&clean=true")
        assert clean_res.status_code == 200
        assert "手稿编号" not in clean_res.text
        assert "$I_{REGC1}$/A" in clean_res.text
        assert "影響" not in clean_res.text and "第 $i$ 个" in clean_res.text
        assert "参数间变化" not in clean_res.text
    print("PASS Bug #1: Word (.docx) and Offline HTML (?clean=true) unified export cleanups")


def test_2_cross_page_stitching_precision():
    """Never fuse uppercase independent bio/sentence starts; pull only the completing first sentence."""
    # 2A: Author biography on next page must NOT stitch onto unpunctuated prior bio tail.
    p19 = (
        "His current research interests include microgrid and stability analysis. "
        "He was the recipient of Best Paper Award at the 2025 IEEE 8th International"
    )
    p20_bio = (
        "Jitao Zhang received the B.S. degree in electrical engineering from Henan Normal "
        "University, Henan, China, in 2022, and is currently working toward a Master degree."
    )
    assert lp.extract_cross_page_continuation(p19, p20_bio) is None

    # Genuine noun-phrase completion ("Electrical and Energy Conference.") MUST still stitch!
    p20_true = "Electrical and Energy Conference.\n\n" + p20_bio
    res_true = lp.extract_cross_page_continuation(p19, p20_true)
    assert res_true is not None
    assert "2025 IEEE 8th International Electrical and Energy Conference." in res_true[0]
    assert res_true[2].startswith("Jitao Zhang received the B.S. degree")

    # Unrelated sentence starting with "The ..." after period-dropped tail must NOT stitch.
    assert lp.extract_cross_page_continuation(
        "This section summarizes the hardware parameters used in the experiment",
        "The proposed controller is implemented on a DSP TMS320F28335 board.",
    ) is None

    # 2B: Only pull the first completing sentence, leaving equation lead-in on page N+1!
    p4 = "Radial topology must be maintained i.e. any closed loop formation should be avoided"
    p5 = "by operating the switches in the network. Which can be verified from:\n\n$$\\mathrm{Det}(P)=0$$"
    res45 = lp.extract_cross_page_continuation(p4, p5)
    assert res45 is not None
    stitched4, pulled5, rem5 = res45
    assert stitched4.endswith("should be avoided by operating the switches in the network.")
    assert pulled5 == "by operating the switches in the network."
    assert rem5.startswith("Which can be verified from:\n\n$$\\mathrm{Det}(P)=0$$"), rem5
    print("PASS Bug #2: Cross-page uppercase new-sentence guard and first-sentence-only pull")


def test_3_single_page_retranslation_and_resume_boundaries():
    """Single-page re-translation of Page N or N+1 (and resumed jobs) must never drop or duplicate sentences."""
    p1 = "Recent studies have systematically developed renewable"
    p2 = (
        "hosting capacity assessment methods for distribution networks [20]-[24]. "
        "By contrast, harmonic stability has received less attention."
    )
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('D3','stitch.pdf',2,'done','pdf')")
        c.execute("INSERT INTO results(doc,number,md,revision) VALUES('D3',1,?,1)", (p1,))
        c.execute("INSERT INTO results(doc,number,md,revision) VALUES('D3',2,?,1)", (p2,))

    fake = types.ModuleType("translate_client")
    fake.TranslationError = Exception
    fake.TranslationCancelled = Exception
    seen_inputs: list[str] = []

    def mock_tr(md, cancel):
        seen_inputs.append(md)
        return f"【译】{md}"

    fake.translate = mock_tr
    old_mod = sys.modules.get("translate_client")
    sys.modules["translate_client"] = fake
    try:
        # 1) Full 2-page translation
        tr.start(token="D3")
        _wait_tr("done")
        t1_full = tr.fetch("D3", 1)["md"]
        t2_full = tr.fetch("D3", 2)["md"]
        assert "developed renewable hosting capacity assessment methods" in t1_full
        assert "hosting capacity assessment methods" not in t2_full
        assert "By contrast, harmonic stability" in t2_full

        # 2) Single-page re-translation of Page 1 ONLY (`number=1, force=True`)
        seen_inputs.clear()
        tr.start(token="D3", number=1, force=True)
        _wait_tr("done")
        assert tr.fetch("D3", 1)["md"] == t1_full, tr.fetch("D3", 1)["md"]

        # 3) Single-page re-translation of Page 2 ONLY (`number=2, force=True`)
        seen_inputs.clear()
        tr.start(token="D3", number=2, force=True)
        _wait_tr("done")
        assert tr.fetch("D3", 2)["md"] == t2_full, tr.fetch("D3", 2)["md"]

        # 4) Resumed translation starting at Page 2 (when Page 1 was already translated earlier)
        with lib.db() as c:
            c.execute("DELETE FROM translations WHERE doc='D3' AND number=2")
        seen_inputs.clear()
        tr.start(token="D3")
        _wait_tr("done")
        assert len(seen_inputs) == 1
        assert tr.fetch("D3", 2)["md"] == t2_full, tr.fetch("D3", 2)["md"]
    finally:
        if old_mod is not None:
            sys.modules["translate_client"] = old_mod
    print("PASS Bug #3: Single-page re-translation (Page N & Page N+1) and resumed job boundary consistency")


def test_4_bidirectional_concurrency_lock():
    """Workbench translation and `/v1/chat/completions` must mutually exclude each other."""
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('D4','lock.pdf',1,'done','pdf')")
        c.execute("INSERT INTO results(doc,number,md,revision) VALUES('D4',1,' Feeder voltage limit. ',1)")

    # Case A: While `/v1/chat/completions` holds `_slot`, `tr.start` and `app.translate` must return 409.
    assert translation_api._slot.acquire(blocking=False)
    try:
        try:
            tr.start(token="D4", force=True)
        except lib.Problem as exc:
            assert exc.code == 409
        else:
            raise AssertionError("Expected 409 when translation_api is busy")
    finally:
        translation_api._slot.release()

    # Case B: While workbench `tr.busy()` is True, `/v1/chat/completions` must return 429.
    entered = threading.Event()
    release = threading.Event()
    fake = types.ModuleType("translate_client")
    fake.TranslationError = Exception
    fake.TranslationCancelled = Exception

    def slow_tr(md, cancel):
        entered.set()
        release.wait(3.0)
        return "译文"

    fake.translate = slow_tr
    old_mod = sys.modules.get("translate_client")
    sys.modules["translate_client"] = fake
    try:
        tr.start(token="D4", force=True)
        assert entered.wait(2.0)
        assert tr.busy()
        res = translation_api._translate("Hello world", threading.Event())
        assert getattr(res, "status_code", None) == 429, res
    finally:
        release.set()
        _wait_tr("done")
        if old_mod is not None:
            sys.modules["translate_client"] = old_mod
    print("PASS Bug #4: Bidirectional concurrency exclusion between workbench and /v1 API")


def test_5_rowspan_table_width_and_padding():
    """Tables with rowspan > 1 must not emit false column-mismatch warnings or get phantom cells."""
    rowspan_tbl = (
        "<table>"
        "<tr><th rowspan='3'>LFP</th><th>Scenario</th><th>HC</th><th>Cost</th></tr>"
        "<tr><td>Base</td><td>1.30%</td><td>1072</td></tr>"
        "<tr><td>Low</td><td>1.31%</td><td>910</td></tr>"
        "</table>"
    )
    records: list[str] = []

    class Handler(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    h = Handler()
    lp._logger.addHandler(h)
    try:
        out = lp.clean_html_tables(rowspan_tbl)
        assert out == rowspan_tbl
        assert not any("column-count mismatch" in msg for msg in records), records

        # Split continuation table where Case 2 has a 2-row rowspan on col 0 AND is genuinely missing col 3:
        split_md = (
            "<table><tr><td>Group</td><td>k</td><td>I</td><td>Acc</td></tr>"
            "<tr><td colspan='4'>Case 1: Base</td></tr>"
            "<tr><td>A</td><td>1</td><td>200A</td><td>99.8%</td></tr></table>\n\n"
            "<table><tr><td colspan='3'>Case 2: Filter</td></tr>"
            "<tr><td rowspan='2'>B</td><td>1</td><td>210A</td></tr>"
            "<tr><td>2</td><td>220A</td></tr></table>"
        )
        merged = lp.clean_html_tables(split_md)
        rows = lp._parse_table_rows(merged)
        ncols, widths = lp._compute_table_logical_row_widths(rows)
        assert ncols == 4 and widths == [4, 4, 4, 4, 4, 4], (ncols, widths, rows)
        # Ensure Word's strict non-overlapping grid builder accepts the merged rowspan table!
        docx_blob = we.build_docx(merged, "RowspanCheck")
        assert docx_blob[:2] == b"PK"
    finally:
        lp._logger.removeHandler(h)
    print("PASS Bug #5: Rowspan-aware table logical width calculation and split-table padding")


def test_6_render_js_roman_captions_and_notes():
    """Verify static/render.js regexes match Roman-numeral captions, extended notes, and exclude prose refs."""
    js = (WEB / "static" / "render.js").read_text(encoding="utf-8")
    assert "XVIII|XVII|XVI|XV|XIV|XIII|XII" in js
    assert "proseRefRe" in js
    assert "Replacement\\s+costs?\\s+are" in js
    assert "(?:表注|说明|注)[：:]" in js
    print("PASS Bug #6: static/render.js Roman-numeral table captions, proseRef guard, and extended table notes")


def test_7_pure_scan_follow_mode_header_refresh_past_page_4():
    """Pure-scan PDFs in follow mode must strip repeated running headers even if 3rd occurrence is on page >= 5."""
    hdr = "JOURNAL OF POWER ELECTRONICS, VOL. 19, NO. 4"
    scan_pages = [
        "# Title Page Without Running Header\n\nAbstract body.",
        f"{hdr}\n\nPage 2 body text.",
        "![Full-page diagram](data:image/png;base64,iVBORw0KGgo=)\n\nFig. 1. Full-page diagram.",
        f"{hdr}\n\nPage 4 body text.",
        f"{hdr}\n\nPage 5 reaches third header occurrence and ends mid-sentence with",
        f"{hdr}\n\nharmonic stability verification on page 6.",
    ]
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('SCAN','scan.pdf',6,'done','pdf')")
        for idx, md in enumerate(scan_pages, 1):
            c.execute("INSERT INTO results(doc,number,md,revision) VALUES('SCAN',?,?,1)", (idx, md))

    fake = types.ModuleType("translate_client")
    fake.TranslationError = Exception
    fake.TranslationCancelled = Exception
    sent: list[str] = []

    def rec(md, cancel):
        sent.append(md)
        return "译：" + md

    fake.translate = rec
    old_mod = sys.modules.get("translate_client")
    sys.modules["translate_client"] = fake
    try:
        # Simulate follow=True across all 6 pages!
        tr.start(token="SCAN", follow=True)
        _wait_tr("done")
        # By Page 5 & Page 6, 3 pages (2, 4, 5) have `hdr`, so `hdr` MUST be stripped
        # from Page 5 and Page 6 AND Page 5->6 cross-page sentence MUST stitch cleanly!
        assert not any(hdr in s for s in sent[-2:]), sent
        assert any("ends mid-sentence with harmonic stability verification on page 6." in s for s in sent), sent
    finally:
        if old_mod is not None:
            sys.modules["translate_client"] = old_mod
    print("PASS Bug #7: Pure-scan follow-mode dynamic header refresh past page 4")


def test_8_multi_dot_stems_and_safe_zip_filenames():
    """Multi-dot stems without known extension stay intact, and ZIP inner names sanitize Windows-illegal chars."""
    assert lib.doc_stem("B.v1.pdf") == "B.v1"
    assert lib.doc_stem("LAPSE-2023.15194-1v1.pdf") == "LAPSE-2023.15194-1v1"
    assert lib.doc_stem("Paper-v1.2") == "Paper-v1.2"
    assert lib.doc_stem("Fig.3.2.PNG") == "Fig.3.2"

    buf = io.BytesIO()
    Image.new("RGB", (16, 16), "white").save(buf, format="PNG")
    zbytes = me.build_markdown_zip('AUX: "bad/name*?"<>|.. ', "# Text", [("images/fig_01.png", buf.getvalue())])
    with zipfile.ZipFile(io.BytesIO(zbytes)) as zf:
        md_names = [n for n in zf.namelist() if n.endswith(".md")]
        assert len(md_names) == 1
        inner = md_names[0]
        assert not any(ch in inner for ch in '\\/:*?"<>|'), inner
        assert not inner[:-3].endswith("."), inner

    assert me.safe_filename_stem("NUL") == "_NUL"
    assert me.safe_filename_stem("COM1") == "_COM1"
    print("PASS Bug #8: Multi-dot doc_stem preservation and Windows-safe ZIP inner filenames")


def test_9_new_update_and_real_paper_10_bugs():
    """Verify all 10 second-round audit & real-paper stress-test fixes."""
    import glossary as gl
    import page_merge as pm
    import translate_client as tc

    # 1) Pure-scan follow=True dynamic running-header threshold shift must not raise 409 on Page 2.
    long_hdr = "IEEE TRANSACTIONS ON POWER DELIVERY, MANUSCRIPT DRAFT"
    p1 = "The hosting capacity of active distribution networks depends on"
    p2 = f"{long_hdr}\n\nthe thermal and voltage limits. Second sentence on page two."
    p3 = f"{long_hdr}\n\nThird page body prose."
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('F1','scan_follow.pdf',3,'running','pdf')")
        c.execute("INSERT INTO results(doc,number,md,revision) VALUES('F1',1,?,1)", (p1,))
        c.execute("INSERT INTO results(doc,number,md,revision) VALUES('F1',2,?,1)", (p2,))

    fake = types.ModuleType("translate_client")
    fake.TranslationError = Exception
    fake.TranslationCancelled = Exception
    calls: list[str] = []

    def follow_mock(md, cancel):
        calls.append(md)
        if len(calls) == 1:
            # While Page 1 translates (having only seen 2 OCR pages), Page 3 finishes OCR!
            with lib.db() as c2:
                c2.execute("INSERT OR REPLACE INTO results(doc,number,md,revision) VALUES('F1',3,?,1)", (p3,))
                c2.execute("UPDATE docs SET status='done' WHERE id='F1'")
        return "【译】" + md

    fake.translate = follow_mock
    old_mod = sys.modules.get("translate_client")
    sys.modules["translate_client"] = fake
    try:
        tr.start(token="F1", follow=True)
        _wait_tr("done")
        assert "Second sentence on page two." in (tr.fetch("F1", 2)["md"] or "")
    finally:
        if old_mod is not None:
            sys.modules["translate_client"] = old_mod

    # 2) Windows CRLF `\r\n\r\n` paragraph splitting in `_without_fragment` and layout stitching.
    crlf_src = "<table><tr><td>1</td></tr></table>\r\n\r\nthe battery model. Fresh paragraph."
    stripped_crlf = tr._without_fragment(crlf_src, "the battery model.")
    assert "<table>" in stripped_crlf and "Fresh paragraph." in stripped_crlf and "the battery model." not in stripped_crlf
    assert lp.ends_mid_sentence("Intro.\r\n\r\nThe optimal battery sizing model is formulated with")
    cont_crlf = lp.extract_cross_page_continuation(
        "Intro.\r\n\r\nThe optimal battery sizing model is formulated with",
        "<table><tr><td>x</td></tr></table>\r\n\r\nproper continuation. Next sentence.",
    )
    assert cont_crlf is not None and "formulated with proper continuation." in cont_crlf[0]

    # 3a & 3b) `_repair_english_sentence` when sentence count changes (4 -> 5), and CJK-adjacent `key = value`.
    assert gl.find_untranslated_english_words("设置运行工况，其中scenario = load，结果收敛。") == []
    en_4 = (
        "First sentence. Second sentence. "
        "The synthetic realizations preserve autocorrelations: the variance stays within 2.5%. "
        "Fourth sentence."
    )
    zh_5 = "第一句。第二句。模拟结果保留了 autocorrelations：。方差保持在 2.5% 以内。第四句。"
    orig_raw = tc._translate_raw
    try:
        tc._translate_raw = lambda text, *a, **kw: (
            "第一句。第二句。模拟结果保留了自相关性：方差保持在 2.5% 以内。第四句。",
            "stop",
        )
        dummy_sess = types.SimpleNamespace(retries=0, saved=[], preview=None)
        repaired_zh = tc._repair_english_sentence(en_4, zh_5, "mock-model", threading.Event(), dummy_sess)
        assert "autocorrelations" not in repaired_zh and "自相关性" in repaired_zh, repaired_zh
    finally:
        tc._translate_raw = orig_raw

    # 4) `version="zh"` export must not double-stitch across a page boundary already joined in `translation_joins`.
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('J1','joined.pdf',2,'done','pdf')")
        c.execute("INSERT INTO results(doc,number,md,revision) VALUES('J1',1,'Page one ends with',1)")
        c.execute("INSERT INTO results(doc,number,md,revision) VALUES('J1',2,'pulled tail. Next para.',1)")
        c.execute("INSERT INTO page_links(doc,prev,number,prose,tables,ms) VALUES('J1',1,2,1,0,5)")
        c.execute("INSERT INTO translations VALUES('J1',1,1,1,'第一页已合并跨页句但末尾缺句号',1.0)")
        c.execute("INSERT INTO translations VALUES('J1',2,1,1,'第二页全新独立段落开头。',1.0)")
        c.execute("INSERT INTO translation_joins VALUES('J1',1,1,1,'pulled tail.')")
    _title, zh_exp_pages = tr.export_pages(token="J1")
    assert getattr(zh_exp_pages[1], "pre_joined", False) is True
    prepared_zh = me.prepare_export_pages(zh_exp_pages)
    assert len(prepared_zh) == 2, prepared_zh

    # 5) `reparse_copy` filename suffix deduplication & `page_merge` float bbox level matching.
    import pypdfium2 as pdfium
    pdf_buf = io.BytesIO()
    new_pdf = pdfium.PdfDocument.new()
    new_pdf.new_page(200, 200).close()
    new_pdf.save(pdf_buf)
    new_pdf.close()
    d_orig = lib.ingest(io.BytesIO(pdf_buf.getvalue()), "GridPaper-重新解析.pdf")
    with lib.db() as c:
        c.execute("UPDATE docs SET status='done' WHERE id=?", (d_orig["id"],))
    d_rep = app.reparse_copy(lib.describe(d_orig["id"]), None)
    assert "重新解析-重新解析" not in d_rep["name"], d_rep["name"]

    pc2 = pm.NativePages(
        pipeline=types.SimpleNamespace(
            restructure_pages=lambda items, **kw: [
                {"parsing_res_list": []},
                {"parsing_res_list": [types.SimpleNamespace(label="paragraph_title", bbox=[10, 20, 300, 45], title_level=3, global_group_id=1)]},
            ]
        )
    )
    pc2.processor = object()
    float_blk = types.SimpleNamespace(label="paragraph_title", bbox=[10.4, 20.8, 300.2, 45.9], title_level=None)
    pc2._restructure({}, {}, {"parsing_res_list": [float_blk]})
    assert float_blk.title_level == 3

    # 6) `Algorithm 1 / 2` float promotion, line unwrapping, glued-prose split, and `end for` protection.
    b_algo = types.SimpleNamespace(
        label="text",
        bbox=[40, 50, 480, 320],
        content=(
            "Algorithm 2: Optimal Switching Strategy\n"
            "Input: Network graph $G$, horizon $T$\n"
            "1: for $t = 1$ to $T$ do\n"
            "2: Solve subproblem (14) to obtain\n"
            "the optimal switching vector $u_t$\n"
            "3: end for\n"
            "where $u_t$ denotes the binary line status."
        ),
    )
    b_cont = types.SimpleNamespace(
        label="text",
        bbox=[40, 340, 480, 430],
        content="and satisfies the radiality constraint in Section III. Next paragraph follows.",
    )
    reordered = lp.reorder_page_blocks([b_algo, b_cont], 1000, 1400)
    assert reordered[0] is b_cont and reordered[1] is b_algo
    norm_algo = lp.normalize_algorithm_blocks(b_algo.content)
    assert "2: Solve subproblem (14) to obtain the optimal switching vector $u_t$<br>\n3: end for\n\nwhere $u_t$" in norm_algo, norm_algo
    assert tc._PSEUDOCODE_CONTROL_ONLY.fullmatch("19: end for")

    # 7) Table mixed-case acronyms (`CVaR`, `DLinear`, `PatchTST`), ML baseline cells, `dropout`, `prosumer`.
    for tok in ("CVaR", "DLinear", "PatchTST", "XGBoost", "LightGBM", "Conv1d", "ResNet50"):
        assert tc._TABLE_ACRONYM.fullmatch(tok), tok
    for word in ("Average", "Voltage", "Power", "Times"):
        assert not tc._TABLE_ACRONYM.fullmatch(word), word
    ml_tbl = (
        "<table><tr><th>Model</th><th>NMAE</th></tr>"
        "<tr><td>XGBoost</td><td>4.1%</td></tr>"
        "<tr><td>Transformer</td><td>3.8%</td></tr>"
        "<tr><td>Ridge</td><td>5.2%</td></tr>"
        "<tr><td>Proposed</td><td>3.1%</td></tr></table>"
    )
    orig_batch = tc._batch
    try:
        batched_lines: list[list[str]] = []
        tc._batch = lambda lines, *a, **kw: (batched_lines.append(list(lines)) or ["模型" if x == "Model" else x for x in lines])
        sess_ml = types.SimpleNamespace(prepare=lambda c: None, model="m", preview=None, retries=0)
        out_tbl = tc._translate_body(ml_tbl, threading.Event(), sess_ml)
        assert "<td>Transformer</td>" in out_tbl and "<td>Ridge</td>" in out_tbl and "<td>本文方法</td>" in out_tbl, out_tbl
        assert batched_lines == [["Model"]], batched_lines
    finally:
        tc._batch = orig_batch
    assert gl.find_untranslated_english_words("编码器中采用 dropout 防止过拟合。") == []
    g_blk = gl.build_paper_glossary_block(["Each prosumer trades energy with neighboring prosumers."])
    assert "prosumer = 产消者" in g_blk, g_blk

    # 8) Space-detached bare LaTeX subscripts `Round _{STE}(\cdot)` & `$t$-th` math ordinals.
    wrapped_math = me.wrap_bare_latex_subscripts("通过 Round _{STE}(\\cdot) 与 I _{REGC1}/A 更新权重。")
    assert "$Round_{STE}(\\cdot)$" in wrapped_math and "$I_{REGC1}$/A" in wrapped_math, wrapped_math
    ord_fixed = gl.normalize_zh_ordinals("在$t$-th时段、第$i$-th母线及第$k$-th个节点，在 ⟦X2⟧-th 阶段运行。")
    assert ord_fixed == "在第 $t$ 时段、第 $i$ 个母线及第 $k$ 个节点，在第 ⟦X2⟧ 阶段运行。", ord_fixed

    # 9) Auto-glossary right-to-left trim, 2-col HTML Nomenclature table, and plain-text `REFERENCES` cut.
    assert gl._trim_phrase_to_abbr("depends on depth of discharge", "DoD") == "depth of discharge"
    assert gl._trim_phrase_to_abbr("analyzed using AC Optimal Power Flow", "ACOPF") == "AC Optimal Power Flow"
    assert gl._trim_phrase_to_abbr("short-term solar power forecasting", "SSPF") == "short-term solar power forecasting"
    nom_2col = "<h2>Nomenclature</h2>\n<table><tr><td>BESS</td><td>Battery energy storage system</td></tr></table>"
    assert ("BESS", "Battery energy storage system") in gl.extract_nomenclature_entries([nom_2col])
    ref_page = "Body defines hosting capacity (HC).\n\nVII. REFERENCES\n\n[1] Fake configuration (FC) paper."
    defs = dict(gl.extract_inline_definitions([ref_page]))
    assert "HC" in defs and "FC" not in defs
    assert gl.find_untranslated_english_words("正文正常翻译。\n\nREFERENCES\n\n[1]中文标记但含 configurations 词。") == []

    # 10) `_AFFILIATION_RE` profile metadata lines must not stitch together.
    meta_md = "Author Name\n\nAffiliation: School of Electrical Engineering\n\nResearch interest: Power systems"
    assert lp.stitch_markdown_paragraphs(meta_md) == meta_md
    print("PASS Bug #9-18: All 10 new-update & real-paper stress-test regressions verified")


def test_10_six_1126_regressions():
    """Verify all 6 regressions fixed on top of the 11:26 update."""
    from unittest.mock import patch
    import glossary as gl
    import translate_client as tc

    # 1) `_safe_edge` must accept real journal headers with multiple numbers while rejecting prose/captions.
    for hdr in (
        "Energies 2024, 17, 3812",
        "3 of 21",
        "Sustainable Cities and Society 101 (2024) 105123",
        "Protection and Control of Modern Power Systems (2023) 8:42",
        "IET Gener. Transm. Distrib. 2024;18:1234–1248.",
        "1234 IEEE TRANSACTIONS ON POWER SYSTEMS, VOL. 40, NO. 1, JANUARY 2025",
        "J.L. Bernal-Agustín et al. / Applied Energy 358 (2024) 122541",
    ):
        assert lp._safe_edge(hdr, positioned=True), hdr
    for unpos_hdr in (
        "ZHANG et al.: MAXIMUM HOSTING CAPACITY ASSESSMENT FOR MULTI-INFEED",
        "Energies 2024, 17, 3812",
        "3 of 21",
    ):
        assert lp._safe_edge(unpos_hdr, positioned=False), unpos_hdr
    for prose_or_cap in ("表 2. 设备参数", "图 5. 节点电压", "Power output is 15.4 MW.", "Fig. 1. Voltage response of bus 1."):
        assert not lp._safe_edge(prose_or_cap, positioned=True), prose_or_cap

    # 2A) `_late_margins()` must NOT crash with 409 when a newly confirmed footer cancels a false Pass-1 join.
    footer = "Downloaded from digital library for personal review"
    f_key = lp._normalize_edge_key(footer)
    f_hits = [{"zone": "bot", "key": f_key, "y1": 0.93, "y2": 0.95}]
    hist = {}
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('LM1','lm1.pdf',4,'recognizing','pdf')")
        c.execute("INSERT INTO results(doc,number,md) VALUES('LM1',1,?)", ("The optimal model converges.\n\n" + footer,))
        lib.record_margins(c, "LM1", 1, f_hits, hist)
        c.execute("INSERT INTO results(doc,number,md) VALUES('LM1',2,?)", ("under all operating conditions. Second sentence.",))
    calls_lm1 = []

    def mock_tr_lm1(session, text, cancel):
        calls_lm1.append(text)
        if len(calls_lm1) == 2:
            with lib.db() as c2:
                c2.execute("INSERT INTO results(doc,number,md) VALUES('LM1',3,?)", ("Page three text.\n\n" + footer,))
                lib.record_margins(c2, "LM1", 3, f_hits, hist)
                c2.execute("INSERT INTO results(doc,number,md) VALUES('LM1',4,?)", ("Page four text.\n\n" + footer,))
                lib.record_margins(c2, "LM1", 4, f_hits, hist)
                c2.execute("UPDATE docs SET status='done' WHERE id='LM1'")
        return "译：" + text

    with patch.object(tc.TranslationSession, "translate", mock_tr_lm1):
        tr.start(token="LM1", follow=True)
        tr._job.thread.join(8)
    assert tr._job.status == "done" and not tr._job.error, (tr._job.status, tr._job.error)
    assert "under all operating conditions." in (tr.fetch("LM1", 2)["md"] or "")

    # 2B) `_late_margins()` must forward `native=True` (`page_links.prose`) across leading floats on Page N+1.
    short_footer = "Author Archive - Page 1"
    sf_key = lp._normalize_edge_key(short_footer)
    sf_hits = [{"zone": "bot", "key": sf_key, "y1": 0.93, "y2": 0.95}]
    hist2 = {}
    with lib.db() as c:
        c.execute("DELETE FROM docs")
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('LM2','lm2.pdf',4,'recognizing','pdf')")
        c.execute("INSERT INTO results(doc,number,md) VALUES('LM2',1,?)", ("The optimal hosting capacity is bounded\n\n" + short_footer,))
        lib.record_margins(c, "LM2", 1, sf_hits, hist2)
        c.execute(
            "INSERT INTO results(doc,number,md) VALUES('LM2',2,?)",
            ("<table><tr><td>A</td><td>1</td></tr></table>\n\nThermal limits of the substation. Next paragraph.",),
        )
        c.execute("INSERT INTO page_links(doc,prev,number,prose,tables,ms) VALUES('LM2',1,2,1,0,5)")
    calls_lm2 = []

    def mock_tr_lm2(session, text, cancel):
        calls_lm2.append(text)
        if len(calls_lm2) == 2:
            with lib.db() as c2:
                c2.execute("INSERT INTO results(doc,number,md) VALUES('LM2',3,?)", ("Page three.\n\nAuthor Archive - Page 3",))
                lib.record_margins(c2, "LM2", 3, sf_hits, hist2)
                c2.execute("INSERT INTO results(doc,number,md) VALUES('LM2',4,?)", ("Page four.\n\nAuthor Archive - Page 4",))
                lib.record_margins(c2, "LM2", 4, sf_hits, hist2)
                c2.execute("UPDATE docs SET status='done' WHERE id='LM2'")
        return "译：" + text

    with patch.object(tc.TranslationSession, "translate", mock_tr_lm2):
        tr.start(token="LM2", follow=True)
        tr._job.thread.join(8)
    assert tr._job.status == "done"
    assert "Thermal limits of the substation." in (tr.fetch("LM2", 1)["md"] or "")
    assert "Thermal limits of the substation." not in (tr.fetch("LM2", 2)["md"] or "")

    # 3) `_safe_sentence_repair` must accept realistic `temperature=0.25` synonym variations while rejecting dropped clauses.
    sess = tc.TranslationSession(settings={})
    sess.model = "test"
    sess.saved = [" °C"]
    en_m = "The configuration stops at -5⟦X0⟧; consequently, the feeder remains stable."
    zh_m = "该configuration在 -5⟦X0⟧ 停止。因此，馈线保持稳定。"
    warm_m = "该配置在 -5⟦X0⟧ 停止。因此，馈线维持稳定。"
    with patch.object(tc, "_translate_raw", lambda *a, **kw: (warm_m, "stop")):
        rep = tc._repair_english_sentence(en_m, zh_m, "test", threading.Event(), sess)
    assert "configuration" not in rep and "维持稳定" in rep, rep

    # 4) 4-space nested Markdown lists must be cleaned, `V_i^{\max}` wrapped, and broken braces must not abort lines.
    nested = "- 主要约束：\n    - 子约束含裸下标 I_{REGC1}/A、繁体字 影響、空格公式 $ a + b $ 与 在$t$-th时段。"
    cleaned_nested = me.prepare_export_pages([nested])[0]
    assert "$I_{REGC1}$/A" in cleaned_nested and "影响" in cleaned_nested and "$a + b$" in cleaned_nested and "在第 $t$ 时段" in cleaned_nested, cleaned_nested
    v_wrapped = me.wrap_bare_latex_subscripts("电压上下限 V_i^{\\min} 与 V_i^{\\max} 满足要求。")
    assert "$V_i^{\\min}$" in v_wrapped and "$V_i^{\\max}$" in v_wrapped, v_wrapped
    partial_broken = me.wrap_bare_latex_subscripts("前项破损 X_{t}^{\\mathrm{AC} 后项正常 P_{i,t}^{\\mathrm{DG}} 仍在同一行。")
    assert "X_{t}^{\\mathrm{AC}" in partial_broken and "$P_{i,t}^{\\mathrm{DG}}$" in partial_broken, partial_broken

    # 5) Appendix after References must still run t2s, ordinal cleanup, and untranslated-English detection.
    ref_app = "## VII. REFERENCES\n\n[1] J. Smith, Configurations, 2024.\n\n## APPENDIX A\n\n在$t$-th时段矩阵影響含 configurations 漏译。"
    fixed_app = gl.normalize_zh_ordinals(gl.to_simplified_chinese(ref_app))
    assert "在第 $t$ 时段矩阵影响" in fixed_app and "Configurations" in fixed_app, fixed_app
    assert gl.find_untranslated_english_words(ref_app) == ["th", "configurations"]
    assert gl.find_untranslated_english_words(fixed_app) == ["configurations"]

    # 6) English-only metadata/pseudocode lines must not emit false untranslated warnings, and UI caches joined_into.
    for meta_line in (
        "Author contributions: Conceptualization, methodology, software, validation, writing of the original draft.",
        "Corresponding author at the department of electrical engineering, Tsinghua University.",
        "11: if power flow converges without voltage violations then",
    ):
        assert gl.find_untranslated_english_words(meta_line) == [], meta_line
    app_js = (WEB / "static" / "app.js").read_text(encoding="utf-8")
    assert "joinedCache" in app_js
    print("PASS Bug #19-24: All 6 11:26 update regressions verified")


if __name__ == "__main__":
    test_1_word_and_html_export_cleanups()
    test_2_cross_page_stitching_precision()
    test_3_single_page_retranslation_and_resume_boundaries()
    test_4_bidirectional_concurrency_lock()
    test_5_rowspan_table_width_and_padding()
    test_6_render_js_roman_captions_and_notes()
    test_7_pure_scan_follow_mode_header_refresh_past_page_4()
    test_8_multi_dot_stems_and_safe_zip_filenames()
    test_9_new_update_and_real_paper_10_bugs()
    test_10_six_1126_regressions()
    print("ALL 25 AUDIT BUG REGRESSION CHECKS PASSED")
