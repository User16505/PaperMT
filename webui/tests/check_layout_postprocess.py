"""Offline verification for P0 layout parsing, reading order, headings, captions and stitching."""
from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace as NS

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB))
import layout_postprocess as lp


def blk(label, bbox, content="", image=None):
    return NS(label=label, bbox=list(bbox), content=content, image=image)


def test_nested_image_dedup():
    # Composite 3x3 figure (Page 10 geometry) + 9 nested sub-images + 4 leaked panel labels + Fig. 2 caption.
    outer = blk("image", [150, 440, 750, 1080], image={"path": "imgs/outer.jpg", "img": "OUTER"})
    blocks = [
        blk("text", [50, 100, 430, 380], "First column paragraph ending cleanly."),
        blk("text", [460, 100, 840, 380], "Fig. 2 shows the normalised HV evolution for all nine combinations."),
        blk("figure_title", [180, 422, 320, 438], "LFP / Base"),
        outer,
    ]
    for r in range(3):
        for c in range(3):
            x1 = 165 + c * 195
            y1 = 455 + r * 205
            blocks.append(blk(
                "image", [x1, y1, x1 + 185, y1 + 190],
                image={"path": f"imgs/sub_{r}_{c}.jpg", "img": f"SUB_{r}_{c}"},
            ))
            if (r, c) in {(0, 1), (1, 0), (1, 2)}:
                blocks.append(blk("text", [x1 + 30, y1 - 12, x1 + 150, y1 + 2], f"VRFB / Panel {r}-{c}"))
    blocks.append(blk("figure_title", [300, 1090, 600, 1110], "Fig. 2. NSGA-II hypervolume convergence."))

    kept, dropped = lp.dedup_nested_images(blocks, 893, 1191, iom_threshold=0.80)
    imgs = [b for b in kept if b.label in ("image", "chart")]
    assert len(imgs) == 1 and imgs[0] is outer, f"Expected 1 outer image, got {len(imgs)}"
    assert len(dropped) == 9, f"Expected 9 dropped sub-images, got {len(dropped)}"
    texts = [b.content for b in kept if b.content]
    assert "Fig. 2. NSGA-II hypervolume convergence." in texts
    assert "LFP / Base" not in texts
    assert not any("VRFB / Panel" in t for t in texts)

    # Non-overlapping & <=80% overlap images must both be kept.
    side_a = blk("image", [50, 100, 400, 400], image={"path": "a.jpg", "img": "A"})
    side_b = blk("image", [450, 100, 800, 400], image={"path": "b.jpg", "img": "B"})
    part_a = blk("image", [50, 500, 450, 700], image={"path": "c.jpg", "img": "C"})
    part_b = blk("image", [130, 500, 530, 700], image={"path": "d.jpg", "img": "D"})  # IoM = 320/400 = 0.80 (not > 0.80)
    kept2, dropped2 = lp.dedup_nested_images([side_a, side_b, part_a, part_b], 893, 1191)
    assert len(kept2) == 4 and not dropped2
    print("PASS nested image IoM > 0.80 deduplication and panel-label pruning")


