from __future__ import annotations

import re

from typing import Any

from ...config import get_settings
from ...models import CandidateProfile, InterviewRequest, MatchRequest, ResumeRequest
from .context_access import (
    candidate_from_session as _candidate_from_session,
    fallback_candidate as _fallback_candidate,
    load_context as _load_context,
    resume_text_from_session as _resume_text_from_session,
)


from .schemas import (
    COMMIT_PROFILE_UPDATE_SCHEMA,
    FETCH_JOB_JD_SCHEMA,
    GET_CURRENT_DATE_SCHEMA,
    GET_JOB_DETAIL_SCHEMA,
    INTERVIEW_TOOL_SCHEMA,
    LIST_ARTIFACTS_SCHEMA,
    MATCH_TOOL_SCHEMA,
    PROPOSE_PROFILE_UPDATE_SCHEMA,
    READ_ARTIFACT_SCHEMA,
    READ_PORTRAIT_SCHEMA,
    READ_USER_PROFILE_SCHEMA,
    RESUME_TOOL_SCHEMA,
    SEARCH_EXTERNAL_JOBS_SCHEMA,
    SEARCH_INTERVIEW_EXPERIENCES_SCHEMA,
    SEARCH_INTERVIEW_KNOWLEDGE_SCHEMA,
    SEARCH_INTERVIEW_QUESTIONS_SCHEMA,
    SEARCH_KNOWLEDGE_SCHEMA,
    SEARCH_TOOL_SCHEMA,
    UPDATE_PORTRAIT_SCHEMA,
    WEB_FETCH_SCHEMA,
    WEB_SEARCH_SCHEMA,
    ZIZAI_APPLY_SCHEMA,
)


def _agent_tool_enabled(tool_name: str) -> bool:
    try:
        from ..tool_management import enabled_agent_tool_names

        return tool_name in enabled_agent_tool_names()
    except Exception:
        return True


def _run_match_jobs(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_role: str | None = None,
    limit: int = 15,
    session_id: int | None = None,
    preferred_city: str | None = None,
    use_external_jobs: bool | None = None,
    **extra: Any,
) -> dict:
    from .match_events import iter_match_events_as_dict, iter_match_tool_events

    args: dict[str, Any] = {
        "candidate": candidate,
        "resume_text": resume_text,
        "target_role": target_role,
        "limit": limit,
        "session_id": session_id,
        "preferred_city": preferred_city,
        **extra,
    }
    if use_external_jobs is not None:
        args["use_external_jobs"] = use_external_jobs
    return iter_match_events_as_dict(iter_match_tool_events(args))


def _build_resume_request(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_job_id: str | None = None,
    session_id: int | None = None,
    job_snapshot: dict | None = None,
    phase: str | None = None,
    review_session_id: str | None = None,
    reviewSessionId: str | None = None,
    target_role: str | None = None,
    resume_asset_id: int | None = None,
    modification_request: str | None = None,
    modificationRequest: str | None = None,
    supplement_text: str | None = None,
    supplementText: str | None = None,
    auto_review: bool = True,
    skip_clarification: bool = False,
    **_: Any,
) -> ResumeRequest:
    """Build a resume request anchored to the session's latest active draft."""
    context = _load_context(session_id)
    resume_text = (
        resume_text
        or (context.active_resume_text() if context else None)
        or _resume_text_from_session(session_id)
    )
    candidate = (
        candidate
        or _candidate_from_session(session_id)
        or _fallback_candidate(target_role)
    )
    if not isinstance(candidate, dict):
        candidate = _fallback_candidate(target_role)
    profile = CandidateProfile.model_validate(candidate)
    if target_role and target_role.strip():
        profile = profile.model_copy(update={"target_role": target_role.strip()})

    instruction = (modification_request or modificationRequest or "").strip()
    prior_result = (
        (context.tool_results.get("generate_resume") or {}) if context else {}
    )
    if (
        not instruction
        and isinstance(prior_result, dict)
        and prior_result.get("optimizedResume")
        and context
    ):
        messages = context.conversation_messages or context.history
        last_user = next(
            (
                str(m.get("content") or "").strip()
                for m in reversed(messages)
                if m.get("role") == "user"
            ),
            "",
        )
        generic_starts = ("帮我优化", "优化一下简历", "帮我优化一下简历")
        if (
            last_user
            and len(last_user) < 600
            and not last_user.startswith(generic_starts)
        ):
            instruction = last_user

    supplement = (supplement_text or supplementText or "").strip()
    if supplement:
        resume_text = "\n\n".join(
            filter(None, [resume_text, f"【用户补充的真实经历】\n{supplement}"])
        )

    effective_phase = phase or "draft"
    plan_mode = "off"
    if effective_phase == "draft":
        # Do not interrupt a combined workflow, an explicit skip, or a style-only edit.
        skip = skip_clarification or any(
            word in instruction for word in ("跳过", "直接生成", "不要追问", "无需补充")
        )
        needs_details = not instruction or any(
            word in instruction
            for word in (
                "优化",
                "量化",
                "指标",
                "数据",
                "补充",
                "突出",
                "细节",
                "成果",
                "职责",
                "丰富",
            )
        )
        if skip or supplement:
            plan_mode = "continue"
        elif needs_details:
            plan_mode = "chat"
    return ResumeRequest(
        candidate=profile,
        resume_text=resume_text,
        target_job_id=target_job_id,
        structured_resume=None,
        job_snapshot=job_snapshot,
        resume_asset_id=resume_asset_id,
        conversation_session_id=session_id,
        phase=effective_phase,
        review_session_id=review_session_id or reviewSessionId,
        plan_mode=plan_mode,
        auto_review=bool(auto_review) if effective_phase == "draft" else False,
        edit_instructions=instruction or None,
    )


