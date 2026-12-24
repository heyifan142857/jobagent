"""web_fetch 模块单元测试（网络请求通过 mock，不发起真实 HTTP 请求）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

import json

import pytest

from app.config import Settings
from app.web_fetch import fetch_webpage

pytestmark = pytest.mark.usefixtures("public_test_dns")


@pytest.fixture
def offline_get(monkeypatch):
    import httpx

    requested = []

    def fail_request(self, url, **kwargs):
        requested.append(url)
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.Client, "get", fail_request)
    return requested


def test_private_dns_result_blocks_fetch(offline_get, monkeypatch):
    from app import ssrf_guard

    monkeypatch.setattr(ssrf_guard.socket, "getaddrinfo",
                        lambda host, port: [(2, 1, 6, "", ("10.0.0.1", 0))])
    result = fetch_webpage("https://example.com", _settings=make_settings())
    assert "拒绝访问内网地址" in result["error"]
    assert offline_get == []


def make_settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


# ---------------------------------------------------------------------------
# HTML → text 解析
# ---------------------------------------------------------------------------

SIMPLE_HTML = """<!DOCTYPE html>
<html>
<head><title>测试页面</title></head>
<body>
    <main>
        <h1>招聘信息</h1>
        <p>后端开发实习生 - 深圳</p>
        <p>要求：Python、Go</p>
    </main>
    <script>console.log('noise')</script>
    <style>.hidden{{display:none}}</style>
    <nav><a href="/">首页</a></nav>
    <footer>© 2025 测试公司</footer>
</body>
</html>
"""


def test_fetch_simple_html_extracts_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """基本的 HTML 文本提取：去除 script/style/nav/footer，保留 main 内容。"""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SIMPLE_HTML

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    s = make_settings()
    result = fetch_webpage("https://example.com/jobs", _settings=s)

    assert result["url"] == "https://example.com/jobs"
    assert result["status_code"] == 200
    assert result["title"] == "测试页面"
    assert result["content_length"] > 0
    # noise tags should be removed
    assert "console.log" not in result["text"]
    assert "display:none" not in result["text"]
    assert "首页" not in result["text"]  # nav removed
    assert "© 2025" not in result["text"]  # footer removed
    # content should be present
    assert "后端开发实习生" in result["text"]
    assert "Python" in result["text"]


def test_fetch_extracts_title(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证页面标题被正确提取。"""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html"}
        text = "<html><head><title>腾讯校园招聘</title></head><body><p>内容</p></body></html>"

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    s = make_settings()
    result = fetch_webpage("https://join.qq.com", _settings=s)
    assert result["title"] == "腾讯校园招聘"


def test_fetch_truncates_long_content(monkeypatch: pytest.MonkeyPatch) -> None:
    """超长内容应被截断，不超过配置的 max_content_length。"""
    import httpx

    long_text = "A" * 5000

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html"}
        text = f"<html><head><title>Long</title></head><body><p>{long_text}</p></body></html>"

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    s = make_settings(web_fetch_max_content_length=200)
    result = fetch_webpage("https://example.com", _settings=s)
    assert result["content_length"] <= 250  # slightly over 200 due to truncation message
    assert "截断" in result["text"] or "内容过长" in result["text"]


# ---------------------------------------------------------------------------
# 错误处理
# ---------------------------------------------------------------------------


def test_fetch_empty_url_returns_error() -> None:
    s = make_settings()
    result = fetch_webpage("", _settings=s)
    assert result["error"] is not None
    assert result["content_length"] == 0


def test_fetch_missing_scheme_adds_https(offline_get) -> None:
    s = make_settings(WEB_FETCH_JS_RENDER_ENABLED=False)
    result = fetch_webpage("careers.tencent.com", _settings=s)
    assert offline_get == ["https://careers.tencent.com"]
    assert result["url"] == "https://careers.tencent.com"


def test_fetch_http_timeout_returns_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            raise httpx.TimeoutException("timeout")

    monkeypatch.setattr(httpx, "Client", FakeClient)
    s = make_settings(web_fetch_timeout_seconds=1.0)
    result = fetch_webpage("https://slow.example.com", _settings=s)
    assert result["error"] is not None
    assert "超时" in result["error"]


def test_fetch_http_404_returns_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    class FakeResponse:
        status_code = 404
        headers = {"content-type": "text/html"}

        def raise_for_status(self):
            raise httpx.HTTPStatusError("404", request=None, response=self)  # type: ignore[arg-type]

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    s = make_settings()
    result = fetch_webpage("https://example.com/404", _settings=s)
    assert result["error"] is not None
    assert "404" in result["error"]


def test_fetch_non_html_content_type_returns_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "application/pdf"}

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    s = make_settings()
    result = fetch_webpage("https://example.com/doc.pdf", _settings=s)
    assert result.get("warning") is not None
    assert "pdf" in result["warning"] or "非 HTML" in result["warning"]


# ---------------------------------------------------------------------------
# job identity 集成
# ---------------------------------------------------------------------------


