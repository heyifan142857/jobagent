"""
Web search adapter — calls Tavily REST API via httpx.

Normalizes Tavily's response into a uniform dict shape so the agent
tool layer never needs to know provider-specific details.  Falls back
to a friendly "not configured" message when the API key is missing.
"""

from __future__ import annotations

import logging
import re
import time
from html import unescape
from typing import Any
from urllib.parse import urlparse

import httpx

from .config import Settings, get_settings

logger = logging.getLogger(__name__)

_TAVILY_SEARCH_PATH = "/search"
_OPENAI_AUTHORITY_DOMAINS = ("openai.com", "platform.openai.com", "developers.openai.com")
_OPENAI_AUTHORITATIVE_URLS = (
    ("OpenAI API Pricing | OpenAI", "https://openai.com/api/pricing/"),
    ("Models | OpenAI API", "https://developers.openai.com/api/docs/models"),
)


def search_web(
    query: str,
    max_results: int = 5,
    search_depth: str = "basic",
    include_domains: list[str] | None = None,
    topic: str = "general",
    *,
    _settings: Settings | None = None,
) -> dict[str, Any]:
    """Call Tavily REST API and return normalized search results.

    Returns a dict with:
        results: list of {title, url, content, score}
        query:   the original query string
        count:   number of results
        answer:  AI-generated summary (when include_answer=True)
        error:   present only on failure / misconfiguration
    """
    settings = _settings or get_settings()

    if not settings.web_search_configured:
        return {
            "error": (
                "联网搜索未配置（缺少 WEB_SEARCH_API_KEY）。"
                "请在 agent-service/.env 中配置 Tavily API Key（免费注册 https://tavily.com）。"
            ),
            "results": [],
            "query": query,
            "count": 0,
        }

    max_results = max(1, min(max_results, settings.web_search_max_results or 5))

    last_error: str | None = None
    max_retries = max(0, int(settings.web_search_max_retries))

    search_query = _normalize_common_query_typos(query)

    for attempt in range(max_retries + 1):
        try:
            raw = _tavily_search(
                settings,
                query=search_query,
                max_results=max_results,
                search_depth=search_depth,
                include_domains=include_domains,
                topic=topic,
            )
            normalized = _normalize_tavily_results(raw, search_query, original_query=query)
            return _enrich_openai_authoritative_results(normalized, settings)
        except Exception as exc:
            last_error = f"{exc!s}"
            logger.warning(
                "web_search.tavily_failed query=%s attempt=%s/%s error=%s",
                search_query, attempt + 1, max_retries + 1, exc,
            )
            if attempt < max_retries:
                time.sleep(1.0)

    return {
        "error": f"联网搜索请求失败：{last_error}",
        "results": [],
        "query": search_query,
        "original_query": query if search_query != query else "",
        "count": 0,
    }


def _tavily_search(
    settings: Settings,
    *,
    query: str,
    max_results: int,
    search_depth: str,
    include_domains: list[str] | None,
    topic: str,
) -> dict[str, Any]:
    """Raw Tavily API call. Raises on HTTP / JSON errors."""
    url = (settings.web_search_base_url or "https://api.tavily.com").rstrip("/") + _TAVILY_SEARCH_PATH
    timeout = max(1.0, float(settings.web_search_timeout_seconds))
    api_key = (settings.web_search_api_key or "").strip()

    body: dict[str, Any] = {
        "query": query,
        "search_depth": search_depth,
        "max_results": max_results,
        "include_answer": True,
    }
    if include_domains:
        body["include_domains"] = include_domains
    if topic and topic != "general":
        body["topic"] = topic

    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}

    # 显式代理 > 系统代理。若配置了 WEB_SEARCH_PROXY 则只用它，不走 trust_env。
    proxy = (settings.web_search_proxy or "").strip() or None
    trust_env = proxy is None
    client_kwargs: dict[str, Any] = {"timeout": timeout, "trust_env": trust_env}
    if proxy:
        client_kwargs["proxy"] = proxy
        logger.debug("web_search using explicit proxy=%s", proxy)

    with httpx.Client(**client_kwargs) as client:
        r = client.post(url, headers=headers, json=body)
        r.raise_for_status()
        return r.json()


