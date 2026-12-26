"""Regressions for the layout/export audit fixes (math promotion, display bars, Word currency, dirty colspan).

Read-only with respect to real data: PADDLE_WORKBENCH_DATA points at a temporary directory.
No OCR/translation model is started.
"""
from __future__ import annotations

import atexit
import io
import os
from pathlib import Path
import sys
import tempfile

WEB = Path(__file__).resolve().parents[1]
_TMP = tempfile.TemporaryDirectory()
atexit.register(_TMP.cleanup)
os.environ["PADDLE_WORKBENCH_DATA"] = _TMP.name
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]

from docx import Document

import layout_postprocess as lp
import markdown_export as me
import word_export as we

_MATH_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


def _oMath_texts(doc) -> list[str]:
    return [
        "".join(node.text or "" for node in math.iter(_MATH_NS + "t"))
        for math in doc.element.body.iter(_MATH_NS + "oMath")
    ]


def _docx(markdown: str):
    return Document(io.BytesIO(we.build_docx_pages([markdown], "AuditFix")))


def test_standalone_inline_promotion_never_swallows_prose():
    unchanged = [
        "$x=1$ is the value of $y$.",
        r"$\alpha$ is a constant and $\beta$ is another constant, where $\alpha = 2\beta$.",
        "$a = b$ and $c = d$.",
        "The value $x=1$ is the value of $y$.",
        "$x=1$ and $y=2$.",
    ]
    for md in unchanged:
        out = me.clean_ocr_math_artifacts(md)
        assert out == md, (md, out)
        assert "$$" not in out, out

    # Genuinely standalone inline equations are still promoted to display math.
    assert me.clean_ocr_math_artifacts(r"$ \min f_2 = C_{BESS}^{ann} $,") == (
        r"$$\min f_2 = C_{BESS}^{ann},$$"
    )
    assert me.clean_ocr_math_artifacts("$x = 1 + y$") == "$$x = 1 + y$$"
    assert me.clean_ocr_math_artifacts("$ x = 1 $.") == "$$x = 1.$$"
    # Non-equation single formula text is not promoted.
    assert me.clean_ocr_math_artifacts("$\\alpha$") == "$\\alpha$"

    # The unified export pipeline keeps the sentence and both formulas.
    prepared = me.prepare_export_pages([unchanged[0]])[0]
    assert "$$" not in prepared, prepared
    assert "$x=1$" in prepared and "$y$" in prepared and "is the value of" in prepared, prepared

    # Word: the prose is still prose and each inline formula is its own OMML object.
    doc = _docx(unchanged[0])
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "is the value of" in text, text
    maths = _oMath_texts(doc)
    assert maths == ["x=1", "y"], maths
    assert all("value" not in m and "constant" not in m for m in maths), maths

    doc = _docx(unchanged[1])
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "is a constant and" in text and "another constant" in text, text
    maths = _oMath_texts(doc)
    assert len(maths) == 3 and all("constant" not in m for m in maths), maths
    print("PASS standalone inline-equation promotion cannot swallow multi-formula prose")


def test_display_math_delimiter_bars_are_not_treated_as_ocr_noise():
    keep = [
        r"$$\left. F(x) \right|$$",
        r"$$\left|x\right|$$",
        r"$$\left\|x\right\|$$",
        r"$$\left\{ x \middle| x > 0 \right\}$$",
        r"$$\big| x \big|$$",
        r"$$\Bigl| x \Bigr| + \biggl| y \biggr|$$",
        r"$$x \Big| y \Bigg|$$",
    ]
    for md in keep:
        out = me.clean_ocr_math_artifacts(md)
        assert out == md, (md, out)

    # Real stray bars are still cleaned as before.
    assert me.clean_ocr_math_artifacts(r"$$x = y,|$$") == "$$x = y,$$"
    assert me.clean_ocr_math_artifacts(r"$$x = y |$$") == "$$x = y$$"
    assert me.clean_ocr_math_artifacts(r"$$|V_i^{min} \leq |V_{i,t}| \leq V_i^{max}$$") == (
        r"$$V_i^{min} \leq |V_{i,t}| \leq V_i^{max}$$"
    )
    tagged = r"$$  |V_{i}^{min}\leq|V_{i,t}|\leq V_{i}^{max},\quad\forall i,t,|   \tag*{(29)}$$"
    assert me.clean_ocr_math_artifacts(tagged) == (
        r"$$V_{i}^{min}\leq|V_{i,t}|\leq V_{i}^{max},\quad\forall i,t, \tag*{(29)}$$"
    )
    # Balanced bare bars stay untouched.
    balanced = r"$$|S_{ij,t}|\leq\overline{S}_{ij},\quad\forall(i,j)\in\mathcal{E},\forall t. \tag*{(30)}$$"
    assert me.clean_ocr_math_artifacts(balanced) == balanced
    print("PASS delimiter bars (\\left|, \\right|, \\middle|, \\big|, ...) are preserved")


