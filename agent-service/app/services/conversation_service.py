from typing import Any

from fastapi import Body, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..backend_store import get_backend_store
from ..models import (
    ChatRequest,
    JobDescriptionAnalysis,
    MatchResponse,
    ResumeResponse,
    StructuredResume,
)
from ..resume_profile_infer import normalize_target_role as _normalize_target_role
from ..workflows.chat import abandon_conversation_interviews, iter_chat_events, run_chat
from .api_common import _api_limiter, _stream
from .interview_sync_service import _persist_interview
from .job_service import _match_response
from .memory_service import _memory_owner
from .resume_service import _resume_response


def _interview_response(session_id: int | None, response: Any) -> dict[str, Any]:
    from ..api.interview_sync import interview_response

    return interview_response(session_id, response)


def _patch_conversation_active_interview(
    conversation_session_id: int | None, interview_backend_id: int | None
) -> None:
    if conversation_session_id is None:
        return
    saved = get_backend_store().get_conversation(conversation_session_id)
    if not saved:
        return
    from ..agent.context import AgentContext

    ctx = AgentContext.from_dict(saved["context"])
    ctx.active_interview_session_id = interview_backend_id
    get_backend_store().update_conversation(conversation_session_id, ctx.to_dict())


def _chat_interview_metadata(payload: ChatRequest) -> dict[str, Any]:
    action = payload.confirmed_action or {}
    if not isinstance(action, dict) or action.get("actionType") != "start_interview":
        return {"source": "chat", "deliveryMode": "chat_quick", "interviewType": "simple"}
    config = action.get("interviewConfig") or {}
    if not isinstance(config, dict):
        config = {}
    interview_type = str(config.get("interviewType") or "simple").strip() or "simple"
    metadata: dict[str, Any] = {
        "source": "chat",
        "deliveryMode": action.get("deliveryMode") or "chat_quick",
        "interviewType": interview_type,
        "useInterviewMemory": bool(config.get("useInterviewMemory", True)),
    }
    for source_key, target_key in (
        ("recommendationReason", "recommendationReason"),
        ("targetCompany", "targetCompany"),
        ("targetRole", "targetRole"),
    ):
        value = config.get(source_key)
        if value:
            metadata[target_key] = value
    return metadata