def _run_generate_resume(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_job_id: str | None = None,
    session_id: int | None = None,
    job_snapshot: dict | None = None,
    phase: str | None = None,
    review_session_id: str | None = None,
    reviewSessionId: str | None = None,
    **extra: Any,
) -> dict:
    from .resume_events import iter_resume_events_as_dict

    request = _build_resume_request(
        candidate=candidate,
        resume_text=resume_text,
        target_job_id=target_job_id,
        session_id=session_id,
        job_snapshot=job_snapshot,
        phase=phase,
        review_session_id=review_session_id,
        reviewSessionId=reviewSessionId,
        **extra,
    )
    return iter_resume_events_as_dict(request)


def _run_start_interview(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_job_id: str | None = None,
    target_role: str | None = None,
    targetRole: str | None = None,
    target_company: str | None = None,
    targetCompany: str | None = None,
    rounds: int = 7,
    session_id: int | None = None,
    interviewType: str | None = None,
    focusInstructions: list[str] | None = None,
    customInstructions: str | None = None,
    useInterviewMemory: bool | None = None,
    **_: Any,
) -> dict:
    from .interview_events import iter_interview_start_events_as_dict

    resume_text = resume_text or _resume_text_from_session(session_id)
    candidate = (
        candidate or _candidate_from_session(session_id) or _fallback_candidate()
    )
    if not isinstance(candidate, dict):
        candidate = _fallback_candidate()
    effective_role = (targetRole or target_role or "").strip()
    if effective_role and not (
        candidate.get("targetRole") or candidate.get("target_role")
    ):
        candidate["targetRole"] = effective_role
    effective_company = (targetCompany or target_company or "").strip()
    focus = list(focusInstructions or [])
    if effective_company:
        company_focus = f"目标公司：{effective_company}"
        if company_focus not in focus:
            focus.append(company_focus)
    profile = CandidateProfile.model_validate(candidate)
    try:
        rounds_n = max(3, min(20, int(rounds)))
    except (TypeError, ValueError):
        rounds_n = 7
    request = InterviewRequest(
        action="start",
        candidate=profile,
        target_job_id=target_job_id,
        resume_text=resume_text,
        rounds=rounds_n,
        conversation_session_id=session_id,
        interview_type=interviewType or "simple",
        focus_instructions=focus,
        custom_instructions=customInstructions,
        use_interview_memory=useInterviewMemory,
    )
    return iter_interview_start_events_as_dict(request)


def _run_search_jobs(
    query: str | None = None,
    preferred_skills: list[str] | None = None,
    limit: int = 15,
    candidate: dict | None = None,
    resume_text: str | None = None,
    session_id: int | None = None,
    preferred_city: str | None = None,
    **_: Any,
) -> dict:
    from ...tools import search_jobs

    resume_text = resume_text or _resume_text_from_session(session_id)
    candidate = candidate or _candidate_from_session(session_id)
    if not isinstance(candidate, dict):
        candidate = None
    inferred_query = query or _infer_job_query(candidate, resume_text, preferred_skills)
    inferred_skills = preferred_skills or []
    if not inferred_skills and candidate:
        inferred_skills = candidate.get("skills") or []
    inferred_city = preferred_city
    if not inferred_city and candidate:
        inferred_city = candidate.get("preferredCity") or candidate.get(
            "preferred_city"
        )
    results = search_jobs(
        query=inferred_query,
        preferred_skills=inferred_skills,
        limit=limit,
        preferred_city=inferred_city,
        candidate_role=(candidate or {}).get("targetRole") if candidate else None,
    )
    return {"jobs": results, "query": inferred_query, "count": len(results)}


def _run_get_job_detail(
    job_id: str | None = None,
    provider: str | None = None,
    provider_job_id: str | None = None,
    canonical_job_id: str | None = None,
    **_: Any,
) -> dict:
    from ...tools import get_job_detail

    return get_job_detail(
        job_id=job_id,
        provider=provider,
        provider_job_id=provider_job_id,
        canonical_job_id=canonical_job_id,
    )


def _run_search_external_jobs(
    query: str | None = None,
    preferred_skills: list[str] | None = None,
    limit: int = 15,
    candidate: dict | None = None,
    resume_text: str | None = None,
    session_id: int | None = None,
    preferred_city: str | None = None,
    **_: Any,
) -> dict:
    from ...tools import search_external_jobs

    resume_text = resume_text or _resume_text_from_session(session_id)
    candidate = candidate or _candidate_from_session(session_id)
    if not isinstance(candidate, dict):
        candidate = None
    inferred_query = query or _infer_job_query(candidate, resume_text, preferred_skills)
    inferred_skills = preferred_skills or []
    if not inferred_skills and candidate:
        inferred_skills = candidate.get("skills") or []
    inferred_city = preferred_city
    if not inferred_city and candidate:
        inferred_city = candidate.get("preferredCity") or candidate.get(
            "preferred_city"
        )
    return search_external_jobs(
        query=inferred_query,
        preferred_skills=inferred_skills,
        limit=limit,
        preferred_city=inferred_city,
        candidate_role=(candidate or {}).get("targetRole") if candidate else None,
    )


