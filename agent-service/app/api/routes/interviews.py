import json
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from ...backend_store import get_backend_store
from ...models import CandidateProfile, InterviewEarlyExitApiPayload, InterviewReplyApiPayload, InterviewRequest, InterviewStartApiPayload, InterviewTurn, UpdateInterviewApiPayload
from ...workflows.interview import (
    DEFAULT_INTERVIEW_ROUNDS,
    interview_target_rounds_from_plan_summary,
    iter_interview_events,
    run_interview,
)
from ..deps import api_limiter
from ..http_stream import single_result_stream, stream
from ..interview_sync import (
    existing_interview_for_launch,
    patch_conversation_active_interview,
    persist_interview,
    reply_stream_result,
    sync_interview_result_to_conversation,
)
from ..serializers import candidate_from_payload, optional_int

router = APIRouter()


@router.get("/interviews")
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


@router.patch("/interviews/{session_id}")
def update_interview(session_id: int, payload: UpdateInterviewApiPayload = Body(...)) -> dict[str, Any]:
    updated = get_backend_store().update_interview_metadata(
        session_id,
        title=payload.title,
        tags=payload.tags,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


@router.post("/interviews/{session_id}/archive")
def archive_interview(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_interview_session(session_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


@router.post("/interviews/{session_id}/restore")
def restore_interview(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_interview_session(session_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


@router.post("/interviews/start")
@api_limiter.limit("20/minute")
def start_interview(request: Request, payload: InterviewStartApiPayload = Body(...)) -> dict[str, Any]:
    existing_id = existing_interview_for_launch(payload.model_dump(by_alias=True))
    if existing_id is not None:
        return get_interview(existing_id)
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    resume_asset_id = optional_int(payload.resumeAssetId)
    avoid_list = payload.avoidFirstQuestions
    rounds = payload.rounds if payload.rounds > 0 else DEFAULT_INTERVIEW_ROUNDS
    interview_request = InterviewRequest(
        action="start",
        candidate=candidate_from_payload(candidate_dict),
        targetJobId=payload.targetJobId,
        resumeText=payload.resumeText,
        rounds=rounds,
        avoidFirstQuestions=avoid_list or None,
        history=[],
        answer=None,
        finishAfterAnswer=False,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        interviewType=payload.interviewType or "simple",
        focusInstructions=payload.focusInstructions,
        avoidInstructions=payload.avoidInstructions,
        customInstructions=payload.customInstructions,
        competencies=payload.competencies,
    )
    conv_session_id = payload.conversationSessionId or payload.chatSessionId or payload.sessionId
    return persist_interview(
        candidate_id,
        payload.targetJobId,
        payload.resumeText,
        candidate_dict,
        run_interview(interview_request),
        conv_session_id,
        resume_asset_id,
        payload.metadata,
    )


@router.post("/interviews/start/stream")
@api_limiter.limit("20/minute")
def start_interview_stream(request: Request, payload: InterviewStartApiPayload = Body(...)):
    existing_id = existing_interview_for_launch(payload.model_dump(by_alias=True))
    if existing_id is not None:
        return single_result_stream(get_interview(existing_id))
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    resume_asset_id = optional_int(payload.resumeAssetId)
    avoid_list = payload.avoidFirstQuestions
    rounds = payload.rounds if payload.rounds > 0 else DEFAULT_INTERVIEW_ROUNDS
    interview_request = InterviewRequest(
        action="start",
        candidate=candidate_from_payload(candidate_dict),
        targetJobId=payload.targetJobId,
        resumeText=payload.resumeText,
        rounds=rounds,
        avoidFirstQuestions=avoid_list or None,
        history=[],
        answer=None,
        finishAfterAnswer=False,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        interviewType=payload.interviewType or "simple",
        focusInstructions=payload.focusInstructions,
        avoidInstructions=payload.avoidInstructions,
        customInstructions=payload.customInstructions,
        competencies=payload.competencies,
    )
    conv_session_id = payload.conversationSessionId or payload.chatSessionId or payload.sessionId
    return stream(
        iter_interview_events(interview_request),
        lambda response: persist_interview(
            candidate_id,
            payload.targetJobId,
            payload.resumeText,
            candidate_dict,
            response,
            conv_session_id,
            resume_asset_id,
            payload.metadata,
        ),
    )


@router.post("/interviews/{session_id}/reply")
@api_limiter.limit("20/minute")
def reply_interview(request: Request, session_id: int, payload: InterviewReplyApiPayload) -> dict[str, Any]:
    session = get_backend_store().get_interview_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    turns = get_backend_store().get_interview_turns(session_id)
    turns.append({"speaker": "candidate", "content": payload.answer or "", "score": None, "feedback": None})
    candidate_json = json.loads(session["candidate_json"]) if session["candidate_json"] else None
    pr = payload.plannedRounds or payload.rounds
    stored_plan = session["plan_summary"] or ""
    reply_rounds = int(pr) if isinstance(pr, int) and pr > 0 else interview_target_rounds_from_plan_summary(stored_plan)
    conv_id = payload.conversationSessionId or payload.chatSessionId or session["conversation_session_id"]
    interview_request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile.model_validate(candidate_json) if candidate_json else None,
        targetJobId=session["job_posting_id"],
        resumeText=session["resume_text"],
        rounds=reply_rounds,
        basePlanSummary=stored_plan,
        history=[InterviewTurn.model_validate(turn) for turn in turns],
        answer=payload.answer,
        finishAfterAnswer=payload.finishAfterAnswer,
        conversationSessionId=conv_id,
        interviewSessionId=session_id,
    )
    response = run_interview(interview_request)
    response_payload = response.model_dump(by_alias=True)
    merged_turns = turns + response_payload.get("turns", [])
    out_status = response_payload.get("status") or "in_progress"
    if out_status == "completed":
        plan_for_db = (response_payload.get("planSummary") or "").strip() or stored_plan
    else:
        plan_for_db = stored_plan or (response_payload.get("planSummary") or "").strip()
    get_backend_store().update_interview_session(
        session_id,
        status=out_status,
        plan_summary=plan_for_db,
        current_question=response_payload.get("nextQuestion"),
        overall_score=response_payload.get("overallScore"),
        turns=merged_turns,
        reflection=response_payload.get("reflection"),
    )
    sync_interview_result_to_conversation(conv_id, session_id, response_payload, merged_turns)
    fresh_row = get_backend_store().get_interview_session(session_id)
    fresh_meta = json.loads(fresh_row["metadata_json"]) if fresh_row and fresh_row["metadata_json"] else {}
    return {
        "sessionId": session_id,
        "status": response_payload.get("status"),
        "planSummary": response_payload.get("planSummary"),
        "nextQuestion": response_payload.get("nextQuestion"),
        "overallScore": response_payload.get("overallScore"),
        "turns": merged_turns,
        "reflection": response_payload.get("reflection"),
        "trace": response_payload.get("trace") or [],
        "warnings": response_payload.get("warnings") or [],
        "metadata": fresh_meta,
        "executionPlan": response_payload.get("executionPlan") or fresh_meta.get("interview_state", {}).get("execution_plan"),
        "currentPlanStep": response_payload.get("currentPlanStep"),
    }


@router.post("/interviews/{session_id}/early-exit")
def interview_early_exit(
    session_id: int,
    payload: InterviewEarlyExitApiPayload = Body(default_factory=InterviewEarlyExitApiPayload),
) -> dict[str, Any]:
    store = get_backend_store()
    session_row = store.get_interview_session(session_id)
    if session_row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    if session_row["status"] != "in_progress":
        raise HTTPException(status_code=400, detail="Interview not in progress")

    turns_before = store.get_interview_turns(session_id)
    from ...workflows.interview import _count_substantive_candidate_answers, run_interview_early_exit_completion

    cand_n = _count_substantive_candidate_answers(turns_before)
    conv_raw = payload.conversationSessionId or payload.chatSessionId or session_row["conversation_session_id"]
    try:
        conv_int = int(conv_raw) if conv_raw is not None else None
    except (TypeError, ValueError):
        conv_int = None

    if cand_n == 0:
        store.mark_interview_session_abandoned(session_id)
        patch_conversation_active_interview(conv_int, None)
        return {
            "sessionId": session_id,
            "status": "abandoned",
            "planSummary": "面试已提前结束（尚无实质作答）",
            "nextQuestion": None,
            "overallScore": None,
            "turns": turns_before,
            "reflection": None,
            "trace": [],
            "warnings": ["没有可复盘的实质作答，面试已提前结束。"],
        }

    cand_json = session_row["candidate_json"]
    tr = ""
    if cand_json:
        try:
            data = json.loads(cand_json)
            tr = (data.get("targetRole") or data.get("target_role") or "").strip()
        except (json.JSONDecodeError, TypeError):
            tr = ""
    target_role = tr or "目标岗位"

    merged_turns, resp, _trace_steps = run_interview_early_exit_completion(
        turns_before,
        target_role,
        session_row["resume_text"],
        session_row["plan_summary"] or "",
    )
    payload_out = resp.model_dump(by_alias=True)
    plan_for_db = (payload_out.get("planSummary") or "").strip() or (session_row["plan_summary"] or "")
    store.update_interview_session(
        session_id,
        status="completed",
        plan_summary=plan_for_db,
        current_question=None,
        overall_score=payload_out.get("overallScore"),
        turns=merged_turns,
        reflection=payload_out.get("reflection"),
    )
    patch_conversation_active_interview(conv_int, None)
    sync_interview_result_to_conversation(conv_int, session_id, payload_out, merged_turns)
    return {
        "sessionId": session_id,
        "status": payload_out.get("status"),
        "planSummary": payload_out.get("planSummary"),
        "nextQuestion": payload_out.get("nextQuestion"),
        "overallScore": payload_out.get("overallScore"),
        "turns": merged_turns,
        "reflection": payload_out.get("reflection"),
        "trace": payload_out.get("trace") or [],
        "warnings": payload_out.get("warnings") or [],
    }


@router.post("/interviews/{session_id}/reply/stream")
@api_limiter.limit("20/minute")
def reply_interview_stream(request: Request, session_id: int, payload: InterviewReplyApiPayload):
    session = get_backend_store().get_interview_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    turns = get_backend_store().get_interview_turns(session_id)
    turns.append({"speaker": "candidate", "content": payload.answer or "", "score": None, "feedback": None})
    candidate_json = json.loads(session["candidate_json"]) if session["candidate_json"] else None
    pr = payload.plannedRounds or payload.rounds
    stored_plan = session["plan_summary"] or ""
    reply_rounds = int(pr) if isinstance(pr, int) and pr > 0 else interview_target_rounds_from_plan_summary(stored_plan)
    conv_id = payload.conversationSessionId or payload.chatSessionId or session["conversation_session_id"]
    interview_request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile.model_validate(candidate_json) if candidate_json else None,
        targetJobId=session["job_posting_id"],
        resumeText=session["resume_text"],
        rounds=reply_rounds,
        basePlanSummary=stored_plan,
        history=[InterviewTurn.model_validate(turn) for turn in turns],
        answer=payload.answer,
        finishAfterAnswer=payload.finishAfterAnswer,
        conversationSessionId=conv_id,
        interviewSessionId=session_id,
    )
    return stream(iter_interview_events(interview_request), lambda response: reply_stream_result(session_id, payload, response))


@router.get("/interviews/{session_id}")
def get_interview(session_id: int) -> dict[str, Any]:
    session = get_backend_store().get_interview_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    reflection = json.loads(session["reflection_json"]) if session["reflection_json"] else None
    tags = json.loads(session["tags_json"]) if session["tags_json"] else []
    metadata = json.loads(session["metadata_json"]) if session["metadata_json"] else {}
    return {
        "sessionId": session_id,
        "candidateId": session["candidate_profile_id"],
        "resumeAssetId": session["resume_asset_id"],
        "conversationSessionId": session["conversation_session_id"],
        "targetJobId": session["job_posting_id"],
        "title": session["title"],
        "status": session["status"],
        "planSummary": session["plan_summary"],
        "nextQuestion": session["current_question"],
        "overallScore": session["overall_score"],
        "turns": get_backend_store().get_interview_turns(session_id),
        "reflection": reflection,
        "tags": tags,
        "metadata": metadata,
        "executionPlan": metadata.get("interview_state", {}).get("execution_plan"),
        "archivedAt": session["archived_at"],
        "deletedAt": session["deleted_at"],
        "createdAt": session["created_at"],
        "updatedAt": session["updated_at"],
        "trace": [],
        "warnings": [],
    }
