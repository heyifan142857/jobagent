from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ...config import get_settings
from ...models import CandidateProfile, MatchRequest
from ...workflows.matching import iter_match_events
from ._workflow_helpers import run_workflow_to_dict
from .context_access import (
    candidate_from_session as _candidate_from_session,
    fallback_candidate as _fallback_candidate,
    load_context,
    resume_text_from_session as _resume_text_from_session,
)


def _clean_explicit_target_role(raw: Any) -> str:
    from ...resume_profile_infer import normalize_target_role as _normalize_resume_role
    from ...target_role_normalize import normalize_target_role
    from ..session_target_role import is_plausible_target_role

    text = str(raw or "").strip()
    if not text:
        return ""
    role = _normalize_resume_role(text, fallback="") or normalize_target_role(text)
    if not is_plausible_target_role(role):
        return ""
    return role


def _build_match_request(resolved_args: dict[str, Any]) -> MatchRequest:
    from ..session_target_role import resolve_effective_target_role
    from ..tool_management import enabled_agent_tool_names

    session_id = resolved_args.get("session_id")
    resume_text = resolved_args.get("resume_text") or _resume_text_from_session(session_id)
    fallback = _fallback_candidate(resolved_args.get("target_role"))
    candidate = dict(
        resolved_args.get("candidate")
        or _candidate_from_session(session_id)
        or fallback
    )
    for key, value in fallback.items():
        if candidate.get(key) is None or candidate.get(key) == "":
            candidate[key] = value

    context = load_context(session_id)
    user_profile = context.user_profile if context else None

    effective_role = _clean_explicit_target_role(resolved_args.get("target_role"))
    if not effective_role:
        effective_role = resolve_effective_target_role(
            candidate,
            resume_text=resume_text,
            user_profile=user_profile,
        )
    if effective_role:
        candidate["targetRole"] = effective_role
        candidate.pop("target_role", None)

    preferred_city = resolved_args.get("preferred_city") or resolved_args.get("preferredCity")
    if isinstance(preferred_city, str) and preferred_city.strip():
        candidate["preferredCity"] = preferred_city.strip()
        candidate.pop("preferred_city", None)

    profile = CandidateProfile.model_validate(candidate)
    limit = resolved_args.get("limit")
    if limit is None:
        limit = get_settings().agent_jobs_list_min_limit
    try:
        limit = max(1, min(30, int(limit)))
    except (TypeError, ValueError):
        limit = get_settings().agent_jobs_list_min_limit

    use_external_arg = resolved_args.get("use_external_jobs")
    if use_external_arg is None and "useExternalJobs" in resolved_args:
        use_external_arg = resolved_args.get("useExternalJobs")
    external_enabled = "search_external_jobs" in enabled_agent_tool_names()
    use_external = external_enabled and use_external_arg is not False

    return MatchRequest(
        candidate=profile,
        resume_text=resume_text,
        limit=limit,
        conversation_session_id=session_id,
        use_external_jobs=use_external,
    )


def iter_match_tool_events(resolved_args: dict[str, Any]) -> Iterator[tuple[str, Any]]:
    """Stream match workflow events for chat (trace before result)."""
    request = _build_match_request(resolved_args)
    yield from iter_match_events(request)


def iter_match_events_as_dict(request_like) -> dict:
    return run_workflow_to_dict(iter_match_events(request_like), "Match workflow")
