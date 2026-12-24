"""Research result normalizer -- unifies tool outputs into consistent evidence + sources.

Each research tool returns a different shape (documents, results, items, hits, etc.).
This module normalizes them into a uniform schema so downstream consumers
(ResearchResult, ChatResponse.sources) don't need per-tool branching.
"""

from __future__ import annotations

from typing import Any

from .research_models import ResearchEvidence, ResearchResult


def normalize_research_tool_result(
    tool_name: str,
    raw_result: Any,
) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize a single tool's raw result into (evidence_list, source_list).

    Returns a tuple where:
    - evidence_list: ResearchEvidence objects for the LLM context
    - source_list: dicts matching the unified source schema
    """
    handler = _TOOL_NORMALIZERS.get(tool_name)
    if handler is None:
        return [], []
    return handler(raw_result)


def _normalize_knowledge(raw_result: Any, kind: str = "knowledge") -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize knowledge/interview_knowledge tool results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    docs = raw_result.get("documents") or raw_result.get("results") or []
    if not isinstance(docs, list):
        return evidence, sources

    for doc in docs[:5]:
        if not isinstance(doc, dict):
            continue
        f = _kw_source_fields(doc)
        title = f["title"] or "Knowledge"
        evidence.append(ResearchEvidence(
            kind=kind,
            title=title,
            summary=f["snippet"],
            source=f["url"] or f["collection"],
        ))
        sources.append(_build_source_dict(
            kind=kind,
            title=title,
            url=f["url"] or None,
            snippet=f["snippet"],
            collection=f["collection"] or None,
            section=f["section"] or None,
            document_id=f["document_id"] or None,
            chunk_id=f["chunk_id"] or None,
        ))
    return evidence, sources


def _normalize_interview_questions(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize interview question bank results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    items = raw_result.get("items") or raw_result.get("documents") or raw_result.get("results") or []
    if not isinstance(items, list):
        return evidence, sources

    for idx, doc in enumerate(items[:5], start=1):
        if not isinstance(doc, dict):
            continue
        f = _kw_source_fields(doc)
        title = f["title"] or f"Question {idx}"
        evidence.append(ResearchEvidence(
            kind="interview_question",
            title=title,
            summary=f["snippet"],
            source=f["collection"] or f["url"],
        ))
        sources.append(_build_source_dict(
            kind="interview_question",
            title=title,
            url=f["url"] or None,
            snippet=f["snippet"],
            collection=f["collection"] or None,
            section=f["section"] or None,
            document_id=f["document_id"] or None,
            chunk_id=f["chunk_id"] or f"search_interview_questions-{idx}",
        ))
    return evidence, sources


def _normalize_interview_experiences(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize interview experience results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    items = raw_result.get("items") or raw_result.get("documents") or raw_result.get("results") or []
    if not isinstance(items, list):
        return evidence, sources

    for idx, doc in enumerate(items[:5], start=1):
        if not isinstance(doc, dict):
            continue
        f = _kw_source_fields(doc)
        title = f["title"] or f"Experience {idx}"
        evidence.append(ResearchEvidence(
            kind="interview_experience",
            title=title,
            summary=f["snippet"],
            source=f["collection"] or f["url"],
        ))
        sources.append(_build_source_dict(
            kind="interview_experience",
            title=title,
            url=f["url"] or None,
            snippet=f["snippet"],
            collection=f["collection"] or None,
            section=f["section"] or None,
            document_id=f["document_id"] or None,
            chunk_id=f"search_interview_experiences-{idx}",
        ))
    return evidence, sources


def _normalize_web_search(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize web search results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    items = raw_result.get("results") or []
    if not isinstance(items, list):
        return evidence, sources

    for item in items[:5]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "Web result")
        url = str(item.get("url") or "").strip()
        snippet = str(item.get("snippet") or item.get("content") or "")[:200]
        evidence.append(ResearchEvidence(
            kind="web",
            title=title,
            summary=snippet,
            source=url,
        ))
        sources.append(_build_source_dict(
            kind="web",
            title=title,
            url=url or None,
            snippet=snippet or None,
        ))
    return evidence, sources


def _normalize_webpage(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize fetched webpage results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    title = str(raw_result.get("title") or raw_result.get("url") or "Webpage")
    url = str(raw_result.get("url") or "").strip()
    snippet = str(raw_result.get("text") or raw_result.get("content") or "")[:200]
    evidence.append(ResearchEvidence(
        kind="webpage",
        title=title,
        summary=snippet,
        source=url,
    ))
    sources.append(_build_source_dict(
        kind="webpage",
        title=title,
        url=url or None,
        snippet=snippet or None,
    ))
    return evidence, sources


def _normalize_external_jobs(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize external job search results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    jobs = raw_result.get("results") or []
    if isinstance(jobs, list) and jobs:
        first = jobs[0]
        if isinstance(first, dict):
            title = str(first.get("title") or first.get("jobName") or "Job")
            summary = str(first.get("summary") or first.get("description") or "")[:200]
            evidence.append(ResearchEvidence(
                kind="job",
                title=title,
                summary=summary,
                source="",
            ))
    return evidence, sources


def _normalize_job_jd(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize job JD fetch results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    title = str(raw_result.get("title") or "JD")
    summary = str(raw_result.get("content") or "")[:200]
    evidence.append(ResearchEvidence(
        kind="job_jd",
        title=title,
        summary=summary,
        source="",
    ))
    return evidence, sources


def _normalize_local_jobs(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize local job search results."""
    evidence: list[ResearchEvidence] = []
    sources: list[dict[str, Any]] = []
    if not isinstance(raw_result, dict):
        return evidence, sources

    jobs = raw_result.get("results") or []
    if isinstance(jobs, list) and jobs:
        first = jobs[0]
        if isinstance(first, dict):
            title = str(first.get("title") or first.get("jobName") or "Local Job")
            summary = str(first.get("summary") or first.get("description") or "")[:200]
            evidence.append(ResearchEvidence(
                kind="job",
                title=title,
                summary=summary,
                source="",
            ))
    return evidence, sources


