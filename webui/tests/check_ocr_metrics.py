"""Offline check: asynchronous VL calls, retry counts and mixed-stage intervals."""
import asyncio
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ocr_worker import _busy, measure_steps


class Transport:
    async def send(self):
        await asyncio.sleep(0)


class Completions:
    def __init__(self, transport):
        self.transport = transport

    async def create(self, *, messages):
        query = messages[0]["query"]
        await self.transport.send()
        if query.startswith("Table"):
            await self.transport.send()  # second attempt on just this coroutine
        if query.startswith("OCR"):
            return NS(choices=[NS(finish_reason="length")])
        count = 10 if query.startswith("Table") else 20
        return NS(usage=NS(completion_tokens=count, prompt_tokens=100),
                  timings={"predicted_ms": 50}, choices=[NS(finish_reason="stop")])


class Vision:
    def __init__(self):
        transport = Transport()
        self.genai_client = NS(openai_client=NS(
            chat=NS(completions=Completions(transport)), _client=transport))

    def _doc_vlm_genai_build_request_specs(self, client, data):
        return [([{"query": row["query"], "content": [
            {"image_url": {"url": "data:image/png;base64,private"}}]}], {}) for row in data]


class Core:
    def __init__(self):
        self.layout_det_model = lambda images: iter(images)
        self.vl_rec_model = Vision()

    def _paddleocr_vl_collect_page_vlm_entries_core(self, page_idx, blocks_for_img):
        return [(page_idx, i, block["image"]) for i, block in enumerate(blocks_for_img)], False, set()


async def run():
    assert _busy([(0, 3), (2, 5), (1, 2), (7, 9)]) == 7
    core = Core()
    pipeline = NS(paddlex_pipeline=NS(_pipeline=core))
    vl = core.vl_rec_model
    client = vl.genai_client.openai_client
    original = (core.layout_det_model, client.chat.completions.create, client._client.send)
    blocks = [
        dict(image=NS(shape=(10, 20, 3)), query="OCR:", label="title"),
        dict(image=NS(shape=(25, 45, 3)), query="Formula Recognition:", label="display_formula"),
        dict(image=NS(shape=(90, 50, 3)), query="Table Recognition:", label="table"),
    ]
    for _ in range(2):
        report = {}
        with measure_steps(pipeline, report):
            assert core.layout_det_model([123]) == [123]
            core._paddleocr_vl_collect_page_vlm_entries_core(0, blocks)
            specs = vl._doc_vlm_genai_build_request_specs(client, list(reversed(blocks)))
            await asyncio.gather(*(client.chat.completions.create(messages=msg) for msg, _ in specs))
        assert original == (core.layout_det_model, client.chat.completions.create, client._client.send)
        assert report["layout_calls"] == 1 and report["layout"] >= 0
        assert "private" not in json.dumps(report)
        rows = report["regions"]
        assert [row["kind"] for row in rows] == ["body", "formula", "table"]
        assert [row["label"] for row in rows] == ["title", "display_formula", "table"]
        assert [row["calls"] for row in rows] == [1, 1, 2] and rows[2]["retries"] == 1
        assert [row["tokens"] for row in rows] == [None, 20, 10]
        assert [row["truncated"] for row in rows] == [True, False, False]
        assert (rows[1]["width"], rows[1]["height"], rows[1]["generation"]) == (45, 25, 0.05)
        for row in rows:
            assert row["start"] >= row["wait"] >= 0 and report[row["kind"]] == row["seconds"]
            assert len(row["fingerprint"]) == 16

    report = {}
    try:
        with measure_steps(pipeline, report):
            raise RuntimeError("test")
    except RuntimeError:
        pass
    assert original == (core.layout_det_model, client.chat.completions.create, client._client.send)
    core.vl_rec_model = object()
    with measure_steps(pipeline, report):
        core.layout_det_model([1])
    assert report["body"] is None and report["regions"] == [] and report["layout_calls"] == 1
    print("PASS independent OCR requests, actual labels, retries, unavailable metrics and cleanup")


if __name__ == "__main__":
    asyncio.run(run())
