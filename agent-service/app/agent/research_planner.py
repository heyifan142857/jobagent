"""Research Planner -- determines which research tools to use for a user message.

Consolidates tool selection logic from intent_planner.infer_research_tools_from_message()
and orchestrator._run_research_stage() into a single entry point.

Rules-based fast path for explicit requests, LLM fallback for ambiguous messages.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

from ..llm import NarrativeEngine
from .intent_gate import (
    intent_text,
    user_message_requests_knowledge_search,
    user_message_requests_web_fetch,
    user_message_requests_web_search,
)
from .prompts import get_current_date_string
from .tool_scopes import RESEARCH_TOOL_NAMES


_WORKFLOW_TOOLS: frozenset[str] = frozenset({
    "match_jobs",
    "generate_resume",
    "start_interview",
    "apply_zizai_job",
})


@dataclass
class ResearchToolCall:
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    confidence: float = 0.0


@dataclass
class ResearchToolPlan:
    tools: list[str]
    reason: str
    source: Literal["llm", "rules", "fallback"]
    confidence: float = 0.0
    tool_calls: list[ResearchToolCall] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.tool_calls and not self.tools:
            self.tools = [call.tool for call in self.tool_calls if call.tool]
        if self.tools and not self.tool_calls:
            self.tool_calls = [
                ResearchToolCall(
                    tool=tool,
                    arguments={},
                    reason=self.reason,
                    confidence=self.confidence,
                )
                for tool in self.tools
            ]


def plan_research_tools(
    *,
    message: str,
    context_summary: str = "",
    rag_catalog_text: str | None = None,
    engine: NarrativeEngine | None = None,
) -> ResearchToolPlan:
    url_plan = _plan_url_fetch_by_rules(message)
    if url_plan.tools:
        return url_plan

    if engine is not None and engine.mode == "llm":
        return _plan_by_llm(message, context_summary, rag_catalog_text, engine)

    plan = _plan_by_rules(message, rag_catalog_text)
    if plan.tools:
        return plan

    return ResearchToolPlan(tools=[], reason="no rules matched", source="fallback")


def plan_research_arguments(
    *,
    message: str,
    tools: list[str],
    context_summary: str = "",
    rag_catalog_text: str | None = None,
    engine: NarrativeEngine | None = None,
) -> ResearchToolPlan:
    """Fill arguments for already-selected research tools.

    This intentionally bypasses rule-based tool selection: the orchestrator has
    already fixed the research tool scope, so the LLM's job is to resolve
    contextual references into concrete tool arguments.
    """
    valid_tools = [tool for tool in tools if tool in RESEARCH_TOOL_NAMES and tool not in _WORKFLOW_TOOLS]
    if not valid_tools:
        return ResearchToolPlan(tools=[], reason="no research tools selected", source="fallback")
    if engine is None or engine.mode != "llm":
        return ResearchToolPlan(
            tools=valid_tools,
            reason="llm argument planner unavailable",
            source="fallback",
        )

    prompt = _build_llm_plan_prompt(
        message,
        context_summary,
        rag_catalog_text,
        tools=valid_tools,
        argument_only=True,
    )
    raw = engine.render(
        system_message="You are a research tool argument planner. Resolve contextual references into concrete tool arguments.",
        human_message=prompt,
        fallback=lambda: "",
    )
    if not raw:
        return ResearchToolPlan(
            tools=valid_tools,
            reason="llm returned empty",
            source="llm",
            confidence=0.0,
        )
    parsed = _parse_llm_plan(raw)
    filtered_calls = [
        call for call in parsed.tool_calls
        if call.tool in valid_tools
    ]
    if not filtered_calls:
        return ResearchToolPlan(
            tools=valid_tools,
            reason=parsed.reason or "llm returned no usable arguments",
            source="llm",
            confidence=parsed.confidence,
        )
    return ResearchToolPlan(
        tools=[call.tool for call in filtered_calls],
        reason=parsed.reason,
        source="llm",
        confidence=parsed.confidence,
        tool_calls=filtered_calls,
    )


def _plan_by_rules(message: str, rag_catalog_text: str | None = None) -> ResearchToolPlan:
    url_plan = _plan_url_fetch_by_rules(message)
    if url_plan.tools:
        return url_plan

    if _message_requests_explicit_knowledge_source(message):
        return ResearchToolPlan(
            tools=["search_knowledge"],
            reason="user explicitly mentions knowledge base / RAG / imported docs",
            source="rules",
            confidence=1.0,
        )

    if user_message_requests_web_search(message):
        return ResearchToolPlan(
            tools=["web_search"],
            reason="user explicitly requests web search",
            source="rules",
            confidence=1.0,
        )

    if user_message_requests_knowledge_search(message, rag_catalog_text=rag_catalog_text):
        return ResearchToolPlan(
            tools=["search_knowledge"],
            reason="user asks about stable technical knowledge covered by RAG",
            source="rules",
            confidence=0.92,
        )

    text = intent_text(message)

    if "\u9762\u8bd5\u77e5\u8bc6\u5e93" in text or "\u9762\u8bd5rag" in text:
        return ResearchToolPlan(
            tools=["search_interview_knowledge"],
            reason="user asks interview knowledge base",
            source="rules",
            confidence=1.0,
        )

    if "\u9762\u8bd5\u9898\u5e93" in text or "\u9762\u8bd5\u9898" in text:
        return ResearchToolPlan(
            tools=["search_interview_questions"],
            reason="user asks interview question bank",
            source="rules",
            confidence=1.0,
        )

    if "\u9762\u7ecf" in text or "\u9762\u8bd5\u7ecf\u9a8c" in text:
        return ResearchToolPlan(
            tools=["search_interview_experiences"],
            reason="user asks interview experiences",
            source="rules",
            confidence=1.0,
        )

    return ResearchToolPlan(tools=[], reason="no rules matched", source="rules")


def _plan_url_fetch_by_rules(message: str) -> ResearchToolPlan:
    if user_message_requests_web_fetch(message):
        return ResearchToolPlan(
            tools=["fetch_webpage"],
            reason="user provided URL with view/summarize intent",
            source="rules",
            confidence=1.0,
        )
    return ResearchToolPlan(tools=[], reason="no url fetch request", source="rules")


def _message_requests_explicit_knowledge_source(message: str) -> bool:
    text = intent_text(message)
    raw = (message or "").strip().lower()
    if not text and not raw:
        return False
    english_sources = (
        "knowledge base",
        "knowledgebase",
        "rag",
        "imported doc",
        "imported document",
        "local doc",
        "local document",
        "document database",
        "vector store",
    )
    english_actions = (
        "search",
        "lookup",
        "look up",
        "query",
        "find",
        "retrieve",
        "use",
        "refer to",
    )
    if any(marker in raw for marker in english_sources) and any(marker in raw for marker in english_actions):
        return True
    source_markers = (
        "\u77e5\u8bc6\u5e93",
        "\u77e5\u8b58\u5e93",
        "\u8d44\u6599\u5e93",
        "\u8cc7\u6599\u5e93",
        "\u5bfc\u5165\u6587\u6863",
        "\u5c0e\u5165\u6587\u6a94",
        "\u672c\u5730\u6587\u6863",
        "\u672c\u5730\u6587\u6a94",
        "\u5df2\u5bfc\u5165",
        "\u5df2\u5c0e\u5165",
        "rag",
        "\u5411\u91cf\u5e93",
        "\u5411\u91cf\u5eab",
    )
    action_markers = (
        "\u68c0\u7d22",
        "\u641c\u7d22",
        "\u67e5\u627e",
        "\u67e5\u8be2",
        "\u67e5\u4e00\u4e0b",
        "\u67e5",
        "\u641c\u4e00\u4e0b",
        "\u641c",
        "\u627e\u4e00\u4e0b",
        "\u627e",
        "\u770b\u770b",
        "\u53c2\u8003",
    )
    has_source = any(marker.lower() in raw for marker in source_markers) or any(
        marker in text for marker in source_markers
    )
    has_action = any(marker.lower() in raw for marker in action_markers) or any(
        marker in text for marker in action_markers
    )
    return has_source and has_action


def _plan_by_llm(
    message: str,
    context_summary: str,
    rag_catalog_text: str | None,
    engine: NarrativeEngine,
) -> ResearchToolPlan:
    prompt = _build_llm_plan_prompt(message, context_summary, rag_catalog_text)
    raw = engine.render(
        system_message="You are a research tool planner. Determine which research tools are needed.",
        human_message=prompt,
        fallback=lambda: "",
    )
    if not raw:
        return ResearchToolPlan(tools=[], reason="llm returned empty", source="llm", confidence=0.0)
    return _parse_llm_plan(raw)


def _build_llm_plan_prompt(
    message: str,
    context_summary: str,
    rag_catalog_text: str | None,
    *,
    tools: list[str] | None = None,
    argument_only: bool = False,
) -> str:
    available_tools = sorted(tools or list(RESEARCH_TOOL_NAMES))
    tool_list = "\n".join("  - " + t for t in available_tools)
    task_intro = (
        "Fill arguments for the already-selected research tools. Do not choose tools outside the list."
        if argument_only
        else "Determine which research tools to use for the user message, and fill tool arguments from context."
    )
    return (
        f"Current date: {get_current_date_string()}.\n\n"
        f"{task_intro}\n\n"
        f"Available research tools:\n{tool_list}\n\n"
        "Selection table:\n"
        "| Tool                          | When to use                                                       | When NOT to use                                        |\n"
        "|-------------------------------|-------------------------------------------------------------------|--------------------------------------------------------|\n"
        "| search_knowledge              | Stable technical knowledge (APIs, specs, coding concepts)         | Latest news / volatile external facts \u2192 web_search    |\n"
        "| web_search                    | Latest info, news, trends, prices, company dynamics               | Job matching, resume optimization, stable tech facts   |\n"
        "| fetch_webpage                 | User provides URL; summarize/extract page content                 | No URL provided \u2192 web_search                          |\n"
        "| search_interview_questions    | Interview questions, practice problems, technical Q&A             | Interview process/stories \u2192 search_interview_experiences |\n"
        "| search_interview_experiences  | Interview experiences, company interview process, stories         | Specific technical Q&A \u2192 search_interview_questions     |\n"
        "| search_interview_knowledge    | Interview planning, question design, answer evaluation (interviewer side) | Jobseeker side practice \u2192 search_interview_questions |\n"
        "| search_jobs                   | Local job database (test/demo)                                    | Real job search \u2192 search_external_jobs                 |\n"
        "| search_external_jobs          | Condition-based real job retrieval with explicit role/company/city/industry/stack/salary constraints | Personal fit scoring/ranking \u2192 match_jobs             |\n"
        "| get_job_detail                | Fetch details of a known job by ID                                | Initial job discovery \u2192 search_external_jobs           |\n"
        "| fetch_job_jd                  | Full JD + JobSnapshot for a known job                             | Brief job info \u2192 get_job_detail                       |\n\n"
        "Rules:\n"
        "- Prefer one tool. Use multiple only when explicitly asked.\n"
        "- When the user explicitly asks to search/query/retrieve/use knowledge base, RAG, imported docs, web, webpage, JD, company information, interview questions, interview experiences, or technical references, you MUST return at least one research tool.\n"
        "- Do not answer by yourself and do not return an empty tool list for explicit retrieval requests.\n"
        "- This planner chooses research/retrieval tools only. match_jobs is a workflow tool for profile/resume-based matching and is not available here.\n"
        "- For pure job retrieval with explicit target conditions, use search_external_jobs and fill a concrete query from the requested conditions.\n"
        "- For profile/resume-based job matching, the intent planner should schedule job_match instead of forcing a research tool.\n"
        "- For 'find jobs, then rank/match them for me', search_external_jobs may run before a later job_match workflow stage.\n"
        "- If the user refers to prior results (top job, first matched company, first two companies, this company), resolve it from context.\n"
        "- Never use unresolved placeholders such as 'top matched company', 'first job company', 'this company', or 'ranking first job company' as a query when context contains concrete company/job names.\n"
        "- For search tools, include a concrete query argument whenever possible.\n"
        "- For fetch tools, include url or job id arguments only when available.\n"
        "- If no research is needed, return empty list.\n\n"
        'Output ONLY valid JSON: {"tool_calls": [{"tool": "tool_name", "arguments": {"query": "..."}, '
        '"reason": "reason", "confidence": 0.95}], "reason": "reason", "confidence": 0.95}\n'
        'Backward compatible {"tools": ["tool_name"]} is accepted but less useful.\n\n'
        + (f"\n{rag_catalog_text}\n" if rag_catalog_text else "")
        + f"User message:\n{message}\n\n"
        f"Context summary:\n{context_summary}\n"
    )


def _parse_llm_plan(raw: str) -> ResearchToolPlan:
    text = raw.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return ResearchToolPlan(tools=[], reason="invalid json", source="llm", confidence=0.0)

    if not isinstance(parsed, dict):
        return ResearchToolPlan(tools=[], reason="non-dict", source="llm", confidence=0.0)

    try:
        confidence = float(parsed.get("confidence", 0.0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    reason = str(parsed.get("reason") or "").strip()
    tool_calls: list[ResearchToolCall] = []
    raw_calls = parsed.get("tool_calls") or parsed.get("toolCalls") or []
    if isinstance(raw_calls, list):
        for item in raw_calls:
            if not isinstance(item, dict):
                continue
            name = str(item.get("tool") or item.get("name") or "").strip()
            if name not in RESEARCH_TOOL_NAMES or name in _WORKFLOW_TOOLS:
                continue
            arguments = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
            try:
                call_confidence = float(item.get("confidence", confidence))
            except (TypeError, ValueError):
                call_confidence = confidence
            tool_calls.append(
                ResearchToolCall(
                    tool=name,
                    arguments=dict(arguments),
                    reason=str(item.get("reason") or reason or "").strip(),
                    confidence=max(0.0, min(1.0, call_confidence)),
                )
            )

    if not tool_calls:
        raw_tools = parsed.get("tools") or []
        if not isinstance(raw_tools, list):
            raw_tools = []
        for t in raw_tools:
            name = str(t).strip() if isinstance(t, str) else ""
            if name in RESEARCH_TOOL_NAMES and name not in _WORKFLOW_TOOLS:
                tool_calls.append(
                    ResearchToolCall(
                        tool=name,
                        arguments={},
                        reason=reason,
                        confidence=confidence,
                    )
                )

    tool_calls = tool_calls[:3]
    valid_tools = [call.tool for call in tool_calls]

    return ResearchToolPlan(
        tools=valid_tools,
        reason=reason or "llm determined",
        source="llm",
        confidence=confidence,
        tool_calls=tool_calls,
    )
