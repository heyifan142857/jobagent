"""Research planning, query resolution and evidence collection."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from ...llm import NarrativeEngine
from ...models import TraceStep
from ..chat_tool_runtime import ChatToolRuntime
from ..context import AgentContext
from ..registry import ToolRegistry
from ..stage_result import StageResult
from ..tracing import completed_step
from .execution_plan import ExecutionStage
from .stage_context import (
    _active_jobs_from_context, _as_plain_data, _is_contextual_research_query,
    _looks_like_compound_request, context_summary,
)
from ..research_agent import apply_research_to_context, extract_research_result_from_context
from ..tool_scopes import RESEARCH_TOOL_NAMES
from .stage_context import _first_non_empty


_RESEARCH_INTERNAL_TRACE_STEPS = {
    "agent.plan",
    "agent.think",
    "agent.continue",
    "agent.answer",
}


def _should_expose_research_trace(step: TraceStep) -> bool:
    """Expose retrieval evidence, not the nested agent's reply lifecycle."""
    if step.step in _RESEARCH_INTERNAL_TRACE_STEPS:
        return False
    return True


def _classify_research_tools(message: str, rag_catalog_text: str | None = None) -> list[str]:
    """Compatibility wrapper — delegates to research_planner."""
    from ..research_planner import plan_research_tools

    plan = plan_research_tools(message=message, rag_catalog_text=rag_catalog_text)
    return plan.tools


def _message_refers_to_prior_result(message: str) -> bool:
    text = str(message or "").lower()
    markers = (
        "top",
        "first",
        "rank",
        "matched",
        "this company",
        "that company",
        "this job",
        "that job",
        "第一",
        "首个",
        "排名",
        "匹配",
        "该公司",
        "这个公司",
        "这家公司",
        "该岗位",
        "这个岗位",
        "上一",
        "刚才",
    )
    return any(marker in text for marker in markers)


def _message_refers_to_multiple_prior_results(message: str) -> bool:
    text = str(message or "").lower()
    markers = (
        "top two",
        "first two",
        "top 2",
        "前两",
        "前二",
        "两个",
        "两名",
        "2个",
        "2 名",
    )
    return any(marker in text for marker in markers)


def _is_bad_default_search_query(query: str, message: str) -> bool:
    q = str(query or "").strip()
    m = str(message or "").strip()
    if not q:
        return False
    if q == m and _looks_like_compound_request(m):
        return True
    return _is_contextual_research_query(q)


def _tool_requires_query(specialist: ChatToolRuntime, tool_name: str) -> bool:
    try:
        spec = specialist.registry.get(tool_name)
    except (KeyError, ValueError):
        return False
    required = spec.parameters.get("required") if isinstance(spec.parameters, dict) else []
    return isinstance(required, list) and "query" in required


def _research_argument_context(context: AgentContext) -> str:
    wm = context.working_memory or {}
    payload = {
        "activeJobs": _active_jobs_from_context(context, limit=5),
        "workingMemory": {
            key: value
            for key, value in wm.items()
            if key in {
                "activeCompany",
                "activeJobTitle",
                "activeJobId",
                "topMatchedJob",
                "activeJobRef",
                "lastStageResult",
                "stageResults",
                "targetRole",
                "sessionTargetRole",
            }
        },
        "recentObservations": [
            {
                "text": str(item.get("text") or "")[:300],
                "data": _as_plain_data(item.get("data") or {}),
            }
            for item in (context.observations or [])[-5:]
            if isinstance(item, dict)
        ],
    }
    try:
        return json.dumps(payload, ensure_ascii=False, default=str)[:5000]
    except (TypeError, ValueError):
        return str(payload)[:5000]


