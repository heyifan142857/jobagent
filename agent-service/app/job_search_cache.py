"""In-memory TTL cache for external/mock job search results."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_entries: dict[str, tuple[float, list[dict[str, Any]], list[str]]] = {}


def _normalize_keyword(keyword: str) -> str:
    return (keyword or "").strip().lower()


def build_search_cache_key(
    *,
    keyword: str,
    limit: int,
    source: str = "zizai",
    recruit_type: int | None = None,
) -> str:
    kw = _normalize_keyword(keyword)
    rt = recruit_type if recruit_type is not None else -1
    return f"{source}|{kw}|{int(limit)}|{rt}"


def get_cached_search(
    key: str,
    *,
    ttl_seconds: float,
) -> tuple[list[dict[str, Any]], list[str]] | None:
    now = time.monotonic()
    with _lock:
        entry = _entries.get(key)
        if not entry:
            return None
        expires_at, jobs, warnings = entry
        if now >= expires_at:
            _entries.pop(key, None)
            return None
        return list(jobs), list(warnings)


def set_cached_search(
    key: str,
    jobs: list[dict[str, Any]],
    warnings: list[str],
    *,
    ttl_seconds: float,
) -> None:
    if not jobs:
        return
    expires_at = time.monotonic() + max(1.0, ttl_seconds)
    with _lock:
        _entries[key] = (expires_at, list(jobs), list(warnings))
    logger.info("job_search_cache.set key=%s count=%s ttl=%ss", key[:64], len(jobs), int(ttl_seconds))


def clear_search_cache() -> None:
    with _lock:
        _entries.clear()
