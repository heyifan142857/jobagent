from typing import Any

from ..resume_profile_infer import normalize_target_role
from ..services import get_profile_service


def profile_memory_trace(stage: str, summary: str, payload: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "step": stage,
            "status": "completed",
            "summary": summary,
            "toolCalls": [],
            "warnings": [],
            **({"payload": payload} if payload is not None else {}),
        }
    ]


def session_messages(context: dict[str, Any]) -> list[dict[str, str]]:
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


def session_user_profile(context: dict[str, Any], session_id: int | None = None) -> dict[str, Any]:
    profile = get_profile_service().read_for_context(context)
    if session_id is not None and profile and not profile.get("sessionId"):
        profile = dict(profile)
        profile["sessionId"] = session_id
    return profile


def build_fallback_portrait(
    user_profile: dict[str, Any],
    *,
    session_id: int | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    return {
        "candidateId": candidate_id,
        "sessionId": session_id,
        "summary": user_profile.get("memorySummary") or user_profile.get("basicInfo", {}).get("name") or "",
        "skills": user_profile.get("skills") or [],
        "strengths": user_profile.get("strengths") or [],
        "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
        "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
    }


def portrait_is_empty(portrait: dict[str, Any] | None) -> bool:
    if not portrait:
        return True
    return not (portrait.get("skills") or portrait.get("targetRoles") or portrait.get("summary"))


def resolve_session_portrait(
    context: dict[str, Any],
    user_profile: dict[str, Any],
    *,
    session_id: int,
    candidate_id: int | None = None,
    store=None,
) -> dict[str, Any]:
    from ..backend_store import get_backend_store

    portrait = context.get("portrait") or (store or get_backend_store()).read_portrait(session_id=session_id)
    if portrait_is_empty(portrait):
        return build_fallback_portrait(user_profile, session_id=session_id, candidate_id=candidate_id)
    return portrait


def agent_preferences_from_context(context: dict[str, Any]) -> dict[str, bool]:
    wm = context.get("working_memory") or {}
    enabled = wm.get("crossSessionRetrievalEnabled")
    return {"crossSessionRetrievalEnabled": enabled is not False}


def display_profile_from_session(
    context: dict[str, Any],
    user_profile: dict[str, Any],
    portrait: dict[str, Any],
    *,
    session_id: int | None = None,
    candidate_id: int | None = None,
) -> dict[str, Any]:
    candidate = context.get("candidate") or {}
    if not context.get("memory_sharing_enabled", True):
        user_profile = {}
    sources = user_profile.get("sourceMap") or {}
    roles = user_profile.get("careerGoals", {}).get("targetRoles") or []
    override = (context.get("working_memory") or {}).get("sessionTargetRoleOverride")
    raw_target = candidate.get("targetRole") or (portrait.get("targetRoles") or [""])[0]
    if not override and (roles or "careerGoals.targetRoles" in sources):
        raw_target = roles[0] if roles else ""
    target_role = (
        raw_target
        if isinstance(raw_target, str)
        and len(raw_target.strip()) <= 50
        and not any(
            marker in raw_target
            for marker in ("性别:", "出生年月", "教育背景", "个人主⻚", "个人主页", "简历", "项目", "实习", "工作经历")
        )
        else ""
    )
    skills = user_profile.get("skills") or []
    if not skills and "skills" not in sources:
        skills = candidate.get("skills") or portrait.get("skills") or []
    name = user_profile.get("basicInfo", {}).get("name")
    if not name or name == "同学":
        name = candidate.get("name") or "同学"
    memory_summary = str(user_profile.get("memorySummary") or "").strip()
    if any(marker in memory_summary for marker in ("性别:", "出生年月", "教育背景", "项目", "实习", "工作经历")):
        memory_summary = ""
    if len(memory_summary) > 180:
        memory_summary = memory_summary[:180].rstrip()
    upload_file_name: str | None = None
    active_resume_artifact_id = context.get("active_artifacts", {}).get("resume")
    if active_resume_artifact_id:
        for artifact in context.get("artifacts") or []:
            if artifact.get("id") == active_resume_artifact_id:
                upload_file_name = artifact.get("fileName") or artifact.get("title") or None
                break
    return {
        "candidateId": candidate_id,
        "sessionId": session_id,
        "name": name,
        "targetRole": normalize_target_role(target_role, fallback=""),
        "skills": [str(item).strip() for item in skills if str(item).strip()][:12],
        "resumeUploaded": bool(context.get("resume_text") or context.get("active_artifacts", {}).get("resume")),
        "uploadFileName": upload_file_name,
        "memorySummary": memory_summary,
    }
