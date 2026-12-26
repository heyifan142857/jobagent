"""Multi-Agent orchestrator: route stages and commit each turn once."""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator, Iterator
from time import perf_counter
from typing import Any

from ...config import get_settings
from ...llm import NarrativeEngine
from ...logging_config import request_id_var
from ...models import ChatAction, ChatResponse, TraceStep
from ..chat_execution import elapsed_ms
from ..context import AgentContext
from ..confirmed_tools import ConfirmedToolRuntime
from ..execution_logger import AgentExecutionLogger
from ..response_composer import ResponseComposer
from ..turn import ChatTurn
from ..stage_result import StageResult
from ..intent_planner import IntentPlan, plan_intent
from ..registry import ToolRegistry, get_global_registry
from ..session_target_role import extract_target_role_from_message
from ..working_memory import set_session_target_role
from ..tool_management import enabled_agent_tool_names
from ..tool_scopes import (
    CHAT_SPECIALIST_TOOL_NAMES,
    MATCH_AGENT_TOOL_NAMES,
    ORCHESTRATOR_TOOL_NAMES,
    RESUME_AGENT_TOOL_NAMES,
    specialist_id_for_tool,
)
from ..source_links import ensure_source_links
from ..tracing import completed_step, running_step
from ..workflow_executor import WorkflowExecutor
from .execution_plan import ExecutionStage, InvalidPlan, build_execution_plan
from .handoff import record_active_specialist
from .router import SPECIALIST_LABELS, SpecialistId

from .memory import MemorySpecialist
from .research import ResearchSpecialist
from .recall import recall_match
from .presentation import _filter_actions_for_plan, _merge_actions, _merge_sources
from .stage_context import context_summary, _record_stage_result

logger = logging.getLogger(__name__)


_SPECIALIST_TOOLS: dict[str, frozenset[str]] = {
    "match": MATCH_AGENT_TOOL_NAMES,
    "resume": RESUME_AGENT_TOOL_NAMES,
    "chat": CHAT_SPECIALIST_TOOL_NAMES,
    "orchestrator": ORCHESTRATOR_TOOL_NAMES,
}


def _strip_negated_workflow_actions(
    actions: list[Any] | None, message: str
) -> list[Any] | None:
    if actions is None:
        return None
    from ..intent_gate import (
        user_message_declines_interview,
        user_message_requests_interview_consultation,
        user_message_declines_job_search,
        user_message_declines_resume_workflow,
    )

    blocked: set[str] = set()
    if user_message_declines_interview(
        message
    ) or user_message_requests_interview_consultation(message):
        blocked |= {
            "start_interview",
            "handoff_interview",
            "confirm_tool:start_interview",
        }
    if user_message_declines_job_search(message):
        blocked |= {
            "match_jobs",
            "search_jobs",
            "search_external_jobs",
            "handoff_match",
            "confirm_tool:match_jobs",
        }
    if user_message_declines_resume_workflow(message):
        blocked |= {"generate_resume", "handoff_resume", "confirm_tool:generate_resume"}
    if not blocked:
        return actions
    out = []
    for a in actions:
        at = getattr(a, "action_type", None) or (
            a.get("actionType") if isinstance(a, dict) else None
        )
        if at not in blocked:
            out.append(a)
    return out