def test_page14_two_column_order_and_floats():
    # Scrambled Page 14 layout: 5.10 fed BEFORE 5.9, Table 15 caption split from Table 15 body!
    blocks = [
        # Table 12 (top-left) + caption (using PP-DocLayoutV4's `figure_title`!) + footnote
        blk("figure_title", [60, 75, 420, 105], "Table 12 VRFB round-trip-efficiency sensitivity."),
        blk("table", [60, 110, 420, 185], "<table><tr><td>T12</td></tr></table>"),
        blk("text", [60, 190, 300, 206], "Annual costs are in $10^{3}$ EUR/yr."),
        # Left column body (continuation from page 13 + 5.8)
        blk("text", [60, 240, 425, 390], "against VRFB, the full NSGA-II campaign is re-run. Table 12 reports medians over five seeds."),
        blk("text", [60, 400, 425, 560], "The maximum achievable HC of VRFB is essentially flat."),
        blk("paragraph_title", [60, 580, 410, 600], "5.8. Sensitivity to the initial state-of-charge assumption"),
        blk("text", [60, 610, 425, 750], "The operational LP adopts the standard perfect-foresight assumption. Table 13 reports the outcome."),
        blk("text", [60, 760, 425, 950], "The three cases yield indistinguishable hosting-capacity outcomes to four decimal places."),
        # Scrambled 5.10 placed EARLY in raw input!
        blk("paragraph_title", [465, 840, 830, 860], "5.10. Robustness of the technology cost ranking"),
        blk("text", [465, 870, 830, 950], "A Latin-Hypercube Sampling (LHS) experiment quantifies the robustness of the technology cost ranking under joint perturbation of all parameters, the O&M coefficient (±50%),"),
        # Table 13 (bottom-left)
        blk("figure_title", [60, 990, 420, 1020], "Table 13 Initial-SoC sensitivity for the LFP/Base knee plan."),
        blk("table", [60, 1025, 420, 1105], "<table><tr><td>T13</td></tr></table>"),
        # Table 14 (top-right, split into 2 `figure_title` caption blocks)
        blk("figure_title", [465, 75, 560, 90], "Table 14"),
        blk("figure_title", [465, 92, 825, 108], "PV forecast-error robustness for the LFP/Base knee plan."),
        blk("table", [465, 112, 825, 185], "<table><tr><td>T14</td></tr></table>"),
        # Table 15 caption scrambled far from its table
        blk("figure_title", [465, 980, 825, 1015], "Table 15 Sensitivity of the LFP/Base knee plan to AR(1)."),
        # Section 5.9 (right column) + Equation (34)
        blk("paragraph_title", [465, 220, 780, 240], "5.9. Robustness to PV forecast errors"),
        blk("text", [465, 250, 830, 325], "Forecast errors are modelled by a stationary multiplicative AR(1) process,"),
        blk("formula_number", [790, 340, 830, 360], "(34)"),  # intentionally before formula to test pairing!
        blk("display_formula", [470, 335, 760, 365], "$$\\varepsilon_t = \\varphi \\varepsilon_{t-1}$$"),
        blk("text", [465, 375, 830, 500], "with autocorrelation $\\varphi=0.90$. Table 14 reports the median effective HC."),
        blk("text", [465, 510, 830, 620], "The median effective hosting capacity decreases by less than 1%."),
        blk("text", [465, 630, 830, 815], "Sensitivity to the autocorrelation coefficient. Table 15 reports the outcome."),
        # Table 15 body at bottom-right
        blk("table", [465, 1020, 825, 1105], "<table><tr><td>T15</td></tr></table>"),
    ]
    out = lp.reorder_page_blocks(blocks, 893, 1191)
    contents = [b.content for b in out]

    def pos(sub):
        for idx, c in enumerate(contents):
            if sub in c:
                return idx
        raise AssertionError(f"Missing {sub!r} in {contents}")

    # 1. Strict section order: 5.7 cont -> 5.8 -> 5.9 -> 5.10
    assert pos("against VRFB") < pos("5.8.") < pos("5.9.") < pos("5.10."), contents
    # 2. Table 12 comes AFTER the page-top continuation sentence (not splitting Page 13->14!), with its footnote.
    assert pos("against VRFB") < pos("Table 12 VRFB") < pos("T12") < pos("Annual costs") < pos("5.8.")
    # 3. Table 13 bound right after 5.8, before 5.9.
    assert pos("5.8.") < pos("Table 13 Initial-SoC") < pos("T13") < pos("5.9.")
    # 4. Equation (34) stays formula-then-number right inside 5.9!
    assert pos("AR(1) process,") + 1 == pos("\\varepsilon_t")
    assert pos("\\varepsilon_t") + 1 == pos("(34)")
    assert pos("(34)") + 1 == pos("with autocorrelation")
    # 5. Table 14 bound (both caption lines + table) after the paragraph that cites it!
    assert pos("with autocorrelation") < contents.index("Table 14") < pos("PV forecast-error") < pos("T14")
    # 6. Table 15 caption + body bound together BEFORE 5.10 (NOT splitting 5.10's unfinished page-tail!).
    assert pos("Sensitivity to the autocorrelation") < pos("Table 15 Sensitivity") < pos("T15") < pos("5.10.")
    assert contents[-1].endswith("(±50%),"), f"Page tail should remain exposed: {contents[-1]}"
    print("PASS Page 14 two-column ordering, formula-number pairing, and float binding")


def test_mid_sentence_float_and_stitching():
    # Page 15: left col ends "...and steeper", bottom-left has Tables 16 & 17 (with `figure_title`!), right col begins "DoD–cycle-life..."
    blocks = [
        blk("text", [60, 80, 425, 220], "First paragraph ends cleanly with a period."),
        blk("text", [60, 240, 425, 700], "Second, the head-to-head comparison captures a more ambitious deployment that, given the higher minimum SoC and steeper"),
        blk("figure_title", [60, 760, 180, 780], "Table 16"),
        blk("table", [60, 785, 420, 890], "<table><tr><td>T16</td></tr></table>"),
        blk("figure_title", [60, 940, 180, 960], "Table 17"),
        blk("table", [60, 965, 420, 1080], "<table><tr><td>T17</td></tr></table>"),
        blk("text", [465, 80, 830, 210], "DoD–cycle-life curve of PbA, becomes more expensive per unit of HC gain."),
        blk("paragraph_title", [465, 240, 700, 260], "5.11. Discussion"),
        blk("text", [465, 280, 830, 420], "The results support three main points."),
    ]
    out = lp.reorder_page_blocks(blocks, 893, 1191)
    contents = [b.content for b in out]
    # Unfinished sentence stitched cleanly across Tables 16 & 17!
    stitched = [c for c in contents if "and steeper DoD–cycle-life curve of PbA" in c]
    assert len(stitched) == 1, f"Sentence was not stitched: {contents}"
    idx_stitched = contents.index(stitched[0])
    idx_t16 = next(i for i, c in enumerate(contents) if "T16" in c)
    idx_t17 = next(i for i, c in enumerate(contents) if "T17" in c)
    idx_511 = next(i for i, c in enumerate(contents) if "5.11." in c)
    assert idx_stitched < idx_t16 < idx_t17 < idx_511, contents

    # Page 10: prose starting with "Fig. 2 shows ... is defined as" above Fig. 2 must NOT be mistaken for a caption!
    p10 = [
        blk("text", [465, 220, 830, 340], "This subsection quantifies stability across the full campaign."),
        blk("text", [465, 350, 830, 420], "Fig. 2 shows the normalised HV evolution for all combinations; the normalised HV is defined as"),
        blk("image", [150, 440, 750, 1080], "IMG_FIG2"),
        blk("figure_title", [300, 1090, 600, 1110], "Fig. 2. NSGA-II hypervolume convergence."),
    ]
    out10 = lp.reorder_page_blocks(p10, 893, 1191)
    c10 = [b.content for b in out10]
    assert c10[-1].endswith("defined as"), f"Page-tail continuation should stay last for cross-page stitching: {c10}"
    assert c10.index("IMG_FIG2") + 1 == c10.index("Fig. 2. NSGA-II hypervolume convergence.")
    print("PASS mid-sentence float relocation, prose-ref guard, and cross-column paragraph stitching")


