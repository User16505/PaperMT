"""Offline MathJax preview / print checks with synthetic table and equation OCR."""
from pathlib import Path
import sys
import tempfile
import time

from bs4 import BeautifulSoup

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib")]
import pdf_export

SAMPLE = r"""
<table>
<tr><th>Unit ($/MWh)</th><th>\(x_i\)</th><th>$x_i$</th><th>$p_i&lt;q_i$</th></tr>
<tr><td>$x_i</td><td>untouched</td><td>$z_i$</td><td>$y_i$</td></tr>
<tr><td>\(x_i</td><td>OK</td><td>\(p_i\)</td><td>\(q_i\)</td></tr>
<tr><td colspan="2">$c_{k}^{O\&amp;M}$</td><td colspan="2">$c_{k}^{O&amp;M}$</td></tr>
</table>

价格 $3.50 per unit and $C_t$，取 $ x_i $时，$\alpha_{\mathrm{eff}}^{\star},$。

$$
\begin{array}{r}{P_{i,t}^{\mathrm{DER}}=P_{i,t}^{\mathrm{DER,base}}+\alpha\widehat{P}_{i,t}^{\mathrm{DER}},}\end{array}\qquad (1)
$$

\begin{equation}
p = v i
\end{equation}

\begin{align}
x_i & =\sum_{j=1}^{n}y_j\\P_{i,t}&=12.3
\end{align}

$$
V = I R
$$ (12b)

$$
\begin{array}{r}
{P_{i,t} = a_{i,t} \tag{3}}\\
{Q_{i,t} = b_{i,t} \tag{4}}
\end{array}
$$

~~~
\begin{equation}x_i\end{equation} $z_i$
~~~
"""


def main():
    tmp = tempfile.TemporaryDirectory()
    try:
        result = pdf_export._render(pdf_export._browser(), Path(tmp.name), [SAMPLE])
    finally:
        # Windows may keep writing the private browser profile briefly after exit.
        for i in range(12):
            try:
                tmp.cleanup()
                break
            except OSError:
                if i == 11:
                    raise
                time.sleep(.15)
    root = BeautifulSoup(result.decode("utf-8"), "html.parser")
    assert not root.select(".paper-fallback,code svg"), root.get_text()
    assert len(root.select("th,td")) == 14
    assert len(root.select("th svg,td svg")) == 9
    assert root.select("td svg")[-2]["aria-label"] == r"c_{k}^{O\&M}"
    assert root.select("td svg")[-1]["aria-label"] == r"c_{k}^{O\&M}"
    assert root.select_one("th").text == "Unit ($/MWh)"
    assert root.select("td")[1].text == "untouched"
    assert root.select("td")[5].text == "OK"
    assert "价格 $3.50 per unit" in root.get_text()
    assert [s["aria-label"] for s in root.select("p .paper-inline > svg")] == [
        "C_t", "x_i", r"\alpha_{\mathrm{eff}}^{\star},"
    ]
    blocks = [v["aria-label"] for v in root.select(".paper-block > svg")]
    assert len(blocks) == 5, blocks
    assert r"\widehat{P}_{i,t}^{\mathrm{DER}}" in blocks[0]
    assert r"\begin{equation}" in blocks[1] and r"\begin{align}" in blocks[2]
    assert blocks[3].endswith(r"\tag{12b}")
    assert blocks[4].count(r"\tag") == 2
    numbered = root.select(".paper-numbered > svg")
    assert len(numbered) == 3 and all("--paper-width-ex" in item["style"] for item in numbered)
    print("PASS isolated HTML cells, inline math, equation numbers, aligned rows and code fences")


if __name__ == "__main__":
    main()
