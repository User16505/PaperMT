"""Isolated profiler tests. No model, real document, network or GPU access."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PIL import Image
from PIL.PngImagePlugin import PngInfo

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web),str(web/"web_lib")]
temp = TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = temp.name
import library as lib
import task_stats as stats

assert lib.DATA == Path(temp.name).resolve()


class Stats(unittest.TestCase):
    def setUp(self):
        lib.init()
        stats.init()
        self.enterContext(patch.object(stats.resources,"subscribe"))
        self.enterContext(patch.object(stats.resources,"unsubscribe"))
        with lib.db() as c:
            c.execute("DELETE FROM paper_stats")
        stats.init()

    def test_overlap_and_gaps(self):
        m = stats.pipeline([(1,6),(6,8),(9,10)],[(3,5),(4,7),(8,11)],20,[(11,13)])
        self.assertEqual(m["ocr_spans"],[[1,8],[9,10]])
        self.assertEqual(m["tr_spans"],[[3,7],[8,11]])
        self.assertEqual((m["ocr_busy"],m["tr_busy"],m["parallel"]), (8,7,5))
        self.assertEqual((m["ocr_idle"],m["tr_idle"],m["neither"]), (12,13,10))
        self.assertEqual(m["gaps"],[[13,20]])

    def test_details_skip_cache_and_roundtrip(self):
        t = stats.Task(["a"],"translate",["a"])
        t.ocr_queued("a",None,3,2)
        t.ocr_dequeued("a")
        t.ocr_cache("a",1,True)
        t.translation_cache(1,2)
        for n in (2,3):
            t.translation_queued("a",n)
            t.ocr_cache("a",n,False)
            info = PngInfo()
            info.add_text("papermt_render",str(n/10))
            image = lib.DATA/f"{n}.png"
            Image.new("RGB",(123,456),"orange").save(image,pnginfo=info)
            t.page_image(image,True,n==2)
            t.ocr_load(t.start,.12)
            t.ocr_begin()
            region = dict(kind="body",label="text",width=45,height=16,calls=2,retries=1,
                          seconds=.1,tokens=42,fingerprint="hidden crop")
            t.ocr_report(dict(regions=[region,region],layout=.03,body=.1,layout_calls=1))
            t.ocr_end(True)
            t.translation_wait("a",n,.01)
            t.translation_begin("a",n)
            t.translation_source("a",n,"hidden source")
            record = dict(start=t.start+.2,seconds=1,prefill=.125,generation=.75,
                          input_tokens=800,output_tokens=15,context=815,limit=8192,
                          prefill_tokens=500,cached_tokens=300,retry=False,failed=False,
                          fingerprint="hidden request",text="hidden payload")
            t.translation_call(record)
            t.add("translation",.75)
            if n==3:
                t.translation_call({**record,"retry":True,"retry_reason":"marker",
                                    "generation":None,"prefill":None})
            t.translation_end("a",n)
        t.sample(t.start,dict(cpu=15,memory=234))
        live = stats.detail(t.id)
        self.assertEqual(live["status"],"running")
        self.assertEqual(live["pages"][1]["ocr_calls"],4)
        t.finish("a","done")
        self.assertEqual(stats.results()[0]["status"],"running")
        t.translation_finished("done")
        self.assertNotIn("pages",stats.results()[0])
        trace = stats.detail(t.id)
        self.assertNotIn("hidden",json.dumps(trace))
        self.assertEqual(trace["queues"][0]["depth"],2)
        self.assertEqual(trace["samples"][0]["cpu"],15)
        self.assertEqual((trace["ocr_hits"],trace["tr_hits"]),(1,1))
        self.assertEqual((trace["ocr_count"],trace["tr_count"]),(3,3))
        self.assertTrue(trace["pages"][0]["tr_cached"])
        self.assertEqual(trace["translation"],sum(p.get("translation",0) for p in trace["pages"]))
        self.assertEqual((trace["regions"],trace["ocr_calls"],trace["tr_calls"]),(4,8,3))
        self.assertEqual((trace["input_tokens"],trace["output_tokens"]),(2400,45))
        self.assertEqual((trace["prefill_tokens"],trace["decode_tokens"]),(1000,30))
        self.assertEqual((trace["prefill"],trace["decode"],trace["overhead"]),(.25,1.5,.25))
        self.assertIsNone(trace["calls"][-1]["overhead"])
        self.assertEqual(trace["calls"][0]["overhead"],.125)
        self.assertEqual(trace["issues"],{"ocr":1,"translate":1,"crop":2,"reload_ocr":1,
                                          "ocr_retry":4,"request":1,"retry":1})
        self.assertEqual((trace["render"],trace["preview"]),(.5,.2))
        self.assertEqual(trace["pages"][1]["width"],123)
        stats.record_export(["a"],.75,"pdf")
        stats.init()
        self.assertEqual(stats.detail(t.id),{**trace,"export":.75,"export_format":"pdf"})
        stats.forget("a")
        self.assertRaises(lib.Problem,stats.detail,t.id)
        with lib.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM paper_details").fetchone()[0],0)

    def test_follow_existing_job_and_legacy(self):
        now = 100
        self.enterContext(patch.object(stats.time,"perf_counter",side_effect=lambda:now))
        o = stats.Task(["b"],"ocr",["b"])
        o.ocr_cache("b",1,False)
        o.ocr_begin()
        now = 101
        t = stats.Task(["b"],"translate")
        t.translation_queued("b",1)
        t.translation_begin("b",1)
        now = 102
        t.translation_call(dict(start=101.25,seconds=.75))
        t.translation_end("b",1,False)
        t.translation_finished("error")
        self.assertEqual(stats.detail(t.id)["pipeline"]["parallel"],.75)
        o.ocr_end(False)
        o.finish("b","cancelled")
        self.assertEqual(stats.detail(o.id)["status"],"cancelled")
        with lib.db() as c:
            c.execute("INSERT INTO paper_stats VALUES(?,?,?)",("old",1,'{"id":"old","started":1,"ids":["x"]}'))
        stats.init()
        self.assertIsNone(stats.detail("old")["pipeline"])
        stats.record_export(["x"],.5,"md")
        self.assertEqual(stats.detail("old")["export"],.5)

    def test_retention_and_cancel(self):
        task = stats.Task(["a"],"ocr",["a"])
        task.discard()
        self.assertEqual(stats.results(),[])
        for i in range(81):
            t = stats.Task(["c"],"translate")
            t.translation_finished("done")
        self.assertEqual(len(stats.results()),80)
        with lib.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM paper_details").fetchone()[0],80)


if __name__=="__main__":
    unittest.main()