def test_elsevier_page1_asymmetric_bands():
    blocks = [
        blk("doc_title", [60, 220, 800, 280], "Techno-economic planning of BESS"),
        blk("text", [60, 290, 780, 315], "Author A*, iD, Author B iD"),
        blk("paragraph_title", [60, 360, 260, 380], "HIGHLIGHTS"),
        blk("text", [60, 390, 700, 440], "• Bullet one.\n• Bullet two."),
        blk("paragraph_title", [60, 490, 230, 510], "ARTICLE INFO"),
        blk("text", [60, 520, 260, 620], "Keywords:\nHosting capacity"),
        blk("paragraph_title", [310, 490, 480, 510], "ABSTRACT"),
        blk("text", [310, 520, 835, 700], "This paper presents a techno-economic framework."),
        blk("paragraph_title", [60, 740, 260, 760], "1. Introduction"),
        blk("text", [60, 780, 425, 920], "Left column intro paragraph ending in"),
        blk("text", [465, 740, 835, 900], "right column continuation sentence."),
    ]
    out = lp.reorder_page_blocks(blocks, 893, 1191)
    contents = [b.content for b in out]
    assert contents[0].startswith("Techno-economic")
    assert contents.index("ARTICLE INFO") < contents.index("Keywords:\nHosting capacity") < contents.index("ABSTRACT")
    assert contents.index("1. Introduction") > contents.index("This paper presents a techno-economic framework.")
    assert any("ending in right column continuation sentence." in c for c in contents), contents
    print("PASS Elsevier Page 1 mixed banner + asymmetric band + 2-column intro")


def test_markdown_postprocess():
    sample = """# Techno-economic planning of BESS

José L. Bernal-Agustín*, iD, Juan M. Lujano-Rojas, Jesús S. Artal-Sevil iD, Rodolfo Dufo-López iD

Department of Electrical Engineering, Universidad de Zaragoza

## HIGHLIGHTS

## ARTICLE INFO

## ABSTRACT

### 1. Introduction

#### 1.1. Context and motivation

##### 1.1.1. Fine detail

## Cycle identification

Some body paragraph about cycle identification and bus ID numbering.

## Battery replacement cost

## Economic scenarios

## CRediT authorship contribution statement

## Declaration of competing interest

## References

<div style="text-align: center;">Table 17</div>


<div style="text-align: center;">Table 17 Annualised-cost distribution under LHS parameter uncertainty.</div>

<div style="text-align: center;">Table 14</div>


<div style="text-align: center;">PV forecast-error robustness for the LFP/Base knee plan.</div>

<div style="text-align: center;">表 17 表 17 成本分布</div>

<table border=1 style='margin: auto; word-wrap: break-word;'><tr><td style='text-align: center; word-wrap: break-word;'>Nomenclature</td><td style='text-align: center; word-wrap: break-word;'>HV Hypervolume</td></tr><tr><td style='text-align: center; word-wrap: break-word;'>AC Alternating current</td><td style='text-align: center; word-wrap: break-word;'>LFP Lithium iron phosphate</td></tr><tr><td style='text-align: center; word-wrap: break-word;'>BESS Battery energy storage</td><td style='text-align: center; word-wrap: break-word;'>PV Photovoltaic</td></tr><tr><td style='text-align: center; word-wrap: break-word;'></td><td style='text-align: center; word-wrap: break-word;'>VUB Variable upper bound</td></tr></table>
"""
    out = lp.postprocess_markdown(sample)
    # 1. ORCID iD stripped on author line, untouched in prose ("bus ID")
    assert "José L. Bernal-Agustín*, Juan M. Lujano-Rojas, Jesús S. Artal-Sevil, Rodolfo Dufo-López" in out, out
    assert "bus ID numbering." in out
    # 2. Headings calibrated & unnumbered run-in subheadings downgraded to bold
    assert "\n# Techno-economic planning of BESS\n" in "\n" + out
    assert "\n## HIGHLIGHTS\n" in out
    assert "\n## ARTICLE INFO\n" in out
    assert "\n## ABSTRACT\n" in out
    assert "\n## 1. Introduction\n" in out
    assert "\n### 1.1. Context and motivation\n" in out
    assert "\n#### 1.1.1. Fine detail\n" in out
    assert "\n**Cycle identification**\n" in out
    assert "\n**Battery replacement cost**\n" in out
    assert "\n**Economic scenarios**\n" in out
    assert "\n## CRediT authorship contribution statement\n" in out
    assert "\n## Declaration of competing interest\n" in out
    assert "\n## References\n" in out
    # 3. Caption deduplication & merging
    assert out.count("Table 17") == 1, out
    assert '<div style="text-align: center;">Table 17 Annualised-cost distribution under LHS parameter uncertainty.</div>' in out
    assert '<div style="text-align: center;">Table 14 PV forecast-error robustness for the LFP/Base knee plan.</div>' in out
    assert '<div style="text-align: center;">表 17 成本分布</div>' in out
    # 4. Nomenclature table alignment repaired
    assert "<thead><tr><th colspan='2'" in out and ">Nomenclature</th></tr></thead>" in out
    assert "AC Alternating current</td><td style='text-align: left; word-wrap: break-word;'>HV Hypervolume</td>" in out
    assert "BESS Battery energy storage</td><td style='text-align: left; word-wrap: break-word;'>LFP Lithium iron phosphate</td>" in out
    print("PASS ORCID cleanup, heading calibration, caption dedup, Nomenclature table fix")


