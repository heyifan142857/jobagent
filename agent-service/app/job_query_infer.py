"""Infer job search keywords from target role, resume, and skills."""

from __future__ import annotations

from .resume_profile_infer import infer_target_role_from_resume_text


def infer_match_search_query(
    *,
    target_role: str | None,
    resume_text: str | None,
    skills: list[str] | None,
    parsed_resume: dict | None = None,
) -> str:
    from .agent.session_target_role import is_plausible_target_role

    structured = parsed_resume if isinstance(parsed_resume, dict) else {}
    role = (target_role or "").strip()
    if role and not is_plausible_target_role(role):
        role = ""
    if resume_text:
        from_resume = infer_target_role_from_resume_text(resume_text, structured)
        if from_resume:
            role = from_resume
    if len(role) > 40:
        from .resume_profile_infer import normalize_target_role
        role = normalize_target_role(role, fallback=role[:40])

    combined = f"{role}\n{resume_text or ''}\n{' '.join(skills or [])}".lower()
    skill_text = " ".join(skills or []).lower()

    if any(k in combined for k in ("全栈", "fullstack", "full stack", "全端")):
        return role or "全栈开发"
    if any(k in combined or k in skill_text for k in ("前端", "react", "vue", "angular", "typescript", "javascript", "next")):
        if role and "前端" in role:
            return role
        return "前端开发"
    if any(k in combined for k in ("后端", "java", "spring", "golang", "go语言", "服务端")):
        if role and "后端" in role:
            return role
        return "后端开发"
    if any(k in combined for k in ("数据", "算法", "机器学习", "ai")):
        return role or "数据分析"
    return role or "软件开发"
