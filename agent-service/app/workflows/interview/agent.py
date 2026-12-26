from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ...agent.context_adapter import InterviewContextAdapter
from ...agent.registry import get_global_registry
from ...agent.runtime import BaseAgentRuntime
from ...agent.tool_scopes import INTERVIEW_AGENT_TOOL_NAMES
from ...llm import NarrativeEngine
from ...models import InterviewRequest, InterviewResponse, TraceStep
from ...workflow_tool_audit import invoke_tool_logged
from .agent_support import (
    DEFAULT_INTERVIEW_ROUNDS,
    SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
    InterviewContext,
    InterviewToolbox,
    _competency_context,
    _coverage_summary_text,
    _current_competency_state,
    _interview_knowledge_trace_metadata,
    _interview_memory_trace_step,
    _minimum_required_rounds,
    _type_trace_metadata,
    logger,
)
from .answering import AnsweringMixin
from .context import InterviewContextBuilder
from .decisions import DecisionsMixin
from .interview_prompting import InterviewPromptComposer
from .interview_store import DefaultInterviewStateStore, InterviewStateRef
from .opening import OpeningMixin
from .questioning import norm_opening_key as _norm_opening_key
from .session_events import SessionEventsMixin
from .state import InterviewSessionState
from .tool_execution import InterviewToolExecutor
from .tool_policy import ToolPolicyMixin
from .types import InterviewAgentStep, InterviewToolDecision


class InterviewAgent(
    OpeningMixin, ToolPolicyMixin, DecisionsMixin, AnsweringMixin, SessionEventsMixin, BaseAgentRuntime
):
    """Interview-specific agent boundary.

    The backend owns persistence and lifecycle. This agent owns interview
    context assembly, tool-use decisions, tool execution, question planning,
    answer evaluation and final reflection.
    """

    def __init__(
        self, toolbox: InterviewToolbox | None = None, engine: NarrativeEngine | None = None, state_store=None
    ) -> None:
        super().__init__(
            engine=engine or NarrativeEngine(),
            registry=get_global_registry(),
            allowed_tools=INTERVIEW_AGENT_TOOL_NAMES,
            tool_running_summaries={
                "search_interview_questions": "正在检索面试题...",
                "search_interview_experiences": "正在检索面经...",
                "search_interview_knowledge": "正在检索面试知识库...",
                "read_portrait": "正在读取求职档案...",
                "read_user_profile": "正在读取长期档案...",
                "fetch_job_jd": "正在读取岗位 JD...",
            },
        )
        self.context_adapter = InterviewContextAdapter()
        self.context_builder = InterviewContextBuilder(
            default_rounds=DEFAULT_INTERVIEW_ROUNDS,
            avoid_key=_norm_opening_key,
        )
        self.toolbox = toolbox
        self._tool_executor = InterviewToolExecutor(self)
        self.workflow_toolbox = InterviewToolbox()
        self.state_store = state_store or DefaultInterviewStateStore()

    def build_context(self, request: InterviewRequest) -> InterviewContext:
        return self.context_builder.build(request)

    def build_state(self, context: InterviewContext) -> InterviewSessionState:
        persisted = self.load_state(context)
        return InterviewSessionState.from_context(context, persisted_state=persisted)

    def resolve_state_ref(self, context: InterviewContext) -> InterviewStateRef | None:
        request = context.request
        if request.interview_session_id:
            return InterviewStateRef("interview_session", request.interview_session_id)
        if request.conversation_session_id:
            return InterviewStateRef("conversation", request.conversation_session_id)
        return None

    def load_state(self, context: InterviewContext) -> dict | None:
        ref = self.resolve_state_ref(context)
        if ref is None:
            return None
        return self.state_store.load(ref)

    def save_state(self, context: InterviewContext, state: InterviewSessionState) -> None:
        ref = self.resolve_state_ref(context)
        if ref is not None:
            self.state_store.save(ref, state)

    def decide_step(
        self,
        context: InterviewContext,
        state: InterviewSessionState | None = None,
    ) -> InterviewAgentStep:
        """Unified decision entry point for the interview agent loop."""
        if state is None:
            state = self.build_state(context)
        phase = state.phase

        if phase == "opening":
            return InterviewAgentStep(
                phase="pending",
                next_action="pending",
                tool_decisions=[],
                step_decision=None,
                state=state,
            )

        tool_plan_phase = "reply_follow_up"
        step_decision = self.decide_next_step(context, state=state)
        if step_decision.action == "finish":
            return InterviewAgentStep(
                phase="completed",
                next_action="finish",
                tool_decisions=[],
                step_decision=step_decision,
                state=state,
            )
        tool_decisions = self.decide_tools(context, phase=tool_plan_phase, state=state)
        return InterviewAgentStep(
            phase=phase,
            next_action="follow_up",
            tool_decisions=tool_decisions,
            step_decision=step_decision,
            state=state,
        )

    def require_tool_decision(
        self,
        decisions: list[InterviewToolDecision],
        name: str,
    ) -> InterviewToolDecision:
        for decision in decisions:
            if decision.name == name:
                return decision
        raise ValueError(f"InterviewAgent did not choose required tool '{name}'")

    def with_arguments(self, decision: InterviewToolDecision, **updates: Any) -> InterviewToolDecision:
        arguments = dict(decision.arguments)
        arguments.update(updates)
        return InterviewToolDecision(
            name=decision.name,
            reason=decision.reason,
            tool=decision.tool,
            arguments=arguments,
            source=decision.source,
        )

    def call_tool(self, decision: InterviewToolDecision, context: InterviewContext) -> Any:
        return self._tool_executor.execute(decision, context)

    def iter_events(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        if request.action == "start":
            yield from self.start(request)
            return
        yield from self.reply(request)

    def start(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        yield from self.iter_start_events(request)

    def reply(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        yield from self.iter_reply_events(request)

    def complete_early_exit(
        self,
        turns_raw: list[dict[str, Any]],
        target_role: str,
        resume_text: str | None,
        stored_plan_summary: str,
    ) -> tuple[list[dict[str, Any]], InterviewResponse, list[TraceStep]]:
        from .reflection import run_interview_early_exit_completion_impl

        return run_interview_early_exit_completion_impl(
            turns_raw,
            target_role,
            resume_text,
            stored_plan_summary,
        )

    def run(self, request: InterviewRequest) -> InterviewResponse:
        final_result: InterviewResponse | None = None
        for event, payload in self.iter_events(request):
            if event == "result":
                final_result = payload

        if final_result is None:
            raise ValueError("Interview workflow did not produce a result")

        return final_result