def test_cross_page_stitching():
    p15 = "Some earlier paragraph.\n\nCost model. The annualised cost does not include PCS replacement. These exclusions do not invalidate"
    p16 = "the relative ranking between technologies under the same accounting scope, but the absolute cost figures should be treated as comparative.\n\n## 6. Conclusions"
    res = lp.extract_cross_page_continuation(p15, p16)
    assert res is not None
    stitched, pulled, rem = res
    assert "These exclusions do not invalidate the relative ranking between technologies" in stitched
    assert rem == "## 6. Conclusions"
    # Short mock tokens (like check_translations.py's "A1", "A2") must NOT stitch!
    assert lp.extract_cross_page_continuation("A1", "A2") is None
    # Complete sentences and ellipsis tails must NOT stitch!
    assert lp.extract_cross_page_continuation("This paragraph ends cleanly with a period.", "Next paragraph starts cleanly.") is None
    assert not lp.ends_mid_sentence("综合来看，这些比较表明文献中存在许多较强的部分性表述，但相对较少的研究……")
    assert lp.extract_cross_page_continuation(
        "综合来看，这些比较表明文献中存在许多较强的部分性表述，但相对较少的研究……",
        "研究电池化学特性、衰减情况如何共同塑造规划结果。",
    ) is None
    # Leading table + table footnote + figure on page N+1 (Page 11 -> Page 12 pattern):
    # pull the continuation paragraph across leading floats BEFORE translation while keeping
    # the table, footnote, and figure intact on page N+1!
    p11 = (
        "LFP achieves the highest HC gain (1.30%) at the lowest annualised cost, "
        "because of its high round-trip efficiency (94%) and low capital cost. "
        "VRFB attains slightly lower HC"
    )
    p12 = (
        '<div style="text-align: center;">Table 8 Knee-point technology comparison.</div>\n\n'
        "<table><tr><td>Tech</td><td>HC</td></tr></table>\n\n"
        "Cost columns are in $10^{3}$ EUR/yr. Entries are medians across five seeds.\n\n"
        '<div style="text-align: center;"><img src="data:image/png;base64,AAA"></div>\n\n'
        '<div style="text-align: center;">Fig. 4. Technology comparison Pareto fronts.</div>\n\n'
        "(1.25%) at three times the cost ($3250 \\times 10^{3}$ EUR/yr), reflecting its high power-conversion costs.\n\n"
        "Next paragraph discusses PbA."
    )
    assert lp.ends_mid_sentence(p11)
    res_f = lp.extract_cross_page_continuation(p11, p12)
    assert res_f is not None, "should bridge across leading floats on next page"
    stitched_11, pulled_12, rem_12 = res_f
    assert "VRFB attains slightly lower HC (1.25%) at three times the cost" in stitched_11
    assert rem_12.startswith('<div style="text-align: center;">Table 8')
    assert "Cost columns are in $10^{3}$ EUR/yr." in rem_12
    assert "Fig. 4. Technology comparison Pareto fronts." in rem_12
    assert "(1.25%) at three times the cost" not in rem_12
    assert rem_12.endswith("Next paragraph discusses PbA.")
    # Safety guard: do NOT falsely pull an unrelated new uppercase paragraph across a leading table
    # when the previous tail does not end with a syntactic connector.
    p12_new_para = (
        '<div style="text-align: center;">Table 8 Summary.</div>\n\n'
        "<table><tr><td>A</td></tr></table>\n\n"
        "Independent discussion begins here with a fresh topic."
    )
    assert lp.extract_cross_page_continuation(p11, p12_new_para) is None
    # IEEE author line (without `*`) followed by inline `Abstract—...` must NEVER be stitched!
    ieee_p1 = (
        "# Maximum Hosting Capacity Assessment\n\n"
        "Lei Qi, Jitao Zhang, Yurui Wang, Jiaxun Teng, Wei Zhao, Xiaofeng Sun, Member, IEEE\n\n"
        "Abstract—With the increasing penetration of renewable energy, harmonic resonance occurs.\n\n"
        "Index Terms—Distribution network, hosting capacity."
    )
    ieee_out = lp.postprocess_markdown(ieee_p1)
    ieee_blocks = [b.strip() for b in ieee_out.split("\n\n") if b.strip()]
    assert len(ieee_blocks) == 4, ieee_blocks
    assert ieee_blocks[1].endswith("Member, IEEE")
    assert ieee_blocks[2].startswith("Abstract—With")
    print("PASS cross-page paragraph stitching and safety guards")


