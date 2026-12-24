import json

import httpx
import pytest

from app import llm, web_search
from app.config import Settings


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("host", ["api.deepseek.com", "api.deepseek.com.example.org"])
def test_chat_request(monkeypatch, enabled, host):
    settings = Settings(_env_file=None, LLM_BASE_URL=f"https://{host}",
                        LLM_MODEL="deepseek-flash", LLM_API_KEY="test",
                        LLM_ENABLE_REASONING=enabled, LLM_MAX_RETRIES=0)
    monkeypatch.setattr(llm, "get_settings", lambda: settings)
    requests = []

    def send(self, request, **kwargs):
        requests.append(request)
        return httpx.Response(200, request=request, json={
            "id": "chatcmpl-test", "object": "chat.completion", "created": 1,
            "model": "deepseek-flash",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "ok"}}],
        })

    monkeypatch.setattr(httpx.Client, "send", send)
    engine = llm.NarrativeEngine()
    assert engine._llm.invoke("hello").content == "ok"
    request, = requests
    assert request.url.path == "/chat/completions"
    body = json.loads(request.content)
    assert body["model"] == "deepseek-flash"
    if host == "api.deepseek.com":
        assert body["thinking"] == {"type": "enabled" if enabled else "disabled"}
        assert "reasoning_effort" not in body
    else:
        assert "thinking" not in body
        assert body.get("reasoning_effort") == ("medium" if enabled else None)


def test_tavily_header(monkeypatch):
    def send(self, request, **kwargs):
        assert str(request.url) == "https://api.tavily.com/search"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert "api_key" not in json.loads(request.content)
        assert b"test-key" not in request.content
        return httpx.Response(200, request=request, json={"results": []})

    monkeypatch.setattr(httpx.Client, "send", send)
    settings = Settings(_env_file=None, WEB_SEARCH_API_KEY="test-key")
    assert web_search._tavily_search(
        settings, query="jobs", max_results=2, search_depth="basic",
        include_domains=None, topic="general",
    ) == {"results": []}
