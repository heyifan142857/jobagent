"""Interview workflow facade.

This package keeps the legacy ``app.workflows.interview`` import path stable
while implementation details live in focused submodules.
"""

import re
from collections.abc import Iterator
from typing import Any

from ...data_store import get_data_store
from ...llm import NarrativeEngine
from ...models import InterviewRequest, InterviewResponse, InterviewTurn, JobPosting, Reflection, TraceStep
from ...tools import (
    PARSE_RESUME_TOOL,
    SEARCH_INTERVIEW_EXPERIENCES_TOOL,
    SEARCH_INTERVIEW_QUESTIONS_TOOL,
)
from .agent import InterviewAgent, InterviewToolbox
from .display import format_interview_for_chat_display
from .history import (
    append_opening_to_conversation_session as _append_opening_to_conversation_session,
    collect_avoid_opening_questions as _collect_avoid_opening_questions,
)
from .questioning import (
    collect_prior_interview_questions as _collect_prior_interview_questions,
    norm_opening_key as _norm_opening_key,
    opening_similar_to_any as _opening_similar_to_any,
)
from .reflection import (
    build_reflexion_graph,
    count_substantive_candidate_answers as _count_substantive_candidate_answers,
    drop_trailing_agent_question as _drop_trailing_agent_question,
    last_scored_overall as _last_scored_overall,
    parse_llm_reflection as _parse_llm_reflection,
    parse_reflection_heuristic as _parse_reflection_heuristic,
    review_answers as _review_answers,
    review_answers_heuristic as _review_answers_heuristic,
    review_answers_with_llm as _review_answers_with_llm,
    run_interview_early_exit_completion_impl as _run_interview_early_exit_completion_impl,
    strip_scored_feedback_agent_rows as _strip_scored_feedback_agent_rows,
)
from .execution_plan import (
    InterviewExecutionPlan,
    InterviewPlanStep,
    apply_answer_to_plan,
    build_execution_plan,
    current_plan_step,
    execution_plan_summary,
    maybe_replan_after_answer,
    plan_completed,
    sync_competency_states_from_plan,
)
from .interview_plan import (
    InterviewCompetencySpec,
    InterviewCompetencyState,
    InterviewPlanSpec,
    InterviewPromptProfile,
    build_custom_plan_spec,
    build_default_plan_spec,
)
from .interview_prompting import InterviewPromptComposer
from .interview_store import serialize_interview_state
from .state import InterviewSessionState
from .types import (
    InterviewAgentDecision,
    InterviewAgentStep,
    InterviewAnswerEvaluation,
    InterviewBankSearch,
    InterviewFinalReflection,
    InterviewOpeningPlan,
    InterviewQuestionGeneration,
    InterviewResumeAnalysis,
    InterviewStepDecision,
    InterviewToolDecision,
)
from .workflow import (
    interview_target_rounds_from_plan_summary,
    iter_interview_reply_events_with_agent as _iter_interview_reply_events_with_agent,
    iter_interview_start_events_with_agent as _iter_interview_start_events_with_agent,
    reply_target_rounds as _reply_target_rounds,
)
# 与对话、面试页、全链路工作流共用的默认轮数
DEFAULT_INTERVIEW_ROUNDS = 7


def _resolve_job_context(target_job_id: str | None) -> JobPosting | None:
    if not target_job_id:
        return None
    store = get_data_store()
    if str(target_job_id).startswith("sha256:"):
        from ...tools import get_job_detail

        try:
            detail = get_job_detail(canonical_job_id=str(target_job_id))
            clean = {k: v for k, v in detail.items() if k != "jobRef"}
            return JobPosting.model_validate(clean)
        except ValueError:
            return None
    for job in store.load_jobs():
        if job.id == target_job_id:
            return job
    return None


def _get_target_role(request: InterviewRequest) -> str:
    job_context = _resolve_job_context(request.target_job_id)
    if job_context:
        return job_context.title
    if request.candidate:
        return request.candidate.target_role
    return "目标岗位"


def get_interview_agent() -> InterviewAgent:
    return InterviewAgent()


def run_interview_early_exit_completion(
    turns_raw: list[dict[str, Any]],
    target_role: str,
    resume_text: str | None,
    stored_plan_summary: str,
) -> tuple[list[dict[str, Any]], InterviewResponse, list[TraceStep]]:
    return get_interview_agent().complete_early_exit(
        turns_raw,
        target_role,
        resume_text,
        stored_plan_summary,
    )


def iter_interview_start_events(request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
    yield from get_interview_agent().start(request)


def iter_interview_reply_events(request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
    yield from get_interview_agent().reply(request)


def iter_interview_events(request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
    yield from get_interview_agent().iter_events(request)


def run_interview(request: InterviewRequest) -> InterviewResponse:
    return get_interview_agent().run(request)


__all__ = [
    "InterviewAgent",
    "InterviewToolbox",
    "InterviewSessionState",
    "InterviewCompetencySpec",
    "InterviewCompetencyState",
    "InterviewPlanSpec",
    "InterviewPromptProfile",
    "InterviewExecutionPlan",
    "InterviewPlanStep",
    "build_custom_plan_spec",
    "build_default_plan_spec",
    "build_execution_plan",
    "apply_answer_to_plan",
    "current_plan_step",
    "execution_plan_summary",
    "plan_completed",
    "sync_competency_states_from_plan",
    "serialize_interview_state",
    "maybe_replan_after_answer",
    "format_interview_for_chat_display",
    "get_interview_agent",
    "interview_target_rounds_from_plan_summary",
    "iter_interview_events",
    "iter_interview_reply_events",
    "iter_interview_start_events",
    "run_interview",
    "run_interview_early_exit_completion",
    "NarrativeEngine",
    "PARSE_RESUME_TOOL",
    "SEARCH_INTERVIEW_EXPERIENCES_TOOL",
    "SEARCH_INTERVIEW_QUESTIONS_TOOL",
    "_append_opening_to_conversation_session",
    "_collect_avoid_opening_questions",
    "_collect_prior_interview_questions",
    "_count_substantive_candidate_answers",
    "_drop_trailing_agent_question",
    "_get_target_role",
    "_iter_interview_reply_events_with_agent",
    "_iter_interview_start_events_with_agent",
    "_last_scored_overall",
    "_norm_opening_key",
    "_opening_similar_to_any",
    "_parse_llm_reflection",
    "_parse_reflection_heuristic",
    "_reply_target_rounds",
    "_resolve_job_context",
    "_review_answers",
    "_review_answers_heuristic",
    "_review_answers_with_llm",
    "_run_interview_early_exit_completion_impl",
    "_strip_scored_feedback_agent_rows",
]