def _normalize_get_job_detail(raw_result: Any) -> tuple[list[ResearchEvidence], list[dict[str, Any]]]:
    """Normalize get_job_detail results (same shape as local jobs)."""
    return _normalize_local_jobs(raw_result)


def _kw_source_fields(doc: dict[str, Any]) -> dict[str, str]:
    """Extract normalized fields from a knowledge/interview document dict."""
    question = str(doc.get("question") or "").strip()
    summary = str(doc.get("summary") or "").strip()
    company = str(doc.get("company") or "").strip()
    role = str(doc.get("role") or "").strip()
    topic = str(doc.get("topic") or doc.get("section") or "").strip()
    title_parts = [part for part in (company, role, topic) if part]
    interview_title = " / ".join(title_parts)
    if question:
        interview_title = f"{interview_title}: {question}" if interview_title else question
    snippet = str(doc.get("snippet") or doc.get("content") or summary or question or "").strip()
    return {
        "title": str(doc.get("title") or interview_title or doc.get("source") or ""),
        "url": str(doc.get("url") or doc.get("sourceUrl") or doc.get("path") or ""),
        "snippet": snippet[:200],
        "collection": str(doc.get("collection") or doc.get("source") or ""),
        "section": topic,
        "document_id": str(doc.get("documentId") or doc.get("docId") or doc.get("document_id") or ""),
        "chunk_id": str(doc.get("chunkId") or doc.get("chunk_id") or doc.get("id") or ""),
    }


def _build_source_dict(
    *,
    kind: str,
    title: str,
    url: str | None = None,
    snippet: str | None = None,
    collection: str | None = None,
    section: str | None = None,
    document_id: str | None = None,
    chunk_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a standardized source dict."""
    source: dict[str, Any] = {
        "kind": kind,
        "title": title,
    }
    if url:
        source["url"] = url
    if snippet:
        source["snippet"] = snippet
    if collection:
        source["collection"] = collection
    if section:
        source["section"] = section
    if document_id:
        source["documentId"] = document_id
    if chunk_id:
        source["chunkId"] = chunk_id
    if metadata:
        source["metadata"] = metadata
    return source


_TOOL_NORMALIZERS: dict[str, Any] = {
    "search_knowledge": lambda r: _normalize_knowledge(r, kind="knowledge"),
    "search_interview_knowledge": lambda r: _normalize_knowledge(r, kind="interview_knowledge"),
    "search_interview_questions": _normalize_interview_questions,
    "search_interview_experiences": _normalize_interview_experiences,
    "web_search": _normalize_web_search,
    "fetch_webpage": _normalize_webpage,
    "search_external_jobs": _normalize_external_jobs,
    "fetch_job_jd": _normalize_job_jd,
    "get_job_detail": _normalize_get_job_detail,
    "search_jobs": _normalize_local_jobs,
}
