from typing import Any

from fastapi import Body, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..backend_store import get_backend_store
from ..models import (
    InterviewEarlyExitApiPayload,
    InterviewReplyApiPayload,
    InterviewStartApiPayload,
    UpdateInterviewApiPayload,
)
from ..streaming import result_event, trace_event
from .api_common import _api_limiter


def list_interviews(
    candidateId: int | None = None,
    status: str | None = None,
    limit: int = 20,
    includeArchived: bool = False,
) -> list[dict[str, Any]]:
    return get_backend_store().list_interview_sessions(
        candidate_id=candidateId,
        status=status,
        limit=limit,
        include_archived=includeArchived,
    )


def update_interview(session_id: int, payload: UpdateInterviewApiPayload = Body(...)) -> dict[str, Any]:
    updated = get_backend_store().update_interview_metadata(
        session_id,
        title=payload.title,
        tags=payload.tags,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


def archive_interview(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_interview_session(session_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


def restore_interview(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_interview_session(session_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


@_api_limiter.limit("20/minute")
def start_interview(request: Request, payload: InterviewStartApiPayload = Body(...)) -> dict[str, Any]:
    from ..services.interview_session_service import start_interview_session

    return start_interview_session(payload)


@_api_limiter.limit("20/minute")
def start_interview_stream(
    request: Request, payload: InterviewStartApiPayload = Body(...)
) -> StreamingResponse:
    from ..services.interview_session_service import start_interview_session

    out = start_interview_session(payload)
    return _payload_stream(out)


def _payload_stream(out: dict[str, Any]) -> StreamingResponse:
    def generate():
        for step in out.get("trace") or []:
            yield trace_event(step)
        yield result_event(out)

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@_api_limiter.limit("20/minute")
def reply_interview(request: Request, session_id: int, payload: InterviewReplyApiPayload) -> dict[str, Any]:
    from ..services.interview_session_service import reply_interview_session

    return reply_interview_session(session_id, payload, sync_conversation=True)


@_api_limiter.limit("20/minute")
def reply_interview_stream(
    request: Request, session_id: int, payload: InterviewReplyApiPayload
) -> StreamingResponse:
    from ..services.interview_session_service import reply_interview_session

    out = reply_interview_session(session_id, payload, sync_conversation=True)
    return _payload_stream(out)


def interview_early_exit(
    session_id: int,
    payload: InterviewEarlyExitApiPayload = Body(default_factory=InterviewEarlyExitApiPayload),
) -> dict[str, Any]:
    from ..services.interview_session_service import early_exit_session

    return early_exit_session(
        session_id, payload.conversationSessionId or payload.chatSessionId, sync_conversation=True
    )


def get_interview(session_id: int) -> dict[str, Any]:
    from ..services.interview_session_service import build_session_payload

    return build_session_payload(session_id)