def _run_fetch_job_jd(
    job_id: str | None = None,
    provider: str | None = None,
    provider_job_id: str | None = None,
    canonical_job_id: str | None = None,
    **_: Any,
) -> dict:
    from ...tools import fetch_job_jd

    return fetch_job_jd(
        job_id=job_id,
        provider=provider,
        provider_job_id=provider_job_id,
        canonical_job_id=canonical_job_id,
    )


def _run_search_interview_experiences(
    query: str | None = None,
    company: str | None = None,
    role: str | None = None,
    limit: int = 8,
    candidate: dict | None = None,
    resume_text: str | None = None,
    session_id: int | None = None,
    **_: Any,
) -> dict:
    from ...tools import search_interview_experiences

    resume_text = resume_text or _resume_text_from_session(session_id)
    candidate = candidate or _candidate_from_session(session_id)
    if not isinstance(candidate, dict):
        candidate = None
    inferred = (query or "").strip() or _infer_job_query(candidate, resume_text, None)
    return search_interview_experiences(
        query=inferred, company=company, role=role, limit=limit
    )


def _run_search_interview_questions(
    query: str | None = None,
    topic: str | None = None,
    limit: int = 10,
    candidate: dict | None = None,
    resume_text: str | None = None,
    session_id: int | None = None,
    **_: Any,
) -> dict:
    from ...tools import search_interview_questions

    resume_text = resume_text or _resume_text_from_session(session_id)
    candidate = candidate or _candidate_from_session(session_id)
    if not isinstance(candidate, dict):
        candidate = None
    inferred = (query or "").strip() or _infer_job_query(candidate, resume_text, None)
    return search_interview_questions(query=inferred, topic=topic, limit=limit)


def _run_search_knowledge(
    query: str,
    collection: str | None = None,
    top_k: int | None = None,
    **_: Any,
) -> dict:
    from ...rag import search_knowledge

    return search_knowledge(query=query, collection=collection, top_k=top_k)


def _run_search_interview_knowledge(
    query: str,
    stage: str | None = None,
    interviewType: str | None = None,
    targetRole: str | None = None,
    targetCompany: str | None = None,
    focus: list[str] | None = None,
    collection: str | None = None,
    top_k: int | None = None,
    **_: Any,
) -> dict:
    from ...rag import search_knowledge

    stage_text = str(stage or "").strip() or "question"
    role_text = str(targetRole or "").strip()
    type_text = str(interviewType or "").strip()
    company_text = str(targetCompany or "").strip()
    focus_terms = [str(item).strip() for item in (focus or []) if str(item).strip()]
    query_parts = [str(query or "").strip()]
    if role_text:
        query_parts.append(role_text)
    if type_text:
        query_parts.append(type_text)
    if company_text:
        query_parts.append(company_text)
    query_parts.extend(focus_terms[:5])
    enhanced_query = " ".join(part for part in query_parts if part).strip()
    try:
        limit = int(top_k or 3)
    except (TypeError, ValueError):
        limit = 3
    result = search_knowledge(
        query=enhanced_query or str(query or "").strip(),
        collection=collection,
        top_k=max(1, min(limit, 5)),
    )
    if not isinstance(result, dict):
        return {"error": "知识库检索返回了无效结果。", "results": [], "count": 0}

    digest_lines: list[str] = []
    for item in (result.get("results") or [])[:5]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("url") or "知识库片段").strip()
        section = str(item.get("section") or "").strip()
        snippet = str(item.get("snippet") or "").replace("\n", " ").strip()
        if len(snippet) > 260:
            snippet = snippet[:257] + "..."
        collection_name = str(item.get("collection") or "").strip()
        label = f"{title} / {section}" if section and section != title else title
        if collection_name:
            label = f"[{collection_name}] {label}"
        if snippet:
            digest_lines.append(f"- {label}: {snippet}")

    result["stage"] = stage_text
    result["interviewType"] = type_text
    result["targetRole"] = role_text
    result["targetCompany"] = company_text
    result["focus"] = focus_terms
    result["digest"] = "\n".join(digest_lines)
    result["usage"] = (
        "Use these hits only as interviewer grounding for plan/question/review. "
        "During live questioning, do not teach or reveal answers directly."
    )
    return result


def _infer_job_query(
    candidate: dict | None,
    resume_text: str | None,
    preferred_skills: list[str] | None,
    *,
    message: str | None = None,
    working_memory: dict | None = None,
) -> str:
    """Infer a search query from user message, session memory, profile, or resume."""
    if message:
        from ..session_target_role import extract_target_role_from_message

        extracted = extract_target_role_from_message(message)
        if extracted:
            return extracted
    from ..session_target_role import is_plausible_target_role

    if working_memory and working_memory.get("sessionTargetRoleOverride"):
        wm_role = str(working_memory.get("targetRole") or "").strip()
        if is_plausible_target_role(wm_role):
            return wm_role
    if working_memory and working_memory.get("targetRole"):
        wm_role = str(working_memory.get("targetRole") or "").strip()
        if is_plausible_target_role(wm_role):
            return wm_role
    if candidate:
        target_role = str(candidate.get("targetRole") or "").strip()
        if is_plausible_target_role(target_role):
            return target_role
    text = resume_text or ""
    lower = text.lower()
    if "后端" in text or "Java" in text or "Spring" in text or "backend" in lower:
        return "后端开发"
    if "前端" in text or "React" in text or "Vue" in text or "frontend" in lower:
        return "前端开发"
    if "数据" in text or "Python" in text or "机器学习" in text or "data" in lower:
        return "数据分析"
    if preferred_skills:
        return preferred_skills[0]
    return "软件开发"


