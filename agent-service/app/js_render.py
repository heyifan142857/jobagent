"""
JavaScript page renderer — renders pages with Playwright (headless Chromium)
to capture content from SPAs that load dynamically via JavaScript.

This module is intentionally separate from web_fetch.py so that Playwright is
only imported when the JS render fallback is actually triggered.  Users who
never enable JS rendering pay zero import cost.
"""

from __future__ import annotations

import logging
from typing import Any

from .ssrf_guard import check_ssrf as _validate_url_safe

logger = logging.getLogger(__name__)


def render_page_with_js(
    url: str,
    *,
    timeout: float = 25.0,
    proxy: str | None = None,
    user_agent: str | None = None,
    headless: bool = True,
) -> str:
    """Render a URL with headless Chromium and return the full HTML.

    Parameters
    ----------
    url:
        Target URL (must include scheme).
    timeout:
        Seconds to wait for ``networkidle``.  If the timeout fires the
        already-loaded content is returned rather than raising.
    proxy:
        Optional proxy URL string (e.g. ``http://127.0.0.1:7897``).
    user_agent:
        Custom User-Agent header.  When *None* Playwright's default is used.
    headless:
        Whether to run Chromium in headless mode.

    Returns
    -------
    str
        Rendered HTML content as a string.

    Raises
    ------
    ImportError
        If the ``playwright`` package is not installed.
    RuntimeError
        If the browser cannot be launched (e.g. missing system dependencies).
    """
    from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

    launch_kwargs: dict[str, Any] = {"headless": headless}
    if proxy:
        launch_kwargs["proxy"] = {"server": proxy}

    # SSRF protection — reject private / reserved addresses before launching the browser
    error = _validate_url_safe(url)
    if error:
        logger.warning("js_render.ssrf_blocked url=%s", url)
        raise RuntimeError(error)

    logger.info(
        "js_render.start url=%s timeout=%s proxy=%s headless=%s",
        url, timeout, bool(proxy), headless,
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(**launch_kwargs)
        try:
            page_kwargs: dict[str, Any] = {}
            if user_agent:
                page_kwargs["user_agent"] = user_agent
            page = browser.new_page(**page_kwargs)
            try:
                page.goto(url, wait_until="networkidle", timeout=int(timeout * 1000))
            except PlaywrightTimeout:
                logger.warning(
                    "js_render.networkidle_timeout url=%s timeout=%s — using partial content",
                    url, timeout,
                )
            html = page.content()
            logger.info(
                "js_render.success url=%s html_chars=%s",
                url, len(html),
            )
            return html
        finally:
            browser.close()
