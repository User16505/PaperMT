"""Exercise offline browser printing with generated content, never the live library."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import pypdfium2 as pdfium

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib")]
import pdf_export as exporter

SAMPLE = [
    r"""# 配电网光伏承载力评估

## 1 研究方法

本文通过准静态时序仿真分析光伏接入对馈线电压的影响。在给定的负荷和光伏出力序列下，逐步提高光伏装机容量，记录首次发生电压越限之前的可行接入容量。

设 $V_{i,t}$ 表示时段 $t$ 节点 $i$ 的电压幅值，$V_{\min}$ 和 $V_{\max}$ 分别为允许电压的下限和上限。仿真中各节点应满足

$$V_{\min}\le V_{i,t}\le V_{\max},\quad i\in\mathcal{N},\quad t\in\mathcal{T}.$$

其中 $\mathcal{N}$ 为节点集合，$\mathcal{T}$ 为仿真时段集合。

## 2 算例结果

表 1 比较了三个示例场景的光伏承载力和最大电压幅值。表中数值仅用于测试文档排版。

| 场景 | 承载力（MW） | 最高电压（p.u.） |
| :--- | ---: | ---: |
| 基准场景 | 3.20 | 1.048 |
| 无功功率调节 | 3.76 | 1.047 |
| 光伏限发 | 4.00 | 1.050 |

计算相对提升幅度时，使用基准场景的承载力作为分母。以无功功率调节场景为例，提升幅度为

$$\frac{3.76-3.20}{3.20}\times 100\% = 17.5\%.$$

在该示例中，无功功率调节提高了光伏承载力。评估限发场景的经济性时，还需考虑不同时间段的限发电量及其成本。""",
    "## 附录  测试数据\n\n" + "\n\n".join(
        f"记录 {i:02d}　The feeder hosting capacity is 3.20 MW. 测试公式 $P_{{i,t}}^{{\\mathrm{{PV}}}}$ 和长段落自动换页。"
        for i in range(1, 49)
    ) + "\n\n末尾校验完成",
]


def main():
    try:
        exporter.build_pdf("", [])
        raise AssertionError("Empty pages accepted")
    except RuntimeError:
        pass
    with tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        original = tempfile.mkdtemp
        with patch.object(exporter.tempfile, "mkdtemp", lambda **kw: original(dir=temp, **kw)):
            result = exporter.build_pdf("PaperMT · 中文排版测试", SAMPLE)
        assert not list(temp.iterdir())
    assert result.startswith(b"%PDF-") and b"/JavaScript" not in result
    doc = pdfium.PdfDocument(result)
    try:
        assert len(doc) >= 2
        texts = []
        for page in doc:
            w, h = page.get_size()
            assert abs(w - 595.3) < 2 and abs(h - 841.9) < 2
            text = page.get_textpage()
            texts.append(text.get_text_bounded())
            text.close()
            page.close()
        assert "配电网光伏承载力评估" in texts[0] and "3.76" in texts[0]
        assert any("附录" in t for t in texts) and "末尾校验完成" in texts[-1]
        assert not any("file:///" in t for t in texts)
        print("PASS A4, selectable Chinese, table, multipage, natural flow, isolated profile cleanup", len(doc), len(result))
    finally:
        doc.close()
    # Natural pagination: two short source pages must flow onto 1 PDF page without forced break.
    flow_pdf = exporter.build_pdf("NaturalFlow", ["# 第一段\n\n简短正文一。", "简短正文二，应自然接续在同一页。"])
    with pdfium.PdfDocument(flow_pdf) as fdoc:
        assert len(fdoc) == 1, f"Expected 1 page with natural flow, got {len(fdoc)}"
    print("PASS natural flow merges short pages without forced page breaks")
    if "--sample" in sys.argv:
        Path(sys.argv[sys.argv.index("--sample") + 1]).write_bytes(result)


if __name__ == "__main__":
    main()