def test_fetch_result_includes_url_in_response(offline_get) -> None:
    """返回结果中必须包含原始 URL，方便 agent 引用来源。"""
    s = make_settings(WEB_FETCH_JS_RENDER_ENABLED=False)
    result = fetch_webpage("https://careers.huawei.com", _settings=s)
    assert offline_get == ["https://careers.huawei.com"]
    assert result["error"]
    assert result["url"] == "https://careers.huawei.com"


# ---------------------------------------------------------------------------
# 工具注册
# ---------------------------------------------------------------------------


def test_fetch_webpage_tool_is_registered() -> None:
    """验证 fetch_webpage 工具已在全局注册表中注册。"""
    from app.agent.registry import get_global_registry

    registry = get_global_registry()
    tool = registry.get("fetch_webpage")
    assert tool is not None
    assert tool.name == "fetch_webpage"
    assert tool.category == "query"
    assert tool.display_name == "网页抓取"


def test_fetch_webpage_schema_has_required_url() -> None:
    """Schema 中 url 为必填字段。"""
    from app.agent.registry import get_global_registry

    registry = get_global_registry()
    tool = registry.get("fetch_webpage")
    assert tool is not None
    assert "url" in tool.parameters.get("properties", {})
    assert "url" in tool.parameters.get("required", [])


# ---------------------------------------------------------------------------
# JS render fallback tests
# ---------------------------------------------------------------------------


SPA_SHELL_HTML = """<!DOCTYPE html>
<html>
<head><title>Tencent Careers</title></head>
<body>
    <div id="root"></div>
    <script src="/static/js/main.js"></script>
</body>
</html>
"""

RICH_PAGE_HTML = """<!DOCTYPE html>
<html>
<head><title>Tencent Campus Recruitment</title></head>
<body>
    <main>
        <h1>2026 腾讯校园招聘</h1>
        <p>后端开发实习生 - 深圳</p>
        <p>要求：Python、Go、熟悉分布式系统</p>
        <p>前端开发实习生 - 北京</p>
        <p>要求：React、TypeScript、Vue</p>
    </main>
</body>
</html>
"""


def test_fetch_static_result_has_render_method(monkeypatch: pytest.MonkeyPatch) -> None:
    """Static fetch result should include render_method: 'static'."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SIMPLE_HTML

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    s = make_settings()
    result = fetch_webpage("https://example.com/jobs", _settings=s)
    assert result.get("render_method") == "static"
    assert "js_render_error" not in result


def test_fetch_js_fallback_when_content_too_short(monkeypatch: pytest.MonkeyPatch) -> None:
    """When static fetch returns an SPA shell, JS render fallback is triggered."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SPA_SHELL_HTML

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    # Mock the JS render to return rich content
    def fake_render_page_with_js(url, **kwargs):
        return RICH_PAGE_HTML

    monkeypatch.setattr(
        "app.js_render.render_page_with_js",
        fake_render_page_with_js,
    )

    s = make_settings(
        web_fetch_js_render_enabled=True,
        web_fetch_js_render_min_content_length=500,
    )
    result = fetch_webpage("https://join.qq.com/jobs", _settings=s)

    assert result["render_method"] == "js_fallback"
    # RICH_PAGE_HTML yields ~82 chars — well above the 0 chars from the SPA shell
    assert result["content_length"] > 50
    assert "后端开发实习生" in result["text"]
    assert "Tencent Campus Recruitment" in result["title"]


def test_fetch_js_fallback_is_enabled_by_default_for_spa_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default settings should render obvious SPA shells."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SPA_SHELL_HTML

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr("app.js_render.render_page_with_js", lambda url, **kwargs: RICH_PAGE_HTML)

    result = fetch_webpage("https://join.qq.com/jobs", _settings=make_settings())

    assert result["render_method"] == "js_fallback"
    assert "后端开发实习生" in result["text"]


def test_fetch_skips_js_render_for_short_static_html(monkeypatch: pytest.MonkeyPatch) -> None:
    """Short but already-readable HTML should not launch a browser."""
    import httpx

    short_html = """<!DOCTYPE html>
<html>
<head><title>短页面</title></head>
<body>
    <main><p>短内容</p></main>
    <script src="/analytics.js"></script>
</body>
</html>
"""

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = short_html

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    js_render_called = []

    def fake_render_page_with_js(url, **kwargs):
        js_render_called.append(url)
        return RICH_PAGE_HTML

    monkeypatch.setattr("app.js_render.render_page_with_js", fake_render_page_with_js)

    s = make_settings(web_fetch_js_render_enabled=True, web_fetch_js_render_min_content_length=500)
    result = fetch_webpage("https://example.com/short", _settings=s)

    assert result["render_method"] == "static"
    assert result["content_length"] < 500
    assert result["text"] == "短内容"
    assert js_render_called == []


