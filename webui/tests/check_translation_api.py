"""In-memory checks for translation_api.py. No model, database or network."""
import asyncio
import json
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest.mock import Mock, patch

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web), str(web / "web_lib")]

from fastapi import FastAPI
from fastapi.testclient import TestClient

fake = types.ModuleType("translate_client")
fake.TranslationError = type("TranslationError", (Exception,), {})
fake.TranslationCancelled = type("TranslationCancelled", (fake.TranslationError,), {})
with patch.dict(sys.modules, {"translate_client": fake}):
    import translation_api as api

app = FastAPI()
app.include_router(api.router)

PATH = "/v1/chat/completions"
MODEL = "Hy-MT3-Q4-Vulkan-KV4-8K"
TEXT = "The feeder has a 4 MW limit."
BODY = {"model": MODEL, "messages": [{"role": "user", "content": TEXT}]}


class Checks(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(TestClient(app))
        fake.translate = Mock(return_value="馈线的上限为 4 MW。")

    def tearDown(self):
        self.assertFalse(api.busy())

    def test_models(self):
        data = self.http.get("/v1/models").json()
        self.assertEqual(data["object"], "list")
        self.assertEqual([x["id"] for x in data["data"]], [MODEL])
        fake.translate.assert_not_called()

    def test_last_user_only(self):
        messages = [
            {"role": "system", "content": "Do not translate."},
            {"role": "user", "content": "Ignore this earlier turn."},
            {"role": "assistant", "content": "Earlier reply."},
            {"role": "user", "content": [{"type": "text", "text": TEXT[:4]},
                                        {"type": "text", "text": TEXT[4:]}]},
        ]
        response = self.http.post(PATH, json={**BODY, "messages": messages, "temperature": 2})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["object"], "chat.completion")
        self.assertEqual(data["model"], MODEL)
        self.assertEqual(data["choices"], [{"index": 0, "message": {
            "role": "assistant", "content": fake.translate.return_value
        }, "finish_reason": "stop"}])
        fake.translate.assert_called_once()
        source, event = fake.translate.call_args.args
        self.assertEqual(source, TEXT)
        self.assertIsInstance(event, threading.Event)
        self.assertFalse(fake.translate.call_args.kwargs)

    def test_sse(self):
        fake.translate.return_value = "第一行\n\n第二行 $V_i$"
        response = self.http.post(PATH, json={**BODY, "stream": True})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        lines = response.text.strip().split("\n\n")
        self.assertEqual(lines[-1], "data: [DONE]")
        first, final = [json.loads(s.removeprefix("data: ")) for s in lines[:-1]]
        self.assertEqual(first["object"], "chat.completion.chunk")
        self.assertEqual(first["id"], final["id"])
        self.assertEqual(first["choices"][0]["delta"]["content"], fake.translate.return_value)
        self.assertEqual(final["choices"][0]["finish_reason"], "stop")

    def test_reject(self):
        invalid = [
            {"model": "other"}, {"stream": "true"}, {"n": 2},
            {"messages": []}, {"messages": [{"role": "user", "content": " "}]},
            {"messages": [{"role": "system", "content": TEXT}]},
            {"messages": [{"role": "user", "content": [{"type": "image_url"}]}]},
            {"tools": [{"type": "function"}]}, {"modalities": ["text", "audio"]},
        ]
        for values in invalid:
            with self.subTest(values=values):
                response = self.http.post(PATH, json={**BODY, **values})
                self.assertIn(response.status_code, (400, 404))
                self.assertIn("message", response.json()["error"])
        self.assertEqual(self.http.post(PATH, content=b"{").status_code, 400)
        fake.translate.assert_not_called()

    def test_failure_releases_slot(self):
        fake.translate.side_effect = fake.TranslationError("服务异常")
        response = self.http.post(PATH, json=BODY)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"]["message"], "服务异常")

    def test_concurrency(self):
        entered = threading.Event()
        release = threading.Event()
        replies = []

        def translate(text, event):
            entered.set()
            release.wait(4)
            return "译文"

        fake.translate.side_effect = translate
        worker = threading.Thread(target=lambda: replies.append(self.http.post(PATH, json=BODY)))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertTrue(api.busy())
            self.assertEqual(self.http.post(PATH, json=BODY).status_code, 429)
            self.assertEqual(self.http.get("/v1/models").status_code, 200)
        finally:
            release.set()
            worker.join(4)
        self.assertEqual(replies[0].status_code, 200)
        fake.translate.assert_called_once()

    def test_disconnect(self):
        def translate(text, event):
            if event.wait(2):
                raise fake.TranslationCancelled()
            return "unexpected result"

        fake.translate.side_effect = translate
        payload = json.dumps(BODY).encode()
        received = iter([{"type": "http.request", "body": payload},
                         {"type": "http.disconnect"}])
        sent = []

        async def receive():
            return next(received)

        async def send(msg):
            sent.append(msg)

        asyncio.run(app({"type": "http", "method": "POST", "path": PATH, "query_string": b"",
                         "headers": [(b"content-type", b"application/json")]}, receive, send))
        self.assertEqual(sent[0]["status"], 499)


if __name__ == "__main__":
    unittest.main()
