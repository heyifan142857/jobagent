from __future__ import annotations

from typing import Any


def load_context(session_id: int | None) -> Any | None:
    if session_id is None:
        return None
    from ...backend_store import get_backend_store
    from ..context import AgentContext

    saved = get_backend_store().get_conversation(session_id)
    if not saved:
        return None
    context = AgentContext.from_dict(saved["context"])
    context.session_id = session_id
    return context


def resume_text_from_session(session_id: int | None) -> str | None:
    context = load_context(session_id)
    return context.active_resume_text() if context else None


def candidate_from_session(session_id: int | None) -> dict | None:
    context = load_context(session_id)
    if context is None:
        return None
    from ..context_adapter import ChatContextAdapter

    resolved = ChatContextAdapter().candidate(context)
    if resolved:
        return resolved
    if context.candidate and isinstance(context.candidate, dict):
        return context.candidate
    portrait = context.portrait
    if not isinstance(portrait, dict):
        portrait = {}
    skills = portrait.get("skills") or []
    target_roles = portrait.get("targetRoles") or portrait.get("target_roles") or []
    if skills or target_roles or portrait.get("summary"):
        preferred_city = portrait.get("preferredCity") or portrait.get("preferred_city")
        candidate = {
            "name": "同学",
            "targetRole": target_roles[0] if target_roles else "",
            "summary": portrait.get("summary") or "",
            "skills": skills,
            "projects": [],
        }
        if preferred_city:
            candidate["preferredCity"] = preferred_city
        return candidate
    return None


def fallback_candidate(target_role: str | None = None) -> dict:
    return {"name": "同学", "targetRole": target_role or "", "skills": [], "projects": [], "preferredCity": None}