def test_fetch_skips_js_render_when_content_sufficient(monkeypatch: pytest.MonkeyPatch) -> None:
    """When static fetch already returns enough content, skip JS render."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SIMPLE_HTML  # enough extractable text to clear the threshold

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    js_render_called = []

    def fake_render_page_with_js(url, **kwargs):
        js_render_called.append(url)
        return RICH_PAGE_HTML

    monkeypatch.setattr(
        "app.js_render.render_page_with_js",
        fake_render_page_with_js,
    )

    s = make_settings(
        web_fetch_js_render_enabled=True,
        web_fetch_js_render_min_content_length=10,
    )
    result = fetch_webpage("https://example.com/jobs", _settings=s)

    assert result["render_method"] == "static"
    assert len(js_render_called) == 0
    assert "后端开发实习生" in result["text"]


def test_fetch_skips_js_render_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """When JS render is disabled, fallback is never attempted even for empty pages."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SPA_SHELL_HTML  # SPA shell, would trigger if enabled

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    js_render_called = []

    def fake_render_page_with_js(url, **kwargs):
        js_render_called.append(url)
        return RICH_PAGE_HTML

    monkeypatch.setattr(
        "app.js_render.render_page_with_js",
        fake_render_page_with_js,
    )

    s = make_settings(web_fetch_js_render_enabled=False)
    result = fetch_webpage("https://join.qq.com/jobs", _settings=s)

    assert result["render_method"] == "static"
    assert len(js_render_called) == 0
    # With SPA shell, content should be minimal
    assert result["content_length"] < 500
    assert "js_render_skipped" in result


def test_fetch_js_render_empty_content_adds_warning(monkeypatch: pytest.MonkeyPatch) -> None:
    """If rendered HTML is still empty, surface a warning for the timeline."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SPA_SHELL_HTML

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    monkeypatch.setattr(
        "app.js_render.render_page_with_js",
        lambda url, **kwargs: "<html><head><title>空页面</title></head><body><div id='app'></div></body></html>",
    )

    result = fetch_webpage("https://join.qq.com/jobs", _settings=make_settings(web_fetch_js_render_enabled=True))

    assert result["render_method"] == "js_fallback"
    assert result["content_length"] == 0
    assert result["warning"] == "浏览器渲染后仍未提取到正文内容。"


def test_fetch_js_render_graceful_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """When JS render raises an exception, the result includes js_render_error."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SPA_SHELL_HTML

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    def fake_render_page_with_js(url, **kwargs):
        raise RuntimeError("Browser crashed")

    monkeypatch.setattr(
        "app.js_render.render_page_with_js",
        fake_render_page_with_js,
    )

    s = make_settings(web_fetch_js_render_enabled=True)
    result = fetch_webpage("https://join.qq.com/jobs", _settings=s)

    # Should still have the static result
    assert result["render_method"] == "static"
    assert result.get("js_render_error") == "Browser crashed"


def test_fetch_js_render_handles_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """When Playwright is not installed, ImportError is caught gracefully."""
    import httpx

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "text/html; charset=utf-8"}
        text = SPA_SHELL_HTML

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)

    # Simulate playwright not installed: mock render_page_with_js to raise ImportError.
    def fake_render_with_import_error(url, **kwargs):
        raise ImportError("No module named 'playwright'")

    monkeypatch.setattr(
        "app.js_render.render_page_with_js",
        fake_render_with_import_error,
    )

    s = make_settings(web_fetch_js_render_enabled=True)
    result = fetch_webpage("https://join.qq.com/jobs", _settings=s)

    assert result["render_method"] == "static"
    assert result.get("js_render_error") is not None
    assert "Playwright" in result["js_render_error"]


def test_fetch_error_with_js_fallback_triggered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Static fetch errors (e.g. timeout) should also trigger JS fallback."""
    import httpx

    class FakeClient:
        def __init__(self, timeout=15.0, follow_redirects=True, **_):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def get(self, url, headers=None):
            raise httpx.TimeoutException("timeout")

    monkeypatch.setattr(httpx, "Client", FakeClient)

    def fake_render_page_with_js(url, **kwargs):
        return RICH_PAGE_HTML

    monkeypatch.setattr(
        "app.js_render.render_page_with_js",
        fake_render_page_with_js,
    )

    s = make_settings(web_fetch_js_render_enabled=True)
    result = fetch_webpage("https://join.qq.com/jobs", _settings=s)

    # JS fallback should have worked despite the httpx timeout
    assert result["render_method"] == "js_fallback"
    assert result["content_length"] > 50
    assert "Tencent Campus Recruitment" in result["title"]


def test_extract_text_from_html_regression() -> None:
    """The refactored _extract_text_from_html produces identical output to the
    old inline logic for the same input."""
    from app.web_fetch import _extract_text_from_html

    s = make_settings()
    result = _extract_text_from_html(SIMPLE_HTML, "https://example.com/jobs", 200, s)

    assert result["url"] == "https://example.com/jobs"
    assert result["status_code"] == 200
    assert result["title"] == "测试页面"
    assert result["content_length"] > 0
    assert "console.log" not in result["text"]
    assert "display:none" not in result["text"]
    assert "首页" not in result["text"]
    assert "© 2025" not in result["text"]
    assert "后端开发实习生" in result["text"]
    assert "Python" in result["text"]
