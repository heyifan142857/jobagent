"""
Web page fetcher — retrieves a URL and extracts clean, readable text content.

Uses httpx for HTTP requests and BeautifulSoup for HTML parsing. Strips
non-content elements (script, style, nav, footer, header) and returns the
remaining text for the agent (LLM) to analyze. This is intentionally a
general-purpose tool — the agent is responsible for interpreting the text,
not this module.

When ``WEB_FETCH_JS_RENDER_ENABLED`` is true, JavaScript-rendered SPAs are
handled transparently: if the static fetch yields no text, a clear SPA shell,
or an error, the page is re-fetched through headless Chromium (Playwright) and
the rendered HTML is parsed the same way.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from .config import Settings, get_settings

logger = logging.getLogger(__name__)

# Tags to completely remove before text extraction
_STRIP_TAGS = {"script", "style", "nav", "footer", "header", "noscript", "iframe", "svg"}

# Tags whose text content is unlikely to be main content
# These are matched as *exact* class names (not substrings) to avoid false
# positives with CSS frameworks like TDesign (t-nav, t-menu, t-header, …).
_SKIP_CLASS_EXACT = {
    "sidebar", "side-bar", "nav", "menu", "footer", "header",
    "banner", "advertisement", "popup", "modal", "cookie",
    "comment", "related-posts", "recommend",
}

# Class-name *prefixes* that indicate non-content (e.g. "ad-" matches "ad-banner").
_SKIP_CLASS_PREFIXES = ("ad-",)


# ── SSRF protection ────────────────────────────────────────────────────
from .ssrf_guard import check_ssrf as _is_ssrf_target  # noqa: E402


def _class_matches_skip(v: str | list[str]) -> bool:
    """Return *True* when *any* class name matches a skip pattern.

    Matching is **exact** (after splitting compound class strings) so that
    framework classes like ``t-nav`` or ``t-header`` are NOT stripped.
    Prefix patterns (e.g. ``ad-``) are also checked.
    """
    if isinstance(v, list):
        classes: list[str] = v
    else:
        classes = str(v).split()
    for c in classes:
        if c in _SKIP_CLASS_EXACT:
            return True
        if c.startswith(_SKIP_CLASS_PREFIXES):
            return True
    return False


def _id_matches_skip(v: str) -> bool:
    """Return *True* when the element id suggests non-content."""
    parts = set(v.lower().replace("-", " ").replace("_", " ").split())
    return bool(parts & _SKIP_CLASS_EXACT)


def _extract_text_from_html(
    html: str,
    url: str,
    status_code: int,
    settings: Settings,
) -> dict[str, Any]:
    """Parse HTML with BeautifulSoup and return the standard result dict.

    This is a pure function of the HTML string — it does no I/O.
    Extracted from ``fetch_webpage`` so that both the static and JS-render
    paths share identical parsing logic.
    """
    max_length = int(settings.web_fetch_max_content_length)

    soup = BeautifulSoup(html, "lxml")

    # Extract title
    title = ""
    if soup.title and soup.title.string:
        title = soup.title.string.strip()

    # Remove unwanted elements
    for tag in _STRIP_TAGS:
        for el in soup.find_all(tag):
            el.decompose()

    # Remove elements whose class/id suggest non-content
    for el in soup.find_all(
        class_=lambda v: _class_matches_skip(v) if v else False
    ):
        el.decompose()
    for el in soup.find_all(id=lambda v: v and _id_matches_skip(str(v))):
        el.decompose()

    # Prefer <main> or <article>, fall back to <body>
    content_el = (
        soup.find("main")
        or soup.find("article")
        or soup.find("div", class_="content")
        or soup.find("body")
    )

    if content_el:
        text = content_el.get_text(separator="\n", strip=True)
    else:
        text = soup.get_text(separator="\n", strip=True)

    # Normalize whitespace
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    text = "\n".join(lines)

    # Truncate if needed
    if len(text) > max_length:
        text = text[:max_length] + f"\n\n[... 内容过长，已截断，原文共 {len(text)} 字符 ...]"

    return {
        "url": url,
        "title": title,
        "text": text,
        "status_code": status_code,
        "content_length": len(text),
    }


def _looks_like_js_shell(html: str, extracted_text: str, settings: Settings) -> bool:
    """Return True when static HTML looks like a client-rendered app shell."""
    if len(extracted_text) >= int(settings.web_fetch_js_render_min_content_length):
        return False

    soup = BeautifulSoup(html, "lxml")
    body = soup.find("body")
    if body is None:
        return False

    script_count = len(body.find_all("script"))
    if script_count == 0:
        return False

    def _is_app_shell_id(value: str | None) -> bool:
        return bool(value) and str(value).lower() in {"app", "root", "__next", "___gatsby"}

    app_shell = body.find(id=_is_app_shell_id)
    if app_shell is not None and not app_shell.get_text(separator="", strip=True):
        return True

    body_text = body.get_text(separator="\n", strip=True)
    return not body_text and script_count >= 2


def _should_attempt_js_render(result: dict[str, Any], settings: Settings) -> bool:
    """Return *True* when the static fetch result suggests a JS-only page.

    Triggers when:
    - The feature is enabled in settings, AND
    - The static fetch returned an error, extracted no text, or the original
      HTML looked like a client-rendered SPA shell.
    """
    if not settings.web_fetch_js_render_enabled:
        return False
    if result.get("non_html") or result.get("http_status_error"):
        return False
    if result.get("error"):
        return True
    content_length = result.get("content_length", 0)
    return content_length == 0 or bool(result.get("static_js_shell"))


def fetch_webpage(
    url: str,
    *,
    timeout: float | None = None,
    _settings: Settings | None = None,
) -> dict[str, Any]:
    """Fetch a URL and return cleaned text content.

    When ``WEB_FETCH_JS_RENDER_ENABLED`` is *True* and the static fetch
    returns too little content (or an error), the function transparently
    falls back to headless Chromium (Playwright) to render JavaScript and
    re-parses the rendered HTML.

    Returns a dict with:
        url:              the original URL
        title:            page <title> text
        text:             cleaned body text (whitespace-normalized)
        status_code:      HTTP status code
        content_length:   character count of the extracted text
        render_method:    ``"static"`` or ``"js_fallback"``
        error:            present only on failure
        js_render_error:  present when JS fallback was attempted but failed
        js_render_skipped: present when JS fallback would help but is disabled

    The extracted text is intentionally plain — the agent (LLM) is expected
    to interpret it, extract structured information, and present it to the user.
    """
    settings = _settings or get_settings()
    timeout_val = timeout if timeout is not None else float(settings.web_fetch_timeout_seconds)
    user_agent = str(settings.web_fetch_user_agent)

    # 显式代理 > 系统代理
    proxy = (settings.web_fetch_proxy or "").strip() or None
    trust_env = proxy is None

    # Basic URL sanity check
    url = (url or "").strip()
    if not url:
        return {
            "url": "",
            "title": "",
            "text": "",
            "status_code": 0,
            "content_length": 0,
            "render_method": "static",
            "error": "未提供 URL。",
        }
    if not (url.startswith("http://") or url.startswith("https://")):
        url = "https://" + url

    # SSRF protection: reject URLs that resolve to private / reserved IPs
    ssrf_error = _is_ssrf_target(url)
    if ssrf_error:
        logger.warning("web_fetch.ssrf_blocked url=%s", url)
        return {
            "url": url,
            "title": "",
            "text": "",
            "status_code": 0,
            "content_length": 0,
            "render_method": "static",
            "error": ssrf_error,
        }

    # ── static fetch (httpx + BeautifulSoup) ────────────────────────────
    result: dict[str, Any]

    try:
        headers = {
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.5",
        }
        client_kwargs: dict[str, Any] = {
            "timeout": timeout_val,
            "follow_redirects": True,
            "trust_env": trust_env,
        }
        if proxy:
            client_kwargs["proxy"] = proxy

        with httpx.Client(**client_kwargs) as client:
            r = client.get(url, headers=headers)
            status_code = r.status_code
            r.raise_for_status()

        content_type = r.headers.get("content-type", "")
        if "text/html" not in content_type and "application/xhtml" not in content_type:
            result = {
                "url": url,
                "title": "",
                "text": f"[非 HTML 内容，Content-Type: {content_type}]",
                "status_code": status_code,
                "content_length": 0,
                "render_method": "static",
                "non_html": True,
                "warning": f"返回的不是 HTML 页面（Content-Type: {content_type}），无法提取文本。",
            }
        else:
            result = _extract_text_from_html(r.text, url, status_code, settings)
            result["render_method"] = "static"
            result["static_js_shell"] = _looks_like_js_shell(str(r.text), str(result.get("text") or ""), settings)
            logger.info(
                "web_fetch.success url=%s status=%s title=%s extracted_chars=%s",
                url, status_code, result["title"][:100] if result["title"] else "", result["content_length"],
            )

    except httpx.TimeoutException:
        logger.warning("web_fetch.timeout url=%s timeout=%s", url, timeout_val)
        result = {
            "url": url,
            "title": "",
            "text": "",
            "status_code": 0,
            "content_length": 0,
            "render_method": "static",
            "error": f"请求超时（{timeout_val} 秒）。目标网站响应过慢，请稍后重试。",
        }
    except httpx.HTTPStatusError as exc:
        logger.warning("web_fetch.http_error url=%s status=%s", url, exc.response.status_code)
        result = {
            "url": url,
            "title": "",
            "text": "",
            "status_code": exc.response.status_code,
            "content_length": 0,
            "render_method": "static",
            "http_status_error": True,
            "error": f"HTTP {exc.response.status_code}：无法访问该页面。",
        }
    except httpx.RequestError as exc:
        logger.warning("web_fetch.request_error url=%s error=%s", url, exc)
        result = {
            "url": url,
            "title": "",
            "text": "",
            "status_code": 0,
            "content_length": 0,
            "render_method": "static",
            "error": f"网络请求失败：{exc!s}。请检查 URL 是否有效。",
        }
    except Exception as exc:
        logger.exception("web_fetch.unexpected_error url=%s", url)
        result = {
            "url": url,
            "title": "",
            "text": "",
            "status_code": 0,
            "content_length": 0,
            "render_method": "static",
            "error": f"网页抓取异常：{exc!s}",
        }

    if (
        not settings.web_fetch_js_render_enabled
        and not result.get("non_html")
        and not result.get("error")
        and (result.get("content_length", 0) == 0 or result.get("static_js_shell"))
    ):
        result["js_render_skipped"] = "静态抓取未提取到正文，且 JavaScript 渲染未启用。"

    # ── JS render fallback (Playwright headless Chromium) ───────────────
    if _should_attempt_js_render(result, settings):
        result["js_render_attempted"] = True
        try:
            from .js_render import render_page_with_js

            rendered_html = render_page_with_js(
                url,
                timeout=float(settings.web_fetch_js_render_timeout_seconds),
                proxy=proxy,
                user_agent=user_agent,
                headless=bool(settings.web_fetch_js_render_headless),
            )
            result = _extract_text_from_html(rendered_html, url, 200, settings)
            result["render_method"] = "js_fallback"
            result["js_render_attempted"] = True
            if result.get("content_length", 0) == 0:
                result["warning"] = "浏览器渲染后仍未提取到正文内容。"
            logger.info(
                "web_fetch.js_fallback.success url=%s chars=%s title=%s",
                url, result["content_length"], result["title"][:100] if result["title"] else "",
            )
        except ImportError:
            logger.warning("web_fetch.js_fallback.playwright_not_installed url=%s", url)
            result["js_render_error"] = (
                "Playwright 未安装，无法渲染 JavaScript 页面。"
                "请在虚拟环境中运行：python -m playwright install chromium"
            )
        except Exception as exc:
            logger.warning("web_fetch.js_fallback.failed url=%s error=%s", url, exc)
            result["js_render_error"] = str(exc)

    return result
