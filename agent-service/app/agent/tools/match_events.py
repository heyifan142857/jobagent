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


def _build_match_request(resolved_args: dict[str, Any]) -> MatchRequest:
    from ..tool_management import enabled_agent_tool_names

    session_id = resolved_args.get("session_id")
    resume_text = resolved_args.get("resume_text") or _resume_text_from_session(session_id)
    candidate = dict(
        resolved_args.get("candidate")
        or _candidate_from_session(session_id)
        or _fallback_candidate(resolved_args.get("target_role"))
    )
    fallback = _fallback_candidate(resolved_args.get("target_role"))
    for key, value in fallback.items():
        candidate.setdefault(key, value)
    from ..session_target_role import is_plausible_target_role, resolve_effective_target_role

    context = load_context(session_id)
    user_profile = context.user_profile if context else None
    effective_role = resolve_effective_target_role(
        candidate,
        resume_text=resume_text,
        user_profile=user_profile,
    )
    if effective_role:
        candidate["targetRole"] = effective_role
    profile = CandidateProfile.model_validate(candidate)
    target_role = resolved_args.get("target_role")
    if target_role and is_plausible_target_role(str(target_role)) and not profile.target_role:
        profile = CandidateProfile(
            name=profile.name,
            targetRole=target_role,
            skills=profile.skills,
            projects=profile.projects,
            summary=profile.summary,
            education=profile.education,
            email=profile.email,
            phone=profile.phone,
            experienceLevel=profile.experience_level,
            preferredCity=profile.preferred_city,
        )
    limit = resolved_args.get("limit")
    if limit is None:
        limit = get_settings().agent_jobs_list_min_limit
    try:
        limit = max(1, min(30, int(limit)))
    except (TypeError, ValueError):
        limit = get_settings().agent_jobs_list_min_limit
    return MatchRequest(
        candidate=profile,
        resume_text=resume_text,
        limit=limit,
        conversation_session_id=session_id,
        use_external_jobs="search_external_jobs" in enabled_agent_tool_names(),
    )


def iter_match_tool_events(resolved_args: dict[str, Any]) -> Iterator[tuple[str, Any]]:
    """Stream match workflow events for AgentCore (trace before result)."""
    request = _build_match_request(resolved_args)
    yield from iter_match_events(request)


def iter_match_events_as_dict(request_like) -> dict:
    return run_workflow_to_dict(iter_match_events(request_like), "Match workflow")
