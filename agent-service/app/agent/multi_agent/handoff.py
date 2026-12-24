"""Specialist handoff: suggest next agent and record active specialist."""

from __future__ import annotations

from typing import Any

from ...models import ChatAction, MatchResponse, ResumeResponse
from .router import SPECIALIST_LABELS, SpecialistId

HANDOFF_PROMPTS: dict[str, str] = {
    "handoff_resume": "请简历优化专员根据刚才的匹配结果，帮我优化简历",
    "handoff_interview": "请针对刚才匹配的岗位，帮我开始模拟面试",
    "handoff_match": "请岗位匹配专员帮我重新匹配岗位",
}

HANDOFF_LABELS: dict[str, str] = {
    "handoff_resume": "交给简历专员优化",
    "handoff_interview": "开始模拟面试",
    "handoff_match": "重新匹配岗位",
}


def suggest_handoff_actions(
    specialist_id: str | None,
    *,
    match_result: MatchResponse | None,
    resume_result: ResumeResponse | None,
    interview_pending: bool = False,
) -> list[ChatAction]:
    """Build one-click handoff actions after a specialist completes."""
    if not specialist_id:
        return []

    actions: list[ChatAction] = []
    if specialist_id == "match" and match_result and match_result.matches:
        actions.append(
            ChatAction(
                actionType="handoff_resume",
                description=HANDOFF_LABELS["handoff_resume"],
            )
        )
        if not interview_pending:
            actions.append(
                ChatAction(
                    actionType="handoff_interview",
                    description=HANDOFF_LABELS["handoff_interview"],
                )
            )
    elif specialist_id == "resume" and resume_result and not interview_pending:
        actions.append(
            ChatAction(
                actionType="handoff_interview",
                description=HANDOFF_LABELS["handoff_interview"],
            )
        )
    return actions


def handoff_message(action_type: str) -> str:
    return HANDOFF_PROMPTS.get(action_type, "请继续帮我处理求职相关任务")


def handoff_trace_summary(from_id: SpecialistId, to_id: SpecialistId) -> str:
    from_label = SPECIALIST_LABELS.get(from_id, from_id)
    to_label = SPECIALIST_LABELS.get(to_id, to_id)
    return f"{from_label}已完成本阶段，移交给{to_label}继续处理。"


def record_active_specialist(context: Any, specialist_id: str | None) -> None:
    if not specialist_id:
        return
    wm = dict(context.working_memory or {})
    wm["activeSpecialist"] = specialist_id
    context.working_memory = wm
    if hasattr(context, "refresh_working_memory"):
        context.refresh_working_memory()
