"""Isolated timing, queue and retry checks. No network or real library access."""
from pathlib import Path
import json
import os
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


class Metrics:
    id = "test"

    def __init__(self):
        self.events, self.calls = [], []
        self.done = threading.Event()
        self.generated = self.generation = self.duration = 0

    def tokens(self, n, seconds):
        self.generated += n
        self.generation += seconds

    def add(self, key, seconds):
        assert key == "translation"
        self.duration += seconds

    def translation_call(self, report):
        self.calls.append(report)

    def translation_finished(self, status):
        self.status = status
        self.done.set()

    def __getattr__(self, key):
        if not key.startswith("translation_"):
            raise AttributeError(key)
        def record(*args, **kwargs):
            self.events.append((key[12:], args, kwargs))
        return record

    def args(self, key):
        return [args for name, args, _ in self.events if name == key]


class Checks(unittest.TestCase):
    def setUp(self):
        self.m = Metrics()
        self.pending = []
        self.load = (time.perf_counter(), 0.5)
        self.enterContext(patch.object(client.service, "ensure", self.ensure))
        self.enterContext(patch.object(client, "_send", self.reply))

    def ensure(self, *args, **kwargs):
        load, self.load = self.load, None
        return load

    def reply(self, path, payload, cancel, timeout):
        if path == "/v1/models":
            return {"data":[{"id":"test"}]}
        if path == "/tokenize":
            return {"tokens":[1, 2]}
        self.assertEqual(path, "/v1/chat/completions")
        # Return a realistic Chinese rendering while retaining the synthetic
        # uppercase sentinel used to verify prompts/caching.
        text = payload["messages"][1]["content"].upper() + "。中文译文补充说明。"
        action = self.pending.pop(0) if self.pending else "stop"
        if action == "disconnect":
            raise ConnectionResetError()
        if action == "structure":
            action, text = "stop", text.replace("\n", "")
        if action == "marker":
            action, text = "stop", text.replace("⟦", "")
        return {"choices":[{"message":{"content":text}, "finish_reason":action}],
                "usage":{"completion_tokens":9, "prompt_tokens":380, "total_tokens":389,
                         "prompt_tokens_details":{"cached_tokens":300}},
                "timings":{"predicted_n":9, "predicted_ms":450, "prompt_n":80, "prompt_ms":100}}

    def test_transport_and_cache(self):
        self.pending = ["disconnect"]
        s = client.TranslationSession(self.m)
        for _ in range(2):
            self.assertEqual(s.translate("Private test", threading.Event()), "PRIVATE TEST。中文译文补充说明。")
        self.assertEqual(len(self.m.args("load")), 1)
        self.assertEqual((self.m.generated, self.m.generation), (18, .9))
        first, retry, repeat = self.m.calls
        self.assertTrue(first["failed"])
        self.assertIsNone(first["input_tokens"])
        self.assertIsNone(first["generation"])
        self.assertFalse(first["retry"])
        self.assertTrue(retry["retry"])
        self.assertEqual(retry["retry_reason"], "transport")
        self.assertFalse(repeat["retry"])
        self.assertEqual(len({r["fingerprint"] for r in self.m.calls}), 1)
        self.assertNotIn("private", json.dumps(self.m.calls).lower())
        self.assertEqual((retry["input_tokens"],retry["prefill_tokens"],retry["cached_tokens"]), (380,80,300))
        self.assertEqual((retry["output_tokens"],retry["context"],retry["limit"]), (9,389,8192))
        self.assertEqual((retry["prefill"],retry["generation"]), (.1,.45))
        self.assertLessEqual(first["start"] + first["seconds"], retry["start"])
        self.assertIsNone(client._active_session.get())

    def test_model_recovery(self):
        for reason, text in [("length","first\n\nsecond"), ("structure","first\n\nsecond"),
                             ("marker", "first $x$ second")]:
            self.m.calls.clear()
            self.pending = [reason]
            result = client.TranslationSession(self.m).translate(text, threading.Event())
            expected_text = "\n\n".join(
                line.upper().replace("$X$", "$x$") + "。中文译文补充说明。"
                for line in text.split("\n\n"))
            self.assertEqual(result, expected_text)
            expected = [None, reason, reason]
            self.assertEqual([r["retry_reason"] for r in self.m.calls],expected)
            self.assertEqual(len({r["fingerprint"] for r in self.m.calls}),len(expected))

    def test_unavailable_and_timings_only(self):
        report = client._call_report({}, {"usage":{"completion_tokens":7}}, time.perf_counter(), None)
        for key in ["input_tokens","prefill_tokens","cached_tokens","prefill","generation","context"]:
            self.assertIsNone(report[key])
        report = client._call_report({}, {"timings":{"prompt_n":20, "cache_n":10, "predicted_n":7}},
                                     time.perf_counter(), None)
        self.assertEqual((report["input_tokens"],report["context"]), (30,37))

    def test_queue_wait_and_resumption(self):
        lib.init()
        tr.init()
        self.addCleanup(tr.close)
        with lib.db() as c:
            c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('T','test',3,'queued','pdf')")
            c.execute("INSERT INTO results(doc,number,md) VALUES('T',1,'cached')")
            c.execute("INSERT INTO translations VALUES('T',1,1,1,'CACHED',1)")
        tr.start(token="T",follow=True,metrics=self.m)
        deadline = time.monotonic()+3
        while time.monotonic() < deadline:
            with lib.db() as c:
                if tr.snapshot(c, [])["waiting"]:
                    break
            time.sleep(.01)
        with lib.db() as c:
            for n in (2,3):
                c.execute("INSERT INTO results(doc,number,md) VALUES('T',?,'same body')", (n,))
        tr.notify("T")
        self.assertTrue(self.m.done.wait(3))
        self.assertEqual(self.m.status, "done")
        self.assertEqual(self.m.args("cache"), [(1,2)])
        self.assertEqual(self.m.args("queued"), [("T",2),("T",3)])
        self.assertEqual(self.m.args("begin"), self.m.args("queued"))
        self.assertTrue(any(args[2] > 0 for args in self.m.args("wait")))
        self.assertEqual([kw for k, _, kw in self.m.events if k=="end"], [{"success":True}]*2)
        self.assertEqual(self.m.args("source")[0][2], self.m.args("source")[1][2])
        self.assertGreater(self.m.duration, 0)
        self.pending = ["disconnect","disconnect"]
        failed = Metrics()
        tr.start(token="T",number=2,force=True,metrics=failed)
        self.assertTrue(failed.done.wait(3))
        self.assertEqual(failed.status, "error")
        self.assertEqual([kw for k, _, kw in failed.events if k=="end"], [{"success":False}])
        self.assertEqual(len(failed.calls), 2)
        self.assertTrue(all(r["failed"] for r in failed.calls))
        self.assertEqual(tr.fetch("T",2)["revision"], 1)


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        tmp.cleanup()