class ResearchSpecialist:
    def __init__(self, engine: NarrativeEngine, registry: ToolRegistry):
        self.engine = engine
        self.registry = registry.subset(RESEARCH_TOOL_NAMES)

    def run(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
    ) -> Iterator[tuple[str, TraceStep | StageResult | list[dict]]]:

        start = len(context.tool_calls)

        tools = [
            t for t in (stage.research_tools or [])
            if t in RESEARCH_TOOL_NAMES
        ]
        planned_arguments: dict[str, dict[str, Any]] = {}

        query = stage.inputs.get("query")
        if query:
            message = query
        if not tools:
            from ..research_planner import plan_research_tools

            rag_text = str(context.working_memory.get("_rag_catalog_text", "") or "")
            plan = plan_research_tools(
                message=message,
                context_summary=context_summary(context, message),
                rag_catalog_text=rag_text or None,
                engine=self.engine,
            )
            tools = [t for t in plan.tools if t in RESEARCH_TOOL_NAMES]
            planned_arguments = {
                call.tool: dict(call.arguments or {})
                for call in getattr(plan, "tool_calls", []) or []
                if call.tool in tools
            }
            if tools:
                forced_plan = list(tools)
            else:
                forced_plan = None
        else:
            forced_plan = list(tools)
        stage.research_tools = list(tools)
        if isinstance(stage.inputs, dict):
            raw_tool_args = stage.inputs.get("tool_arguments") or stage.inputs.get("toolArguments") or {}
            if isinstance(raw_tool_args, dict):
                for tool, args in raw_tool_args.items():
                    if str(tool) in tools and isinstance(args, dict):
                        planned_arguments[str(tool)] = dict(args)

        allowed_tools = frozenset(tools)
        specialist = ChatToolRuntime(self.engine, self.registry, allowed_tools)

        argument_source = "stage_inputs" if planned_arguments else "fallback"
        if tools and getattr(self.engine, "mode", None) == "llm":
            from ..tool_argument_planner import plan_tool_arguments

            rag_text = str(context.working_memory.get("_rag_catalog_text", "") or "")
            argument_context = (
                context_summary(context, message)
                + "\n\nStructured prior execution context JSON:\n"
                + _research_argument_context(context)
            )
            arg_calls = plan_tool_arguments(
                engine=self.engine,
                registry=specialist.registry,
                tools=tools,
                message=message,
                context_block=argument_context,
                system_hint=(
                    "\nFor research/search tools, resolve contextual references into concrete company, role, "
                    "job, technology, or topic keywords. Do not use the entire compound request as query."
                    + (f"\nRAG catalog:\n{rag_text}" if rag_text else "")
                ),
            )
            llm_arguments = {
                call.tool: dict(call.arguments or {})
                for call in arg_calls
                if call.tool in tools
            }
            if not llm_arguments:
                from ..research_planner import plan_research_arguments

                arg_plan = plan_research_arguments(
                    message=message,
                    tools=tools,
                    context_summary=argument_context,
                    rag_catalog_text=rag_text or None,
                    engine=self.engine,
                )
                llm_arguments = {
                    call.tool: dict(call.arguments or {})
                    for call in getattr(arg_plan, "tool_calls", []) or []
                    if call.tool in tools
                }
            if llm_arguments:
                planned_arguments.update(llm_arguments)
                argument_source = "llm"
            else:
                argument_source = "llm_empty"

        if query:
            for tool in tools:
                if specialist.registry.has(tool) and _tool_requires_query(specialist, tool):
                    planned_arguments.setdefault(tool, {})["query"] = query

        tool_results = getattr(context, "tool_results", None)
        if isinstance(tool_results, dict):
            for tool in tools:
                tool_results.pop(tool, None)

        yield "trace", completed_step(
            "agent.stage.research.selection",
            "Research tools selected: " + (", ".join(tools) if tools else "none"),
            metadata={
                "tools": list(tools),
                "forced": forced_plan is not None,
                "constraintSource": stage.tool_constraint_source or ("inferred" if forced_plan else "llm"),
                "argumentSource": argument_source,
                "plannedArguments": planned_arguments,
            },
        )

        if not tools:
            yield "trace", completed_step(
                "agent.stage.research.selection",
                "No research tools determined; skipping research stage",
                metadata={"tools": [], "forced": False, "constraintSource": "fallback"},
            )
            yield "stage_result", StageResult("skipped")
            return

        for tool in tools:
            if tool not in allowed_tools or not specialist.registry.has(tool):
                yield "trace", TraceStep(
                    step=f"agent.stage.research.{tool}.warning",
                    status="warning",
                    summary=f"Research tool {tool} was selected but is not available.",
                    metadata={"tool": tool, "available": False},
                )
                continue
            yield from self._run_research_tool_direct(
                specialist,
                tool,
                context,
                message,
                planned_arguments.get(tool),
            )

        tool_results = getattr(context, "tool_results", {}) or {}
        for tool in tools:
            result = tool_results.get(tool)
            if isinstance(result, dict) and result.get("error"):
                yield "trace", TraceStep(
                    step=f"agent.stage.research.{tool}.warning",
                    status="warning",
                    summary=f"{tool} failed: {result.get('error')}",
                    metadata={"tool": tool, "error": result.get("error")},
                )

        result = extract_research_result_from_context(context, tool_names=set(tools))
        if result:
            apply_research_to_context(context, result)
            if result.sources:
                context.working_memory["currentResearchSources"] = result.sources
                yield "research_sources", result.sources
            yield "trace", completed_step(
                "agent.stage.research.result",
                f"Research: {result.summary[:120]}",
                metadata={
                    "evidenceCount": len(result.evidence),
                    "hasJob": result.selected_job is not None,
                    "hasJD": result.selected_jd is not None,
                    "sourceCount": len(result.sources),
                },
            )

        yield "stage_result", StageResult.tools(context.tool_calls[start:], result.sources if result else None)

    def _run_research_tool_direct(
        self,
        specialist: ChatToolRuntime,
        tool_name: str,
        context: AgentContext,
        message: str,
        planned_arguments: dict[str, Any] | None = None,
    ) -> Iterator[tuple[str, TraceStep]]:
        default_args = specialist._default_arguments(tool_name, context, message)
        if tool_name in {"web_search", "search_knowledge", "search_interview_questions", "search_interview_experiences", "search_interview_knowledge", "search_jobs", "search_external_jobs"}:
            query = str(default_args.get("query") or "").strip()
            if _is_bad_default_search_query(query, message):
                default_args.pop("query", None)
        context_args = self._research_arguments_from_context(tool_name, context, message)
        args: dict[str, Any] = {}
        argument_source = "fallback"
        if planned_arguments:
            argument_source = "llm_or_stage"
            for key, value in planned_arguments.items():
                if value in ("", None, []):
                    continue
                args[key] = value
        for key, value in context_args.items():
            if value in ("", None, []):
                continue
            if key not in args or (key == "query" and _is_contextual_research_query(str(args.get(key) or ""))):
                args[key] = value
                if argument_source == "fallback":
                    argument_source = "context_fallback"
                else:
                    argument_source += "+context_repair"
        for key, value in default_args.items():
            if value in ("", None, []):
                continue
            args.setdefault(key, value)
        resolved_args = specialist._resolve_arguments(tool_name, args, context)
        if _tool_requires_query(specialist, tool_name) and not str(resolved_args.get("query") or "").strip():
            yield "trace", TraceStep(
                step=f"agent.tool.{tool_name}",
                status="warning",
                summary=f"{tool_name} skipped because no concrete query could be resolved from context.",
                toolCalls=[tool_name],
                warnings=["missing_concrete_query"],
                metadata={
                    "argumentSource": argument_source,
                    "plannedArguments": planned_arguments or {},
                    "contextArguments": context_args,
                    "defaultArguments": default_args,
                },
            )
            return
        yield from specialist.run_tool(
            tool_name, resolved_args, context,
            metadata={
                "argumentSource": argument_source,
                "plannedArguments": planned_arguments or {},
                "contextArguments": context_args,
            },
        )

    def _research_arguments_from_context(
        self,
        tool_name: str,
        context: AgentContext,
        message: str,
    ) -> dict[str, Any]:
        wm = context.working_memory or {}
        max_jobs = 2 if _message_refers_to_multiple_prior_results(message) else 1
        active_jobs = _active_jobs_from_context(context, limit=max_jobs)
        top_job = active_jobs[0] if active_jobs else {}
        company = _first_non_empty(
            wm.get("activeCompany"),
            top_job.get("company"),
        )
        title = _first_non_empty(
            wm.get("activeJobTitle"),
            top_job.get("title"),
        )
        job_id = _first_non_empty(
            wm.get("activeJobId"),
            top_job.get("jobId"),
            top_job.get("canonicalJobId"),
        )
        args: dict[str, Any] = {}
        if tool_name in {"web_search", "search_knowledge", "search_interview_questions", "search_interview_experiences", "search_interview_knowledge"}:
            query_parts = []
            refers_to_prior = (
                _message_refers_to_prior_result(message)
                or _message_refers_to_multiple_prior_results(message)
            )
            if active_jobs and refers_to_prior:
                for job in active_jobs:
                    label = " ".join(
                        part
                        for part in [str(job.get("company") or ""), str(job.get("title") or "")]
                        if part
                    ).strip()
                    if label:
                        query_parts.append(label)
            else:
                if company:
                    query_parts.append(company)
                if title:
                    query_parts.append(title)
            if query_parts and refers_to_prior:
                query_parts.append(message)
                args["query"] = " ".join(query_parts).strip()
        elif tool_name in {"get_job_detail", "fetch_job_jd"} and job_id:
            args["job_id"] = job_id
            args["jobId"] = job_id
        return args