def test_ieee_p0_headers_and_two_column_order():
    # 1. Cross-page repeated header/footer stripping restores broken cross-page sentences.
    pages = [
        "**> REPLACE THIS LINE WITH YOUR MANUSCRIPT ID NUMBER (DOUBLE-CLICK HERE TO EDIT) <**\n\n# Paper Title\n\nRecent studies have systematically developed renewable",
        "**> REPLACE THIS LINE WITH YOUR MANUSCRIPT ID NUMBER (DOUBLE-CLICK HERE TO EDIT) <**\n\nhosting capacity assessment methods for power grids.\n\nIEEE TRANSACTIONS ON INDUSTRY APPLICATIONS, VOL. 62, NO. 1",
        "IEEE TRANSACTIONS ON INDUSTRY APPLICATIONS, VOL. 62, NO. 1\n\n## II. METHODOLOGY\n\nBody paragraph three.\n\nIEEE TRANSACTIONS ON INDUSTRY APPLICATIONS, VOL. 62, NO. 1",
        "IEEE TRANSACTIONS ON INDUSTRY APPLICATIONS, VOL. 62, NO. 2\n\nBody paragraph four.\n\nIEEE TRANSACTIONS ON INDUSTRY APPLICATIONS, VOL. 62, NO. 2",
        "IEEE TRANSACTIONS ON INDUSTRY APPLICATIONS, VOL. 62, NO. 3\n\nBody paragraph five.\n\nIEEE TRANSACTIONS ON INDUSTRY APPLICATIONS, VOL. 62, NO. 3",
    ]
    stripped = lp.strip_repeated_edge_headers(pages, min_pages=3)
    for sp in stripped:
        assert "REPLACE THIS LINE" not in sp, sp
        assert "IEEE TRANSACTIONS ON INDUSTRY APPLICATIONS" not in sp, sp
    stitched = lp.stitch_markdown_pages(stripped)
    assert "developed renewable hosting capacity assessment methods" in stitched[0], stitched[0]

    # 2. Strict full-width gate (>60% content width) + Page 3 geometry:
    #    Left col has Fig. 1 at top, then B. + Eq.(1)(2); right col has Eq.(3) at top.
    #    Even with a top full-width banner, Eq.(3) MUST NOT jump ahead of B. and Eq.(1)(2)!
    p3 = [
        blk("paragraph_title", [96, 149, 1073, 176], "IEEE RUNNING BANNER HEADER"),
        blk("image", [160, 195, 578, 525], "IMG_FIG1"),
        blk("figure_title", [95, 537, 649, 581], "Fig. 1. Generalized network."),
        blk("paragraph_title", [95, 575, 575, 618], "B. Generalized Polygon-Star Network Transformation"),
        blk("text", [94, 622, 649, 779], "The complex meshed topology is shown in Fig. 1."),
        blk("display_formula", [225, 937, 509, 1032], "$$U_{vpoc}=...$$"),
        blk("formula_number", [618, 967, 646, 993], "(1)"),
        blk("display_formula", [110, 1365, 620, 1604], "$$i_0=...$$"),
        blk("formula_number", [618, 1469, 645, 1494], "(2)"),
        blk("display_formula", [717, 203, 1175, 236], "$$i_0=Y_{01}(U_0-U_1)$$"),
        blk("formula_number", [1193, 207, 1222, 232], "(3)"),
        blk("text", [670, 242, 1224, 293], "Equating the coefficients in (2) and (3) yields:"),
        blk("display_formula", [883, 295, 999, 520], "$$Y_{01}=...$$"),
        blk("formula_number", [1194, 395, 1222, 421], "(4)"),
        blk("text", [669, 526, 1226, 634], "Similarly, node 1..n can be obtained."),
    ]
    out3 = lp.reorder_page_blocks(p3, 1323, 1871)
    c3 = [b.content for b in out3]
    assert c3.index("B. Generalized Polygon-Star Network Transformation") < c3.index("(1)") < c3.index("(2)") < c3.index("(3)") < c3.index("(4)"), c3

    # 3. Page 17 geometry: Table XII starts at bottom-left (Header + Case 1 + Case 2 note)
    #    and continues at top-right (Case 2 data + Case 3 + Case 4).
    #    Must NOT jump before Eqs.(47)-(51) AND must merge into one unified Table XII!
    t_left = (
        "<table><tr><td>$\\rho$</td><td>$PM_{spred}$</td><td>$PM_{sexact}$</td><td>$PM_{s0}$</td><td>$e_{AE}$</td><td>$e_{PM}$</td></tr>"
        "<tr><td colspan='6'>Case 1: 0.5% perturbation of $I_{sum}$</td></tr>"
        "<tr><td>60%</td><td>37.55</td><td>37.55</td><td>37.93</td><td>0.00</td><td>0.15</td></tr></table>"
    )
    t_r1 = "<table><tr><td>60%</td><td>37.16</td><td>37.17</td><td>37.93</td><td>0.00</td><td>0.35</td></tr></table>"
    t_r2 = (
        "<table><tr><td colspan='6'>Case 3: 2% perturbation of $I_{sum}$</td></tr>"
        "<tr><td>60%</td><td>36.39</td><td>36.41</td><td>37.93</td><td>0.01</td><td>0.74</td></tr></table>"
    )
    t_r3 = (
        "<table><tr><td colspan='6'>Case 4: 5% perturbation of $I_{sum}$</td></tr>"
        "<tr><td>60%</td><td>34.08</td><td>34.16</td><td>37.93</td><td>0.07</td><td>1.92</td></tr></table>"
    )
    p17 = [
        blk("doc_title", [94, 149, 1073, 176], "SECTION HEADER BANNER"),
        blk("paragraph_title", [95, 201, 604, 227], "C. Local Linearization Accuracy"),
        blk("text", [94, 232, 650, 389], "First paragraph before Eq. (47)."),
        blk("display_formula", [169, 398, 568, 449], "$$PM_{spred}=...$$"),
        blk("formula_number", [607, 406, 646, 431], "(47)"),
        blk("text", [93, 1223, 650, 1459], "As shown in Table XII, the error stays small."),
        blk("figure_title", [114, 1476, 630, 1518], "TABLE XII LOCAL LINEARIZATION ERRORS"),
        blk("table", [103, 1517, 640, 1650], t_left),
        blk("vision_footnote", [260, 1646, 484, 1664], "Case 2: 1% perturbation of $I_{sum}$"),
        blk("table", [678, 197, 1216, 284], t_r1),
        blk("figure_title", [838, 284, 1061, 300], "Case 3: 2% perturbation of $I_{sum}$"),
        blk("table", [677, 289, 1216, 382], t_r2),
        blk("table", [675, 389, 1216, 486], t_r3),
        blk("text", [668, 487, 1227, 772], "Moreover, the proposed method does not extrapolate globally."),
    ]
    out17 = lp.reorder_page_blocks(p17, 1323, 1871)
    c17 = [b.content for b in out17]
    tables17 = [b.content for b in out17 if b.label == "table"]
    assert len(tables17) == 1, f"Expected 1 merged Table XII, got {len(tables17)}: {c17}"
    merged_t = tables17[0]
    assert merged_t.index("Case 1:") < merged_t.index("Case 2:") < merged_t.index("37.16") < merged_t.index("Case 3:") < merged_t.index("Case 4:"), merged_t
    assert merged_t.count("Case 3:") == 1, merged_t
    idx_47 = c17.index("(47)")
    idx_cap = next(i for i, x in enumerate(c17) if "TABLE XII" in x)
    idx_tbl = next(i for i, x in enumerate(c17) if "<table" in x)
    idx_moreover = next(i for i, x in enumerate(c17) if x.startswith("Moreover,"))
    assert idx_47 < idx_cap < idx_tbl < idx_moreover, c17
    assert not any("Case 2:" in x and "Moreover," in x for x in c17), c17

    # 4. Page 19 author biography wrap-around portrait: `vision_footnote` below bio text
    #    must stay stitched at the end of the bio, NOT jump above it with the portrait!
    p19 = [
        blk("reference_content", [99, 201, 649, 1600], "[4] Left column reference."),
        blk("reference_content", [675, 201, 1224, 1312], "[39] Right column reference."),
        blk("image", [675, 1352, 834, 1574], "PORTRAIT_LEI_QI"),
        blk("text", [847, 1354, 1224, 1433], "Lei Qi received the Ph.D. degree in 2024."),
        blk("text", [846, 1433, 1226, 1590], "He was a Lecturer since 2017 and served on the IEEE Sustainable Power and"),
        blk("vision_footnote", [673, 1593, 919, 1614], "Electrical and Energy Conference."),
    ]
    out19 = lp.reorder_page_blocks(p19, 1323, 1871)
    c19 = [b.content for b in out19]
    assert any("IEEE Sustainable Power and Electrical and Energy Conference." in x for x in c19), c19
    print("PASS IEEE P0 repeated edge headers, strict full-width 2-col order, Table XII merge, and author bio wrap")


