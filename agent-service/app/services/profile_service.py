"""Single entry for user_profile read/write and per-person identity binding."""

from __future__ import annotations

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
        if context.get("memory_sharing_enabled") is False:
            return {}
        return self.read(profile_user_id)

    def save(self, profile: dict[str, Any], profile_user_id: str) -> dict[str, Any]:
        return self._store.save_user_profile(profile, profile_user_id)

    def propose_resume_updates(
        self, profile: dict[str, Any], candidate: dict[str, Any], structured: dict[str, Any],
        text: str, session_id: int | None, asset_id: int,
    ) -> list[dict[str, Any]]:
        from ..profile_update_quality import is_valid_name, summary_changed_significantly

        name = candidate.get("name")
        roles = filter_target_roles([candidate.get("targetRole") or structured.get("headline") or ""])
        skills = clean_skill_list([*profile["skills"], *(candidate.get("skills") or []), *(structured.get("skills") or [])])
        summary = build_resume_memory_summary(structured, text)
        changes = [
            ("basicInfo.name", profile["basicInfo"]["name"], name if name and is_valid_name(name) else None, "姓名"),
            ("basicInfo.education", profile["basicInfo"]["education"], structured.get("education"), "教育经历"),
            ("careerGoals.targetRoles", profile["careerGoals"]["targetRoles"], roles, "目标岗位"),
            ("skills", profile["skills"], skills, "技能"),
        ]
        if summary_changed_significantly(profile["memorySummary"], summary):
            changes.append(("memorySummary", profile["memorySummary"], summary, "摘要"))
        return [
            self._store.create_pending_profile_update(
                source_type="resume_upload", operation="update", path=path, old_value=old,
                new_value=new, reason=f"简历上传同步{label}", evidence=[f"resume_asset:{asset_id}"],
                user_id=profile["userId"], session_id=session_id,
            )
            for path, old, new, label in changes if new and new != old
        ]

    def infer_name(
        self,
        extracted_text: str | None,
        structured: dict | None = None,
        candidate: dict | None = None,
    ) -> str:
        return infer_name_from_resume(extracted_text, structured, candidate)


def get_profile_service() -> ProfileService:
    return ProfileService()
