"""Offline code-preservation regressions. No engine, server or document DB."""
from pathlib import Path
import re
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import translate_client as tr


class CodeProtection(unittest.TestCase):
    def render(self, source, *, lose_boundary=False):
        self.requests = []
        self.prompts = []
        self.queries = []

        def request(path, payload, cancel, timeout=90):
            self.requests.append(path)
            if path == "/v1/models":
                return {"data": [{"id": "synthetic"}]}
            if path == "/tokenize":
                self.queries.append(payload["content"])
                return {"tokens": list(payload["content"])}
            self.assertEqual(path, "/v1/chat/completions")
            text = payload["messages"][-1]["content"]
            self.prompts.append(text)
            # Deliberately damage any exposed identifiers/literals. The fake
            # knows nothing about the client's choice of placeholder syntax.
            for key, value in (("False", "否"), ("True", "是"), ("None", "无"),
                               ("with_der", "含分布式资源"), ("loader", "加载器"),
                               ("Before", "之前"), ("After", "之后"), ("Check", "检查"),
                               ("network", "网络"), ("feeder", "馈线")):
                text = text.replace(key, value)
            # These synthetic responses replace only a few probe words. If the
            # remaining sentence is still mostly English, append a substantial
            # Chinese continuation so the realistic completeness check accepts
            # this mock as a translated paragraph rather than a tiny summary.
            if len(re.findall(r"[A-Za-z]+", text)) >= 4 and any(
                    "\u4e00" <= ch <= "\u9fff" for ch in text):
                text += "。以上为测试段落的完整中文译文补充说明，其余部分同样已经逐句译出并保持原有技术含义与行文结构。"
            if lose_boundary and len(self.prompts) == 1:
                text = text.replace("\n\n", " ")
            return {"choices": [{"finish_reason": "stop", "message": {"content": text}}]}

        session = tr.TranslationSession(settings={"prompt": tr.SYSTEM_PROMPT, "skip_references": True})
        with patch.object(tr, "_request", request):
            return session.translate(source, threading.Event())

    def assert_private(self, *literals):
        for text in self.queries + self.prompts:
            for literal in literals:
                self.assertNotIn(literal, text)

    def test_independent_code_bypasses_model_and_tokenizer(self):
        for text in (
            "    with_der = False.",
            "    with_der = False\n    retain_bus = True\n    output = None\n",
            "```python\r\nwith_der = False\r\n```\r\n",
            "~~~py\nprint('network')\n~~~",
            "<pre><code>create_network(with_der=False)</code></pre>",
            "`with_der = False`",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.render(text), text)
                self.assertEqual(self.requests, [])

    def test_page_nine_loader_and_indented_assignment(self):
        source = ("• Validation network: loader create_cigre_network_mv, with\n\n"
                  "    with_der = False.\n\n"
                  "• Principal network: loader mv_oberrhein, with scenario = load.")
        result = self.render(source)
        self.assertIn("\n\n    with_der = False.\n\n", result)
        for code in ("create_cigre_network_mv", "mv_oberrhein", "scenario = load"):
            self.assertIn(code, result)
        self.assert_private("create_cigre_network_mv", "mv_oberrhein", "scenario", "with_der", "False")
        self.assertEqual(result.count("网络"), 2)
        self.assertEqual(result.count("•"), 2)
        self.assertNotIn("否", result)

    def test_inline_markup_calls_and_argument_values(self):
        for expression in (
            "`with_der=False`",
            "<code>with_der=False</code>",
            "pp.networks.create_cigre_network_mv(with_der=False)",
            "build_network(with_der=True, fallback=None)",
        ):
            with self.subTest(expression=expression):
                result = self.render("Before " + expression + " After")
                self.assertIn(expression, result)
                self.assertIn("之前", result)
                self.assertIn("之后", result)
                self.assert_private("with_der", "False", "True", "None", "fallback",
                                    "pp.networks", "create_cigre_network_mv", "build_network")

    def test_ocr_indent_and_english_words_still_translate(self):
        source = ("    The feeder is connected to this network.\n\n"
                  "False alarms are uncommon. True values vary. None of the results changed.")
        result = self.render(source)
        for translation in ("馈线", "网络", "否", "是", "无"):
            self.assertIn(translation, result)
        self.assertTrue(self.prompts)
        self.assertFalse(result.startswith("    "))

    def test_constants_and_ordinary_words(self):
        result = self.render("This is True. None of the results is False. Check the feeder.")
        self.assertIn("This is 是",result)
        self.assertIn("无 of the results is 否",result)
        self.render("If keep_bus is False, set retry_count to 1. A flag set to True is valid.")
        self.assert_private("keep_bus","False","retry_count","True")

    def test_indented_program_and_nested_html(self):
        for src in ["    def run(x):\n        if x is None:\n            return False\n        return True",
                    "<pre>Before <code>with_der=True</code> After</pre>",
                    "    # Check the feeder\n    network = build(x, b=True)"]:
            self.assertEqual(self.render(src),src)
            self.assertEqual(self.requests,[])

    def test_ordinary_prose_after_method_or_parameter(self):
        self.render("The method yields results under parameter uncertainty.")
        self.assertTrue(any("method yields results under parameter uncertainty" in t for t in self.prompts))
        self.render("For each parameter configuration, and for online parameter acquisition, check the network.")
        self.assertTrue(any("parameter configuration" in t and "parameter acquisition" in t for t in self.prompts))

    def test_code_with_math_and_table_markup(self):
        source = ("<table><tr><td>Check the feeder</td><td><code>with_der=False</code></td>"
                  "<td>$P_{i,t}$</td></tr></table>\n\n![network](grid.png)")
        self.assertEqual(self.render(source), source.replace("Check the feeder", "检查 the 馈线"))
        self.assert_private("with_der", "False", "P_{i,t}", "grid.png")

    def test_fenced_and_html_code_excluded_even_when_text_needs_repair(self):
        block = "```python\n# Check the feeder\nwith_der = False\n```"
        html = "<pre class='python'>with_der = True</pre>"
        source = "Before\n\n" + block + "\n\n" + html + "\n\nAfter"
        result = self.render(source, lose_boundary=True)
        self.assertEqual(result, source.replace("Before", "之前").replace("After", "之后"))
        self.assert_private("with_der", "False", "True", "feeder")

    def test_inline_method_codes_keep_sentence_intact_and_private(self):
        caption = (
            "Figure 17. Before INT_OUT_EXT "
            "[GBT, RF, PHYS(v1&v2) $\\rightarrow$KNNR, MLP, LSTM] After network."
        )
        result = self.render(caption)
        # Must stay ONE single prompt line (not shattered into `[GBT, RF,` fragments).
        self.assertEqual(len(self.prompts), 1)
        self.assertNotIn("\n\n", self.prompts[0])
        self.assertIn("INT_OUT_EXT", result)
        self.assertIn("PHYS(v1&v2)", result)
        self.assertIn("网络", result)
        self.assert_private("INT_OUT_EXT", "PHYS(v1&v2)")

    def test_optional_english_plural_not_treated_as_code_call(self):
        result = self.render("Input data Code(s) and feeder(s) for network.")
        self.assertTrue(any("Code(s)" in p for p in self.prompts))
        self.assertIn("网络", result)

    def test_table_cell_acronyms_bypass_model_while_headers_and_defs_translate(self):
        html = (
            "<table><tr><td>ACF</td><td>Check network</td></tr>"
            "<tr><td>nMAE</td><td>TOTAL</td></tr>"
            "<tr><td>R</td><td>feeder</td></tr></table>"
        )
        result = self.render(html)
        self.assertIn("<td>ACF</td>", result)
        self.assertIn("<td>nMAE</td>", result)
        self.assertIn("<td>R</td>", result)
        self.assertIn("<td>检查 网络</td>", result)
        self.assertIn("<td>馈线</td>", result)
        # Standalone technical acronyms in <td> cells are kept verbatim without calling the model;
        # ordinary ALL-CAPS English headers like TOTAL still go to the model.
        self.assert_private("ACF", "nMAE")
        self.assertTrue(any("TOTAL" in p for p in self.prompts))

    def test_duplicate_short_lines_deduplicated_before_model_call(self):
        src = "Check network\n\nCheck network\n\nAfter feeder"
        result = self.render(src)
        self.assertEqual(result, "检查 网络\n\n检查 网络\n\n之后 馈线")
        # Only one copy of "Check network" was sent to the model.
        self.assertEqual(self.prompts, ["Check network\n\nAfter feeder"])


if __name__ == "__main__":
    unittest.main()
