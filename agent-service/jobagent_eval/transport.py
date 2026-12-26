"""Bound synchronous OpenAI-compatible requests, including SDK retries."""

import json
import os
from contextlib import contextmanager
from threading import Lock
from unittest.mock import patch

import httpx


@contextmanager
def meter(req, base=None):
    usage = {
        "requests": 0,
        "reserved": 0,
        "input": 0,
        "output": 0,
        "unknown": 0,
        "errors": 0,
        "blocked": False,
    }
    send = httpx.Client.send
    lock = Lock()

    def wrapped(client, request, **kwargs):
        url = (base or os.getenv("LLM_BASE_URL", "")).rstrip("/") + "/chat/completions"
        if str(request.url) != url:
            if str(request.url).rstrip("/") == url:
                raise RuntimeError("unexpected API URL")
            if request.url.path.endswith(("/chat/completions", "/responses")):
                usage["blocked"] = True
                raise RuntimeError("unsupported model endpoint")
            return send(client, request, **kwargs)
        data = json.loads(request.content)
        cap = req["output_limit"]
        reserve = len(request.content) + 1024 + cap
        with lock:
            if (
                usage["requests"] >= req["calls"]
                or usage["reserved"] + reserve > req["tokens"]
            ):
                usage["blocked"] = True
                raise RuntimeError("budget")
            usage["requests"] += 1
            usage["reserved"] += reserve
        data["max_tokens"] = cap
        if data.get("stream"):
            data["stream_options"] = {"include_usage": True}
        headers = dict(request.headers)
        headers.pop("content-length", None)
        new = httpx.Request(
            request.method,
            request.url,
            headers=headers,
            json=data,
            extensions=request.extensions,
        )
        try:
            response = send(client, new, **kwargs)
            response.read()
            if response.is_error:
                usage["errors"] += 1
            events = (
                [
                    json.loads(x[6:])
                    for x in response.text.splitlines()
                    if x.startswith("data: ") and "[DONE]" not in x
                ]
                if data.get("stream")
                else [response.json()]
            )
            count = next((v["usage"] for v in events if v.get("usage")), None)
            if count:
                usage["input"] += count["prompt_tokens"]
                usage["output"] += count["completion_tokens"]
            else:
                usage["unknown"] += 1
            return response
        except Exception:
            usage["errors"] += 1
            raise

    with patch.object(httpx.Client, "send", wrapped):
        yield usage
