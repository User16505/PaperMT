"""Regression checks for continuity across recognition, translation and export."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web), str(web/"web_lib"), str(web/"word_lib")]
tmp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = tmp.name
import app
import library as lib
import translations as tr
import layout_postprocess as lp
import markdown_export as me
from page_merge import NativePages

LEFT = "The proposed solution is designed to improve the distribution network by incorporating"
RIGHT = "the charging limits of each battery. The model is linear."
def table(n,header="Power", label="Feeder"):
    return (f"<table><tr><th>{label}</th><th>{header}</th></tr>"
            f"<tr><td>F{n}</td><td>{n}</td></tr></table>")

class Merge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        lib.init()
        tr.init()

    def test_preserve_rows_and_remainder(self):
        p = me.prepare_export_pages(["# Table 1\n\n"+table(1),table(2),table(3)+"\n\n# Results"])
        self.assertEqual(len(p),2)
        self.assertEqual(p[0].count("<table"),1)
        self.assertEqual(p[0].count("<tr"),4)
        self.assertEqual(p[0].count("Power"),1)
        self.assertIn("Results",p[1])

    def test_headerless_requires_evidence(self):
        right = "<table><tr><td>$F_i$</td><td>2</td></tr></table>"
        self.assertIsNone(lp._join_continued_table(table(1),right))
        value,rest = lp._join_continued_table(table(1),right,True)
        self.assertEqual(value.count("<tr"),3)
        self.assertIn("$F_i$",value)
        self.assertEqual(rest,"")

    def test_guard_rows(self):
        for other in [table(2,"Energy"),"Table 2 (continued)\n\n"+table(2),
                      table(2).replace("<td>","<td colspan='2'>"),"# Different\n\n"+table(2),
                      "<table><tr><td>3</td></tr></table>",table(2).replace("<th>","<th rowspan='3'>")]:
            self.assertIsNone(lp._join_continued_table("Table 1\n\n"+table(1),other,True))
        self.assertIsNotNone(lp._join_continued_table("Table 1\n\n"+table(1),"Table 1 (continued)\n\n"+table(2)))
        self.assertIsNotNone(lp._join_continued_table('<div>Table 1. Results</div>\n\n'+table(1),
                                                     '<div>Table 1 (continued)</div>\n\n'+table(2)))
        self.assertIsNone(lp._join_continued_table(table(1,"1","F01"),table(2,"1","F01"),True))

    def test_native_paragraph(self):
        stitched, pulled, rest = lp.extract_cross_page_continuation(LEFT,RIGHT+"\n\n## Next",native=True)
        self.assertEqual(pulled,RIGHT)
        self.assertEqual(rest,"## Next")
        self.assertTrue(stitched.endswith(RIGHT))
        self.assertEqual(lp.extract_cross_page_continuation(LEFT,RIGHT,native=True,translating=True)[2],
                         'The model is linear.')
        self.assertIsNone(lp.extract_cross_page_continuation(LEFT+".",RIGHT,native=True))
        self.assertIsNone(lp.extract_cross_page_continuation(LEFT,"## Heading",native=True))
        self.assertIsNone(lp.extract_cross_page_continuation(LEFT,"text $a+b$ "*520,native=True))

    def test_native_scope(self):
        class Fake:
            calls = 0
            def process(self, pages):
                self.calls+=1
                for page in pages:
                    page["parsing_res_list"][0]["global_group_id"]=0
                return {"pages":pages}
        processor=NativePages()
        processor.processor=Fake()
        page={"width":[1000],"height":[1400],"parsing_res_list":[
            SimpleNamespace(bbox=(1,2,50,100),label="text",content=LEFT)]}
        for name in ("A","B"):
            (lib.LIB/name).mkdir(exist_ok=True)
            (lib.LIB/name/"original.pdf").touch()
        for key in ["A/1.png","B/2.png","B/4.png"]:
            self.assertFalse(processor.observe(lib.LIB/key,page))
        info=processor.observe(lib.LIB/"B/5.png",page)
        self.assertTrue(info["text"])
        self.assertFalse(info["table"])
        self.assertEqual(processor.processor.calls,1)

    def test_ownership(self):
        with lib.db() as c:
            for k in ("A","B"):
                c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES(?,?,4,'ready','pdf')",(k,k))
                for n in (1,2,4):
                    c.execute("INSERT INTO results(doc,number,md) VALUES(?,?,?)",(k,n,table(n)))
                    c.execute("INSERT INTO translations(doc,number,md,source_revision,revision,seconds) VALUES(?,?,?,1,1,1)",(k,n,table(n,"功率","馈线")))
                lib.record_boundary(c,k,2,{"text":False,"table":True,"ms":30})
        group=lib.create_group("组",["A","B"])
        for pages in [lib.group_pages(group["id"],True)[1],tr.export_pages(gid=group["id"],partial=True)[1]]:
            self.assertEqual(len(pages),6)
            self.assertEqual(len(me.prepare_export_pages(pages)),4)
        single=app.document_export("A",False,"original",2)[1]
        self.assertEqual(single,[table(2)])
        self.assertEqual(len(me.prepare_export_pages(single)),1)
        lib.save_edit("A",1,1,"changed")
        with lib.db() as c:
            self.assertEqual(c.execute("SELECT doc FROM page_links").fetchall()[0][0],"B")
            self.assertEqual(c.execute("SELECT count(*) FROM page_links").fetchone()[0],1)

if __name__=="__main__":
    unittest.main()
