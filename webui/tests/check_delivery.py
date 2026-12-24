"""End-to-end edge cases for exports, follow mode, retries and local terminology."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB),str(WEB/"web_lib"),str(WEB/"word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
import glossary as gl
import layout_postprocess as lp
import library as lib
import markdown_export as me
import task_stats as stats
import translate_client as tc
import translations as tr


class Delivery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert lib.DATA == Path(TMP.name).resolve()
        lib.init()
        tr.init()
        stats.init()

    def attempt(self, source, answers):
        session = tc.TranslationSession(settings={})
        session.model = "test"
        calls = []
        def reply(path, data, cancel, timeout=90):
            if path == "/tokenize":
                return {"tokens":[1]}
            calls.append((session.retry_reason,data))
            index=min(len(calls)-1,len(answers)-1)
            return {"choices":[{"message":{"content":answers[index]},"finish_reason":"stop"}]}
        with patch.object(tc,"_request",reply):
            output = session.translate(source,threading.Event())
        return output,session.last_warnings,calls

    def test_prose_and_captions_survive(self):
        data = [f"The annual cost is {n} million USD and the optimal capacity is {n*10} MW.\n\n"
                f"Fig. {n}. Voltage response of bus {n}." for n in (1,2,3)]
        self.assertEqual(me.prepare_export_pages(data),data)
        for line in ("表 2. 设备参数", "图 5. 节点电压", "Power output is 15.4 MW."):
            self.assertFalse(lp._safe_edge(line,positioned=True))

    def test_unpositioned_numbered_body_and_headings(self):
        for line in ("The feeder supplies {} customers", "## Voltage response at bus {}",
                     "Annual energy demand at bus {}", "VOLTAGE RESPONSE AT BUS {}",
                     "The proposed configuration for the distribution system"):
            pages = [line.format(n) + "\n\nThe network operates at 50 Hz." for n in (120,240,360)]
            self.assertEqual(lp.strip_repeated_edge_headers(pages), pages, line)
            self.assertEqual(me.prepare_export_pages(pages), pages, line)
        for line in ("The feeder supplies 120 customers", "## Voltage response at bus 3"):
            block = SimpleNamespace(label="text", bbox=[20,35,600,55], content=line)
            self.assertEqual(lp.collect_page_edge_blocks([block],1000), [])

    def test_reference_doi_is_not_an_imprint(self):
        doi = "https://doi.org/10.1234/abc.2025.15"
        ref = "## References\n\n[1] A. Smith. Advances in renewable power, 2025.\n\n"+doi
        for pages in ([doi], [ref], [ref]*3):
            self.assertEqual(lp.strip_repeated_edge_headers(pages),pages)
            self.assertEqual(me.prepare_export_pages(pages),pages)
        block = SimpleNamespace(label="text", bbox=[20,945,800,981], content=doi)
        self.assertEqual(lp.filter_page_edge_blocks([block],1000),[block])

    def test_page_counters_and_journal_abbreviations(self):
        body = "The feeder is stable."
        for header in ("{} of 21", "Page {} of 21", "IEEE TRANSACTIONS ON POWER SYSTEMS, MAY 2025",
                       "IET Gener. Transm. Distrib. 2024;18:1234–1248.",
                       "{} J. Smith et al. / Applied Energy, May 2024", "VOLUME 8, 2020 {}",
                       "ISBN 978-3-8007-4121-2 © VDE VERLAG GMBH {}",
                       "International ETG Congress 2015 November 17 – 18, 2015, Bonn"):
            heads = [header.format(i) for i in range(3,6)]
            for pages in ([h+"\n\n"+body for h in heads], [body+"\n\n"+h for h in heads]):
                self.assertEqual(lp.strip_repeated_edge_headers(pages), [body]*3, header)
            self.assertTrue(lp._safe_edge(heads[0],positioned=True),header)
        for labels in (["3 of 21"]*3, ["1 of 21","2 of 30","3 of 21"],["1 of 21","2 of 21"]):
            pages = [x+"\n\n"+body for x in labels]
            self.assertEqual(lp.strip_repeated_edge_headers(pages),pages)
        self.assertFalse(lp._safe_edge("The solution may increase demand",positioned=True))
        key = lp._normalize_edge_key("1 of 21")
        filters = lp.scan_edge_candidates({("top",key):[(1,.04,.06),(2,.04,.06)]},3)
        blocks = [SimpleNamespace(label="text",bbox=[20,40,800,60],content=s)
                  for s in ("3 of 21","3 of 22","The feeder supplies 3 customers")]
        self.assertEqual(lp.filter_page_edge_blocks(blocks,1000,filters),blocks[1:])

    def test_complete_english_echo_and_exclusions(self):
        cases = (
            "We compare the active power limits for different configurations.",
            "We determine the optimal battery capacity for each feeder.",
            "We evaluate the impact of renewable penetration on voltage stability.",
            "We investigate the effect of solar power on the distribution network.",
            "The authors report the results of the experiment.",
        )
        for src in cases:
            zh, notes, calls = self.attempt(src, [src, "已翻译的完整句子。"])
            self.assertEqual(zh, "已翻译的完整句子。",src)
            self.assertEqual([reason for reason,_ in calls], [None,"untranslated"])
            self.assertEqual(calls[1][1]["temperature"],0.25)
            self.assertFalse(notes)
        original = cases[0]
        zh, notes, calls = self.attempt(original, [original,original])
        self.assertEqual(zh,original)
        # The retained-original block is reported once as a validation notice;
        # its English words must not be duplicated into leak warnings.
        self.assertFalse(notes)
        self.assertGreaterEqual(len(calls),2)
        self.assertTrue(all(reason=="untranslated" for reason,_ in calls[1:]), calls)
        self.assertLessEqual(len(calls),1+tc.MAX_LEAK_RETRIES)
        for s in ("His current research interests include energy management of microgrid.",
                  "Author contributions: "+original, "## References\n[1] "+original,
                  "<code>"+original+"</code>", "~~~python\n"+original+"\n~~~",
                  "11: if power flow converges without voltage violations then"):
            self.assertFalse(gl.find_untranslated_english_words(s,source=s),s)
        src = "We compare the voltage limits for $P_{i,t}$."
        marked = src.replace("$P_{i,t}$","⟦X0⟧")
        zh, notes, calls = self.attempt(src,[marked,"我们对比⟦X0⟧的电压限值。"])
        self.assertEqual(zh,"我们对比$P_{i,t}$的电压限值。")
        self.assertFalse(notes)

    def test_repair_polarity_and_clause_reuse(self):
        src = "The configuration regulates the feeder voltage; consequently, the feeder voltage remains stable."
        draft = "该configuration调节馈线电压。馈线电压保持稳定。"
        for wrong in ("该配置调节馈线电压。","该配置调节馈线电压。馈线电压不再保持稳定。",
                      "该配置调节馈线电压，馈线电压失去稳定。","该配置降低功率损耗，馈线电压保持稳定。"):
            zh, notes, calls = self.attempt(src,[draft,wrong])
            self.assertEqual(zh,draft)
            self.assertIn("configuration",notes)
            self.assertEqual(len(calls),2)
        self.assertFalse(tc._safe_sentence_repair(src,"该configuration提高电压。","该配置降低电压。",[]))
        self.assertFalse(tc._safe_sentence_repair(src,"该configuration不会改变电压。","该配置会改变电压。",[]))

    def test_accept_joined_repair_and_synonyms(self):
        src = "The configuration reduces power loss. The feeder remains stable."
        draft = "该configuration降低功率损耗，馈线保持稳定。"
        for good in ("该配置降低功率损耗，且馈线保持稳定。","该配置降低功率损耗。馈线维持稳定。",
                     "该配置降低了功率损耗；馈线保持稳定。"):
            zh, notes, calls = self.attempt(src,[draft,good])
            self.assertEqual(zh,good)
            self.assertFalse(notes)
            self.assertEqual(len(calls),2)
        zh, notes, _ = self.attempt(src,[draft,"该配置降低功率损耗。"])
        self.assertEqual(zh,draft)
        self.assertTrue(notes)
        self.assertTrue(tc._safe_sentence_repair("The configuration remains stable after acquisition.",
                                                "采集后，该configuration保持稳定。","采集后该配置保持稳定。",[]))

    def test_unsafe_repair_keeps_draft(self):
        src = "The configuration stops at -5 °C. The feeder remains stable."
        first = "该configuration在-5⟦X0⟧停止，馈线保持稳定。"
        for wrong in ("配置在5⟦X0⟧停止。馈线保持稳定。","配置在-5⟦X0⟧停止。"):
            result,warnings,calls = self.attempt(src,[first,wrong])
            self.assertEqual(result,first.replace("⟦X0⟧"," °C"))
            self.assertIn("configuration",warnings)
            self.assertEqual(len(calls),2)
        for a,b in (("−1.2e-3","1.2e-3"),("≥5","≤5"),("2 MW","2 V"),
                    ("5⟦X0⟧ and 7⟦X1⟧","7⟦X0⟧和5⟦X1⟧")):
            self.assertNotEqual(tc._repair_values(a,[" MW"," V"]),tc._repair_values(b,[" MW"," V"]))
        good,_,_ = self.attempt(src,[first,"该配置在−5⟦X0⟧停止。馈线保持稳定。"])
        self.assertEqual(good,"该配置在−5 °C停止。馈线保持稳定。")

    def test_echo_and_duplicate(self):
        src = "The configuration remains stable after acquisition."
        out,warning,calls = self.attempt(src,[src,"采集后该配置保持稳定。"])
        self.assertEqual(out,"采集后该配置保持稳定。")
        self.assertEqual([reason for reason,_ in calls],[None,"untranslated"])
        self.assertFalse(warning)
        zh = "该configuration对应⟦X0⟧，馈线达到⟦X1⟧。"
        out,warning,calls = self.attempt("The configuration references $P$. The feeder reaches $Q$.",[zh,zh])
        self.assertEqual(len(calls),2)
        self.assertIn("configuration",warning)
        self.assertIn("$P$",out)
        self.assertIn("$Q$",out)
        for protected in ("## References\n\n[1] "+src, "<code>"+src+"</code>", "~~~\n"+src+"\n~~~"):
            self.assertFalse(gl.find_untranslated_english_words(protected))

    def test_reference_continuation_and_bfs(self):
        self.assertEqual([m[0] for m in tc._PROTECTED.finditer("HC SoC BFS XHC hc soc BFS2")],
                         ["HC", "SoC", "BFS"])
        pages = ["This study assesses HC.\n\n## References\n\n[1] Paper.",
                 "[2] Heat capacity (HC) of water.\n\n## Appendix A\nbackward/forward sweep (BFS)."]
        prompt = gl.build_paper_glossary_block(pages)
        self.assertNotIn("Heat capacity",prompt)
        self.assertIn("BFS（前推回代法）",prompt)
        self.assertEqual(gl.extract_inline_definitions(["depth of discharge (DoD)"]),[("DoD","depth of discharge")])

    def test_times(self):
        for row in ("|Times|0s|2s|58.8s|\n|---|---|---|---|",
                    " **Times** | 0 s | 2.5 ms ",
                    "<table><tr><th>Times</th><td>0s</td></tr></table>"):
            text,_,calls = self.attempt(row,[])
            self.assertEqual(text,row.replace("Times","时间"))
            self.assertEqual(calls,[])
        out,_,calls=self.attempt("| Times | 7 |\n| 0s | 2s |",["次数"])
        self.assertIn("次数",out)
        self.assertEqual(len(calls),1)

    def test_math_and_literals(self):
        raw = r"变量 P_{i,t}^{\mathrm{DG}} 和 P_{\mathrm{max}}，\alpha _{i} 与 \sum _{t=1}^{T}。"
        expected = r"变量 $P_{i,t}^{\mathrm{DG}}$ 和 $P_{\mathrm{max}}$，$\alpha_{i}$ 与 $\sum_{t=1}^{T}$。"
        self.assertEqual(me.prepare_markdown_export([raw])[0],expected)
        self.assertEqual(me.wrap_bare_latex_subscripts(expected),expected)
        for literal in [r"![a](images/fig_{1}.png)",r"[data](../exp(v2)/file_{a}.md)",
                        "    name = 'A_{i}'", "<code>name = 'A_{i}'</code>",
                        "<pre>\nname = 'A_{i}'\n</pre>",r"\(P_{i}^{2}\)",r"X_{t}^{\mathrm{AC}"]:
            self.assertEqual(me.prepare_markdown_export([literal])[0],literal)

    def test_scan_late_evidence(self):
        name = "Power Systems Research Bulletin"
        key = lp._normalize_edge_key(name)
        hits = [{"zone":"top","key":key,"y1":.04,"y2":.06}]
        history = {}
        def insert(c,n,body):
            c.execute("INSERT INTO results(doc,number,md) VALUES('S',?,?)",(n,body))
            lib.record_margins(c,"S",n,hits,history)
        with lib.db() as c:
            c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('S','S.pdf',3,'recognizing','pdf')")
            insert(c,1,name+"\n\nThe hosting capacity depends on")
            insert(c,2,name+"\n\nthe voltage limits. Another sentence.")
        calls = []
        def translate(session,text,cancel):
            calls.append(text)
            if len(calls)==1:
                with lib.db() as c:
                    insert(c,3,"The final section.")
                    c.execute("UPDATE docs SET status='done' WHERE id='S'")
            return text
        with patch.object(tc.TranslationSession,"translate",translate):
            tr.start(token="S",follow=True)
            tr._job.thread.join(6)
        self.assertEqual(tr._job.status,"done",tr._job.error)
        self.assertEqual(tr._job.done,3)
        first = tr.fetch("S",1)["md"]
        self.assertIn("depends on the voltage limits.",first)
        self.assertNotIn(name,first)
        self.assertNotIn(name,tr.fetch("S",2)["md"])
        self.assertNotIn(name,lib.fetch_page("S",1)["md"])
        self.assertEqual(calls.count("The final section."),1)
        lib.save_edit("S",1,1,name+"\n\nA hand edit.")
        self.assertIn(name,lib.fetch_page("S",1)["md"])

    def test_joined_export(self):
        with lib.db() as c:
            c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('J','J.pdf',2,'done','pdf')")
            for n,src,zh in [(1,"The current depends on","电流取决于电压。"),(2,"voltage.","")]:
                c.execute("INSERT INTO results(doc,number,md) VALUES('J',?,?)",(n,src))
                c.execute("INSERT INTO translations VALUES('J',?,1,1,?,1)",(n,zh))
            c.execute("INSERT INTO translation_joins VALUES('J',1,1,1,'voltage.')")
        self.assertEqual(tr.fetch("J",2,summary=True)["joined_into"],1)
        name,pages=tr.export_pages(token="J",number=2)
        self.assertIn("第1-2页-跨页合译",name)
        self.assertEqual(pages,["电流取决于电压。"])
        self.assertEqual(me.prepare_export_pages(tr.export_pages(token="J")[1]),pages)

    def test_repeat_metrics(self):
        with patch.object(stats.resources,"subscribe"), patch.object(stats.resources,"unsubscribe"):
            task=stats.Task(["D"],"translate")
            try:
                task.translation_begin("D",1)
                for reason in (None,"untranslated","untranslated"):
                    task.translation_call(dict(seconds=.2,start=time.perf_counter(),retry=bool(reason),
                                               fingerprint="same",retry_reason=reason))
                self.assertEqual(task.issues["retry"],2)
                self.assertEqual(task.issues["repeat_retry"],1)
                self.assertEqual(task.data["tr_calls"],3)
                self.assertTrue(task.calls[-1]["duplicate"])
            finally:
                task.discard()


if __name__ == "__main__":
    unittest.main()
