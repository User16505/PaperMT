"""Standalone tests using only synthetic data. Run with --live for 8119."""
import atexit
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

LIVE = "--live" in sys.argv
if LIVE:
    sys.argv.remove("--live")
else:
    _tmp_data = tempfile.TemporaryDirectory()
    atexit.register(_tmp_data.cleanup)
    os.environ["PADDLE_WORKBENCH_DATA"] = _tmp_data.name

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import translate_client as tr

EXAMPLE = r"""## Grid Decarbonization

The distribution grid hosting capacity limit is 10 MW. The feeder has a PV curtailment of 3.4% [2].

The reactive power $Q_{i,t}$ and active power \(P_{i,t}\) in Eq. (5) affect power quality.

- Voltage regulation
- Energy imbalance market

$$
x = \alpha y
$$

| Levelized cost of electricity | 20 |
| :-- | --: |
| Active power curtailment | 2.1 MW |

![plot](data:image/png;base64,ABC+123=)

<table><tr><th>Economic dispatch</th><td>Reverse power flow</td></tr></table>"""

class Fake:
    def __init__(self, transform=lambda s: s):
        self.calls = []
        self.transform = transform

    def __call__(self, path, payload, cancel, timeout=0):
        if path == "/v1/models":
            return {"data": [{"id":"fake"}]}
        if path == "/tokenize":
            return {"tokens": list(payload["content"])}
        assert path == "/v1/chat/completions"
        sys_msg, usr_msg = payload["messages"]
        assert sys_msg["role"] == "system"
        # Normal calls use the frozen prompt; bounded leak-repair calls append
        # a short task note to the same prompt.
        assert sys_msg["content"] == tr.SYSTEM_PROMPT or sys_msg["content"].startswith(tr.SYSTEM_PROMPT + "\n")
        assert usr_msg["role"] == "user"
        text = usr_msg["content"]
        assert len(text) + payload["max_tokens"] + tr.PROMPT_RESERVE <= 8192
        self.calls.append(text)
        output = self.transform(text)
        return {"choices": [{"message": {"content":output}, "finish_reason":"stop" if output else "length"}]}


class Tests(unittest.TestCase):
    def run_fake(self, source, transform=lambda s:s):
        self.fake = Fake(transform)
        with patch.object(tr, "_request", self.fake):
            return tr.translate(source, threading.Event())

    def test_roundtrip(self):
        long = ("At least three feeders must comply with the distribution network constraints. " * 1700)
        source = EXAMPLE + "\n\n" + long + "\n" + ("# Hosting capacity\n\n" * 320)
        self.assertEqual(source, self.run_fake(source))
        self.assertGreater(len(self.fake.calls), 50)
        self.assertGreaterEqual(tr.SYSTEM_PROMPT.count(" = "), 30)

    def test_protection(self):
        src = (r"![abc](data:image/png;base64," + "A"*2_000_000 + ")\n"
               "~~~py\nmain()\n~~~\n"
               r"\begin{align}z = \beta\end{align}" "\n"
               r"\[x_t^2\]" "\n"
               r"<pre>literal</pre>" "\n"
               r"Feeder $P_1$ [23] and \(Q\).")
        self.assertEqual(src, self.run_fake(src))
        self.assertEqual(len(self.fake.calls), 1)
        self.assertEqual(self.fake.calls[0], "Feeder ⟦X5⟧ ⟦X6⟧ and ⟦X7⟧.")

    def test_recover_after_truncation(self):
        src = "grid distribution network " * 12
        self.assertEqual(src, self.run_fake(src, lambda text: text if len(text) < 90 else None))
        self.assertGreater(len(self.fake.calls), 1)

    def test_recover_after_corrupt_marker(self):
        src = r"The feeder $P_1$ has a load of 50 kW."
        expected = src.replace("feeder","馈线")
        self.assertEqual(expected, self.run_fake(src, lambda text: text.replace("feeder","馈线").replace("⟦","X")))

    def test_recover_after_lost_boundaries(self):
        src = "Row A\n\nRow B\r\n* Row C\n"
        self.assertEqual(src, self.run_fake(src, lambda text: text.replace("\n", "")))

    def test_percentages_stay_with_numbers(self):
        src="Output rises 1.25% and falls −0.8 %. Compare with 1.71%."
        self.assertEqual(src,self.run_fake(src))
        self.assertGreaterEqual(len(self.fake.calls),1)
        self.assertEqual(self.fake.calls[0],"Output rises ⟦X0⟧ and falls ⟦X1⟧. Compare with ⟦X2⟧.")

    def test_ignore_only_protected(self):
        src = "  $P_{i,t}$ \n  $Q_{i,t}$\n\n"
        self.assertEqual(src, self.run_fake(src))
        self.assertFalse(self.fake.calls)

    def test_cancel(self):
        c = threading.Event()
        c.set()
        with self.assertRaises(tr.TranslationCancelled):
            tr.translate(EXAMPLE, c)

    @unittest.skipUnless(LIVE, "requires local 8119")
    def test_live(self):
        print(tr.probe())
        result = tr.translate(EXAMPLE,threading.Event())
        print(result)
        for literal in ("## 电网脱碳", "配电网", "承载力上限", "光伏限发", "电能质量", "10 MW",
                        "3.4%", "[2]", r"$Q_{i,t}$", r"\(P_{i,t}\)", r"x = \alpha y",
                        "- 电压调节", "- 电能不平衡市场", "| 平准化度电成本 | 20 |",
                        "![plot](data:image/png;base64,ABC+123=)",
                        "<table><tr><th>经济调度</th><td>反向潮流</td></tr></table>"):
            self.assertIn(literal,result)

    @unittest.skipUnless(LIVE, "requires local 8119")
    def test_live_cancel(self):
        c = threading.Event()
        begin = time.monotonic()
        timer = threading.Timer(.6,c.set)
        timer.start()
        with self.assertRaises(tr.TranslationCancelled):
            tr.translate("Voltage regulation and reverse power flow. "*100,c)
        self.assertLess(time.monotonic() - begin,4)


if __name__ == "__main__":
    unittest.main()