def test_word_currency_is_not_converted_to_equations():
    money = [
        "Cost is $5 to $10 per unit.",
        "We pay $5 million in 2023 and $10 million in 2024.",
        "The range is $5.00 per MWh and $6.00 per MWh.",
        "Between $5 and $10, the cost is fixed.",
    ]
    for md in money:
        doc = _docx(md)
        texts = [p.text for p in doc.paragraphs if p.text.strip()]
        assert texts == [md], (md, texts)
        assert _oMath_texts(doc) == [], (md, _oMath_texts(doc))
        prepared = me.prepare_export_pages([md])[0]
        assert prepared == md, (md, prepared)

    # Genuine LaTeX still becomes OMML, alongside literal currency.
    doc = _docx(r"Value $x+1$ and $P_{i,t}$ here.")
    assert len(_oMath_texts(doc)) == 2, _oMath_texts(doc)
    assert "$" not in "\n".join(p.text for p in doc.paragraphs)

    doc = _docx("Cost $5 to $10 and value $x+1$.")
    texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert texts == ["Cost $5 to $10 and value ."], texts
    assert _oMath_texts(doc) == ["x+1"], _oMath_texts(doc)

    doc = _docx(r"$$E=mc^2$$")
    assert len(_oMath_texts(doc)) == 1, _oMath_texts(doc)
    assert len(doc.element.body.findall(".//" + _MATH_NS + "oMathPara")) == 1
    print("PASS Word keeps currency as literal text and still converts real LaTeX to OMML")


def test_dirty_colspan_in_nomenclature_table_does_not_abort_postprocess():
    dirty = [
        "<table><tr><td>Nomenclature</td><td>HV Hypervolume</td></tr>"
        "<tr><td>AC Alternating current</td><td>LFP Lithium iron phosphate</td></tr>"
        "<tr><td colspan='x'>BESS Battery energy storage</td><td>PV Photovoltaic</td></tr>"
        "<tr><td></td><td>VUB Variable upper bound</td></tr></table>",
        "<table><tr><td>Nomenclature</td><td>HV Hypervolume</td></tr>"
        "<tr><td>AC Alternating current</td><td>LFP Lithium iron phosphate</td></tr>"
        "<tr><td rowspan='y'>BESS Battery energy storage</td><td>PV Photovoltaic</td></tr>"
        "<tr><td></td><td>VUB Variable upper bound</td></tr></table>",
        "<table><tr><td>Nomenclature</td><td>HV Hypervolume</td></tr>"
        "<tr><td>AC Alternating current</td><td>LFP Lithium iron phosphate</td></tr>"
        "<tr><td colspan=''>BESS Battery energy storage</td><td>PV Photovoltaic</td></tr>"
        "<tr><td></td><td>VUB Variable upper bound</td></tr></table>",
        "<table><tr><td>Nomenclature</td><td>HV Hypervolume</td></tr>"
        "<tr><td>AC Alternating current</td><td>LFP Lithium iron phosphate</td></tr>"
        "<tr><td colspan=' 2 '>BESS Battery energy storage</td><td>PV Photovoltaic</td></tr>"
        "<tr><td></td><td>VUB Variable upper bound</td></tr></table>",
    ]
    for table in dirty:
        fixed = lp.fix_nomenclature_tables(table)
        assert isinstance(fixed, str) and "Nomenclature" in fixed, fixed
        out = lp.postprocess_markdown("# Title\n\n" + table + "\n\nBody with $x=1$ and $y$.")
        assert isinstance(out, str), type(out)
        assert "Nomenclature" in out and "Body with $x=1$ and $y$." in out, out
    # Non-numeric colspan must skip this repair, leaving the table unchanged.
    assert lp.fix_nomenclature_tables(dirty[0]) == dirty[0]
    # With spaces the numeric span parses and is treated like colspan=2 (skip repair).
    assert lp.fix_nomenclature_tables(dirty[3]) == dirty[3]

    # A clean table is still repaired as before.
    valid = (
        "<table><tr><td>Nomenclature</td><td>HV Hypervolume</td></tr>"
        "<tr><td>AC Alternating current</td><td>LFP Lithium iron phosphate</td></tr>"
        "<tr><td>BESS Battery energy storage</td><td>PV Photovoltaic</td></tr>"
        "<tr><td></td><td>VUB Variable upper bound</td></tr></table>"
    )
    fixed = lp.fix_nomenclature_tables(valid)
    assert "<thead><tr><th colspan='2'" in fixed and ">Nomenclature</th></tr></thead>" in fixed, fixed
    assert "AC Alternating current</td><td style='text-align: left; word-wrap: break-word;'>HV Hypervolume</td>" in fixed, fixed
    print("PASS dirty colspan/rowspan in Nomenclature tables is skipped without aborting the page")


def test_word_external_ocr_environment():
    from unittest.mock import patch
    from shutil import copyfile
    import settings_store
    root = Path(_TMP.name) / "external ocr"
    xsl = root / "Lib" / "site-packages" / we._MATH_RESOURCE
    xsl.parent.mkdir(parents=True, exist_ok=True)
    copyfile(we.distribution("paddlex").locate_file(we._MATH_RESOURCE), xsl)
    we._math_transform.cache_clear()
    try:
        with patch.object(we, "distribution", side_effect=we.PackageNotFoundError("paddlex")):
            with patch.object(settings_store, "get", return_value={"ocr_python": ""}):
                assert "$x=1$" in _docx("Equation $x=1$.").paragraphs[0].text
            with patch.object(settings_store, "get", return_value={"ocr_python": str(root/"Scripts"/"python.exe")}):
                assert _oMath_texts(_docx("Equation $x=1$."))
    finally:
        we._math_transform.cache_clear()


if __name__ == "__main__":
    test_word_external_ocr_environment()
    test_standalone_inline_promotion_never_swallows_prose()
    test_display_math_delimiter_bars_are_not_treated_as_ocr_noise()
    test_word_currency_is_not_converted_to_equations()
    test_dirty_colspan_in_nomenclature_table_does_not_abort_postprocess()
    print("ALL EXPORT-AUDIT FIX CHECKS PASSED")
