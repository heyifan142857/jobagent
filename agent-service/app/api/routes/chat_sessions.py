from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from ...agent.multi_agent.handoff import suggest_handoff_actions
from ...backend_store import get_backend_store
from ...models import ChatRequest, MatchResponse, ResumeResponse
from ...workflows.chat import abandon_conversation_interviews, iter_chat_events, run_chat
from ..deps import api_limiter
from ..http_stream import stream
from ..serializers import chat_interview_metadata, chat_response, match_response, resume_response
from ..session_presenters import (
    agent_preferences_from_context,
    build_fallback_portrait,
    display_profile_from_session,
    resolve_session_portrait,
    session_messages,
    session_user_profile,
)

router = APIRouter()


@router.get("/chat/sessions")
def list_chat_sessions(limit: int = 20, includeArchived: bool = False) -> list[dict[str, Any]]:
    sessions = get_backend_store().list_conversations(limit=limit, include_archived=includeArchived)
    store = get_backend_store()
    enriched: list[dict[str, Any]] = []
    for session in sessions:
        saved = store.get_conversation(session["id"])
        context = saved["context"] if saved else {}
        dialogue = context.get("conversation_messages") or context.get("history") or []
        if not dialogue:
            continue
        user_profile = session_user_profile(context, session["id"])
        portrait = resolve_session_portrait(
            context,
            user_profile,
            session_id=session["id"],
            candidate_id=saved.get("candidateId") if saved else None,
            store=store,
        )
        enriched.append(
            {
                **session,
                "displayProfile": display_profile_from_session(
                    context,
                    user_profile,
                    portrait,
                    session_id=session["id"],
                    candidate_id=saved.get("candidateId") if saved else None,
                ),
                "portrait": portrait,
            }
        )
    return enriched


@router.post("/chat/sessions")
def create_chat_session() -> dict[str, Any]:
    from ...agent.context import AgentContext
    from ...profile_identity import DEFAULT_PROFILE_USER_ID

    context = AgentContext()
    session_id = get_backend_store().create_conversation(context.to_dict())
    context.session_id = session_id
    store = get_backend_store()
    user_profile = store.read_user_profile(DEFAULT_PROFILE_USER_ID)
    # 新会话 UI 不继承他人长期画像（仅在本会话上传/对话后再绑定 person:*）
    user_profile = {
        **user_profile,
        "userId": DEFAULT_PROFILE_USER_ID,
        "basicInfo": {**(user_profile.get("basicInfo") or {}), "name": "同学"},
        "skills": [],
        "memorySummary": "",
        "careerGoals": {
            **(user_profile.get("careerGoals") or {}),
            "targetRoles": [],
        },
    }
    portrait = build_fallback_portrait(user_profile, session_id=session_id, candidate_id=None)
    return {
        "id": session_id,
        "sessionId": session_id,
        "title": "新会话",
        "summary": "",
        "messages": [],
        "profile": user_profile,
        "userProfile": user_profile,
        "resumeText": None,
        "portrait": portrait,
        "archivedAt": None,
        "pinnedAt": None,
        "stage": None,
        "tags": [],
        "trace": [],
    }