def test_ieee_p1_figures_tables_and_formulas():
    from PIL import Image

    dummy_page_img = Image.new("RGB", (1323, 1871), "white")

    # 1. In-figure text & formula leak pruning (IoM > 0.80) even with a single image on page!
    single_fig = [
        blk("image", [150, 200, 600, 560], image={"path": "imgs/fig.png", "img": "FIG"}),
        blk("text", [180, 240, 320, 270], "Axis tick 100 Hz"),
        blk("display_formula", [220, 310, 420, 350], "$$G_{del}(s)$$"),
        blk("figure_title", [150, 570, 600, 600], "Fig. 5. Control diagram."),
        blk("text", [100, 620, 640, 740], "Normal body paragraph outside the figure."),
    ]
    pruned = lp.prune_in_figure_leaks(single_fig, 1323, 1871, iom_threshold=0.80)
    pruned_txts = [b.content for b in pruned if b.content]
    assert "Axis tick 100 Hz" not in pruned_txts
    assert "$$G_{del}(s)$$" not in pruned_txts
    assert "Fig. 5. Control diagram." in pruned_txts
    assert "Normal body paragraph outside the figure." in pruned_txts

    # 2. Fig. 6 control block diagram misclassified as `display_formula` -> cropped `image` + split caption!
    p5_fig6 = [
        blk("text", [669, 833, 1225, 910], "The control diagram is shown in Fig. 6."),
        blk(
            "display_formula",
            [672, 915, 1221, 1080],
            r"\begin{aligned}&G_{\mathrm{pli}}\xrightarrow{v}\xrightarrow{k}\\&G_{\mathrm{icsiso}}\xrightarrow{G_{\mathrm{del}}}\xrightarrow{G_{\mathrm{pwm}}}\end{aligned}",
        ),
        blk(
            "text",
            [669, 1087, 1227, 1160],
            r"Fig. 6. Small signal control diagram of grid following inverter in the $\alpha\beta$ frame. Based on Fig. 6, the equivalent admittance model is derived.",
        ),
    ]
    rec6 = lp.recover_misclassified_figures(p5_fig6, 1323, 1871, page_image=dummy_page_img)
    assert any(b.label == "image" and b.image is not None for b in rec6), rec6
    assert any(b.label == "figure_title" and b.content.startswith("Fig. 6.") and "Based on Fig. 6" not in b.content for b in rec6), rec6
    assert any(b.label == "text" and b.content.startswith("Based on Fig. 6") for b in rec6), rec6

    # 3. Fig. 12 parallel coordinate plot misclassified as numeric `table` -> cropped `image`!
    fig12_html = (
        "<table>"
        "<tr><td>150</td><td>150</td><td>250</td><td>10</td><td>-0.25</td><td>0.001</td></tr>"
        "<tr><td>120</td><td>120</td><td>200</td><td>8</td><td>-0.2</td><td>0.0008</td></tr>"
        "<tr><td>90</td><td>90</td><td>150</td><td>6</td><td>-0.15</td><td>0.0006</td></tr>"
        "</table>"
    )
    p10_fig12 = [
        blk("table", [158, 486, 584, 729], fig12_html),
        blk("figure_title", [94, 732, 647, 773], "Fig. 12. Parallel coordinate plot of key indicators."),
    ]
    rec12 = lp.recover_misclassified_figures(p10_fig12, 1323, 1871, page_image=dummy_page_img)
    assert rec12[0].label == "image" and rec12[0].image is not None, rec12
    assert rec12[1].label == "figure_title"

    # 4. Fig. 20(a) 6-panel 3x2 grid + Fig. 20(b) 2-panel composite merge (separated by `(a)`!)
    p12_fig20 = [
        blk("chart", [690, 674, 950, 806], image={"path": "p1.png", "img": "1"}),
        blk("chart", [949, 673, 1181, 804], image={"path": "p2.png", "img": "2"}),
        blk("chart", [693, 803, 938, 938], image={"path": "p3.png", "img": "3"}),
        blk("chart", [939, 804, 1181, 933], image={"path": "p4.png", "img": "4"}),
        blk("chart", [693, 932, 948, 1098], image={"path": "p5.png", "img": "5"}),
        blk("chart", [942, 932, 1196, 1096], image={"path": "p6.png", "img": "6"}),
        blk("figure_title", [938, 1098, 960, 1119], "(a)"),
        blk("chart", [687, 1118, 949, 1549], image={"path": "p7.png", "img": "7"}),
        blk("chart", [939, 1113, 1198, 1543], image={"path": "p8.png", "img": "8"}),
        blk("figure_title", [937, 1545, 961, 1565], "(b)"),
        blk("figure_title", [670, 1563, 1223, 1610], "Fig. 20. Output current of grid following inverters."),
    ]
    merged20, drop20 = lp.merge_subfigure_clusters(p12_fig20, 1323, 1871, page_image=dummy_page_img)
    imgs20 = [b for b in merged20 if b.label in lp.IMAGE_LABELS]
    assert len(imgs20) == 2, f"Expected 2 composite images (a)+(b), got {len(imgs20)}"
    assert len(drop20) == 8

    # 5. Fig. 22 side-by-side waveforms (right image y1=646 slightly higher than left image y1=660):
    #    both composite crop (with image) AND row-wise left->right order (without image)!
    p14_fig22 = [
        blk("image", [184, 660, 631, 1065], "WAVE_0_10S", image={"path": "w1.png", "img": "W1"}),
        blk("image", [684, 646, 1135, 1071], "WAVE_56_66S", image={"path": "w2.png", "img": "W2"}),
        blk("figure_title", [94, 1068, 1021, 1092], "Fig. 22. Control sequence and experimental results."),
        blk("text", [93, 1103, 650, 1418], "Left column analysis of Fig. 22."),
        blk("text", [668, 1104, 1226, 1417], "Right column analysis."),
    ]
    # Without page_image: strict row-wise left->right order (`0-10s` BEFORE `56-66s` BEFORE `Fig. 22.`).
    out22_noimg = lp.reorder_page_blocks(p14_fig22, 1323, 1871)
    c22 = [b.content for b in out22_noimg]
    assert c22.index("WAVE_0_10S") < c22.index("WAVE_56_66S") < c22.index("Fig. 22. Control sequence and experimental results."), c22
    # With page_image: merged into 1 crisp composite image!
    merged22, _ = lp.merge_subfigure_clusters(p14_fig22, 1323, 1871, page_image=dummy_page_img)
    assert len([b for b in merged22 if b.label in lp.IMAGE_LABELS]) == 1

    # 6. Fig. 13 cross-column split: `(a)` at bottom-left, `(b)` + `Fig. 13.` at top-right -> strict `(a) -> (b) -> Fig. 13.`!
    p10_fig13 = [
        blk("text", [93, 201, 651, 487], "Left intro paragraph."),
        blk("chart", [142, 1355, 559, 1569], "FIG13_A"),
        blk("figure_title", [360, 1573, 384, 1592], "(a)"),
        blk("chart", [713, 193, 1175, 428], "FIG13_B"),
        blk("figure_title", [936, 423, 960, 443], "(b)"),
        blk("figure_title", [670, 442, 1225, 508], "Fig. 13. Corresponding indicators (a) and (b)."),
        blk("text", [668, 575, 1228, 913], "Right column body."),
    ]
    out13 = lp.reorder_page_blocks(p10_fig13, 1323, 1871)
    c13 = [b.content for b in out13]
    assert c13.index("FIG13_A") < c13.index("(a)") < c13.index("FIG13_B") < c13.index("(b)") < c13.index("Fig. 13. Corresponding indicators (a) and (b)."), c13

    # 7. Table X pre-VLM split-box merge + Layer 2 duplicate Case 2 subheader cleanup.
    raw_p16_boxes = [
        {"label": "figure_title", "score": 0.91, "coordinate": [201.0, 1165.0, 1153.0, 1186.0]},
        {"label": "table", "score": 0.99, "coordinate": [70.0, 1188.0, 1249.0, 1322.0]},
        {"label": "table", "score": 0.94, "coordinate": [71.0, 1327.0, 1249.0, 1405.0]},
        {"label": "figure_title", "score": 0.92, "coordinate": [114.0, 1443.0, 1204.0, 1465.0]},
        {"label": "table", "score": 0.99, "coordinate": [115.0, 1464.0, 1203.0, 1629.0]},
    ]
    merged_raw = lp.merge_split_layout_table_boxes(raw_p16_boxes, 1323, 1871)
    tbl_raw = [b for b in merged_raw if b["label"] == "table"]
    assert len(tbl_raw) == 2, f"Expected Table X merged + Table XI kept = 2 tables, got {len(tbl_raw)}"
    assert tbl_raw[0]["coordinate"][1] == 1188.0 and tbl_raw[0]["coordinate"][3] == 1405.0

    dup_table_x_md = (
        '<div style="text-align: center;">表 X</div>\n\n'
        "<table><tr><td>kp</td><td>ki</td><td>I</td><td>Acc</td></tr>"
        "<tr><td colspan='4'>案例1：控制参数变化</td></tr>"
        "<tr><td>0.8</td><td>1</td><td>203A</td><td>99.69%</td></tr></table>\n\n"
        '<div style="text-align: center;">案例2：滤波器参数变化</div>\n\n'
        "<table><tr><td colspan='3'>案例2. 参数间变化</td></tr>"
        "<tr><td>1</td><td>1</td><td>258A</td></tr></table>"
    )
    cleaned_tx = lp.clean_html_tables(dup_table_x_md)
    assert cleaned_tx.count("<table") == 1, cleaned_tx
    assert "案例2：滤波器参数变化" in cleaned_tx and "参数间变化" not in cleaned_tx, cleaned_tx
    assert 'colspan="4"' in cleaned_tx, cleaned_tx

    # 8. Complex / corrupt formula image fallback (Appendix A2 + unbalanced braces -> image; simple Eq. 16 stays LaTeX).
    good_eq = r"\begin{cases}G_{\mathrm{del}}=\frac{1-0.5T_{\mathrm{del}}s}{1+0.5T_{\mathrm{del}}s}\\G_{\mathrm{pwm}}=\frac{v_{\mathrm{dc}}}{2}\end{cases}"
    bad_braces = r"\frac{a+b}{c+d"
    appendix_a2 = (
        r"\left\{\begin{array}{l}"
        r"\mathbf{G}_{1}=\left[\begin{array}{cc}sL_{\mathrm{f}}+R_{\mathrm{f}}&-\omega L_{\mathrm{f}}\\\omega L_{\mathrm{f}}&sL_{\mathrm{f}}+R_{\mathrm{f}}\end{array}\right]\\"
        r"\mathbf{G}_{2}=\left[\begin{array}{cc}\frac{1}{\frac{1}{sC_{\mathrm{f}}}+R_{\mathrm{d}}}&-\omega C_{\mathrm{f}}\\\omega C_{\mathrm{f}}&\frac{1}{\frac{1}{sC_{\mathrm{f}}}+R_{\mathrm{d}}}\end{array}\right]\\"
        r"\mathbf{G}_{3}=\left[\begin{array}{cc}sL_{\mathrm{t}}+R_{\mathrm{t}}&-\omega L_{\mathrm{t}}\\\omega L_{\mathrm{t}}&sL_{\mathrm{t}}+R_{\mathrm{t}}\end{array}\right]"
        r"\end{array}\right."
    )
    assert not lp.is_corrupt_or_complex_formula(good_eq)[0]
    assert lp.is_corrupt_or_complex_formula(bad_braces)[0]
    assert lp.is_corrupt_or_complex_formula(appendix_a2, allow_complex_fallback=True)[0]
    assert not lp.is_corrupt_or_complex_formula(appendix_a2, allow_complex_fallback=False)[0]
    p18_test = [
        blk("display_formula", [813, 302, 1076, 623], appendix_a2),
        blk("formula_number", [1178, 447, 1222, 473], "(A2)"),
        blk("display_formula", [760, 1268, 1126, 1392], good_eq),
        blk("formula_number", [1178, 1312, 1222, 1336], "(A5)"),
    ]
    fb18 = lp.fallback_complex_formulas_to_images(p18_test, 1323, 1871, page_image=dummy_page_img)
    assert len(fb18) == 3  # (A2)+number collapsed into 1 image; (A5)+number stay LaTeX!
    assert fb18[0].label == "image" and fb18[0].bbox == [813.0, 302.0, 1222.0, 623.0]
    assert fb18[1].label == "display_formula" and fb18[2].label == "formula_number"
    print("PASS IEEE P1 in-figure leak pruning, Fig. 6/12/13/20/22 recovery, Table X, and complex formula fallback")


if __name__ == "__main__":
    test_nested_image_dedup()
    test_page14_two_column_order_and_floats()
    test_mid_sentence_float_and_stitching()
    test_elsevier_page1_asymmetric_bands()
    test_markdown_postprocess()
    test_cross_page_stitching()
    test_ieee_p0_headers_and_two_column_order()
    test_ieee_p1_figures_tables_and_formulas()
    print("ALL P0+P1 LAYOUT POSTPROCESS CHECKS PASSED")