def _chat_response(
    response: Any,
    *,
    candidate_id: int | None,
    target_job_id: str | None,
    resume_text: str | None,
    interview_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    chat_session_id = payload.get("sessionId")
    interview_dict: dict[str, Any] | None = None
    if response.interview:
        if response.interview_session_backend_id is not None:
            interview_dict = _interview_response(response.interview_session_backend_id, response.interview)
            iid_reply = response.interview_session_backend_id
            if chat_session_id and response.interview.status == "in_progress":
                _patch_conversation_active_interview(chat_session_id, int(iid_reply))
            elif chat_session_id and response.interview.status == "completed":
                _patch_conversation_active_interview(chat_session_id, None)
        else:
            interview_dict = _persist_interview(
                candidate_id,
                target_job_id,
                resume_text,
                None,
                response.interview,
                chat_session_id,
                metadata=interview_metadata
                or {"source": "chat", "deliveryMode": "chat_quick", "interviewType": "simple"},
            )
            iid = interview_dict.get("sessionId")
            if iid and chat_session_id and interview_dict.get("status") == "in_progress":
                _patch_conversation_active_interview(chat_session_id, int(iid))
            elif chat_session_id and interview_dict.get("status") == "completed":
                _patch_conversation_active_interview(chat_session_id, None)

    return {
        "sessionId": chat_session_id,
        "message": payload.get("message"),
        "actions": payload.get("actions") or [],
        "match": _match_response(candidate_id, response.match, persist=True) if response.match else None,
        "resume": _resume_response(candidate_id, target_job_id, response.resume, persist=True)
        if response.resume
        else None,
        "interview": interview_dict,
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
        "sources": payload.get("sources"),
    }


def _session_messages(context: dict[str, Any]) -> list[dict[str, str]]:
    messages = []
    for item in context.get("conversation_messages") or context.get("history") or []:
        role = item.get("role")
        content = item.get("content")
        if role not in {"user", "assistant"} or not content:
            continue
        if role == "assistant" and str(content).startswith("[Observation]"):
            continue
        messages.append({"role": role, "content": str(content)})
    return messages


def _session_user_profile(context: dict[str, Any], session_id: int | None = None) -> dict[str, Any]:
    store = get_backend_store()
    if not bool(context.get("memory_sharing_enabled", True)):
        profile = store._default_user_profile("default-user")
    else:
        profile = store.read_user_profile(_memory_owner(session_id))
    if session_id is not None and profile and not profile.get("sessionId"):
        profile = dict(profile)
        profile["sessionId"] = session_id
    return profile


def _filter_target_roles(values: list[Any] | None) -> list[str]:
    roles: list[str] = []
    for item in values or []:
        role = _normalize_target_role(item, fallback="")
        if role and role not in roles:
            roles.append(role)
    if not roles:
        roles.append("后端工程师")
    return roles[:5]


def _clean_summary_text(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    for marker in ("性别:", "出生年月", "教育背景", "项目", "实习", "工作经历", "个人主⻚", "个人主页"):
        value = value.replace(marker, "")
    value = " ".join(value.split())
    return value[:180].strip()


def _build_resume_memory_summary(structured: dict[str, Any], extracted_text: str) -> str:
    parts: list[str] = []
    headline = _clean_summary_text(structured.get("headline") or "")
    if headline:
        parts.append(headline)
    skills = [str(item).strip() for item in structured.get("skills") or [] if str(item).strip()][:5]
    if skills:
        parts.append(f"技能：{'、'.join(skills)}")
    projects = [str(item).strip() for item in structured.get("projects") or [] if str(item).strip()][:2]
    if projects:
        parts.append(f"项目：{'；'.join(projects)}")
    if not parts:
        fallback = _clean_summary_text(extracted_text[:240])
        if fallback:
            parts.append(fallback)
    return " | ".join(parts)[:180]


def _display_profile_from_session(
    context: dict[str, Any],
    user_profile: dict[str, Any],
    portrait: dict[str, Any],
    *,
    session_id: int | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    from ..api.session_presenters import display_profile_from_session

    return display_profile_from_session(
        context,
        user_profile,
        portrait,
        session_id=session_id,
        candidate_id=candidate_id,
    )


def _agent_preferences_from_context(context: dict[str, Any]) -> dict[str, Any]:
    working_memory = context.get("working_memory") if isinstance(context, dict) else {}
    if not isinstance(working_memory, dict):
        working_memory = {}
    return {
        "crossSessionRetrievalEnabled": bool(working_memory.get("crossSessionRetrievalEnabled", True)),
    }


def list_chat_sessions(limit: int = 20, includeArchived: bool = False) -> list[dict[str, Any]]:
    from ..db import request_user_id_var
    from ..profile_identity import DEFAULT_PROFILE_USER_ID, resolve_profile_user_id

    store = get_backend_store()
    items = store.list_conversations_with_details(limit=limit, include_archived=includeArchived)
    account_uid = request_user_id_var.get()
    profile_cache: dict[str, dict[str, Any]] = {}
    enriched: list[dict[str, Any]] = []

    for item in items:
        session = item["session"]
        context = item["context"]
        # 跳过没有实际对话内容的空会话
        dialogue = context.get("conversation_messages") or context.get("history") or []
        if not dialogue:
            continue

        if not bool(context.get("memory_sharing_enabled", True)):
            user_profile = store._default_user_profile("default-user")
        else:
            if account_uid and str(account_uid) != DEFAULT_PROFILE_USER_ID:
                profile_user_id = str(account_uid)
            else:
                profile_user_id = resolve_profile_user_id(
                    context=context,
                    candidate=context.get("candidate") if isinstance(context.get("candidate"), dict) else None,
                    extracted_text=context.get("resume_text"),
                )
            cached = profile_cache.get(profile_user_id)
            if cached is None:
                cached = store.read_user_profile(profile_user_id)
                profile_cache[profile_user_id] = cached
            user_profile = dict(cached)
        if user_profile and session["id"] is not None and not user_profile.get("sessionId"):
            user_profile["sessionId"] = session["id"]

        portrait = context.get("portrait") or item["storedPortrait"]
        if not portrait or not (
            portrait.get("skills") or portrait.get("targetRoles") or portrait.get("summary")
        ):
            portrait = {
                "candidateId": session.get("candidateId"),
                "sessionId": session["id"],
                "summary": user_profile.get("memorySummary")
                or user_profile.get("basicInfo", {}).get("name")
                or "",
                "skills": user_profile.get("skills") or [],
                "strengths": user_profile.get("strengths") or [],
                "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
                "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
            }
        enriched.append(
            {
                **session,
                "displayProfile": _display_profile_from_session(
                    context,
                    user_profile,
                    portrait,
                    session_id=session["id"],
                    candidate_id=session.get("candidateId"),
                ),
                "portrait": portrait,
                "agentPreferences": _agent_preferences_from_context(context),
            }
        )
    return enriched


def create_chat_session() -> dict[str, Any]:
    from ..agent.context import AgentContext

    store = get_backend_store()
    config = store.get_memory_config()
    context = AgentContext(
        memory_sharing_enabled=bool(config.get("shared_memory", True)),
        profile_write_enabled=bool(config.get("profile_write", True)),
    )
    user_profile = (
        store.read_user_profile()
        if context.memory_sharing_enabled
        else store._default_user_profile("default-user")
    )
    context.user_profile = user_profile
    context.portrait = {
        "candidateId": None,
        "sessionId": None,
        "summary": user_profile.get("memorySummary") or user_profile.get("basicInfo", {}).get("name") or "",
        "skills": user_profile.get("skills") or [],
        "strengths": user_profile.get("strengths") or [],
        "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
        "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
    }
    from ..domain.resume.binding import RESUME_BINDING_KEY
    from ..domain.resume.snapshot import (
        ActiveResumeSnapshot,
        apply_active_resume_to_context,
    )

    default_asset = store.get_default_or_latest_resume_asset(None)
    if default_asset is not None:
        snapshot = ActiveResumeSnapshot.from_asset_row(default_asset)
        if snapshot is not None:
            apply_active_resume_to_context(context, snapshot)
    context.working_memory[RESUME_BINDING_KEY] = "auto"

    session_id = store.create_conversation(context.to_dict(), candidate_id=None)
    context.session_id = session_id
    portrait = {**(context.portrait or {}), "sessionId": session_id}
    return {
        "id": session_id,
        "sessionId": session_id,
        "title": "新会话",
        "summary": "",
        "messages": [],
        "completedWorkflows": context.completed_workflows,
        "profile": user_profile,
        "userProfile": user_profile,
        "displayProfile": _display_profile_from_session(
            context.to_dict(), user_profile, portrait, session_id=session_id, candidate_id=None
        ),
        "resumeText": context.resume_text,
        "activeResumeAssetId": context.active_resume_asset_id,
        "resumeBindingMode": "auto",
        "portrait": portrait,
        "archivedAt": None,
        "pinnedAt": None,
        "stage": None,
        "tags": [],
        "memorySharingEnabled": context.memory_sharing_enabled,
        "profileWriteEnabled": context.profile_write_enabled,
        "agentPreferences": _agent_preferences_from_context(context.to_dict()),
        "trace": [],
    }


def _resume_binding_mode(context: dict[str, Any]) -> str:
    from ..domain.resume.binding import get_resume_binding_mode

    return get_resume_binding_mode(context)


def get_chat_session(session_id: int) -> dict[str, Any]:
    saved = get_backend_store().get_conversation(session_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    context = saved["context"]
    user_profile = _session_user_profile(context, session_id)
    portrait = context.get("portrait") or get_backend_store().read_portrait(session_id=session_id)
    if not portrait or not (portrait.get("skills") or portrait.get("targetRoles") or portrait.get("summary")):
        portrait = {
            "candidateId": saved.get("candidateId"),
            "sessionId": saved["id"],
            "summary": user_profile.get("memorySummary")
            or user_profile.get("basicInfo", {}).get("name")
            or "",
            "skills": user_profile.get("skills") or [],
            "strengths": user_profile.get("strengths") or [],
            "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
            "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
        }
    display_profile = _display_profile_from_session(
        context, user_profile, portrait, session_id=saved["id"], candidate_id=saved.get("candidateId")
    )
    # 从 tool_results 中提取匹配结果，转换回 MatchResponse 再经 _match_response 得到前端可用的结构（含 job 字段）
    match_result_transformed = None
    raw_match = (context.get("tool_results") or {}).get("match_jobs")
    if raw_match and isinstance(raw_match, dict) and raw_match.get("matches"):
        try:
            match_obj = MatchResponse.model_validate(raw_match)
            match_result_transformed = _match_response(saved.get("candidateId"), match_obj, persist=False)
        except Exception:
            pass

    # 从 tool_results 中提取简历优化结果，避免前端导航回来后富消息丢失
    resume_result_transformed = None
    raw_resume = (context.get("tool_results") or {}).get("generate_resume")
    if raw_resume and isinstance(raw_resume, dict) and raw_resume.get("structuredResume"):
        try:
            resume_obj = ResumeResponse.model_validate(raw_resume)
            resume_result_transformed = _resume_response(
                saved.get("candidateId"),
                context.get("target_job_id"),
                resume_obj,
                persist=False,
            )
        except Exception:
            pass
    return {
        "id": saved["id"],
        "sessionId": saved["id"],
        "candidateId": saved.get("candidateId"),
        "title": saved.get("title"),
        "summary": saved.get("summary"),
        "messages": _session_messages(context),
        "profile": context.get("candidate") or user_profile,
        "userProfile": user_profile,
        "displayProfile": display_profile,
        "resumeText": context.get("resume_text"),
        "activeResumeAssetId": context.get("active_resume_asset_id"),
        "resumeBindingMode": _resume_binding_mode(context),
        "artifacts": context.get("artifacts") or [],
        "activeArtifacts": context.get("active_artifacts") or {},
        "targetJobId": context.get("target_job_id"),
        "completedWorkflows": context.get("completed_workflows") or [],
        "matchResult": match_result_transformed,
        "resumeResult": resume_result_transformed,
        "portrait": portrait,
        "archivedAt": saved.get("archivedAt"),
        "pinnedAt": saved.get("pinnedAt"),
        "stage": saved.get("stage"),
        "tags": saved.get("tags") or [],
        "memorySharingEnabled": bool(context.get("memory_sharing_enabled", True)),
        "profileWriteEnabled": bool(context.get("profile_write_enabled", True)),
        "agentPreferences": _agent_preferences_from_context(context),
        "createdAt": saved.get("createdAt"),
        "updatedAt": saved.get("updatedAt"),
    }


def update_chat_session(session_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    tags = payload.get("tags")
    if tags is not None:
        if not isinstance(tags, list):
            raise HTTPException(status_code=400, detail="tags must be a list")
        tags = [str(item).strip() for item in tags if str(item).strip()]
    store = get_backend_store()
    updated = store.update_conversation_metadata(
        session_id,
        title=str(payload["title"]) if "title" in payload and payload["title"] is not None else None,
        pinned=bool(payload["pinned"]) if "pinned" in payload else None,
        stage=str(payload["stage"]) if "stage" in payload and payload["stage"] is not None else None,
        tags=tags,
    )
    flags_payload = {
        key: payload[key] for key in ("memorySharingEnabled", "profileWriteEnabled") if key in payload
    }
    if flags_payload:
        store.update_conversation_context_flags(
            session_id,
            memory_sharing_enabled=flags_payload.get("memorySharingEnabled")
            if "memorySharingEnabled" in flags_payload
            else None,
            profile_write_enabled=flags_payload.get("profileWriteEnabled")
            if "profileWriteEnabled" in flags_payload
            else None,
        )
        updated = True
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    saved = get_backend_store().get_conversation(session_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    context = saved["context"]
    user_profile = _session_user_profile(context, session_id)
    portrait = context.get("portrait") or store.read_portrait(session_id=session_id)
    if not portrait or not (portrait.get("skills") or portrait.get("targetRoles") or portrait.get("summary")):
        portrait = {
            "candidateId": saved.get("candidateId"),
            "sessionId": saved["id"],
            "summary": user_profile.get("memorySummary")
            or user_profile.get("basicInfo", {}).get("name")
            or "",
            "skills": user_profile.get("skills") or [],
            "strengths": user_profile.get("strengths") or [],
            "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
            "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
        }
    display_profile = _display_profile_from_session(
        context, user_profile, portrait, session_id=saved["id"], candidate_id=saved.get("candidateId")
    )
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
        "displayProfile": display_profile,
        "memorySharingEnabled": bool(context.get("memory_sharing_enabled", True)),
        "profileWriteEnabled": bool(context.get("profile_write_enabled", True)),
        "agentPreferences": _agent_preferences_from_context(context),
    }


def archive_chat_session(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_conversation(session_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"archived": True, "sessionId": session_id}


def restore_chat_session(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_conversation(session_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"archived": False, "sessionId": session_id}


def delete_all_chat_sessions() -> dict[str, int]:
    return {"deletedCount": get_backend_store().delete_all_conversations()}


def delete_chat_session(session_id: int) -> dict[str, Any]:
    deleted = get_backend_store().delete_conversation(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"deleted": True, "sessionId": session_id}


def bind_chat_session_resume(session_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from ..services.resume_binding_service import update_session_resume_binding

    try:
        update_session_resume_binding(get_backend_store(), session_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Chat session not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return get_chat_session(session_id)


def abandon_chat_interview_session(session_id: int) -> dict[str, Any]:
    """结束指定聊天会话上助手侧的进行中模拟面试（例如面试页已独立结束一场面试）。"""
    if not get_backend_store().get_conversation(session_id):
        raise HTTPException(status_code=404, detail="Chat session not found")
    abandon_conversation_interviews(session_id)
    return {"ok": True, "sessionId": session_id}


@_api_limiter.limit("30/minute")
def chat(request: Request, payload: ChatRequest = Body(...)) -> dict[str, Any]:
    candidate_payload = payload.candidate.model_dump(by_alias=True) if payload.candidate else None
    candidate_id = get_backend_store().save_candidate(candidate_payload)
    response = run_chat(payload)
    return _chat_response(
        response,
        candidate_id=candidate_id,
        target_job_id=payload.target_job_id,
        resume_text=payload.resume_text,
        interview_metadata=_chat_interview_metadata(payload),
    )


@_api_limiter.limit("30/minute")
def chat_stream(request: Request, payload: ChatRequest = Body(...)) -> StreamingResponse:
    candidate_payload = payload.candidate.model_dump(by_alias=True) if payload.candidate else None
    candidate_id = get_backend_store().save_candidate(candidate_payload)
    return _stream(
        iter_chat_events(payload),
        lambda response: _chat_response(
            response,
            candidate_id=candidate_id,
            target_job_id=payload.target_job_id,
            resume_text=payload.resume_text,
            interview_metadata=_chat_interview_metadata(payload),
        ),
    )


def continue_resume_in_chat(session_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from ..agent.context import AgentContext
    from ..models import ResumeGapAnalysis, ResumeVariant
    from ..services.resume_binding_service import update_session_resume_binding

    store = get_backend_store()
    saved = store.get_conversation(session_id)
    if not saved or saved.get("archivedAt"):
        raise HTTPException(status_code=404, detail="Chat session not found")
    markdown = str(payload.get("markdown") or "").strip()
    if not markdown:
        raise HTTPException(status_code=400, detail="续改简历正文不能为空")

    context_dict = dict(saved.get("context") or {})
    previous_resume = (context_dict.get("tool_results") or {}).get("generate_resume") or {}
    raw_structured = payload.get("structuredResume") or previous_resume.get("structuredResume") or {}
    if isinstance(raw_structured, dict):
        structured_data = {
            "headline": raw_structured.get("headline") or target_fallback_title(payload, context_dict),
            "summary": raw_structured.get("summary") or "",
            "skills": raw_structured.get("skills") or [],
            "education": raw_structured.get("education") or [],
            "projects": raw_structured.get("projects") or [],
            "experience": raw_structured.get("experience") or [],
            "internships": raw_structured.get("internships") or [],
        }
    else:
        structured_data = {
            "headline": target_fallback_title(payload, context_dict),
            "summary": "",
            "skills": [],
            "education": [],
            "projects": [],
            "experience": [],
            "internships": [],
        }

    title = (
        str(
            payload.get("title") or (previous_resume.get("optimizedResume") or {}).get("title") or "优化简历"
        ).strip()
        or "优化简历"
    )
    target_role = str(
        payload.get("targetRole") or (context_dict.get("candidate") or {}).get("targetRole") or ""
    ).strip()
    asset_id = store.save_resume_asset(
        candidate_id=saved.get("candidateId"),
        session_id=session_id,
        target_job_id=context_dict.get("target_job_id"),
        source_type="GENERATED_OPTIMIZED",
        title=title,
        target_role=target_role or None,
        rendered_markdown=markdown,
        structured_content=structured_data,
    )
    update_session_resume_binding(store, session_id, {"mode": "manual", "assetId": asset_id})

    previous_base = (
        previous_resume.get("baseResume") if isinstance(previous_resume.get("baseResume"), dict) else {}
    )
    resume_response = ResumeResponse(
        status="completed",
        structuredResume=StructuredResume.model_validate(structured_data),
        baseResume=ResumeVariant(
            title=previous_base.get("title") or title, markdown=previous_base.get("markdown") or markdown
        ),
        targetedResume=ResumeVariant(title=title, markdown=markdown),
        optimizedResume=ResumeVariant(title=title, markdown=markdown),
        jobDescription=JobDescriptionAnalysis.model_validate(previous_resume.get("jobDescription") or {}),
        gapAnalysis=ResumeGapAnalysis(
            matched=(previous_resume.get("gapAnalysis") or {}).get("matched") or [],
            missing=(previous_resume.get("gapAnalysis") or {}).get("missing") or [],
            weakExpressions=(previous_resume.get("gapAnalysis") or {}).get("weakExpressions") or [],
            score=int((previous_resume.get("gapAnalysis") or {}).get("score") or 0),
        ),
        modifications=previous_resume.get("modifications") or [],
        suggestions=previous_resume.get("suggestions")
        or ["直接告诉我要修改的部分，我会在这一版上继续调整。"],
        trace=[],
        warnings=[],
        reviewItems=[],
        needsUserInput=[],
    )

    latest_saved = store.get_conversation(session_id)
    agent_context = AgentContext.from_dict(latest_saved["context"])
    agent_context.session_id = session_id
    if target_role:
        candidate = dict(agent_context.candidate or {})
        candidate["targetRole"] = target_role
        agent_context.candidate = candidate
    agent_context.tool_results["generate_resume"] = resume_response.model_dump(by_alias=True)
    agent_context.add_assistant_message(
        f"已把「{title}」设为当前会话的修改底稿。你可以直接说想改哪里，例如「把第二个项目精简一点」或「突出 Redis 缓存细节」，我会在这版基础上继续改。"
    )
    store.update_conversation(session_id, agent_context.to_dict(), latest_saved.get("candidateId"))
    return get_chat_session(session_id)


def target_fallback_title(payload: dict[str, Any], context_dict: dict[str, Any]) -> str:
    return str(payload.get("title") or (context_dict.get("candidate") or {}).get("targetRole") or "简历")
