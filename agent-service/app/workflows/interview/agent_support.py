from __future__ import annotations

import logging
from typing import Any

from ...models import TraceStep
from ...workflow_tool_audit import invoke_tool_logged
from .context import InterviewRuntimeContext
from .state import InterviewSessionState
from .types import InterviewToolDecision

logger = logging.getLogger(__name__)


DEFAULT_INTERVIEW_ROUNDS = 7


InterviewContext = InterviewRuntimeContext


SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME = "search_interview_knowledge"


def _interview_knowledge_trace_metadata(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    metadata: dict[str, Any] = {
        "query": result.get("query"),
        "stage": result.get("stage"),
        "collection": result.get("collection"),
        "collectionsSearched": result.get("collectionsSearched") or [],
        "hitCount": result.get("count", 0),
    }
    if result.get("error"):
        metadata["error"] = str(result.get("error"))
    hits: list[dict[str, Any]] = []
    for item in (result.get("results") or [])[:3]:
        if not isinstance(item, dict):
            continue
        hits.append(
            {
                "title": item.get("title"),
                "section": item.get("section"),
                "collection": item.get("collection"),
                "score": item.get("score"),
                "url": item.get("url"),
                "snippet": str(item.get("snippet") or "")[:180],
            }
        )
    if hits:
        metadata["hits"] = hits
    return {key: value for key, value in metadata.items() if value not in (None, "", [])}


def _interview_memory_trace_step(context: InterviewContext, state: InterviewSessionState) -> TraceStep | None:
    requested = context.request.use_interview_memory
    profile = context.memory_profile_used or {}
    items = profile.get("interviewWeakPointItems") or []
    weak_points = [item["label"] for item in items if item.get("status") in {"active", "improving"}]
    if not weak_points:
        weak_points = [str(item) for item in (profile.get("interviewWeakPoints") or []) if str(item).strip()]
    latest_asset = context.memory_resume_asset_used or {}
    if context.use_interview_memory:
        if weak_points and latest_asset:
            summary = "已读取长期画像，使用过往面试薄弱点和最近简历定制本场面试。"
        elif weak_points:
            summary = "已读取长期画像，并将过往面试薄弱点作为本场关注方向。"
        elif latest_asset:
            summary = "已读取长期画像，并使用最近简历补充本场面试上下文。"
        else:
            summary = "已读取长期画像，本场未发现可注入的面试薄弱点或简历内容。"
    elif context.memory_disabled_reason == "disabled_by_interview_request":
        summary = "本场面试已关闭长期记忆，仅使用当前请求上下文。"
    elif context.memory_disabled_reason == "disabled_by_shared_memory":
        summary = "共享记忆已关闭，本场面试不读取长期画像。"
    else:
        summary = "本场面试未使用长期记忆。"
    return TraceStep(
        step="memory.context",
        status="completed",
        summary=summary,
        toolCalls=[],
        warnings=[],
        metadata={
            "requestedUseInterviewMemory": requested,
            "effectiveUseInterviewMemory": bool(context.use_interview_memory),
            "memorySharingEnabled": bool(context.memory_sharing_enabled),
            "disabledReason": context.memory_disabled_reason,
            "interviewWeakPoints": weak_points[:8],
            "activeResumeAssetId": latest_asset.get("id"),
            "activeResumeTitle": latest_asset.get("title") or latest_asset.get("fileName"),
            "focusInstructions": list(
                state.plan_spec.prompt_profile.focus_instructions if state.plan_spec.prompt_profile else []
            ),
        },
    )


def _type_trace_metadata(state) -> dict[str, Any]:
    from .execution_plan import current_plan_step

    step = current_plan_step(state)
    if step and step.metadata:
        return {
            "interviewType": step.metadata.get("interviewType"),
            "typePhase": step.metadata.get("typePhase"),
            "questionConstraints": step.metadata.get("questionConstraints"),
            "scoringFocus": step.metadata.get("scoringFocus"),
        }
    from .interview_plan import get_strategy

    strategy = get_strategy(state.plan_spec.interview_type if state.plan_spec else "simple")
    return {
        "interviewType": state.plan_spec.interview_type if state.plan_spec else "simple",
        "typePhase": "",
        "questionConstraints": strategy.question_constraints,
        "scoringFocus": strategy.scoring_focus,
    }


def _competency_context(
    state: InterviewSessionState,
) -> tuple[str | None, list[str] | None, list[str] | None]:
    current_id = state.current_competency_id
    if not current_id:
        return None, None, None
    for spec in state.plan_spec.competencies:
        if spec.id == current_id:
            return spec.name, list(spec.rubric), list(spec.probe_hints)
    return None, None, None


def _coverage_summary_text(state: InterviewSessionState) -> str | None:
    from .state import compute_competency_coverage

    covered = [cs for cs in state.competency_states if cs.status == "covered"]
    covered_names: list[str] = []
    for cs in covered:
        for spec in state.plan_spec.competencies:
            if spec.id == cs.spec_id:
                covered_names.append(spec.name)
                break
    probing = [cs for cs in state.competency_states if cs.status == "probing"]
    probing_names: list[str] = []
    for cs in probing:
        for spec in state.plan_spec.competencies:
            if spec.id == cs.spec_id:
                probing_names.append(spec.name)
                break
    weak = [cs for cs in state.competency_states if cs.status == "weak"]
    weak_names: list[str] = []
    for cs in weak:
        for spec in state.plan_spec.competencies:
            if spec.id == cs.spec_id:
                weak_names.append(spec.name)
                break
    parts: list[str] = []
    if covered_names:
        parts.append(f"已覆盖：{', '.join(covered_names)}")
    if probing_names:
        parts.append(f"考察中：{', '.join(probing_names)}")
    if weak_names:
        parts.append(f"薄弱：{', '.join(weak_names)}")
    uncovered = [
        spec.name
        for spec in state.plan_spec.competencies
        if spec.id not in {cs.spec_id for cs in state.competency_states if cs.status != "uncovered"}
    ]
    if uncovered:
        parts.append(f"待考察：{', '.join(uncovered)}")
    coverage = compute_competency_coverage(state)
    parts.append(f"覆盖率：{coverage:.0%}")
    return "；".join(parts)


def _minimum_required_rounds(state: InterviewSessionState) -> int:
    target = max(1, min(20, state.target_rounds or DEFAULT_INTERVIEW_ROUNDS))
    return min(target, 3)


def _current_competency_state(state: InterviewSessionState):
    current_id = state.current_competency_id
    if not current_id:
        return None
    return next((cs for cs in state.competency_states if cs.spec_id == current_id), None)


class InterviewToolbox:
    """Executes interview tools with workflow audit logging."""

    def execute(self, decision: InterviewToolDecision, session_id: int | None) -> Any:
        logger.info(
            "interview_agent.tool_call name=%s reason=%s source=%s",
            decision.name,
            decision.reason,
            decision.source,
        )
        return invoke_tool_logged(
            decision.tool,
            decision.arguments,
            source=decision.source,
            session_id=session_id,
        )
