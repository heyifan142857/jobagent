from __future__ import annotations

from typing import Any

from .context_access import candidate_from_session as _candidate_from_session
from .context_access import resume_text_from_session as _resume_text_from_session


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
        inferred_city = candidate.get("preferredCity") or candidate.get("preferred_city")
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
        inferred_city = candidate.get("preferredCity") or candidate.get("preferred_city")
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
    return search_interview_experiences(query=inferred, company=company, role=role, limit=limit)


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
