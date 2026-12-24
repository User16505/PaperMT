"""Single-turn, text-only translation on the workbench's loopback API."""
from __future__ import annotations

import asyncio
import json
import secrets
import sys
import threading
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

import translate_client as client


router = APIRouter()
from edition import MODEL
_slot = threading.Lock()


def busy() -> bool:
    return _slot.locked()


@router.get("/v1/models")
def models():
    return {"object": "list", "data": [
        {"id": MODEL, "object": "model", "created": 0, "owned_by": "local"}
    ]}


def _error(message, status=400, code="invalid_request_error", param=None):
    return JSONResponse({"error": {
        "message": message, "type": code, "param": param, "code": code,
    }}, status_code=status)


def _source(messages):
    """Never concatenate prior turns or caller-provided system instructions."""
    text = None
    if not isinstance(messages, list):
        return None
    for m in messages:
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant", "system", "developer"):
            return None
        content = m.get("content")
        if isinstance(content, list):
            if not all(isinstance(p, dict) and p.get("type") == "text"
                       and isinstance(p.get("text"), str) for p in content):
                return None
            content = "".join(p["text"] for p in content)
        if not isinstance(content, str) or m.get("tool_calls") or m.get("audio"):
            return None
        if m["role"] == "user":
            text = content
    return text


async def _watch_disconnect(request, cancel):
    # The JSON request body is already fully consumed.
    if (await request.receive())["type"] == "http.disconnect":
        cancel.set()


def _workbench_busy() -> bool:
    mod = sys.modules.get("translations")
    return bool(mod and getattr(mod, "busy", lambda: False)())


def _translate(text, cancel):
    if not _slot.acquire(blocking=False):
        return _error("已有外部翻译请求正在处理，请稍后重试。", 429, "rate_limit_error")
    try:
        if _workbench_busy():
            return _error("工作台正在执行翻译任务，请稍后重试。", 429, "rate_limit_error")
        return client.translate(text, cancel)
    except client.TranslationCancelled:
        return _error("翻译已取消。", 499, "request_cancelled")
    except client.TranslationError as exc:
        return _error(str(exc), 503, "service_unavailable")
    finally:
        _slot.release()


def _completion(text, stream):
    common = {"id": "chatcmpl-" + secrets.token_hex(12),
              "created": int(time.time()), "model": MODEL}
    message = {"role": "assistant", "content": text}
    if not stream:
        return {**common, "object": "chat.completion", "choices": [
            {"index": 0, "message": message, "finish_reason": "stop"}
        ]}
    # Only the finished, validated translation is available for streaming.
    def chunk(delta, reason):
        event = {**common, "object": "chat.completion.chunk", "choices": [
            {"index": 0, "delta": delta, "finish_reason": reason}
        ]}
        return "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"

    body = chunk(message, None) + chunk({}, "stop") + "data: [DONE]\n\n"
    return Response(body, media_type="text/event-stream")


@router.post("/v1/chat/completions")
async def complete(request: Request):
    try:
        data = await request.json()
    except (ValueError, RecursionError):
        return _error("请提供有效的 JSON 请求。")
    if not isinstance(data, dict):
        return _error("请提供 JSON 对象。")
    if data.get("model") != MODEL:
        return _error("仅支持本机翻译模型 " + MODEL, 404, "model_not_found", "model")
    stream = data.get("stream", False)
    if not isinstance(stream, bool):
        return _error("stream 必须为布尔值。", param="stream")
    if (data.get("n", 1) != 1 or data.get("tools") or data.get("functions")
            or data.get("audio") or data.get("modalities", ["text"]) != ["text"]):
        return _error("仅支持单条纯文本翻译。")
    text = _source(data.get("messages"))
    if not text or not text.strip():
        return _error("请在最后一条 user 消息中提供非空纯文本。", param="messages")

    cancel = threading.Event()
    watcher = asyncio.create_task(_watch_disconnect(request, cancel))
    try:
        result = await run_in_threadpool(_translate, text, cancel)
    finally:
        cancel.set()
        watcher.cancel()
    if isinstance(result, Response):
        return result
    if not isinstance(result, str) or not result.strip():
        return _error("翻译模型未返回有效文本。", 502, "server_error")
    return _completion(result, stream)