class MultiAgentOrchestrator:
    """Top-level chat orchestrator: classify → route → delegate to specialists."""

    def __init__(
        self, engine: NarrativeEngine, registry: ToolRegistry | None = None
    ) -> None:
        self.engine = engine
        self.registry = registry or get_global_registry()
        self._enabled = enabled_agent_tool_names()
        enabled = self.registry.subset(self._enabled)
        self.memory = MemorySpecialist(engine, enabled)
        self.research = ResearchSpecialist(engine, enabled)
        self.workflows = WorkflowExecutor(engine, enabled)

    def _scoped_registry(self, specialist_id: str) -> ToolRegistry:
        allowed = _SPECIALIST_TOOLS[specialist_id].intersection(self._enabled)
        return self.registry.subset(allowed)

    def _make_specialist(self, specialist_id: str) -> ConfirmedToolRuntime:
        return ConfirmedToolRuntime(
            engine=self.engine,
            registry=self._scoped_registry(specialist_id),
            allowed_tools=_SPECIALIST_TOOLS[specialist_id].intersection(self._enabled),
        )

    def _apply_session_target_from_plan(
        self, context: AgentContext, message: str, intent_plan: IntentPlan
    ) -> str | None:
        from ..match_recall import user_message_requests_match_recall

        if user_message_requests_match_recall(message):
            return None
        update = getattr(intent_plan, "session_update", {}) or {}
        role = ""
        if isinstance(update, dict) and update.get("shouldSetTargetRole"):
            from ..session_target_role import clean_target_role_text

            role = clean_target_role_text(str(update.get("targetRole") or ""))
        if not role:
            role = extract_target_role_from_message(message) or ""
        if not role:
            return None
        set_session_target_role(context, role)
        return role

    def run_with_plan(self, context: AgentContext, message: str):
        """Compatibility entry point for callers using the original plan API."""
        yield from self.run(context, message)

    def run(
        self, context: AgentContext, message: str
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        """Commit only the public answer, before the caller persists the turn."""
        turn = ChatTurn(context, message)
        for event, payload in self._execute_plan(turn.context, message):
            if event == "result" and isinstance(payload, ChatResponse):
                turn.commit(payload.message)
                yield event, payload
                return
            yield event, payload

    def _execute_plan(
        self, context: AgentContext, message: str
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        warnings = list(self.engine.warnings())

        if context.logger is None:
            settings = get_settings()
            context.logger = AgentExecutionLogger(
                task_id=request_id_var.get(),
                log_dir=settings.log_dir,
                enabled=settings.agent_execution_log_enabled,
            )

        context_text = context_summary(context, message)
        rag_catalog_text = ""
        try:
            from ...rag.management import enabled_rag_catalog_text as _rag_catalog

            rag_catalog_text = _rag_catalog()
        except Exception:
            pass
        context.working_memory["_rag_catalog_text"] = rag_catalog_text
        intent_plan = plan_intent(
            message=message,
            context_summary=context_text,
            engine=self.engine,
            rag_catalog_text=rag_catalog_text,
        )
        plan_warnings = list(getattr(intent_plan, "warnings", None) or [])
        try:
            stages = build_execution_plan(intent_plan)
        except InvalidPlan as exc:
            reply = f"无法确定执行顺序（{exc}）。请说明要先完成哪一步。"
            yield "delta", reply
            yield (
                "result",
                ChatResponse(
                    sessionId=context.session_id, message=reply, warnings=[str(exc)]
                ),
            )
            return
        session_role = self._apply_session_target_from_plan(
            context, message, intent_plan
        )
        if session_role:
            logger.info(
                "multi_agent.session_target_role role=%s session=%s source=%s",
                session_role,
                context.session_id,
                intent_plan.source,
            )
        yield (
            "trace",
            TraceStep(
                step="agent.intent_plan",
                status="completed",
                summary="Intent plan: " + intent_plan.primary_goal,
                metadata={
                    "primaryGoal": intent_plan.primary_goal,
                    "taskCount": len(intent_plan.tasks),
                    "confidence": intent_plan.confidence,
                    "source": intent_plan.source,
                    "warnings": plan_warnings,
                    "tasks": [
                        {"kind": t.kind, "goal": t.goal, "confidence": t.confidence}
                        for t in intent_plan.tasks
                    ],
                },
            ),
        )

        recall_only = [t.kind for t in intent_plan.tasks] == ["match_recall"]
        if (not intent_plan.should_call_tool and not recall_only) or not any(
            s.owner != "answer" for s in stages
        ):
            yield from self._compose_reply(context, message, warnings)
            return

        planned_kinds = {t.kind for t in intent_plan.tasks}

        yield (
            "trace",
            TraceStep(
                step="agent.orchestrator.plan",
                status="completed",
                summary="Execution plan: " + str(len(stages)) + " stages",
                metadata={
                    "stageCount": len(stages),
                    "stages": [
                        {
                            "id": s.task_id,
                            "dependsOn": list(s.depends_on),
                            "owner": s.owner,
                            "taskKind": s.task_kind,
                            "goal": s.goal,
                        }
                        for s in stages
                    ],
                },
            ),
        )

        # ── Run stages, accumulate results ───────────────────────────
        accumulated_match: Any = None
        accumulated_resume: Any = None
        accumulated_interview: Any = None
        accumulated_actions: list[Any] = []
        all_traces: list[TraceStep] = []
        current_research_sources: list[dict] = []

        workflow_reply = None
        substantive = [
            s for s in stages if s.task_kind not in {"memory_context", "direct_reply"}
        ]
        context.aggregate_workflow_results = len(substantive) > 1
        summaries = []
        available = set()
        for stage in stages:
            if stage.owner == "answer":
                continue
            if not available.issuperset(stage.depends_on):
                outcome = StageResult("skipped")
                skipped = TraceStep(
                    step=f"agent.stage.{stage.owner}",
                    status="warning",
                    summary=f"前置任务没有可用结果，已跳过「{stage.goal}」。",
                    metadata={
                        "taskId": stage.task_id,
                        "taskKind": stage.task_kind,
                        "owner": stage.owner,
                        "stageStatus": "skipped",
                        "failureCode": "dependency_unavailable",
                        "durationMs": 0,
                        "toolCount": 0,
                    },
                )
                yield "trace", skipped
                all_traces.append(skipped)
                summaries.append(skipped.summary)
            else:
                outcome = yield from self._collect_stage(
                    stage, context, message, warnings, all_traces
                )
            _record_stage_result(stage, context, outcome)
            if outcome.status == "success" and not (
                stage.task_kind == "job_match"
                and outcome.response
                and outcome.response.match
                and not outcome.response.match.matches
            ):
                available.add(stage.task_id)
            current_research_sources = (
                _merge_sources(current_research_sources, outcome.sources) or []
            )
            response = outcome.response
            if response and response.message:
                summaries.append(response.message)
            else:
                summaries.extend(
                    c["summary"]
                    for c in outcome.calls
                    if c.get("success") and c.get("summary")
                )
            if response:
                accumulated_actions = _merge_actions(
                    accumulated_actions, response.actions
                )
                accumulated_match = response.match or accumulated_match
                accumulated_resume = response.resume or accumulated_resume
                accumulated_interview = response.interview or accumulated_interview
                if len(substantive) == 1 and stage.owner in {
                    "workflow",
                    "orchestrator",
                }:
                    workflow_reply = response
            if outcome.stops_plan:
                workflow_reply = response or ChatResponse(
                    sessionId=context.session_id,
                    message=f"未能完成「{stage.goal}」，已停止后续步骤。",
                )
                if outcome.status == "failed":
                    workflow_reply.warnings.append(f"「{stage.goal}」执行失败。")
                break

        if workflow_reply is not None:
            workflow_reply.warnings = list(
                dict.fromkeys([*(workflow_reply.warnings or []), *plan_warnings])
            )
            sources = _merge_sources(workflow_reply.sources, current_research_sources)
            workflow_reply.message = ensure_source_links(
                workflow_reply.message, sources
            )
            workflow_reply.sources = sources
            workflow_reply.actions = _strip_negated_workflow_actions(
                _filter_actions_for_plan(accumulated_actions, planned_kinds), message
            )
            workflow_reply.match = accumulated_match
            workflow_reply.resume = accumulated_resume
            workflow_reply.interview = accumulated_interview
            workflow_reply.trace = all_traces
            workflow_reply.active_specialist = (
                workflow_reply.active_specialist or "orchestrator"
            )
            record_active_specialist(context, workflow_reply.active_specialist)
            yield "delta", workflow_reply.message
            yield "result", workflow_reply
            return

        yield from self._compose_reply(
            context,
            message,
            warnings,
            summaries=summaries,
            traces=all_traces,
            sources=current_research_sources or None,
            actions=_filter_actions_for_plan(accumulated_actions, planned_kinds),
            artifacts={
                "match": accumulated_match,
                "resume": accumulated_resume,
                "interview": accumulated_interview,
            },
            extra_warnings=plan_warnings,
        )

    def _collect_stage(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
        warnings: list[str],
        traces: list[TraceStep],
    ) -> Generator[tuple[str, TraceStep], None, StageResult]:
        """Stream progress while keeping each stage's result local to this turn."""
        started = perf_counter()
        start = len(context.tool_calls)
        identity = {
            "taskId": stage.task_id,
            "taskKind": stage.task_kind,
            "owner": stage.owner,
        }
        response = None
        outcome = None
        sources = []
        for event, value in self._run_stage(stage, context, message, warnings):
            if event == "trace":
                value.metadata.update(identity)
                traces.append(value)
                yield event, value
            elif event == "result":
                response = value
            elif event == "stage_result":
                outcome = value
            elif event == "research_sources":
                sources = _merge_sources(sources, value) or []

        if outcome is None:
            # Legacy stage streams may still emit ChatResponse directly.
            calls = context.tool_calls[start:]
            if stage.workflow_tool:
                outcome = StageResult.workflow(stage.workflow_tool, response, calls)
            elif response:
                outcome = StageResult("success", response, calls)
            else:
                outcome = StageResult.tools(calls, sources)
        outcome.sources = _merge_sources(outcome.sources, sources) or []
        status = outcome.status
        label = {
            "success": "已完成",
            "skipped": "已跳过",
            "failed": "执行失败",
            "waiting_confirmation": "等待确认",
        }[status]
        diagnostics = {
            **identity,
            "stageStatus": status,
            "durationMs": elapsed_ms(started),
            "toolCount": len(outcome.calls),
        }
        if status == "failed":
            diagnostics["failureCode"] = (
                "tool_error"
                if any(not c.get("success") for c in outcome.calls)
                else "missing_artifact"
                if outcome.calls
                else "no_tool_executed"
            )
        terminal = TraceStep(
            step=f"agent.stage.{stage.owner}",
            status="completed" if status == "success" else "warning",
            summary=f"{stage.goal}：{label}",
            metadata=diagnostics,
        )
        traces.append(terminal)
        yield "trace", terminal
        return outcome

    def _run_stage(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
        warnings: list[str],
    ):
        yield (
            "trace",
            running_step(
                f"agent.stage.{stage.owner}",
                stage.goal,
                metadata={
                    "stageStatus": "running",
                    "workflowTool": stage.workflow_tool,
                },
            ),
        )
        if stage.owner == "orchestrator" and stage.task_kind == "match_recall":
            outcome = recall_match(context, message)
            yield (
                "trace",
                completed_step("agent.match_recall", "已回顾本会话的岗位匹配记录。"),
            )
            yield "stage_result", outcome
        elif stage.owner == "workflow" and stage.workflow_tool:
            specialist = specialist_id_for_tool(stage.workflow_tool)
            metadata = {"specialist": specialist, "taskKind": stage.task_kind}
            yield "trace", completed_step("agent.router", stage.goal, metadata=metadata)
            yield (
                "trace",
                running_step(
                    f"agent.specialist.{specialist}", stage.goal, metadata=metadata
                ),
            )
            yield from self._run_workflow_stage(stage, context, message, warnings)
        elif stage.owner == "memory":
            yield from self.memory.run(stage, context, message)
        elif stage.owner == "research":
            yield from self.research.run(stage, context, message)

    def _run_workflow_stage(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
        warnings: list[str],
    ) -> Iterator[tuple[str, TraceStep | StageResult | list[dict]]]:
        tool_name = stage.workflow_tool
        if not tool_name:
            return
        yield from self.workflows.run_stage(
            tool_name=tool_name,
            context=context,
            message=message,
            goal=stage.goal,
        )

    def _compose_reply(
        self,
        context: AgentContext,
        message: str,
        warnings: list[str],
        *,
        summaries: list[str] | None = None,
        traces: list[TraceStep] | None = None,
        sources: list[dict] | None = None,
        actions: list[ChatAction] | None = None,
        artifacts: dict[str, Any] | None = None,
        extra_warnings: list[str] | None = None,
    ):
        specialist = "chat" if summaries is None else "orchestrator"
        record_active_specialist(context, specialist)
        if sources:
            context.working_memory["currentResearchSources"] = sources
        if actions is None:
            tools = self._scoped_registry("chat").all_tools()
            actions = [
                ChatAction(actionType=t.name, description=t.label())
                for t in tools
                if t.category == "workflow"
            ][:3]
        actions = _strip_negated_workflow_actions(actions, message) or []
        trace = list(traces or [])
        trace.append(running_step("agent.answer", "正在组织回答…"))
        yield "trace", trace[-1]
        parts = []
        for chunk in ResponseComposer(self.engine).chunks(context, message, summaries):
            if chunk:
                parts.append(chunk)
                yield "delta", chunk
        text = ensure_source_links("".join(parts), sources)
        trace.append(completed_step("agent.answer", "回答已生成。"))
        yield "trace", trace[-1]
        yield (
            "result",
            ChatResponse(
                sessionId=context.session_id,
                message=text,
                actions=actions,
                trace=trace,
                activeSpecialist=specialist,
                sources=sources,
                **(artifacts or {}),
                warnings=list(
                    dict.fromkeys(
                        [
                            *(extra_warnings or []),
                            *[w for w in self.engine.warnings() if w not in warnings],
                        ]
                    )
                ),
            ),
        )

    def run_confirmed_tool(
        self,
        context: AgentContext,
        message: str,
        confirmed_action: dict[str, Any],
        *,
        claim: Callable[[str, str], None] | None = None,
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        """Route confirmed tool execution to the owning specialist."""
        pending = context.pending_tool_confirmation or {}
        tool_name = str(pending.get("tool") or "")
        specialist_id: SpecialistId = (
            specialist_id_for_tool(tool_name) if tool_name else "chat"
        )

        router_step = completed_step(
            "agent.router",
            f"确认执行路由：交由{SPECIALIST_LABELS[specialist_id]}处理「{tool_name or '未知工具'}」",
            metadata={"specialist": specialist_id, "confirmedTool": tool_name},
        )
        yield "trace", router_step

        specialist_step = running_step(
            f"agent.specialist.{specialist_id}",
            f"已交由{SPECIALIST_LABELS[specialist_id]}执行确认操作…",
            metadata={"specialist": specialist_id, "confirmedTool": tool_name},
        )
        yield "trace", specialist_step

        specialist = self._make_specialist(specialist_id)
        turn = ChatTurn(context, message)
        for event, payload in specialist.run_confirmed_tool(
            turn.context,
            message,
            confirmed_action,
            specialist_id=specialist_id,
            preamble_traces=[router_step, specialist_step],
            claim=claim,
        ):
            if event == "result":
                turn.commit(payload.message)
            yield event, payload
