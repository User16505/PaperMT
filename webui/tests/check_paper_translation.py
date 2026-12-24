"""PaperMT queue and Markdown checks using temporary SQLite + synthetic responses."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import sys
import threading
import time
import unittest

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web), str(web / "web_lib")]
temporary = TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = temporary.name
import library as lib
import settings_store as prefs
import translations as tr
import translate_client as client
import task_stats as stats

assert lib.DATA == Path(temporary.name).resolve() == prefs.DATA


def source(token, n, text):
    with lib.db() as c:
        c.execute("INSERT INTO results(doc,number,md) VALUES(?,?,?)", (token, n, text))
    tr.notify(token)


def doc(token, pages):
    with lib.db() as c:
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES(?,?,?,'queued','pdf')",
                  (token, token + ".pdf", pages))


def state():
    with lib.db() as c:
        return tr.snapshot(c, [])


def until(test, timeout=4):
    deadline = time.monotonic() + timeout
    while not test():
        if time.monotonic() >= deadline:
            raise AssertionError(state())
        time.sleep(.01)


def wait(status="done"):
    until(lambda: not tr.busy())
    assert state()["status"] == status, state()


class PaperMT(unittest.TestCase):
    def setUp(self):
        lib.init()
        tr.init()
        stats.init()
        with lib.db() as c:
            c.execute("DELETE FROM results")
            c.execute("DELETE FROM docs")
        self.settings = {"prompt":"CUSTOM", "skip_references":True}
        self.calls = []
        self.usage_only = False
        fake = patch.object(client, "_request", self.request)
        fake.start()
        self.addCleanup(fake.stop)
        config = patch.object(prefs, "get", lambda: dict(self.settings))
        config.start()
        self.addCleanup(config.stop)

    def tearDown(self):
        tr.close()

    def request(self, path, payload, cancel, timeout=0):
        if path == "/v1/models":
            return {"data":[{"id":"unittest"}]}
        if path == "/tokenize":
            return {"tokens":list(payload["content"])}
        assert path == "/v1/chat/completions"
        prompt, text = [m["content"] for m in payload["messages"]]
        self.calls.append((prompt,text))
        assert len(prompt) + 192 + len(text) + payload["max_tokens"] <= client.CONTEXT
        return {"usage":{"completion_tokens": 5},
                "timings":{} if self.usage_only else {"predicted_n": 5, "predicted_ms": 250},
                "choices":[{"finish_reason":"stop","message":{"content":text.upper()}}]}

    def test_pipeline_overlap_frozen_prompt_and_references(self):
        doc("A", 4)
        m = stats.Task(["A"],"translate",["A"])
        j = tr.start(token="A",follow=True,metrics=m)
        self.assertEqual(j["metrics_id"], m.id)
        self.assertEqual(j["total"],4)
        self.settings.update(prompt="NEW",skip_references=False)
        until(lambda: state()["waiting"])
        source("A",1,"body\n\n## IV. References\n[1] Sir William.")
        until(lambda: state()["done"] == 1 and state()["waiting"])
        self.assertEqual(tr.fetch("A",1)["md"],"BODY\n\n## IV. References\n[1] Sir William.")
        source("A",2,"[2] Smith.")
        source("A",3,"[3] Doe.\n\n# Appendix B. Proof\nmain")
        source("A",4,"conclusion")
        lib.update("A",status="done")
        tr.notify("A")
        m.finish("A","done")
        wait()
        until(lambda: m.data["status"] == "done")
        self.assertEqual(tr.fetch("A",2)["md"],"[2] Smith.")
        self.assertEqual(tr.fetch("A",3)["md"],"[3] Doe.\n\n# Appendix B. Proof\nMAIN")
        self.assertEqual(tr.fetch("A",4)["md"],"CONCLUSION")
        self.assertTrue(all(prompt == "CUSTOM" for prompt, _ in self.calls))
        self.assertTrue(all("Smith" not in text and "Sir William" not in text for _, text in self.calls))
        self.assertEqual(m.data["generated"] / m.data["generation"], 20)
        self.assertEqual((m.data["hits"],m.data["checks"]), (0,4))
        self.assertGreater(m.data["translation"],0)
        tr.start(token="A",number=2,force=True,follow=True)
        wait()
        self.assertEqual(tr.fetch("A",2)["md"],"[2] SMITH.")
        self.assertEqual(self.calls[-1][0],"NEW")

    def test_group_resume_chinese_and_single_page_follow(self):
        doc("A",3)
        doc("B",1)
        g=lib.create_group("group",["A","B"])
        source("A",1,"intro\n# 参 考 文 献\n[1] article")
        tr.start(token="A",number=1)
        wait()
        m=stats.Task(["A","B"],"translate")
        tr.start(gid=g["id"],follow=True,metrics=m)
        source("A",2,"[2] another author")
        source("A",3,"[3] article\n## 附录 A\nsomething")
        source("B",1,"some other text")
        wait()
        self.assertEqual(m.data["hits"],1)
        self.assertEqual(m.data["checks"],4)
        self.assertEqual(tr.export_pages(gid=g["id"])[1],
                         ["INTRO\n# 参 考 文 献\n[1] article","[2] another author",
                            "[3] article\n## 附录 A\nSOMETHING","some other text"])
        doc("C",2)
        tr.start(token="C",number=2,force=True,follow=True)
        until(lambda: state()["waiting"])
        source("C",1,"# Bibliography")
        source("C",2,"[1] skipped")
        wait()
        self.assertEqual(tr.fetch("C",2)["md"],"[1] skipped")
        self.assertIsNone(tr.fetch("C",1)["md"])

    def test_stop_error_and_no_hang(self):
        doc("A",2)
        j=tr.start(token="A",follow=True)
        until(lambda: state()["waiting"])
        tr.cancel(j["id"])
        wait("cancelled")
        tr.start(token="A",follow=True)
        source("A",1,"intro")
        until(lambda: state()["done"]==1 and state()["waiting"])
        lib.update("A",status="error")
        tr.notify("A")
        wait("error")
        self.assertEqual(tr.fetch("A",1)["md"],"INTRO")
        lib.update("A",status="queued")
        tr.start(token="A",follow=True)
        tr.notify("A",failure="cancelled")
        wait("cancelled")

    def test_direct_api_and_budget(self):
        self.settings["prompt"]="long prompt "*480
        text="a paragraph. "*150
        out=client.translate(text+"\n# References\n[1] preserve me",threading.Event())
        # The synthetic model echoes uppercase English instead of translating.
        # It is a large untranslated block, so the only truthful persisted
        # content for a failed rescue is the actual original source.
        self.assertEqual(out,text+"\n# References\n[1] preserve me")
        self.assertGreater(len(self.calls),1)
        self.settings["prompt"]="a"*8000
        with self.assertRaises(client.TranslationError):
            client.translate("Some source text",threading.Event())
        self.settings.update(prompt="",skip_references=False)
        m=stats.Task(["none"],"translate")
        self.usage_only=True
        s=client.TranslationSession(m)
        self.assertEqual(s.translate("References\n[1] special",threading.Event()),
                         "REFERENCES\n[1] SPECIAL")
        self.assertEqual(self.calls[-1][0],client.SYSTEM_PROMPT)
        self.assertEqual(m.data["generated"],5)
        self.assertGreater(m.data["generation"],0)
        self.settings["skip_references"]=True
        untouched="## References\r\n[1] article\r\n[2] text"
        self.assertEqual(client.translate(untouched,threading.Event()),untouched)
        caps="Reference [1] discusses this issue.\nVI. R EFERENCES\n[1] article\n附录A\nnew"
        self.assertEqual(client.translate(caps,threading.Event()),
                         "Reference [1] discusses this issue.\nVI. R EFERENCES\n[1] article\n附录A\nNEW")
        code="~~~\nReferences\n~~~\nReferences to prior research"
        self.assertEqual(client.translate(code,threading.Event()),"~~~\nReferences\n~~~\nReferences to prior research")


if __name__ == "__main__":
    try:
        unittest.main()
    finally:
        temporary.cleanup()
