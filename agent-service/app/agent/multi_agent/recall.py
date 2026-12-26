"""Recall matching results without executing another matching workflow."""

from ...models import ChatResponse, MatchResponse
from ..context import AgentContext
from ..match_recall import (
    format_match_recall_reply,
    has_stored_match_report,
    maybe_apply_active_job_from_recall,
)
from ..stage_result import StageResult


def recall_match(context: AgentContext, message: str) -> StageResult:
    if not has_stored_match_report(context):
        return StageResult(
            "skipped",
            ChatResponse(
                sessionId=context.session_id,
                message="当前会话里还没有岗位匹配记录。你可以先说「帮我匹配岗位」。",
                activeSpecialist="chat",
            ),
        )
    maybe_apply_active_job_from_recall(context, message)
    from ..match_recall import get_last_match_report

    report = get_last_match_report(context) or {}
    stored = context.get_tool_result("match_jobs")
    match = (
        MatchResponse.model_validate(stored)
        if report.get("source") != "search"
        and isinstance(stored, dict)
        and stored.get("matches")
        else None
    )
    return StageResult(
        "success",
        ChatResponse(
            sessionId=context.session_id,
            message=format_match_recall_reply(context, message),
            match=match,
            activeSpecialist="match",
        ),
    )
