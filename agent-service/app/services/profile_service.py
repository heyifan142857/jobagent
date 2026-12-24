"""Single entry for user_profile read/write and per-person identity binding."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from ..backend_store import BackendStore, get_backend_store
from ..domain.profile.summary import build_resume_memory_summary
from ..domain_tools.resume import clean_skill_list
from ..profile_identity import (
    DEFAULT_PROFILE_USER_ID,
    infer_name_from_resume,
    profile_user_id_for_name,
    resolve_profile_user_id,
)
from ..resume_profile_infer import filter_target_roles


class ProfileService:
    def __init__(self, store: BackendStore | None = None) -> None:
        self._store = store or get_backend_store()

    @property
    def store(self) -> BackendStore:
        return self._store

    def user_id_for_name(self, name: str | None) -> str:
        return profile_user_id_for_name(name)

    def resolve_user_id(
        self,
        *,
        context: dict | None = None,
        candidate: dict | None = None,
        extracted_text: str | None = None,
        structured: dict | None = None,
        explicit_user_id: str | None = None,
    ) -> str:
        return resolve_profile_user_id(
            explicit_user_id=explicit_user_id,
            context=context,
            candidate=candidate,
            extracted_text=extracted_text,
            structured=structured,
        )

    def bind_user_id(self, context: Any, profile_user_id: str) -> None:
        context.profile_user_id = profile_user_id
        wm = dict(context.working_memory or {})
        wm["profileUserId"] = profile_user_id
        context.working_memory = wm

    def read(self, profile_user_id: str = DEFAULT_PROFILE_USER_ID) -> dict[str, Any]:
        return self._store.read_user_profile(profile_user_id)

    def read_for_context(self, context: dict[str, Any]) -> dict[str, Any]:
        profile_user_id = self.resolve_user_id(context=context, candidate=context.get("candidate"))
        profile = context.get("user_profile") or {}
        if not profile or not self._store.is_meaningful_profile(profile):
            return self.read(profile_user_id)
        if profile.get("userId") != profile_user_id:
            return self.read(profile_user_id)
        return profile

    def save(self, profile: dict[str, Any], profile_user_id: str) -> dict[str, Any]:
        return self._store.save_user_profile(profile, profile_user_id)

    def save_context_profile(self, context: Any) -> None:
        profile_user_id = getattr(context, "profile_user_id", None) or DEFAULT_PROFILE_USER_ID
        if context.user_profile and self._store.is_meaningful_profile(context.user_profile):
            self.save(context.user_profile, profile_user_id)

    def sync_from_resume_upload(
        self,
        *,
        profile_user_id: str,
        candidate_payload: dict[str, Any],
        structured: dict[str, Any],
        extracted_text: str,
        inferred_target_role: str,
        session_id: int | None,
        file_name: str | None,
    ) -> dict[str, Any]:
        """Replace (not merge) profile fields for this person from a fresh upload."""
        previous = self.read(profile_user_id)
        profile = deepcopy(previous)
        profile.setdefault("basicInfo", {})
        profile.setdefault("careerGoals", {})
        profile["basicInfo"]["name"] = candidate_payload.get("name") or profile["basicInfo"].get("name") or "同学"
        if structured.get("education"):
            profile["basicInfo"]["education"] = [
                str(item) for item in structured.get("education", []) if str(item).strip()
            ]
        if inferred_target_role:
            profile["careerGoals"]["targetRoles"] = [inferred_target_role]
        else:
            profile["careerGoals"]["targetRoles"] = filter_target_roles([
                candidate_payload.get("targetRole"),
                structured.get("headline"),
                candidate_payload.get("summary"),
            ])
        profile["careerGoals"]["preferredIndustries"] = list(
            dict.fromkeys(
                profile["careerGoals"].get("preferredIndustries", [])
                + (["互联网"] if structured.get("skills") else [])
            )
        )
        profile["skills"] = clean_skill_list(
            list(candidate_payload.get("skills") or []) + list(structured.get("skills") or [])
        )
        profile["strengths"] = list(dict.fromkeys(profile.get("strengths", []) + ["具备结构化简历内容", "有项目与实习经历"]))
        profile["resumeIssues"] = list(dict.fromkeys(profile.get("resumeIssues", []) + ["目标岗位信息待明确"]))
        profile["memorySummary"] = build_resume_memory_summary(structured, extracted_text)
        saved = self.save(profile, profile_user_id)

        evidence = [f"resume_asset:{file_name or 'uploaded'}"]
        for path, new_value, old_value, reason, confidence in (
            ("basicInfo.name", saved["basicInfo"]["name"], (previous.get("basicInfo") or {}).get("name"), "upload resume sync name", 0.7),
            ("careerGoals.targetRoles", saved["careerGoals"].get("targetRoles", []), (previous.get("careerGoals") or {}).get("targetRoles", []), "upload resume sync target roles", 0.8),
            ("skills", saved["skills"], previous.get("skills", []), "upload resume sync skills", 0.85),
            ("memorySummary", saved["memorySummary"], previous.get("memorySummary", ""), "upload resume sync memory summary", 0.8),
        ):
            self._store.commit_profile_update(
                operation="update",
                path=path,
                new_value=new_value,
                old_value=old_value,
                reason=reason,
                evidence=evidence,
                confidence=confidence,
                user_id=profile_user_id,
                session_id=session_id,
            )
        return saved

    def infer_name(
        self,
        extracted_text: str | None,
        structured: dict | None = None,
        candidate: dict | None = None,
    ) -> str:
        return infer_name_from_resume(extracted_text, structured, candidate)


def get_profile_service() -> ProfileService:
    return ProfileService()