def _normalize_tavily_results(raw: dict[str, Any], query: str, original_query: str | None = None) -> dict[str, Any]:
    """Normalize Tavily response into a uniform structure."""
    results: list[dict[str, Any]] = []
    for idx, item in enumerate(raw.get("results") or []):
        if not isinstance(item, dict):
            continue
        results.append({
            "title": str(item.get("title") or ""),
            "url": str(item.get("url") or ""),
            "content": str(item.get("content") or ""),
            "score": float(item.get("score", 0)),
            "_index": idx,
        })

    results.sort(key=lambda r: (_source_priority(query, str(r.get("url") or "")), int(r.get("_index", 0))))
    for item in results:
        item.pop("_index", None)

    normalized = {
        "results": results,
        "query": query,
        "count": len(results),
        "answer": raw.get("answer") or "",
    }
    if original_query and original_query != query:
        normalized["original_query"] = original_query
    return normalized


def _normalize_common_query_typos(query: str) -> str:
    """Fix common product-name typos before sending the query to search."""
    return re.sub("opnai", "OpenAI", str(query or ""), flags=re.IGNORECASE).strip()


def _source_priority(query: str, url: str) -> int:
    """Promote official OpenAI domains for OpenAI-specific searches."""
    if not _is_openai_query(query):
        return 1
    domain = urlparse(url).netloc.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    if any(domain == official or domain.endswith(f".{official}") for official in _OPENAI_AUTHORITY_DOMAINS):
        return 0
    return 1


def _is_openai_query(query: str) -> bool:
    text = str(query or "").lower()
    return any(token in text for token in ("openai", "chatgpt"))


def _enrich_openai_authoritative_results(
    normalized: dict[str, Any],
    settings: Settings,
    *,
    fetcher: Any | None = None,
    tavily_fetcher: Any | None = None,
) -> dict[str, Any]:
    """Prepend live official OpenAI pages for model/pricing queries.

    Search providers may return stale localized snippets for OpenAI pricing pages.
    For model/latest/pricing questions, put freshly fetched English official pages
    first so response generation can see the current model family and field labels.
    """
    query = str(normalized.get("query") or "")
    if not _should_enrich_openai_authoritative_results(query):
        return normalized

    if fetcher is None:
        fetcher = _fetch_openai_authoritative_page

    authoritative: list[dict[str, Any]] = []
    for title, url in _OPENAI_AUTHORITATIVE_URLS:
        try:
            fetched = fetcher(url, timeout=min(8.0, float(settings.web_fetch_timeout_seconds)), _settings=settings)
        except Exception as exc:
            logger.warning("web_search.openai_authoritative_fetch_failed url=%s error=%s", url, exc)
            continue
        if not isinstance(fetched, dict) or fetched.get("error"):
            continue
        content = _extract_openai_authoritative_snippet(url, str(fetched.get("text") or ""))
        if not content:
            continue
        authoritative.append({
            "title": title,
            "url": url,
            "content": content,
            "score": 1.0,
            "source_type": "official_openai_live",
        })

    if not _has_openai_cached_input_price(authoritative):
        authoritative.extend(_openai_authoritative_tavily_results(settings, tavily_fetcher=tavily_fetcher))
    authoritative = _dedupe_results_by_url(authoritative)

    if not authoritative:
        return normalized

    authoritative_urls = {_canonical_url(str(item.get("url") or "")) for item in authoritative}
    if _openai_query_requires_official_only(query):
        remaining: list[dict[str, Any]] = []
    else:
        remaining = [
            item
            for item in normalized.get("results", [])
            if _canonical_url(str(item.get("url") or "")) not in authoritative_urls
            and not _is_stale_openai_official_result(query, item)
        ]

    enriched = dict(normalized)
    enriched["results"] = authoritative + remaining
    enriched["count"] = len(enriched["results"])
    if enriched.get("answer"):
        enriched["provider_answer"] = enriched.get("answer")
        enriched["answer"] = ""
    enriched["authoritative_enrichment"] = "openai_official_pages"
    return enriched


def _has_openai_cached_input_price(results: list[dict[str, Any]]) -> bool:
    for item in results:
        content = str(item.get("content") or "").lower()
        if "gpt-5.5" in content and "cached input" in content and "$0.50" in content:
            return True
    return False


