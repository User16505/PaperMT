"""Isolated regressions for page ownership, PDF evidence and Chinese postprocessing."""
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web),str(web/"web_lib"),str(web/"word_lib")]
tmp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = tmp.name
import app
import formula_check as fc
import glossary as g
import library as lib
import translations as tr
import translate_client as tc
assert lib.DATA == Path(tmp.name).resolve()

LEFT = "Existing studies have examined the network constraints, but few studies that"
RIGHT = "examine how annual dispatch and degradation shape planning outcomes. The new model closes this gap."
REF = "[24] Central Bank. New monetary policy strategy. Press release, July 2021. https://example.org/press"

class Pages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        lib.init()
        tr.init()

    def setUp(self):
        with lib.db() as c:
            c.execute("DELETE FROM results")
            c.execute("DELETE FROM docs")
            c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('T','demo.pdf',2,'ready','pdf')")
        self.add(1,LEFT)

    def add(self,n,md):
        with lib.db() as c:
            c.execute("INSERT INTO results(doc,number,md) VALUES('T',?,?)",(n,md))

    def job(self,number=None,force=False,hook=None,expect="done"):
        def translate(session,s,cancel):
            if hook:
                hook(session,s,cancel)
            return s
        with patch.object(tc.TranslationSession,"translate",translate):
            tr.start(token="T",number=number,force=force)
            tr._job.thread.join(6)
            self.assertEqual(tr._job.status,expect,tr._job.summary())

    def exported(self):
        return "\n".join(tr.export_pages(token="T")[1])

    def test_separate_before_ocr(self):
        self.job(1)
        self.add(2,RIGHT)
        self.job(2)
        self.assertEqual(self.exported(),LEFT+"\n"+RIGHT)

    def test_reverse_and_new_single_page(self):
        self.add(2,RIGHT)
        self.job(2)
        self.job(1)
        self.assertEqual(self.exported(),LEFT+"\n"+RIGHT)
        self.job(1,True)
        self.assertEqual(self.exported().count("annual dispatch"),1)

    def test_persistent_owner_and_neighbour_edit(self):
        self.add(2,RIGHT)
        self.job()
        tr.init()
        self.assertIn("annual dispatch",tr.fetch("T",1)["md"])
        self.job(2,True)
        self.assertEqual(self.exported().count("annual dispatch"),1)
        lib.save_edit("T",2,1,RIGHT.replace("annual","hourly"))
        self.assertTrue(tr.fetch("T",1)["stale"])
        self.assertTrue(tr.fetch("T",2)["stale"])
        with self.assertRaises(lib.Problem):
            tr.export_pages(token="T",partial=True)
        self.job()
        self.assertEqual(self.exported().count("hourly dispatch"),1)
        self.assertNotIn("annual dispatch",self.exported())

    def test_owner_changed_first(self):
        self.add(2,RIGHT)
        self.job()
        lib.save_edit("T",1,1,"The first section is now complete.")
        self.assertTrue(tr.fetch("T",2)["stale"])
        self.job()
        self.assertEqual(tr.fetch("T",2)["md"],RIGHT)

    def test_change_during_request(self):
        self.add(2,RIGHT)
        self.job(hook=lambda *_:lib.save_edit("T",2,1,"Updated."),expect="error")
        self.assertEqual(tr.fetch("T",1)["revision"],0)

    def test_partial_commit_does_not_duplicate(self):
        self.add(2,RIGHT)
        self.job(2)
        self.job(1)
        def cancel_second(_,text,event):
            if text.startswith("The new model"):event.set()
        self.job(force=True,hook=cancel_second,expect="cancelled")
        self.assertTrue(tr.fetch("T",2)["stale"])
        self.job()
        self.assertEqual(self.exported().count("annual dispatch"),1)

    def test_notes_persist_only_for_their_revision(self):
        self.job(1,hook=lambda sess,*_:setattr(sess,"last_warnings",["ahead"]))
        self.assertEqual(tr.fetch("T",1)["warnings"],["ahead"])
        tr.save("T",1,1,"修订后的译文")
        self.assertNotIn("warnings",tr.fetch("T",1))

    def test_source_versions_change_even_after_first_edit(self):
        for i in (1,2):
            lib.save_edit("T",1,i,LEFT+str(i))
            self.assertEqual(app.status()["docs"][0]["source_revisions"][1],i+1)

    def test_reparse_invalidates_boundary_only_in_copy(self):
        self.add(2,RIGHT)
        self.job()
        doc=lib.LIB/"T"
        doc.mkdir(exist_ok=True)
        (doc/"original.pdf").write_bytes((web/"PaperMT-Sample.pdf").read_bytes())
        with patch.object(lib,"ingest",return_value={"id":"copy"}):
            with lib.db() as c:
                c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('copy','demo.pdf',2,'ready','pdf')")
            app.reparse_copy(lib.describe("T"),2)
        self.assertTrue(tr.fetch("copy",1)["stale"])
        self.assertFalse(tr.fetch("T",1)["stale"])


