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

    def authenticated_user_id(self) -> str | None:
        from ..db import request_user_id_var

        uid = request_user_id_var.get()
        if uid and str(uid) != DEFAULT_PROFILE_USER_ID:
            return str(uid)
        return None

    def upload_profile_user_id(self, name: str | None) -> str:
        return self.authenticated_user_id() or self.user_id_for_name(name)

    def resolve_user_id(
        self,
        *,
        context: dict | None = None,
        candidate: dict | None = None,
        extracted_text: str | None = None,
        structured: dict | None = None,
        explicit_user_id: str | None = None,
    ) -> str:
        account_uid = self.authenticated_user_id()
        if account_uid:
            return account_uid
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

    def apply_resume_updates(
        self, profile: dict[str, Any], candidate: dict[str, Any], structured: dict[str, Any],
        text: str, session_id: int | None, asset_id: int,
    ) -> list[dict[str, Any]]:
        from ..profile_update_quality import is_valid_name, summary_changed_significantly

        name = candidate.get("name")
        new_roles = filter_target_roles([candidate.get("targetRole") or structured.get("headline") or ""])
        existing_roles = profile.get("careerGoals", {}).get("targetRoles") or []
        roles = filter_target_roles([*new_roles, *existing_roles])
        skills = clean_skill_list([*profile["skills"], *(candidate.get("skills") or []), *(structured.get("skills") or [])])
        summary = build_resume_memory_summary(structured, text)
        changes = [
            ("basicInfo.name", name if name and is_valid_name(name) else None, "姓名"),
            ("basicInfo.education", structured.get("education"), "教育经历"),
            ("careerGoals.targetRoles", roles, "目标岗位"),
            ("skills", skills, "技能"),
        ]
        if summary_changed_significantly(profile["memorySummary"], summary):
            changes.append(("memorySummary", summary, "摘要"))

        applied: list[dict[str, Any]] = []
        for path, value, label in changes:
            if not value:
                continue
            result = self._store.commit_profile_update_if_changed(
                operation="update", path=path, new_value=value,
                reason=f"简历上传自动同步{label}", evidence=[f"resume_asset:{asset_id}"],
                user_id=profile["userId"], session_id=session_id,
            )
            if result.get("applied"):
                applied.append(result)
        return applied

    def infer_name(
        self,
        extracted_text: str | None,
        structured: dict | None = None,
        candidate: dict | None = None,
    ) -> str:
        return infer_name_from_resume(extracted_text, structured, candidate)


def get_profile_service() -> ProfileService:
    return ProfileService()
