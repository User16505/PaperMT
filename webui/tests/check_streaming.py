"""Synthetic local stream and draft tests. No real model or library required."""
import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web), str(web / "web_lib")]
tmp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = tmp.name
import library as lib
import translations as tr
import translate_client as client

assert lib.DATA == Path(tmp.name).resolve()


def packets(*pieces):
    events = [{"choices":[{"delta":{"content":text}}]} for text in pieces]
    events += [
        {"choices":[{"delta":{}, "finish_reason":"stop"}],
         "timings":{"prompt_n":50,"prompt_ms":25,"predicted_n":9,"predicted_ms":450}},
        {"choices":[],"usage":{"completion_tokens":9,"prompt_tokens":350,"total_tokens":359}},
    ]
    return BytesIO(b"".join(b"data: "+json.dumps(event,ensure_ascii=False).encode()+b"\r\n\r\n"
                             for event in events)+b"data: [DONE]\n\n")


class Stream(unittest.TestCase):
    def test_draft_retains_text_after_malformed_closing_delimiter(self):
        updates=[]
        draft=client._Preview(updates.append)
        draft.saved=["$x$","$y$"]
        draft.show("结果⟦X0⟨]与⟦X1⟨相同。⟦X")
        self.assertEqual(updates[-1],"结果$x$与$y$相同。")

    def test_usage_and_draft(self):
        reports, drafts, payloads = [], [], []
        class Metrics:
            def translation_call(self,record):
                reports.append(record)
            def tokens(self,n,s):
                assert n==9 and s==.45

        def send(path,payload,cancel,timeout):
            if path=="/v1/models":
                return {"data":[{"id":"test"}]}
            if path=="/tokenize":
                return {"tokens":[12]}
            payloads.append(payload)
            return client._read_stream(packets("计算⟦X", "0⟧", " 完成"),cancel,client._active_session.get())

        session = client.TranslationSession(Metrics(),settings={})
        session.on_preview=drafts.append
        with patch.object(client.service,"ensure",return_value=None),patch.object(client,"_send",send):
            self.assertEqual(session.translate("Compute $x$ now",threading.Event()),"计算$x$ 完成")
        self.assertEqual(len(payloads),1)
        self.assertTrue(payloads[0]["stream"] and payloads[0]["stream_options"]["include_usage"])
        self.assertEqual(drafts[0],"计算")
        self.assertEqual(drafts[-1],"计算$x$ 完成")
        self.assertEqual(len(reports),1)
        self.assertEqual((reports[0]["input_tokens"],reports[0]["output_tokens"],
                          reports[0]["cached_tokens"],reports[0]["generation"]),(350,9,300,.45))
        self.assertIsNone(session.preview)

    def test_repair_does_not_append_partial_retranslations(self):
        drafts = []
        session = client.TranslationSession(settings={})
        session.on_preview=lambda s:drafts.append((s,session.preview.repairing))
        replies=iter(["初步翻译内容", "不完整草稿", "左侧\n\n右侧"])
        def request(path,payload,cancel,timeout=90):
            if path=="/v1/models":
                return {"data":[{"id":"test"}]}
            if path=="/tokenize":
                return {"tokens":[1]}
            return client._read_stream(packets(next(replies)),cancel,session)
        with patch.object(client,"_request",request):
            text=session.translate("left $x$ right",threading.Event())
        self.assertEqual(text,"左侧 $x$ 右侧")
        self.assertIn(("初步翻译内容", True),drafts)
        self.assertEqual(drafts[-1],(text,False))
        self.assertTrue(all(d[0]=="初步翻译内容" for d in drafts[:-1]))

    def test_incomplete(self):
        with self.assertRaises(client.TranslationError):
            client._read_stream(BytesIO(b'data: {"choices":[{"delta":{"content":"part"}}]}\n'),None,None)

    def test_cancel_draft(self):
        lib.init()
        tr.init()
        self.addCleanup(tr.close)
        with lib.db() as c:
            c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('T','a',1,'done','pdf')")
            c.execute("INSERT INTO results(doc,number,md) VALUES('T',1,'sample')")
            c.execute("INSERT INTO translations VALUES('T',1,1,1,'原译文',1)")
        ready=threading.Event()
        def blocked(session,markdown,cancel):
            session.on_preview("草稿")
            ready.set()
            cancel.wait(4)
            return "未完成"
        async def collect():
            job=tr.start(token="T",number=1,force=True)
            self.assertTrue(ready.wait(1))
            stream=tr.stream(job["id"])
            self.assertIn("草稿",await anext(stream))
            self.assertEqual(tr.fetch("T",1)["md"],"原译文")
            tr.cancel(job["id"])
            self.assertIn("event: end",await anext(stream))
            await stream.aclose()
        with patch.object(client.TranslationSession,"translate",blocked):
            asyncio.run(collect())
        until=time.monotonic()+2
        while tr.busy() and time.monotonic()<until:
            time.sleep(.01)
        self.assertFalse(tr.busy())
        self.assertEqual(tr.fetch("T",1)["md"],"原译文")
        self.assertEqual(tr._job.draft,"")


if __name__=="__main__":
    try:
        unittest.main()
    finally:
        tmp.cleanup()
