"""Research Agent — retrieves jobs, JDs, knowledge, and web information.

The Research Agent uses an AgentCore instance scoped to RESEARCH_TOOLS.
The LLM decides which tools to call based on the research goal.
"""

from __future__ import annotations

from typing import Any

from .research_models import ResearchEvidence, ResearchResult

RESEARCH_TOOLS: frozenset[str] = frozenset({
    "search_jobs",
    "search_external_jobs",
    "get_job_detail",
    "fetch_job_jd",
    "search_knowledge",
    "search_interview_knowledge",
    "search_interview_questions",
    "search_interview_experiences",
    "web_search",
    "fetch_webpage",
})


def apply_research_to_context(context, result: ResearchResult) -> None:
    """Bridge research results into AgentContext working memory.

    Workflow stages (match_jobs, generate_resume, start_interview) read
    these fields to get the research data they need.
    """
    wm = context.working_memory

    if result.selected_job:
        wm["activeJobRef"] = result.selected_job

    if result.selected_jd:
        wm["activeJobJD"] = result.selected_jd

    if result.evidence:
        wm["researchEvidence"] = [
            {
                "kind": e.kind,
                "title": e.title,
                "summary": e.summary,
                "source": e.source,
            }
            for e in result.evidence
        ]

    if result.sources:
        wm["researchSources"] = result.sources

    context.add_observation(
        result.summary or f"Research completed: {result.goal}",
        data={"researchResult": {
            "goal": result.goal,
            "summary": result.summary,
            "evidenceCount": len(result.evidence),
        }},
    )


def _add_source(
    result: ResearchResult,
    *,
    kind: str,
    title: str,
    url: str = "",
    snippet: str = "",
    collection: str = "",
    section: str = "",
    documentId: str = "",
    chunkId: str = "",
) -> None:
    key = (kind, url, collection, documentId, chunkId, str(title)[:80], section)
    existing_keys = {
        (
            str(s.get("kind") or ""),
            str(s.get("url") or ""),
            str(s.get("collection") or ""),
            str(s.get("documentId") or ""),
            str(s.get("chunkId") or ""),
            str(s.get("title") or "")[:80],
            str(s.get("section") or ""),
        )
        for s in result.sources
    }
    if key in existing_keys:
        return
    source: dict[str, Any] = {
        "id": len(result.sources) + 1,
        "kind": kind,
        "title": title,
        "snippet": snippet,
    }
    if url:
        source["url"] = url
    if collection:
        source["collection"] = collection
    if section:
        source["section"] = section
    if documentId:
        source["documentId"] = documentId
    if chunkId:
        source["chunkId"] = chunkId
    result.sources.append(source)


def extract_research_result_from_context(context, tool_names: list[str] | set[str] | None = None) -> ResearchResult | None:
    from .research_result_normalizer import normalize_research_tool_result

    result = ResearchResult(goal="Previous research")
    tool_results = getattr(context, "tool_results", {}) or {}
    allowed_tools = set(tool_names or [])

    def include_tool(name: str) -> bool:
        return not allowed_tools or name in allowed_tools

    if include_tool("search_external_jobs"):
        raw = tool_results.get("search_external_jobs")
        if isinstance(raw, dict):
            jobs = raw.get("results") or []
            if isinstance(jobs, list) and jobs:
                first = jobs[0]
                if isinstance(first, dict):
                    result.selected_job = dict(first)

    if include_tool("fetch_job_jd"):
        raw = tool_results.get("fetch_job_jd")
        if isinstance(raw, dict):
            result.selected_jd = dict(raw)

    for tool_name in sorted(RESEARCH_TOOLS):
        if not include_tool(tool_name):
            continue
        raw = tool_results.get(tool_name)
        if raw is None:
            continue
        evidence_list, source_list = normalize_research_tool_result(tool_name, raw)
        for ev in evidence_list:
            result.evidence.append(ev)
        for src in source_list:
            kw = {k: v for k, v in src.items() if v and k != "id"}
            _add_source(result, **kw)

    if result.evidence:
        result.summary = f"Found {len(result.evidence)} evidence items. "
        result.summary += "; ".join(e.title for e in result.evidence[:3])

    return result if result.evidence or result.selected_job else None