@router.get("/chat/sessions/{session_id}")
def get_chat_session(session_id: int) -> dict[str, Any]:
    saved = get_backend_store().get_conversation(session_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    context = saved["context"]
    user_profile = session_user_profile(context, session_id)
    portrait = resolve_session_portrait(
        context,
        user_profile,
        session_id=session_id,
        candidate_id=saved.get("candidateId"),
    )
    display_profile = display_profile_from_session(
        context, user_profile, portrait, session_id=saved["id"], candidate_id=saved.get("candidateId")
    )
    match_result_transformed = None
    raw_match = (context.get("tool_results") or {}).get("match_jobs")
    if raw_match and isinstance(raw_match, dict) and raw_match.get("matches"):
        try:
            match_obj = MatchResponse.model_validate(raw_match)
            match_result_transformed = match_response(saved.get("candidateId"), match_obj, persist=False)
        except Exception:
            pass

    resume_result_transformed = None
    raw_resume = (context.get("tool_results") or {}).get("generate_resume")
    if raw_resume and isinstance(raw_resume, dict) and raw_resume.get("structuredResume"):
        try:
            resume_obj = ResumeResponse.model_validate(raw_resume)
            resume_result_transformed = resume_response(
                saved.get("candidateId"),
                context.get("target_job_id"),
                resume_obj,
                persist=False,
            )
        except Exception:
            pass

    wm = context.get("working_memory") or {}
    active_specialist = wm.get("activeSpecialist")
    match_obj_for_handoff = None
    resume_obj_for_handoff = None
    if raw_match and isinstance(raw_match, dict) and raw_match.get("matches"):
        try:
            match_obj_for_handoff = MatchResponse.model_validate(raw_match)
        except Exception:
            pass
    if raw_resume and isinstance(raw_resume, dict) and raw_resume.get("structuredResume"):
        try:
            resume_obj_for_handoff = ResumeResponse.model_validate(raw_resume)
        except Exception:
            pass
    suggested_actions = [
        action.model_dump(by_alias=True)
        for action in suggest_handoff_actions(
            active_specialist,
            match_result=match_obj_for_handoff,
            resume_result=resume_obj_for_handoff,
            interview_pending=bool(wm.get("activeInterviewSessionId")),
        )
    ]

    return {
        "id": saved["id"],
        "sessionId": saved["id"],
        "candidateId": saved.get("candidateId"),
        "title": saved.get("title"),
        "summary": saved.get("summary"),
        "messages": session_messages(context),
        "profile": context.get("candidate") or user_profile,
        "userProfile": user_profile,
        "displayProfile": display_profile,
        "resumeText": context.get("resume_text"),
        "activeResumeAssetId": context.get("active_resume_asset_id"),
        "artifacts": context.get("artifacts") or [],
        "activeArtifacts": context.get("active_artifacts") or {},
        "targetJobId": context.get("target_job_id"),
        "completedWorkflows": context.get("completed_workflows") or [],
        "matchResult": match_result_transformed,
        "resumeResult": resume_result_transformed,
        "activeSpecialist": active_specialist,
        "suggestedActions": suggested_actions,
        "portrait": portrait,
        "archivedAt": saved.get("archivedAt"),
        "pinnedAt": saved.get("pinnedAt"),
        "stage": saved.get("stage"),
        "tags": saved.get("tags") or [],
        "createdAt": saved.get("createdAt"),
        "updatedAt": saved.get("updatedAt"),
        "agentPreferences": agent_preferences_from_context(context),
    }


@router.patch("/chat/sessions/{session_id}")
def update_chat_session(session_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    tags = payload.get("tags")
    if tags is not None:
        if not isinstance(tags, list):
            raise HTTPException(status_code=400, detail="tags must be a list")
        tags = [str(item).strip() for item in tags if str(item).strip()]
    updated = get_backend_store().update_conversation_metadata(
        session_id,
        title=str(payload["title"]) if "title" in payload and payload["title"] is not None else None,
        pinned=bool(payload["pinned"]) if "pinned" in payload else None,
        stage=str(payload["stage"]) if "stage" in payload and payload["stage"] is not None else None,
        tags=tags,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    saved = get_backend_store().get_conversation(session_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {
        "id": saved["id"],
        "candidateId": saved.get("candidateId"),
        "title": saved.get("title"),
        "summary": saved.get("summary"),
        "archivedAt": saved.get("archivedAt"),
        "pinnedAt": saved.get("pinnedAt"),
        "stage": saved.get("stage"),
        "tags": saved.get("tags") or [],
        "createdAt": saved.get("createdAt"),
        "updatedAt": saved.get("updatedAt"),
    }


@router.post("/chat/sessions/{session_id}/archive")
def archive_chat_session(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_conversation(session_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"archived": True, "sessionId": session_id}


@router.post("/chat/sessions/{session_id}/restore")
def restore_chat_session(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_conversation(session_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"archived": False, "sessionId": session_id}


@router.delete("/chat/sessions/{session_id}")
def delete_chat_session(session_id: int) -> dict[str, Any]:
    deleted = get_backend_store().delete_conversation(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"deleted": True, "sessionId": session_id}


@router.post("/chat/sessions/{session_id}/abandon-interview")
def abandon_chat_interview_session(session_id: int) -> dict[str, Any]:
    if not get_backend_store().get_conversation(session_id):
        raise HTTPException(status_code=404, detail="Chat session not found")
    abandon_conversation_interviews(session_id)
    return {"ok": True, "sessionId": session_id}


@router.post("/chat")
@api_limiter.limit("30/minute")
def chat(request: Request, payload: ChatRequest = Body(...)) -> dict[str, Any]:
    candidate_payload = payload.candidate.model_dump(by_alias=True) if payload.candidate else None
    candidate_id = get_backend_store().save_candidate(candidate_payload)
    response = run_chat(payload)
    return chat_response(
        response,
        candidate_id=candidate_id,
        target_job_id=payload.target_job_id,
        resume_text=payload.resume_text,
        interview_metadata=chat_interview_metadata(payload),
    )


@router.post("/chat/stream")
@api_limiter.limit("30/minute")
def chat_stream(request: Request, payload: ChatRequest = Body(...)):
    candidate_payload = payload.candidate.model_dump(by_alias=True) if payload.candidate else None
    candidate_id = get_backend_store().save_candidate(candidate_payload)
    return stream(
        iter_chat_events(payload),
        lambda response: chat_response(
            response,
            candidate_id=candidate_id,
            target_job_id=payload.target_job_id,
            resume_text=payload.resume_text,
            interview_metadata=chat_interview_metadata(payload),
        ),
    )
