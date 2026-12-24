"""Unit tests for js_render module (mock Playwright, no real browser)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

import pytest

from app.js_render import render_page_with_js

pytestmark = pytest.mark.usefixtures("public_test_dns")


# ---------------------------------------------------------------------------
# Fake Playwright objects
# ---------------------------------------------------------------------------


class FakePage:
    """Simulates a Playwright Page."""

    def __init__(self, html: str = "<html><body><p>rendered</p></body></html>") -> None:
        self._html = html

    def goto(self, url: str, wait_until: str = "networkidle", timeout: int = 25000) -> None:
        return None

    def content(self) -> str:
        return self._html


class FakeTimeoutPage(FakePage):
    """Simulates a page where networkidle times out but content() still works."""

    def goto(self, url: str, wait_until: str = "networkidle", timeout: int = 25000) -> None:
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        raise PlaywrightTimeout("Timeout")


class FakeBrowser:
    """Simulates a Playwright Browser."""

    def __init__(self, page: FakePage) -> None:
        self._page = page
        self.launch_kwargs: dict | None = None
        self.closed = False

    def new_page(self, **kwargs) -> FakePage:
        return self._page

    def close(self) -> None:
        self.closed = True


class FakePlaywrightContext:
    """Fake sync_playwright context manager."""

    def __init__(self, browser: FakeBrowser) -> None:
        self._browser = browser

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None

    @property
    def chromium(self):
        """Return a chromium launcher object."""
        _browser = self._browser

        class ChromiumLauncher:
            @staticmethod
            def launch(**kwargs) -> FakeBrowser:
                _browser.launch_kwargs = kwargs
                return _browser

        return ChromiumLauncher()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_render_returns_html(monkeypatch: pytest.MonkeyPatch) -> None:
    """Successful render returns the page HTML."""
    fake_page = FakePage("<html><body><p>Hello from JS</p></body></html>")
    fake_browser = FakeBrowser(fake_page)
    fake_pw = FakePlaywrightContext(fake_browser)

    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: fake_pw,
    )

    html = render_page_with_js("https://example.com")
    assert "Hello from JS" in html
    assert fake_browser.launch_kwargs is not None
    assert fake_browser.launch_kwargs["headless"] is True
    assert fake_browser.closed is True


def test_render_returns_partial_content_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """When networkidle times out, still return whatever content loaded so far."""
    fake_page = FakeTimeoutPage("<html><body><p>partial</p></body></html>")
    fake_browser = FakeBrowser(fake_page)
    fake_pw = FakePlaywrightContext(fake_browser)

    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: fake_pw,
    )

    html = render_page_with_js("https://slow.example.com")
    assert "partial" in html
    assert fake_browser.closed is True


def test_render_passes_proxy_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Proxy URL is forwarded to browser launch kwargs."""
    fake_page = FakePage()
    fake_browser = FakeBrowser(fake_page)
    fake_pw = FakePlaywrightContext(fake_browser)

    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: fake_pw,
    )

    render_page_with_js("https://example.com", proxy="http://127.0.0.1:7897")
    assert fake_browser.launch_kwargs is not None
    assert fake_browser.launch_kwargs.get("proxy") == {"server": "http://127.0.0.1:7897"}


def test_render_passes_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    """User-Agent is passed to new_page()."""
    fake_page = FakePage()
    fake_browser = FakeBrowser(fake_page)
    fake_pw = FakePlaywrightContext(fake_browser)

    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: fake_pw,
    )

    # Patch new_page on the browser to capture kwargs
    captured: list = []

    def _capturing_new_page(**kwargs):
        captured.append(kwargs)
        return fake_page

    fake_browser.new_page = _capturing_new_page  # type: ignore[method-assign]

    render_page_with_js("https://example.com", user_agent="JobAgent/1.0 Test")
    assert len(captured) == 1
    assert captured[0].get("user_agent") == "JobAgent/1.0 Test"


def test_render_headless_can_be_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """headless=False should be forwarded to browser launch."""
    fake_page = FakePage()
    fake_browser = FakeBrowser(fake_page)
    fake_pw = FakePlaywrightContext(fake_browser)

    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: fake_pw,
    )

    render_page_with_js("https://example.com", headless=False)
    assert fake_browser.launch_kwargs is not None
    assert fake_browser.launch_kwargs["headless"] is False


def test_render_no_proxy_no_proxy_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """When proxy is None, no proxy key should be in launch kwargs."""
    fake_page = FakePage()
    fake_browser = FakeBrowser(fake_page)
    fake_pw = FakePlaywrightContext(fake_browser)

    monkeypatch.setattr(
        "playwright.sync_api.sync_playwright",
        lambda: fake_pw,
    )

    render_page_with_js("https://example.com", proxy=None)
    assert fake_browser.launch_kwargs is not None
    assert "proxy" not in fake_browser.launch_kwargs
