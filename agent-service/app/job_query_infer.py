"""Infer job search keywords from target role, resume, and skills."""

from __future__ import annotations

import re

from .resume_profile_infer import infer_target_role_from_resume_text
from .resume_profile_infer import normalize_target_role as _normalize_resume_role
from .role_family import detect_role_families

_REQUEST_VERB_RE = re.compile(r"(?:请|帮我|给我|推荐|匹配|搜索|看看|我想|我要)")


def _clean_role(raw: str | None) -> str:
    from .agent.session_target_role import (
        clean_target_role_text,
        is_plausible_target_role,
    )

    text = clean_target_role_text(raw)
    if not text:
        return ""
    role = _normalize_resume_role(text, fallback="")
    if role and is_plausible_target_role(role):
        return role[:40]
    if is_plausible_target_role(text) and not _REQUEST_VERB_RE.search(text):
        return text[:40]
    return ""


def infer_match_search_query(
    *,
    target_role: str | None,
    resume_text: str | None,
    skills: list[str] | None,
    parsed_resume: dict | None = None,
) -> str:
    structured = parsed_resume if isinstance(parsed_resume, dict) else {}
    role = _clean_role(target_role)
    if not role and resume_text:
        role = _clean_role(infer_target_role_from_resume_text(resume_text, structured))

    if role:
        families = detect_role_families(role)
        if any("\u4e00" <= ch <= "\u9fff" for ch in role):
            return role
        if "frontend" in families:
            return "前端开发"
        if "backend" in families:
            return "后端开发"
        if "fullstack" in families:
            return "全栈开发"
        if "data" in families:
            return role if role.lower() in {"ml", "nlp"} else "数据算法"
        return role

    skill_text = " ".join(skills or []).lower()
    if any(
        k in skill_text
        for k in ("react", "vue", "angular", "typescript", "javascript", "next")
    ):
        return "前端开发"
    if any(k in skill_text for k in ("java", "spring", "golang", "go语言", "c++")):
        return "后端开发"
    if any(
        k in skill_text for k in ("机器学习", "深度学习", "pytorch", "数据分析", "sql")
    ):
        return "数据分析"
    return "软件开发"
