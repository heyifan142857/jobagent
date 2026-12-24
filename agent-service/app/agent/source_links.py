"""Source link utilities: inline citation linking and source list cleanup.

This module provides pure functions for processing source citations in
LLM-generated text. It replaces inline [^1] citations with clickable
markdown links and strips unresolved citations when no sources are present.
"""

from __future__ import annotations

import re


def ensure_source_links(text: str, sources: list[dict] | None) -> str:
    """Ensure web-search answers still contain clickable source links when the LLM omits them.

    - If sources is present, replace [^1] inline citations with clickable links.
    - Strip unresolved citations (both numeric and named).
    - Source lists are returned through ChatResponse.sources and rendered by the frontend.
    """
    response = _strip_model_source_list(str(text or "").rstrip())
    if not sources:
        return _strip_unresolved_citations(response, sources_present=False)

    valid_source_ids = _source_ids(sources)
    linked_response, has_linked_citations = _link_inline_citations(response, sources)
    linked_response = _strip_unresolved_citations(
        linked_response,
        sources_present=True,
        valid_source_ids=valid_source_ids,
    )
    if has_linked_citations:
        return linked_response

    return linked_response


def _link_inline_citations(text: str, sources: list[dict]) -> tuple[str, bool]:
    by_id = {
        int(source.get("id")): str(source.get("url") or "").strip()
        for source in sources
        if str(source.get("id") or "").isdigit() and str(source.get("url") or "").strip()
    }
    if not by_id:
        return text, False

    linked_any = False

    def replace(match: re.Match[str]) -> str:
        nonlocal linked_any
        source_id = int(match.group(1))
        url = by_id.get(source_id)
        if not url:
            return ""
        linked_any = True
        return f"[[^{source_id}]](<{url}>)"

    linked = re.sub(r"(?<!\[)\[\^(\d+)\](?!\]\()(?!\s*[:(])", replace, text)
    return linked, linked_any


def _source_ids(sources: list[dict]) -> set[int]:
    ids: set[int] = set()
    for source in sources:
        raw = source.get("id")
        if str(raw or "").isdigit():
            ids.add(int(raw))
    return ids


def _has_inline_citation_marker(text: str) -> bool:
    return bool(
        re.search(r"(?<!\[)\[\^\d+\](?!\s*:)", text)
        or re.search(r"\[\[\^\d+\]\]\(", text)
    )


def _strip_unresolved_citations(
    text: str,
    *,
    sources_present: bool,
    valid_source_ids: set[int] | None = None,
) -> str:
    if not text:
        return text
    valid_source_ids = valid_source_ids or set()
    if sources_present:
        text = re.sub(r"(?m)^[ \t]*\[\^[^\]\n]+\]:[^\n]*(?:\n|$)", "", text)
        remove_numeric_inline = not bool(valid_source_ids)
    else:
        text = re.sub(r"(?m)^[ \t]*\[\^(?!\d+\])[^\]\n]+\]:[^\n]*(?:\n|$)", "", text)
        remove_numeric_inline = not bool(re.search(r"(?m)^[ \t]*\[\^\d+\]:", text))

    text = re.sub(r"(?<!\[)[ \t]*\[\^(?!\d+\])[^\]\n]+\](?!\]\()(?!\s*:)", "", text)
    if remove_numeric_inline:
        text = re.sub(r"(?<!\[)[ \t]*\[\^\d+\](?!\]\()(?!\s*:)", "", text)
    elif sources_present:
        def replace_invalid_numeric(match: re.Match[str]) -> str:
            source_id = int(match.group(1))
            return match.group(0) if source_id in valid_source_ids else ""

        text = re.sub(r"(?<!\[)[ \t]*\[\^(\d+)\](?!\]\()(?!\s*:)", replace_invalid_numeric, text)
    text = re.sub(r"[ \t]+([，。！？；：、,.!?;:])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _strip_model_source_list(text: str) -> str:
    lines = text.splitlines()
    cleaned: list[str] = []
    i = 0
    while i < len(lines):
        if _looks_like_source_list_intro(lines[i]):
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            k = j
            while k < len(lines) and _looks_like_source_list_item(lines[k]):
                k += 1
            if k > j:
                i = k
                continue
        cleaned.append(lines[i])
        i += 1
    return "\n".join(cleaned).strip()


def _looks_like_source_list_intro(line: str) -> bool:
    text = re.sub(r"[*#：:\s]+", "", line)
    if not text:
        return False
    if text in {"参考来源", "引用来源", "资料来源", "来源链接"}:
        return True
    return bool(re.search(r"(点击|阅读|查看).*(标题|原文|来源|链接)", text))


def _looks_like_source_list_item(line: str) -> bool:
    return bool(
        re.match(r"\s*\d+[.、]\s+\[[^\]]+\]\(.+\)(?:\s*\[\^\d+\])?\s*$", line)
        or re.match(r"\s*\[\^[^\]]+\]:\s+\S.*$", line)
    )
