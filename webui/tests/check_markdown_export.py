"""Offline verification for P1 Markdown inline math cleanup, dirty math fixes, and external image ZIP export."""
from __future__ import annotations

import base64
import io
from pathlib import Path
import sys
import zipfile

from PIL import Image

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
import markdown_export as me


def test_inline_math_space_cleanup():
    raw = (
        "reaching a 1.30% gain at  $ 1072 \\times 10^{3} $ EUR/yr, with  $ \\alpha $ and $ C_{\\text{BESS}}^{\\text{ann}} $.\n\n"
        "Code span `$ x + 1 $` and currency $5 to $10 should remain untouched.\n\n"
        "```python\nx = '$ a + b $'\n```\n\n"
        "<table><tr><td>50% of  $ E_{i,k}^{rated} $</td><td>$ \\alpha^{*} $</td></tr></table>\n"
    )
    out = me.clean_inline_math_spaces(raw)
    assert "at $1072 \\times 10^{3}$ EUR/yr" in out, out
    assert "with $\\alpha$ and $C_{\\text{BESS}}^{\\text{ann}}$." in out, out
    assert "`$ x + 1 $`" in out
    assert "$5 to $10" in out
    assert "x = '$ a + b $'" in out
    assert "<td>50% of $E_{i,k}^{rated}$</td><td>$\\alpha^{*}$</td>" in out, out
    print("PASS inline math space cleanup (preserves code, currency, and HTML table cells)")


def test_dirty_math_and_missing_tag():
    p6 = (
        "Both objectives are cast as minimisation:\n\n"
        "$$  f_{1}=\\overline{\\alpha}-\\alpha_{\\mathrm{eff}},   \\tag*{(20)}$$\n\n"
        " $ \\min f_{2} = C_{\\mathrm{BESS}}^{\\mathrm{ann}} $,\n\n"
        "Four related quantities share $\\alpha$."
    )
    p7 = (
        "$$  \\alpha_{\\mathrm{eff}}=\\alpha\\cdot(1-\\gamma_{\\mathrm{curt}}),   \\tag*{(22)}$$\n\n"
        "$$  |V_{i}^{\\mathrm{min}}\\leq|V_{i,t}|\\leq V_{i}^{\\mathrm{max}},\\quad\\forall i,t,|   \\tag*{(29)}$$\n\n"
        "$$  |S_{ij,t}|\\leq\\overline{S}_{ij},\\quad\\forall(i,j)\\in\\mathcal{E},\\forall t.   \\tag*{(30)}$$"
    )
    cleaned_pages = me.recover_missing_equation_tags_pages([
        me.clean_ocr_math_artifacts(me.clean_inline_math_spaces(p6)),
        me.clean_ocr_math_artifacts(me.clean_inline_math_spaces(p7)),
    ])
    assert "$$\\min f_{2} = C_{\\mathrm{BESS}}^{\\mathrm{ann}}, \\tag*{(21)}$$" in cleaned_pages[0], cleaned_pages[0]
    assert "$$V_{i}^{\\mathrm{min}}\\leq|V_{i,t}|\\leq V_{i}^{\\mathrm{max}},\\quad\\forall i,t, \\tag*{(29)}$$" in cleaned_pages[1], cleaned_pages[1]
    # Eq. 30 has balanced `|S_{ij,t}|` and must stay untouched!
    assert "$$|S_{ij,t}|\\leq\\overline{S}_{ij},\\quad\\forall(i,j)\\in\\mathcal{E},\\forall t. \\tag*{(30)}$$" in cleaned_pages[1], cleaned_pages[1]
    print("PASS dirty display math cleanup (Eq. 29 stray bars) and Eq. 21 promotion/tag recovery")


def test_external_image_zip_bundle():
    buf1, buf2 = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (40, 30), "#2266aa").save(buf1, format="PNG")
    Image.new("RGB", (40, 30), "#aa6622").save(buf2, format="PNG")
    b64_1 = base64.b64encode(buf1.getvalue()).decode("ascii")
    b64_2 = base64.b64encode(buf2.getvalue()).decode("ascii")
    pages = [
        f'# Title\n\nValue $ \\alpha $ here.\n\n<div style="text-align: center;"><img src="data:image/png;base64,{b64_1}" alt="Image" width="60%" /></div>\n\nFig. 1. First figure.',
        f'Second page:\n\n![Flowchart](data:image/png;base64,{b64_2})\n\nDuplicate reuse:\n\n![](data:image/png;base64,{b64_1})',
    ]
    md_text, images = me.prepare_markdown_export(pages)
    assert "data:image/" not in md_text
    assert "$\\alpha$" in md_text
    assert "![](images/fig_01.png)" in md_text
    assert "![Flowchart](images/fig_02.png)" in md_text
    assert len(images) == 2  # deduplicated identical image!
    blob = me.build_markdown_zip("paper", md_text, images)
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = sorted(zf.namelist())
        assert names == ["images/fig_01.png", "images/fig_02.png", "paper.md"], names
        assert zf.read("images/fig_01.png") == buf1.getvalue()
        assert zf.read("images/fig_02.png") == buf2.getvalue()
        assert "![](images/fig_01.png)" in zf.read("paper.md").decode("utf-8")
    print("PASS external image extraction, deduplication, and ZIP bundle export")


def test_bare_latex_subscript_wrapping():
    raw = (
        "<table><tr><td>I_{REGC1}/A</td><td>115</td></tr>"
        "<tr><td>I_{REGC2}/A</td><td>138</td></tr>"
        "<tr><td>$I_{sum}$</td><td>253</td></tr></table>\n\n"
        "Parameter V_{dc}^{ref} and plain snake_case_var stay clean, "
        "inline code `I_{REGC1}` and https://example.com/I_{REGC1} stay untouched.\n\n"
        "$$\nP_{REGC,0} = 105\n$$\n"
    )
    out = me.wrap_bare_latex_subscripts(raw)
    assert "<td>$I_{REGC1}$/A</td>" in out, out
    assert "<td>$I_{REGC2}$/A</td>" in out, out
    assert "<td>$I_{sum}$</td>" in out, out
    assert "Parameter $V_{dc}^{ref}$ and plain snake_case_var" in out, out
    assert "`I_{REGC1}`" in out, out
    assert "https://example.com/I_{REGC1}" in out, out
    assert "$$\nP_{REGC,0} = 105\n$$" in out, out
    # Idempotent!
    assert me.wrap_bare_latex_subscripts(out) == out
    print("PASS bare LaTeX subscript/superscript auto-wrapping (idempotent, skips code/math/URLs)")


if __name__ == "__main__":
    test_inline_math_space_cleanup()
    test_dirty_math_and_missing_tag()
    test_external_image_zip_bundle()
    test_bare_latex_subscript_wrapping()
    print("ALL P1 MARKDOWN EXPORT CHECKS PASSED")
