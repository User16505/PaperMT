"""Exercise the retranslation endpoint with a temporary library and no engines."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

web = Path(__file__).resolve().parents[1]
tmp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = tmp.name
sys.path[:0] = [str(web), str(web/"web_lib")]
import app
import library as lib
import settings_store as prefs
import task_stats
import translate_client
import translations as tr

assert lib.DATA == Path(tmp.name).resolve() == prefs.DATA


class Retranslate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        lib.init()
        tr.init()
        task_stats.init()

    def setUp(self):
        with lib.db() as c:
            c.execute("DELETE FROM doc_groups")
            c.execute("DELETE FROM results")
            c.execute("DELETE FROM docs")
            c.executemany("INSERT INTO docs(id,name,pages,kind,status) VALUES(?,?,?,'pdf','cancelled')",
                          [("A","A.pdf",3),("B","B.pdf",1),("C","C.pdf",2)])
            c.executemany("INSERT INTO results VALUES(?,?,?,?,?)",
                          [("A",1,"edited source",7,22.),("A",3,"third page",1,9.),("B",1,"other document",1,6.)])
            c.executemany("INSERT INTO translations VALUES(?,?,?,?,?,?)",
                          [("A",1,3,5,"stale",11.),("A",3,1,1,"original translation",8.),("B",1,1,2,"old",3.)])
        self.gid=lib.create_group("group",["B","A","C"])["id"]
        self.source=self.snapshot()
        self.requests=[]
        self.settings={"prompt":"CUSTOM","skip_references":True}
        for stub in (patch.object(app.work,"enqueue",side_effect=AssertionError("unexpected OCR")),
                     patch.object(app,"reparse_copy",side_effect=AssertionError("unexpected copy")),
                     patch.object(translate_client,"_request",self.request),
                     patch.object(prefs,"get",lambda:dict(self.settings))):
            stub.start()
            self.addCleanup(stub.stop)

    def request(self,path,payload,cancel,timeout=0):
        if path=="/v1/models":
            return {"data":[{"id":"fake"}]}
        if path=="/tokenize":
            return {"tokens":list(payload["content"])}
        self.assertEqual(path,"/v1/chat/completions")
        prompt, source=[msg["content"] for msg in payload["messages"]]
        self.requests.append((prompt,source))
        return {"choices":[{"finish_reason":"stop","message":{"content":prompt+" "+source}}]}

    @staticmethod
    def snapshot():
        with lib.db() as c:
            return ([tuple(r) for r in c.execute("SELECT * FROM results ORDER BY doc,number")],
                    lib.describe(conn=c),lib.groups(c))

    def run_job(self, **target):
        job=app.translate(app.TranslateTarget(force=True,**target))
        self.assertFalse(job["follow"])
        tr._job.thread.join(5)
        self.assertFalse(tr.busy())
        report=task_stats.detail(job["metrics_id"])
        self.assertEqual(report["status"],"done")
        self.assertEqual(report["ocr_calls"],0)
        self.assertEqual(report["ocr_hits"],job["total"])
        self.assertEqual(report["tr_hits"],0)
        self.assertEqual(self.snapshot(),self.source)
        return job

    def test_change_prompt_single_then_file_then_group(self):
        self.assertEqual(self.run_job(token="A",number=1)["total"],1)
        self.assertEqual(tr.fetch("A",1)["md"],"edited source")
        self.assertEqual(tr.fetch("A",3)["md"],"original translation")
        self.settings["prompt"]="NEW"
        self.assertEqual(self.run_job(token="A",expected_revisions={"A":7})["total"],2)
        self.assertEqual(tr.fetch("A",1)["md"],"edited source")
        self.assertEqual(tr.fetch("A",3)["md"],"third page")
        self.assertEqual(tr.fetch("B",1)["md"],"old")
        self.settings["prompt"]="GROUP"
        self.assertEqual(self.run_job(gid=self.gid,expected_revisions={"B":2,"A":9,"C":0})["total"],3)
        self.assertEqual(self.requests[-3:],[("GROUP","other document"),("GROUP","edited source"),("GROUP","third page")])
        self.assertEqual(tr.fetch("A",2)["revision"],0)
        self.assertEqual(tr.fetch("C",1)["revision"],0)

    def test_no_source_no_ocr_and_no_silent_overwrite(self):
        tr.save("B",1,2,"manual edit")
        for args, code in ((dict(token="A",number=2),409),(dict(token="C"),409),
                           (dict(token="A",reparse=True),400),
                           (dict(token="B",expected_revisions={"B":2}),409),
                           (dict(gid=self.gid,expected_revisions={"B":3,"A":6}),409)):
            with self.assertRaises(lib.Problem) as err:
                app.translate(app.TranslateTarget(force=True,**args))
            self.assertEqual(err.exception.code,code)
        self.assertEqual(tr.fetch("B",1)["md"],"manual edit")
        self.assertEqual(self.snapshot(),self.source)
        self.assertEqual(self.requests,[])


if __name__=="__main__":
    try:
        unittest.main()
    finally:
        tr.close()
        tmp.cleanup()