class Quality(unittest.TestCase):
    def test_scan_references_and_resumption(self):
        s=tc.TranslationSession(settings={"skip_references":True})
        with patch.object(tc,"_translate_body",side_effect=AssertionError("unneeded inference")):
            self.assertEqual(s.translate(REF,threading.Event()),REF)
        self.assertEqual(list(s._sections("## Appendix\nAnalysis.")),[(False,"## Appendix\nAnalysis.")])
        self.assertFalse(tc._bibliography_continuation("[24] The feeder was updated in 2021."))
        s=tc.TranslationSession(settings={"skip_references":False})
        self.assertEqual(list(s._sections(REF)),[(False,REF)])

    def test_time_only(self):
        src="<table><tr><td>Times</td><td>0s</td><td>2s</td></tr></table>"
        with patch.object(tc,"_request",side_effect=AssertionError("unneeded inference")):
            self.assertEqual(tc.translate(src,threading.Event()),src.replace("Times","时间"))

    def test_short_leak_automatic_retry_bounded(self):
        s=tc.TranslationSession(settings={})
        s.model="fake"
        with patch.object(tc,"_translate_raw",return_value=("电网的 load 变化。","stop")) as send:
            s.translate("The load varies.",threading.Event())
            # Short ordinary words now get one targeted warm retry, independent
            # of the structural retry budget; no endless retry if it persists.
            self.assertEqual(send.call_count,2)
            self.assertEqual(s.word_retries,1)
        self.assertEqual(s.last_warnings,["load"])
        self.assertEqual(g.find_untranslated_english_words("区域日 ahead预测，公式 $load$ 和 \x60grid\x60。"),["ahead"])

    def test_formulas_need_unique_evidence(self):
        line=r"A sensitivity analysis on $\eta_{i}^{ch/dis}$ is reported in the paper."
        text="A sensitivity analysis on 𝜂\nch∕dis\n𝑘\n is reported in the paper."
        self.assertIn(r"\eta_{k}",fc.reconcile(line,text))
        self.assertEqual(fc.reconcile(line,text*2),line)
        self.assertEqual(fc.reconcile(line,""),line)
        self.assertEqual(fc.reconcile(line,text.replace("ch∕dis","rated")),line)
        code="\x60\x60\x60\n"+line+"\n\x60\x60\x60"
        self.assertEqual(fc.reconcile(code,text),code)
        self.assertEqual(fc.reconcile(line,"Unrelated paragraph."),line)
        self.assertIn(r"\overline{\alpha}",fc.reconcile(r"Replicating the $\overline{a}$ computation introduced earlier.",
                         "Replicating the 𝛼 computation introduced earlier."))

    def test_source_confirmed_repairs(self):
        f=g.refine_translation
        self.assertEqual(f("at ⟦X0⟧ Oberrhein","在⟦X0⟧ 上莱茵河流域",["MV"]),"在⟦X0⟧ Oberrhein")
        self.assertEqual(f("at the campaign median","试验中位处",[]),"试验中位数")
        self.assertEqual(f("with energy bounds:","结合能源约束：",[]),"结合能量约束：")
        self.assertEqual(f("energy policy","能源政策",[]),"能源政策")
        self.assertEqual(f("up to ⟦X0⟧ of cost","占成本的⟦X0⟧",["20%"]),"最高占成本的⟦X0⟧")
        self.assertEqual(f("a cost of ⟦X0⟧","占成本的⟦X0⟧",["20%"]),"占成本的⟦X0⟧")
        self.assertEqual(f("bus- or feeder-level", "馈线或馈线级",[]),"母线级或馈线级")
        self.assertEqual(f("day-ahead forecast","日 ahead预测",[]),"日前预测")
        self.assertEqual(f("Day-Ahead NWP","日 ahead 数值天气预报",[]),"日前NWP")
        self.assertEqual(f("numerical weather prediction (NWP)","数值天气预报",[]),"数值天气预报（NWP）")
        self.assertEqual(f("Correspondence: Ping Wang (p@a.edu)","通讯作者：王平 (p@a.edu)",[]),"通讯作者：Ping Wang (p@a.edu)")
        self.assertEqual(f("Vehicle-to-Grid (⟦X1⟧)","V2G（⟦X1⟧）",["","V2G"]),"车辆向电网送电（⟦X1⟧）")
        self.assertEqual(f("MV concept","馈线或馈线级",[]),"馈线或馈线级")
        self.assertEqual(f("gain ⟦X0⟧ over ⟦X1⟧","增益 ⟦X0⟧ 超过 ⟦X1⟧",["5%","$a=3$"]),
                         "增益为 ⟦X0⟧，对应的基准为 ⟦X1⟧")
        self.assertEqual(f("noise up to ⟦X0⟧","噪声在⟦X0⟧之前",["$s=10%$"]),"噪声水平最高为 ⟦X0⟧ 时")

if __name__=="__main__":
    unittest.main()
