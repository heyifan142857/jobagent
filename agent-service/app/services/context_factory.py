"""Unified AgentContext construction for chat, upload, and API routes."""

from __future__ import annotations

from typing import Any

from ..agent.context import AgentContext
from ..backend_store import BackendStore, ConversationConflict, get_backend_store
from ..domain.profile.summary import build_profile_summary
from ..domain.resume.snapshot import (
    ActiveResumeSnapshot,
    apply_active_resume_to_context,
    apply_resume_skills_to_candidate,
)
from ..models import ChatRequest
from .profile_service import ProfileService, get_profile_service


class ContextFactory:
    def __init__(
        self,
        store: BackendStore | None = None,
        profiles: ProfileService | None = None,
    ) -> None:
        self._store = store or get_backend_store()
        self._profiles = profiles or ProfileService(self._store)

    def load_snapshot(self, session_id: int | None) -> dict[str, Any]:
        return self._store.load_memory_snapshot(session_id=session_id)

    def _apply_snapshot_shell(self, context: AgentContext, snapshot: dict[str, Any]) -> ActiveResumeSnapshot | None:
        conversation = snapshot.get("conversation")
        if conversation:
            context.session_id = conversation["id"]
            context.chat_revision = conversation.get("chatRevision", 0)

        profile = snapshot.get("userProfile") or {}
        context.user_profile = profile
        context.memory_sharing_enabled = snapshot["memoryEnabled"]
        context.profile_write_enabled = snapshot["profileWriteEnabled"]
        user_id = snapshot.get("userId")
        if user_id:
            self._profiles.bind_user_id(context, user_id)

        context.portrait = snapshot.get("portrait")
        from ..domain.resume.binding import RESUME_BINDING_KEY, get_resume_binding_mode

        binding_mode = get_resume_binding_mode(context.to_dict())
        resume = ActiveResumeSnapshot.from_asset_row(snapshot.get("latestResumeAsset"))
        if resume:
            apply_active_resume_to_context(context, resume)
        context.working_memory[RESUME_BINDING_KEY] = binding_mode
        context.profile_summary = build_profile_summary(context.user_profile, fallback="name=同学")
        return resume

    def load_or_create(
        self,
        session_id: int | None,
        *,
        create_if_missing: bool = True,
    ) -> AgentContext:
        snapshot = self.load_snapshot(session_id)
        if snapshot.get("conversation"):
            context = AgentContext.from_dict(snapshot["conversation"]["context"])
            context.session_id = snapshot["conversation"]["id"]
        else:
            context = AgentContext()
            if create_if_missing:
                context.session_id = self._store.create_conversation(context.to_dict())

        self._apply_snapshot_shell(context, snapshot)

        if not snapshot.get("conversation") and create_if_missing and context.session_id is None:
            context.session_id = self._store.create_conversation(context.to_dict())
        return context

    def load_for_chat(self, request: ChatRequest) -> AgentContext:
        # 若用户关闭了跨会话记忆且当前是新会话（无 session_id），
        # 强制用 default-user 加载 snapshot，不通过姓名查找历史 user_profile，
        # 避免在关闭开关时仍自动识别跨会话身份。
        snapshot_session_id = request.session_id
        cross_session_disabled = request.cross_session_retrieval_enabled is False
        if cross_session_disabled and snapshot_session_id is None:
            snapshot = self._store.load_memory_snapshot(session_id=None, user_id="default-user")
        else:
            snapshot = self.load_snapshot(request.session_id)

        if snapshot.get("conversation"):
            context = AgentContext.from_dict(snapshot["conversation"]["context"])
            context.session_id = snapshot["conversation"]["id"]
        else:
            if request.session_id is not None:
                raise ConversationConflict()
            context = AgentContext()

        resume = self._apply_snapshot_shell(context, snapshot)

        recovered_candidate = snapshot.get("candidate")
        if recovered_candidate:
            context.candidate = recovered_candidate
        elif request.candidate:
            context.candidate = request.candidate.model_dump(by_alias=True)
        elif context.user_profile:
            context.candidate = self._store.profile_to_candidate(
                context.user_profile,
                latest_asset=snapshot.get("latestResumeAsset"),
                portrait=context.portrait,
            ) or {}

        if context.candidate:
            context.candidate.setdefault("name", context.user_profile.get("basicInfo", {}).get("name") or "同学")
            wm = context.working_memory or {}
            if not wm.get("sessionTargetRoleOverride"):
                context.candidate.setdefault(
                    "targetRole",
                    (context.user_profile.get("careerGoals", {}).get("targetRoles") or [""])[0],
                )
            if not (resume and resume.skills):
                context.candidate.setdefault("skills", context.user_profile.get("skills") or [])
            if not context.candidate.get("summary"):
                context.candidate["summary"] = context.user_profile.get("memorySummary") or ""

        if request.candidate:
            context.candidate = self._overlay_candidate(context.candidate or {}, request.candidate.model_dump(by_alias=True, exclude_none=True))

        apply_resume_skills_to_candidate(context, resume)
        # Explicit profile edits, including a cleared list, supersede cached resume fields.
        profile = context.user_profile or {}
        sources = profile.get("sourceMap") or {}
        if context.candidate and context.memory_sharing_enabled:
            if "basicInfo.name" in sources:
                context.candidate["name"] = profile.get("basicInfo", {}).get("name") or "同学"
            if "careerGoals.preferredCities" in sources:
                context.candidate["preferredCity"] = (profile.get("careerGoals", {}).get("preferredCities") or [None])[0]
                if not context.candidate["preferredCity"]:
                    (context.working_memory.get("constraints") or {}).pop("city", None)
            if "skills" in sources:
                context.candidate["skills"] = profile.get("skills") or []
            if "careerGoals.targetRoles" in sources and not (context.working_memory or {}).get("sessionTargetRoleOverride"):
                role = (profile.get("careerGoals", {}).get("targetRoles") or [""])[0]
                context.candidate["targetRole"] = role
                context.working_memory.pop("sessionTargetRole", None)
                context.working_memory.pop("targetRole", None)

        if request.resume_text:
            context.resume_text = request.resume_text
        if request.target_job_id:
            context.target_job_id = request.target_job_id
        if not context.history:
            for msg in request.history:
                context.history.append({"role": msg.role, "content": msg.content})

        context.resume_text = context.resume_text or context.active_resume_text()
        context.profile_summary = build_profile_summary(context.user_profile, fallback="")

        if context.session_id is not None and context.active_interview_session_id is None:
            recovered = self._store.find_active_chat_quick_interview_for_conversation(context.session_id)
            if recovered is not None:
                context.active_interview_session_id = recovered

        history_enabled = request.cross_session_retrieval_enabled
        if history_enabled is None:
            history_enabled = (context.working_memory or {}).get("crossSessionRetrievalEnabled", True)
        if context.memory_sharing_enabled and history_enabled:
            context.memory_notes = [
                note["content"] for note in self._store.memory_notes(snapshot["userId"])
            ]
        context.refresh_working_memory()
        return context

    def save(self, context: AgentContext, *, candidate_id: int | None = None) -> None:
        if context.session_id is None:
            context.session_id = self._store.create_conversation(context.to_dict(), candidate_id=candidate_id)
        self._store.update_conversation(context.session_id, context.to_dict(), candidate_id=candidate_id)

    def save_after_chat(self, context: AgentContext) -> None:
        """Save dialogue and portrait atomically. Profile writes use explicit field updates."""
        from ..domain_tools.resume import clean_skill_list

        context.maybe_update_session_summary(use_llm=False)
        payload = context.to_dict()
        if not (payload.get("conversation_messages") or payload.get("history")):
            return
        session_id = context.session_id
        revision = context.chat_revision or 0
        candidate = context.candidate or {}
        with self._store.chat_transaction(session_id, revision):
            if session_id is None:
                session_id = self._store.create_conversation(payload)
                next_revision = 0
            else:
                self._store.update_chat_context(session_id, payload)
                next_revision = revision + 1
            self._store.update_portrait(
                session_id=session_id,
                summary=context.context_summary(),
                skills=clean_skill_list(candidate.get("skills") or []),
                target_roles=[candidate.get("targetRole")] if candidate.get("targetRole") else [],
            )
        context.session_id = session_id
        context.chat_revision = next_revision

    @staticmethod
    def _overlay_candidate(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
        merged = dict(base)
        for key in ("targetRole", "name", "summary"):
            value = overlay.get(key)
            if isinstance(value, str) and value.strip():
                merged[key] = value.strip()
        skills = overlay.get("skills")
        if isinstance(skills, list) and skills:
            merged["skills"] = [str(s).strip() for s in skills if str(s).strip()]
        projects = overlay.get("projects")
        if isinstance(projects, list) and projects:
            merged["projects"] = [str(p).strip() for p in projects if str(p).strip()]
        return merged


def get_context_factory() -> ContextFactory:
    return ContextFactory()