def _run_read_portrait(
    candidate_id: int | None = None, session_id: int | None = None, **_: Any
) -> dict:
    from ...backend_store import get_backend_store

    return get_backend_store().read_portrait(
        candidate_id=candidate_id, session_id=session_id
    )


def _run_read_user_profile(user_id: str = "default-user", **_: Any) -> dict:
    from ...backend_store import get_backend_store

    return get_backend_store().read_user_profile(user_id=user_id)


def _profile_path_value(profile: dict[str, Any], path: str) -> Any:
    current: Any = profile
    for part in str(path or "").split("."):
        if not part:
            return None
        if isinstance(current, dict):
            current = current.get(part)
            continue
        return None
    return current


def _profile_write_allowed(store: Any, session_id: int | None) -> bool:
    if not store.is_profile_write_enabled():
        return False
    if session_id is not None:
        try:
            conversation = store.get_conversation(session_id)
            if conversation and isinstance(conversation.get("context"), dict):
                return bool(conversation["context"].get("profile_write_enabled", True))
        except Exception:
            return False
    return True


def _run_propose_profile_update(
    operation: str,
    path: str,
    new_value: Any = None,
    old_value: Any = None,
    reason: str | None = None,
    evidence: list[str] | None = None,
    confidence: float | None = None,
    user_id: str = "default-user",
    session_id: int | None = None,
    tool_call_id: str | None = None,
    **_: Any,
) -> dict:
    from ...backend_store import get_backend_store
    from ...profile_update_quality import (
        should_accept_chat_profile_update,
        CHAT_PROFILE_UPDATE_PATHS,
    )

    if path not in CHAT_PROFILE_UPDATE_PATHS:
        return {
            "skipped": True,
            "reason": "unsupported_path",
            "message": f"Chat 不支持更新路径 {path}",
        }

    store = get_backend_store()
    if not _profile_write_allowed(store, session_id):
        return {
            "skipped": True,
            "reason": "profile_write_disabled",
            "message": "用户已关闭长期记忆自动写入，本次仅保留在当前会话。",
        }

    accepted, gate_reason = should_accept_chat_profile_update(
        path, new_value, confidence, evidence
    )
    if not accepted:
        return {"skipped": True, "reason": gate_reason, "message": gate_reason}

    evidence_items = evidence or []
    evidence_key = str(evidence_items[0]).strip() if evidence_items else ""
    if evidence_key and store.has_profile_event_by_evidence(
        evidence_key, user_id=user_id, path=path
    ):
        return {"skipped": True, "reason": "duplicate_evidence", "path": path}

    committed = store.commit_profile_update_if_changed(
        operation=operation,
        path=path,
        new_value=new_value,
        reason=reason,
        evidence=evidence_items,
        confidence=confidence,
        user_id=user_id,
        session_id=session_id,
        tool_call_id=tool_call_id,
    )
    if not committed.get("applied"):
        return {"skipped": True, "reason": "no_change", "path": path}

    return {**committed, "sourceType": "agent_profile_suggestion", "status": "applied"}


def _run_commit_profile_update(
    operation: str,
    path: str,
    new_value: Any = None,
    old_value: Any = None,
    reason: str | None = None,
    evidence: list[str] | None = None,
    confidence: float | None = None,
    user_id: str = "default-user",
    session_id: int | None = None,
    tool_call_id: str | None = None,
    **_: Any,
) -> dict:
    from ...backend_store import get_backend_store

    store = get_backend_store()
    if not _profile_write_allowed(store, session_id):
        return {
            "error": "profile_write_enabled is disabled for this user. Use propose_profile_update instead.",
            "operation": operation,
            "path": path,
        }

    return store.commit_profile_update(
        operation=operation,
        path=path,
        new_value=new_value,
        old_value=old_value,
        reason=reason,
        evidence=evidence,
        confidence=confidence,
        user_id=user_id,
        session_id=session_id,
        tool_call_id=tool_call_id,
    )


def _run_update_portrait(
    candidate_id: int | None = None,
    session_id: int | None = None,
    summary: str | None = None,
    skills: list[str] | None = None,
    strengths: list[str] | None = None,
    weak_points: list[str] | None = None,
    target_roles: list[str] | None = None,
    **_: Any,
) -> dict:
    from ...backend_store import get_backend_store

    return get_backend_store().update_portrait(
        candidate_id=candidate_id,
        session_id=session_id,
        summary=summary,
        skills=skills,
        strengths=strengths,
        weak_points=weak_points,
        target_roles=target_roles,
    )


def _run_list_artifacts(session_id: int, kind: str | None = None, **_: Any) -> dict:
    context = _load_context(session_id)
    if context is None:
        return {"artifacts": [], "count": 0, "error": "session not found"}
    artifacts = context.list_artifacts(kind=kind, include_content=False)
    return {"artifacts": artifacts, "count": len(artifacts)}


