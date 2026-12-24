"""Memory Context Agent — reads profile, portrait, artifacts and produces
a context packet.  Also handles post-execution profile update suggestions.

This agent is invoked BEFORE and AFTER other workflow stages to prepare
context and propose updates.  It does NOT commit profile updates directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MEMORY_TOOLS: frozenset[str] = frozenset({
    "read_portrait",
    "read_user_profile",
    "list_artifacts",
    "read_artifact",
    "propose_profile_update",
})


@dataclass
class MemoryContextPacket:
    candidate_name: str = ""
    target_role: str = ""
    active_resume_asset_id: int | None = None
    weak_point_items: list[dict[str, Any]] = field(default_factory=list)
    memory_summary: dict[str, Any] = field(default_factory=dict)
    skills: list[str] = field(default_factory=list)
    strengths: list[str] = field(default_factory=list)
    profile_write_enabled: bool = True
    memory_sharing_enabled: bool = True


def _first_string(values: Any) -> str:
    if isinstance(values, list) and values:
        return str(values[0] or "")
    if isinstance(values, tuple) and values:
        return str(values[0] or "")
    if isinstance(values, str):
        return values
    return ""


def fetch_memory_context(context) -> MemoryContextPacket:
    """Build a context packet from the current AgentContext.

    Reads candidate info, portrait, user profile, and active artifacts.
    This is a deterministic pre-execution step — no LLM involved.
    """
    packet = MemoryContextPacket()

    candidate = getattr(context, "candidate", None) or {}
    portrait = getattr(context, "portrait", None) or {}
    user_profile = getattr(context, "user_profile", None) or {}

    packet.candidate_name = (
        str(candidate.get("name") or "")
        or str(portrait.get("name") or "")
        or str(user_profile.get("basicInfo", {}).get("name") or "")
    )

    target_role = (
        str(context.working_memory.get("sessionTargetRole") or "")
        or str(candidate.get("targetRole") or "")
        or str(portrait.get("targetRole") or "")
        or _first_string(user_profile.get("careerGoals", {}).get("targetRoles"))
    )
    packet.target_role = target_role

    packet.active_resume_asset_id = getattr(context, "active_resume_asset_id", None) or None

    packet.weak_point_items = list(
        user_profile.get("interviewWeakPointItems") or []
    )
    packet.memory_summary = dict(
        user_profile.get("memorySummaryStructured") or {}
    )
    packet.skills = list(user_profile.get("skills") or [])
    packet.strengths = list(user_profile.get("strengths") or [])

    packet.profile_write_enabled = bool(
        getattr(context, "profile_write_enabled", True)
    )
    packet.memory_sharing_enabled = bool(
        getattr(context, "memory_sharing_enabled", True)
    )

    return packet


def apply_memory_context(context, packet: MemoryContextPacket) -> None:
    """Apply the context packet to the AgentContext working memory.

    This makes memory data available for downstream stages
    (research, workflow) without them having to re-read the profile.
    """
    wm = context.working_memory
    wm["candidateName"] = packet.candidate_name
    wm["sessionTargetRole"] = wm.get("sessionTargetRole") or packet.target_role
    wm["activeResumeAssetId"] = packet.active_resume_asset_id
    wm["weakPointItems"] = packet.weak_point_items
    wm["memorySummary"] = packet.memory_summary
    wm["candidateSkills"] = packet.skills
    wm["candidateStrengths"] = packet.strengths
    wm["profileWriteEnabled"] = packet.profile_write_enabled
    wm["memorySharingEnabled"] = packet.memory_sharing_enabled