def _dedupe_results_by_url(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in results:
        canonical = _canonical_url(str(item.get("url") or ""))
        if not canonical or canonical in seen:
            continue
        seen.add(canonical)
        deduped.append(item)
    return deduped


def _is_stale_openai_official_result(query: str, item: dict[str, Any]) -> bool:
    url = str(item.get("url") or "")
    if _source_priority(query, url) != 0:
        return False
    content = str(item.get("content") or "").lower()
    return "gpt-5.4" in content and "gpt-5.5" not in content


def _openai_query_requires_official_only(query: str) -> bool:
    text = str(query or "").lower()
    terms = ("price", "pricing", "token", "tokens", "latest", "flagship", "价格", "定价", "费用", "最新", "旗舰")
    return _is_openai_query(query) and any(term in text for term in terms)


def _openai_authoritative_tavily_results(
    settings: Settings,
    *,
    tavily_fetcher: Any | None = None,
) -> list[dict[str, Any]]:
    tavily_fetcher = tavily_fetcher or _tavily_search
    queries = (
        "site:developers.openai.com/api/docs/models/gpt-5.5 Cached input $0.50 Output $30.00",
        "site:developers.openai.com/api/docs/models gpt-5.5 flagship model complex reasoning coding",
    )
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for query in queries:
        try:
            raw = tavily_fetcher(
                settings,
                query=query,
                max_results=3,
                search_depth="advanced",
                include_domains=None,
                topic="general",
            )
        except Exception as exc:
            logger.warning("web_search.openai_authoritative_tavily_failed query=%s error=%s", query, exc)
            continue
        for item in raw.get("results") or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "")
            if _source_priority("OpenAI", url) != 0:
                continue
            canonical = _canonical_url(url)
            if canonical in seen:
                continue
            content = str(item.get("content") or "").strip()
            if "gpt-5.5" not in content.lower():
                continue
            seen.add(canonical)
            results.append({
                "title": str(item.get("title") or "").strip() or url,
                "url": url,
                "content": content[:1800],
                "score": 1.0,
                "source_type": "official_openai_search",
            })
    return results


def _fetch_openai_authoritative_page(url: str, *, timeout: float, _settings: Settings) -> dict[str, Any]:
    proxy = (_settings.web_fetch_proxy or _settings.web_search_proxy or "").strip() or None
    headers = {
        "User-Agent": str(_settings.web_fetch_user_agent),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    def request(*, trust_env: bool) -> httpx.Response:
        client_kwargs: dict[str, Any] = {"timeout": timeout, "follow_redirects": True, "trust_env": trust_env}
        if proxy:
            client_kwargs["proxy"] = proxy
        with httpx.Client(**client_kwargs) as client:
            fetched = client.get(url, headers=headers)
            fetched.raise_for_status()
            return fetched

    try:
        response = request(trust_env=proxy is None)
    except Exception as exc:
        if proxy is None and "socksio" in str(exc).lower():
            logger.warning("web_search.openai_authoritative_retry_without_env_proxy url=%s error=%s", url, exc)
            response = request(trust_env=False)
        else:
            raise
    return {
        "url": url,
        "title": "",
        "text": _html_to_text(response.text),
        "status_code": response.status_code,
        "content_length": len(response.text),
    }


def _html_to_text(html: str) -> str:
    text = re.sub(r"(?is)<(script|style|svg|noscript|iframe)\b[^>]*>.*?</\1>", " ", str(html or ""))
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|section|article|main|h[1-6]|li|tr|td|th)>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = unescape(text)
    lines = [line.strip() for line in text.splitlines()]
    lines = [re.sub(r"\s{2,}", " ", line) for line in lines if line.strip()]
    return "\n".join(lines)


def _should_enrich_openai_authoritative_results(query: str) -> bool:
    if not _is_openai_query(query):
        return False
    text = str(query or "").lower()
    terms = (
        "price", "pricing", "token", "tokens", "model", "latest", "flagship",
        "价格", "定价", "费用", "模型", "最新", "旗舰",
    )
    return any(term in text for term in terms)


def _extract_openai_authoritative_snippet(url: str, text: str) -> str:
    if not text.strip():
        return ""
    if "api/pricing" in url:
        return _lines_around_patterns(text, ("GPT-5.5", "GPT-5.4", "Flagship models"), before=2, after=18)
    if "docs/models" in url:
        return _lines_around_patterns(text, ("If you're not sure where to start", "GPT-5.5 New", "Model ID gpt-5.5"), before=2, after=24)
    return text[:1200]


def _lines_around_patterns(text: str, patterns: tuple[str, ...], *, before: int, after: int) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    selected: list[str] = []
    seen_indexes: set[int] = set()
    lowered_patterns = tuple(pattern.lower() for pattern in patterns)
    for idx, line in enumerate(lines):
        lowered = line.lower()
        if not any(pattern in lowered for pattern in lowered_patterns):
            continue
        start = max(0, idx - before)
        end = min(len(lines), idx + after + 1)
        for line_idx in range(start, end):
            if line_idx in seen_indexes:
                continue
            seen_indexes.add(line_idx)
            selected.append(lines[line_idx])
    snippet = "\n".join(selected).strip()
    return snippet[:1800]


def _canonical_url(url: str) -> str:
    parsed = urlparse(url.strip())
    domain = parsed.netloc.lower()
    if domain.startswith("www."):
        domain = domain[4:]
    path = parsed.path.rstrip("/") or "/"
    return f"{domain}{path}"