def _run_read_artifact(session_id: int, artifact_id: str, **_: Any) -> dict:
    context = _load_context(session_id)
    if context is None:
        return {"error": "session not found"}
    artifact = context.get_artifact(artifact_id)
    if artifact is None:
        return {"error": "artifact not found"}
    return {"artifact": artifact}


def _summary_match_jobs(result: Any) -> str:
    if isinstance(result, dict) and "matches" in result:
        return f"找到 {len(result['matches'])} 个推荐岗位"
    return "岗位匹配已完成"


def _summary_generate_resume(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("optimizedResume") or result.get("resume"):
            return "生成了优化后的简历"
        if "suggestions" in result:
            return "生成了简历优化建议"
    return "简历优化已完成"


def _summary_start_interview(result: Any) -> str:
    if isinstance(result, dict) and result.get("nextQuestion"):
        return "面试已开始，已生成首个问题"
    return "模拟面试已启动"


def _summary_search_jobs(result: Any) -> str:
    if isinstance(result, dict) and "jobs" in result:
        return f"搜索到 {len(result['jobs'])} 个岗位"
    return "岗位搜索已完成"


def _summary_get_job_detail(result: Any) -> str:
    if isinstance(result, dict):
        title = result.get("title") or result.get("jobTitle") or result.get("name")
        company = result.get("company")
        if title and company:
            return f"已读取岗位详情：{company} - {title}"
        if title:
            return f"已读取岗位详情：{title}"
    return "岗位详情已读取"


def _summary_search_external_jobs(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("jobs"), list):
        return f"检索到 {len(result['jobs'])} 个外部岗位"
    return "外部岗位检索已完成"


def _summary_fetch_job_jd(result: Any) -> str:
    if isinstance(result, dict):
        job = result.get("job") or {}
        title = job.get("title")
        company = job.get("company")
        if title and company:
            return f"已拉取 JD：{company} - {title}"
        if title:
            return f"已拉取 JD：{title}"
    return "JD 已拉取"


def _run_apply_zizai_job(work_pin: str, **_: Any) -> dict[str, Any]:
    from ...config import get_settings
    from ...tools import apply_zizai_job

    settings = get_settings()
    if not getattr(settings, "zizai_allow_apply", False):
        return {
            "error": (
                "自动投递功能未开启。"
                "如需使用，请在 .env 中设置 ZIZAI_ALLOW_APPLY=true，"
                f"然后通过自在招聘官网手动投递：https://zizai.work/work/{work_pin}"
            )
        }
    return apply_zizai_job(work_pin)


def _run_web_search(
    query: str,
    max_results: int = 5,
    search_depth: str = "basic",
    include_domains: list[str] | None = None,
    topic: str = "general",
    **_: Any,
) -> dict:
    from ...web_search import search_web

    settings = get_settings()
    if not settings.web_search_configured:
        return {
            "error": (
                "联网搜索未配置（缺少 WEB_SEARCH_API_KEY）。"
                "请在 agent-service/.env 中配置 Tavily API Key（免费注册 https://tavily.com）。"
            ),
            "results": [],
            "query": query,
            "count": 0,
        }
    return search_web(
        query=query,
        max_results=max(1, min(max_results, settings.web_search_max_results or 5)),
        search_depth=search_depth,
        include_domains=include_domains,
        topic=topic,
        _settings=settings,
    )


def _summary_apply_zizai_job(result: Any) -> str:
    if isinstance(result, dict) and result.get("success"):
        return "已向自在招聘提交投递"
    if isinstance(result, dict) and result.get("message"):
        return str(result["message"])[:200]
    return "自在招聘投递已处理"


def _summary_web_search(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return "联网搜索暂不可用"
        count = result.get("count", 0)
        query = str(result.get("query") or "")
        if count:
            answer = str(result.get("answer") or "")[:300].strip()
            top_titles: list[str] = []
            for r in (result.get("results") or [])[:3]:
                title = str(r.get("title") or "").strip()
                if title:
                    top_titles.append(title)
            parts: list[str] = [f"联网搜索「{query}」返回 {count} 条结果"]
            if answer:
                parts.append(f"搜索服务摘要（需与结果核对）：{answer}")
            if top_titles:
                parts.append(f"前 {len(top_titles)} 条标题：{'；'.join(top_titles)}")
            return "。".join(parts)
        if query:
            return f"联网搜索「{query}」暂时没有找到有效结果"
    return "联网搜索已完成"


def _response_web_search(result: Any, label: str) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"联网搜索暂时不可用：{result['error']}"
        results = result.get("results", [])
        answer = result.get("answer", "")
        if results:
            lines = [
                f"搜索「{result.get('query', '')}」找到 {len(results)} 条相关信息："
            ]
            if answer:
                lines.append(f"\n**搜索服务摘要（需与结果核对）**：{answer}\n")
            for r in results[:8]:
                title = r.get("title", "无标题")
                url = r.get("url", "")
                content = (r.get("content") or "")[:200]
                lines.append(f"- **{title}**\n  {content}\n  {url}")
            return "\n".join(lines)
        return f"搜索「{result.get('query', '')}」未找到相关信息。"
    return f"{label}已完成。"


def _run_fetch_webpage(
    url: str,
    **_: Any,
) -> dict:
    """Fetch a URL and extract clean text content for the agent to analyze."""
    from ...web_fetch import fetch_webpage

    return fetch_webpage(url=url)


def _summary_fetch_webpage(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"网页抓取失败：{result['error']}"
        title = str(result.get("title") or "")
        content_length = result.get("content_length", 0)
        detail_parts = [f"{content_length} 字符"]
        if result.get("render_method") == "js_fallback":
            detail_parts.append("JS 渲染")
        elif result.get("js_render_error"):
            detail_parts.append("JS 渲染失败")
        elif result.get("js_render_skipped"):
            detail_parts.append("JS 渲染未启用")
        detail = "，".join(detail_parts)
        if title:
            return f"已抓取网页「{title}」({detail})"
        return f"已抓取网页（{detail}）"
    return "网页抓取已完成"


def _response_fetch_webpage(result: Any, label: str) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"网页抓取失败：{result['error']}"
        url = str(result.get("url") or "")
        title = str(result.get("title") or "")
        text = str(result.get("text") or "")
        warning = str(result.get("warning") or "")
        js_render_error = str(result.get("js_render_error") or "")
        js_render_skipped = str(result.get("js_render_skipped") or "")
        lines = [f"**页面标题**：{title}" if title else "（无标题）"]
        if result.get("render_method") == "js_fallback":
            lines.append("（已通过浏览器渲染 JavaScript 动态内容）")
        if warning:
            lines.append(f"⚠️ {warning}")
        if js_render_error:
            lines.append(f"⚠️ JS 渲染失败：{js_render_error}")
        if js_render_skipped:
            lines.append(f"⚠️ {js_render_skipped}")
        lines.append(f"**来源**：{url}")
        if text:
            lines.append(f"\n**页面内容**：\n\n{text}")
        return "\n".join(lines)
    return f"{label}已完成。"


def _run_get_current_date(format: str = "readable", **_: Any) -> dict:
    """Return the current date/time for the agent to use as temporal anchor."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    weekday_cn = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    return {
        "iso": now.strftime("%Y-%m-%d"),
        "readable": f"{now.year}年{now.month}月{now.day}日 {weekday_cn[now.weekday()]}",
        "timestamp": int(now.timestamp()),
        "year": now.year,
        "month": now.month,
        "day": now.day,
        "weekday": weekday_cn[now.weekday()],
        "time": now.strftime("%H:%M"),
        "hour": now.hour,
        "minute": now.minute,
        "timezone": "Asia/Shanghai",
        "utcOffset": "+08:00",
        "note": "默认按北京时间（UTC+8）返回。",
    }


def _summary_get_current_date(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("time"):
            return f"当前日期：{result.get('readable', '')}，当前时间：{result['time']}（北京时间）"
        return f"当前日期：{result.get('readable', '')}（北京时间）"
    return "已获取当前日期"


def _response_get_current_date(result: Any, label: str) -> str:
    if isinstance(result, dict):
        return f"当前日期是 {result.get('readable', '')}（北京时间）。"
    return "已获取当前日期。"


def _summary_search_interview_experiences(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        return f"检索到 {len(result['items'])} 条面经"
    return "面经检索已完成"


def _summary_search_interview_questions(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        return f"检索到 {len(result['items'])} 道面试题"
    return "面试题检索已完成"


def _summary_search_knowledge(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return "知识库检索暂不可用"
        collection = str(result.get("collection") or "")
        collections_searched = result.get("collectionsSearched")
        searched_count = (
            len(collections_searched) if isinstance(collections_searched, list) else 0
        )
        count = result.get("count", 0)
        if collection:
            return f"在知识库 {collection} 中检索到 {count} 条片段"
        if searched_count:
            return f"检索 {searched_count} 个知识库，命中 {count} 条片段"
        return f"知识库检索到 {count} 条片段"
    return "知识库检索已完成"


def _summary_search_interview_knowledge(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return "面试知识库检索暂不可用"
        count = result.get("count", 0)
        stage = str(result.get("stage") or "question")
        collections_searched = result.get("collectionsSearched")
        searched_count = (
            len(collections_searched) if isinstance(collections_searched, list) else 0
        )
        if searched_count:
            return (
                f"面试知识库检索 {searched_count} 个库，命中 {count} 条片段（{stage}）"
            )
        return f"面试知识库命中 {count} 条片段（{stage}）"
    return "面试知识库检索已完成"


def _response_search_knowledge(result: Any, label: str) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"知识库检索暂时不可用：{result['error']}"
        results = result.get("results") or []
        if results:
            collections_searched = result.get("collectionsSearched")
            searched_count = (
                len(collections_searched)
                if isinstance(collections_searched, list)
                else 0
            )
            if searched_count:
                lines = [
                    f"检索 {searched_count} 个知识库，找到 {len(results)} 条相关片段："
                ]
            else:
                lines = [f"知识库中找到 {len(results)} 条相关片段："]
            for item in results[:5]:
                title = item.get("title") or item.get("url") or "知识库片段"
                section = item.get("section") or ""
                collection = str(item.get("collection") or "").strip()
                snippet = str(item.get("snippet") or "")[:220]
                label_text = (
                    f"{title} / {section}" if section and section != title else title
                )
                if collection:
                    label_text = f"[{collection}] {label_text}"
                lines.append(f"- **{label_text}**：{snippet}")
            return "\n".join(lines)
        collection = str(result.get("collection") or "").strip()
        if collection:
            return f"知识库「{collection}」没有找到相关内容。"
        return "当前启用知识库没有找到相关内容。"
    return f"{label}已完成。"


def _summary_read_portrait(result: Any) -> str:
    if isinstance(result, dict) and result:
        return "已读取用户画像"
    return "未找到可用用户画像"


def _summary_read_user_profile(result: Any) -> str:
    if isinstance(result, dict) and result:
        return "已读取长期用户画像"
    return "未找到可用长期用户画像"


def _summary_propose_profile_update(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("autoApplied") or result.get("applied"):
            return "已自动写入长期画像"
        if result.get("skipped"):
            return "本次画像无需重复写入"
    return "长期画像已处理"


def _summary_commit_profile_update(result: Any) -> str:
    if isinstance(result, dict) and result.get("event"):
        return "长期画像已提交更新"
    return "长期画像更新已提交"


def _summary_update_portrait(result: Any) -> str:
    return "用户画像已更新"


def _summary_list_artifacts(result: Any) -> str:
    if isinstance(result, dict):
        count = result.get("count")
        if count is None and isinstance(result.get("artifacts"), list):
            count = len(result["artifacts"])
        if count is not None:
            return f"列出 {count} 个上下文文件"
    return "上下文文件列表已读取"


def _summary_read_artifact(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("artifact"), dict):
        artifact = result["artifact"]
        name = (
            artifact.get("fileName")
            or artifact.get("filename")
            or artifact.get("title")
            or artifact.get("name")
            or artifact.get("artifact_id")
            or artifact.get("id")
        )
        if name:
            return f"已读取文件：{name}"
    return "文件内容已读取"


def _response_match_jobs(result: Any, label: str) -> str:
    if isinstance(result, dict) and "matches" in result:
        matches = result["matches"]
        if matches:
            max_score = max(int(m.get("score") or 0) for m in matches)
            lines = [f"为你找到 {len(matches)} 个岗位："]
            if max_score < 50:
                lines.append("匹配分整体偏低，但仍列出最相关结果供参考：")
            for match in matches[:12]:
                lines.append(
                    f"- {match.get('summary', '推荐岗位')}（匹配分 {match.get('score', 0)}）"
                )
            if len(matches) > 12:
                lines.append(f"- … 共 {len(matches)} 个岗位，其余见对话卡片或匹配页")
            return "\n".join(lines)
        return "本次未检索到岗位，可换关键词重试或说出更具体的岗位名称。"
    return f"{label}已有结果。如需别的帮助请直接说。"


def _final_card_bullets(markdown: str, limit: int = 3) -> list[str]:
    selected: list[str] = []

    def _push(text: str) -> bool:
        body = re.sub(r"^[-*+]\s+", "", text.strip()).strip()
        if not body or body.startswith("###"):
            return False
        if re.fullmatch(r"\*\*[^*]+\*\*[：:]?", body):
            return False
        if body and body not in selected:
            selected.append(body)
        return len(selected) >= limit

    in_project = False
    fallback_plain: list[str] = []
    for line in (markdown or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("## "):
            if in_project and selected:
                return selected[:limit]
            in_project = "项目" in s or "经历" in s
            continue
        if s.startswith("#"):
            continue
        if in_project:
            m = re.match(r"^[-*+]\s+(\S.*)$", s)
            if m:
                content = re.sub(r"\*\*[^*]*\*\*[：:]?", "", m.group(1)).strip()
                if len(content) >= 2:
                    if _push(s):
                        return selected[:limit]
            else:
                if _push(s):
                    return selected[:limit]
        elif not selected and not re.match(r"^[-*+]\s+\*\*[^*]+\*\*[：:]?\s*$", s):
            if _push(s):
                return selected[:limit]
    return selected[:limit]


def _verified_modification_pairs(
    result: dict[str, Any], final_md: str
) -> list[tuple[str, str]]:
    norm_md = re.sub(r"[\s\-*+>#]+", "", final_md)
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in result.get("modifications") or []:
        if not isinstance(m, dict):
            continue
        orig = str(m.get("original") or "").strip()
        opt = str(m.get("optimized") or "").strip()
        if (
            not orig
            or not opt
            or orig.strip("：: ")
            in ("工作内容", "项目内容", "项目描述", "职责描述", "技术栈")
        ):
            continue
        norm_o = re.sub(r"[\s\-*+>#]+", "", orig)
        norm_p = re.sub(r"[\s\-*+>#]+", "", opt)
        if not norm_o or norm_o == norm_p or norm_p not in norm_md or opt in seen:
            continue
        seen.add(opt)
        pairs.append((orig[:90], opt[:90]))
    return pairs


def _response_generate_resume(result: Any, label: str) -> str:
    if not isinstance(result, dict):
        return "简历优化已处理。"
    if result.get("status") == "needs_input":
        lines = [
            "我已先核对原文事实并整理了这版简历的优化方向，不会把未确认的信息写成既定事实。"
        ]
        suggestions = result.get("suggestions") or result.get("optimizationPlan") or []
        for item in [str(s).strip() for s in suggestions if str(s).strip()][:3]:
            lines.append(f"- {item}")
        questions = [
            str(q.get("question") or q.get("message") or "").strip()
            for q in (result.get("needsUserInput") or [])
            if isinstance(q, dict) and (q.get("question") or q.get("message"))
        ]
        if questions:
            lines.append("以下细节想请你确认（可在下方卡片选择或补充，也可跳过）：")
            for idx, question in enumerate(questions[:3], 1):
                lines.append(f"{idx}. {question}")
        return "\n".join(lines)

    optimized_obj = (
        result.get("optimizedResume")
        if isinstance(result.get("optimizedResume"), dict)
        else {}
    )
    optimized_md = str(optimized_obj.get("markdown") or "").strip()
    if not optimized_md:
        preview = (
            result.get("reviewPreviewResume")
            if isinstance(result.get("reviewPreviewResume"), dict)
            else {}
        )
        optimized_md = str(preview.get("markdown") or "").strip()

    lines = ["以下为当前优化说明与简历版本内容，与下方简历卡保持一致："]
    pairs = _verified_modification_pairs(result, optimized_md)
    if pairs:
        lines.append(
            f"本次实际写入的修改（共 {len(pairs)} 处，展示前 {min(3, len(pairs))} 项）："
        )
        for orig, opt in pairs[:3]:
            lines.append(f"- 原表述：「{orig}」 → 优化后：「{opt}」")
    bullets = _final_card_bullets(optimized_md, 3)
    if bullets:
        lines.append("简历卡中当前的表述：")
        for b in bullets:
            lines.append(f"- {b}")

    # Analyze gaps in the text itself (explicitly marked as suggestions not yet written).
    project_text = "\n".join(bullets)
    headings = [
        m.group(1).strip()
        for m in (
            re.match(r"^#{3,6}\s+(.+)$", ln.strip()) for ln in optimized_md.splitlines()
        )
        if m and not m.group(1).strip().startswith(("工作", "职责", "技术", "成果"))
    ]
    proj_label = headings[0] if headings else "当前重点经历"
    gaps: list[str] = []
    first_bullet = bullets[0][:24] if bullets else proj_label
    if len(project_text) < 90:
        gaps.append(
            f"细分职责与产出：当前对「{proj_label}」仅写到「{first_bullet}」，未展开具体承担了哪些子模块或交付环节。"
        )
    if not re.search(r"\d", project_text):
        gaps.append(
            f"「{proj_label}」的可核验结果：原文没有数字、规模或验收指标，如有真实数据可补。"
        )
    gaps.append(
        f"「{proj_label}」的过程与佐证方式：原文未说明实际使用的流程、工具或成果载体（如验收记录、演示、仓库），仅可在真实用过时补充。"
    )
    lines.append(
        f"基于以上缺口对「{proj_label}」的具体分析（以下为补充建议，未写入简历卡，需你确认属实后再加）："
    )
    for g in gaps[:3]:
        lines.append(f"- {g}")
    lines.append("可直接在卡片或对话中补充上述真实细节，或指定想精简、突出的部分。")
    return "\n".join(lines)


def _response_start_interview(result: Any, label: str) -> str:
    return (
        "模拟面试第一问已生成。请在下框直接作答第一题；听题后也可先回复「准备好了」再开始。"
        "在**本对话里继续输入**即可追问（与面试专页同一套逻辑）；或打开「模拟面试」专页作答。"
        "需要离开时在本对话发送「退出面试」。"
    )


def _adjust_after_match_jobs(context: Any, result: Any) -> dict | None:
    if not isinstance(result, dict):
        return None
    if result.get("matches"):
        return None
    remaining = context.get_remaining_plan_names()
    new_plan = ["search_external_jobs"] + [
        step for step in remaining if step != "search_external_jobs"
    ]
    return {
        "reason": "岗位匹配没有结果，建议改用岗位搜索获取候选岗位",
        "new_plan": new_plan,
    }


def _adjust_after_generate_resume(context: Any, result: Any) -> dict | None:
    if not isinstance(result, dict):
        return None
    gap = result.get("gapAnalysis", {})
    if not isinstance(gap, dict) or gap.get("score", 100) >= 25:
        return None
    wm_role = str(
        (getattr(context, "working_memory", None) or {}).get("targetRole") or ""
    ).strip()
    profile_roles = (getattr(context, "user_profile", None) or {}).get(
        "careerGoals", {}
    ).get("targetRoles") or []
    if wm_role and profile_roles and wm_role not in profile_roles:
        return None
    remaining = context.get_remaining_plan_names()
    if "match_jobs" not in remaining:
        return None
    new_plan = ["match_jobs"] + [step for step in remaining if step != "match_jobs"]
    return {
        "reason": f"简历与目标岗位匹配度仅 {gap['score']}%，可尝试其他岗位方向",
        "new_plan": new_plan,
    }


def _adjust_after_start_interview(context: Any, result: Any) -> dict | None:
    if context.active_resume_text():
        return None
    remaining = context.get_remaining_plan_names()
    if "generate_resume" in remaining:
        return None
    return {
        "reason": "用户未提供简历，面试缺少针对性，建议先生成简历",
        "new_plan": ["generate_resume"] + remaining,
    }


def register_all(registry: Any) -> None:
    from ..registry import ToolRegistry

    assert isinstance(registry, ToolRegistry)
    from .catalog import list_agent_tool_specs

    for spec in list_agent_tool_specs():
        registry.register_spec(spec)
