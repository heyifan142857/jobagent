"""Resume upload orchestration — profile sync, assets, session context."""

from __future__ import annotations

import logging
from typing import Any

from ..backend_store import get_backend_store
from ..domain.profile.summary import build_profile_summary, build_resume_memory_summary
from ..domain_tools.resume import clean_skill_list
from .context_factory import ContextFactory, get_context_factory
from .profile_service import ProfileService, get_profile_service


class UploadService:
    def __init__(
        self,
        profiles: ProfileService | None = None,
        contexts: ContextFactory | None = None,
    ) -> None:
        self._profiles = profiles or get_profile_service()
        self._contexts = contexts or get_context_factory()
        self._store = self._profiles.store

    def build_candidate_payload(
        self,
        context: Any,
        extracted_text: str,
        structured: dict[str, Any],
        inferred_target_role: str,
    ) -> dict[str, Any]:
        # A new file can belong to a different person than the previous session candidate.
        resume_name = self._profiles.infer_name(extracted_text, {})
        if resume_name == "同学":
            resume_name = self._profiles.infer_name(extracted_text, structured)
        return {
            "name": resume_name,
            "targetRole": inferred_target_role,
            "summary": extracted_text[:1000],
            "skills": clean_skill_list(structured.get("skills") or []),
            "projects": structured.get("projects") or [],
        }

    def apply_quick_context(
        self,
        context: Any,
        *,
        extracted_text: str,
        structured: dict[str, Any],
        candidate_payload: dict[str, Any],
        file_name: str | None,
        target_role_form: str | None,
    ) -> dict[str, Any]:
        context.candidate = candidate_payload
        context.resume_text = extracted_text
        context.working_memory["resumeBindingMode"] = "manual"
        self._profiles.bind_user_id(context, self._profiles.upload_profile_user_id(candidate_payload.get("name")))
        artifact = context.add_artifact(
            kind="resume",
            title=file_name or "Uploaded resume",
            file_name=file_name,
            content=extracted_text,
            structured=structured,
            metadata={"sourceType": "UPLOAD", "targetRole": target_role_form, "persistStatus": "processing"},
            active=True,
        )
        context.memory_summary = (
            f"User uploaded active resume {artifact['id']} ({artifact.get('fileName')}, {artifact.get('charCount')} chars)."
        )
        self._contexts.save(context)
        return artifact

    def persist_parsed_upload(
        self,
        *,
        extracted_text: str,
        structured: dict[str, Any],
        file_name: str | None,
        target_role_form: str | None,
        session_id: int | None,
        candidate_payload: dict[str, Any] | None,
        inferred_target_role: str,
        create_if_missing: bool = True,
    ) -> dict[str, Any]:
        context = self._contexts.load_or_create(session_id, create_if_missing=create_if_missing)
        candidate_payload = candidate_payload or self.build_candidate_payload(
            context, extracted_text, structured, inferred_target_role
        )
        profile_user_id = self._profiles.upload_profile_user_id(candidate_payload.get("name"))
        candidate_id = self._store.save_candidate(candidate_payload)
        profile = self._profiles.read(profile_user_id)
        asset_id = self._store.save_resume_asset(
            candidate_id=candidate_id,
            session_id=context.session_id,
            source_type="UPLOAD",
            file_name=file_name,
            original_content=extracted_text,
            structured_content=structured,
        )
        context.active_resume_asset_id = asset_id
        context.working_memory["resumeBindingMode"] = "manual"
        context.portrait = self._store.update_portrait(
            candidate_id=candidate_id, session_id=context.session_id,
            summary=build_resume_memory_summary(structured, extracted_text),
            skills=candidate_payload.get("skills") or [],
            target_roles=[inferred_target_role] if inferred_target_role else [],
        )
        profile_write_enabled = bool(context.profile_write_enabled and self._store.is_profile_write_enabled())
        applied_updates = self._profiles.apply_resume_updates(
            profile, candidate_payload, structured, extracted_text, context.session_id, asset_id,
        ) if profile_write_enabled else []
        profile = self._store.read_user_profile(profile_user_id) if applied_updates else profile
        context.user_profile = profile if context.memory_sharing_enabled else {}
        context.resume_text = extracted_text
        context.candidate = candidate_payload
        self._profiles.bind_user_id(context, profile_user_id)

        artifact = context.get_active_artifact("resume")
        if artifact and artifact.get("content") == extracted_text:
            artifact["metadata"] = {
                **(artifact.get("metadata") or {}),
                "resumeAssetId": asset_id,
                "sourceType": "UPLOAD",
                "targetRole": target_role_form,
                "persistStatus": "completed",
            }
        else:
            artifact = context.add_artifact(
                kind="resume",
                title=file_name or "Uploaded resume",
                file_name=file_name,
                content=extracted_text,
                structured=structured,
                metadata={"resumeAssetId": asset_id, "sourceType": "UPLOAD", "targetRole": target_role_form},
                active=True,
            )
        context.memory_summary = (
            f"User uploaded active resume {artifact['id']} ({artifact.get('fileName')}, {artifact.get('charCount')} chars)."
        )
        context.profile_summary = build_profile_summary(context.user_profile, fallback="name=同学")
        self._contexts.save(context, candidate_id=candidate_id)

        return {
            "assetId": asset_id,
            "sessionId": context.session_id,
            "profileUserId": profile_user_id,
            "artifactId": artifact["id"],
            "extractedText": extracted_text,
            "structuredResume": structured,
            "candidateId": candidate_id,
            "profile": profile,
            "profileWriteEnabled": profile_write_enabled,
            "appliedProfileUpdates": applied_updates,
            "pendingUpdates": [],
        }

    @staticmethod
    def upload_trace(step: str) -> list[dict[str, Any]]:
        return [
            {
                "step": step,
                "status": "completed",
                "summary": "Uploaded resume text was extracted and converted into a structured preview.",
                "toolCalls": [],
                "warnings": [],
            }
        ]

    def build_persist_trace(self, result: dict[str, Any]) -> list[dict[str, Any]]:
        write_enabled = bool(result.get("profileWriteEnabled"))
        applied_count = len(result.get("appliedProfileUpdates") or [])
        summary = (
            f"简历已保存，长期画像已自动同步 {applied_count} 项更新"
            if write_enabled
            else "简历已保存到当前会话，长期记忆自动写入已关闭"
        )
        return [
            *self.upload_trace("resume.parse_upload"),
            *self._store.profile_memory_trace(
                "profile_update_auto_applied",
                summary,
                {
                    "sessionId": result["sessionId"],
                    "candidateId": result.get("candidateId"),
                    "appliedUpdateCount": applied_count,
                    "profileWriteEnabled": write_enabled,
                },
            ),
        ]

    @staticmethod
    def infer_target_role(
        extracted_text: str,
        structured: dict[str, Any],
        target_role_form: str | None,
        context: Any,
    ) -> str:
        from ..resume_profile_infer import infer_upload_target_role

        return infer_upload_target_role(
            extracted_text,
            structured,
            target_role_form,
            context.candidate if context else None,
        )

    def persist_with_response(
        self,
        *,
        extracted_text: str,
        structured: dict[str, Any],
        file_name: str | None,
        target_role_form: str | None,
        session_id: int | None,
        candidate_payload: dict[str, Any] | None = None,
        create_if_missing: bool = True,
    ) -> dict[str, Any]:
        context = self._contexts.load_or_create(session_id, create_if_missing=create_if_missing)
        inferred_target_role = self.infer_target_role(extracted_text, structured, target_role_form, context)
        candidate_payload = candidate_payload or self.build_candidate_payload(
            context, extracted_text, structured, inferred_target_role
        )
        result = self.persist_parsed_upload(
            extracted_text=extracted_text,
            structured=structured,
            file_name=file_name,
            target_role_form=target_role_form,
            session_id=context.session_id,
            candidate_payload=candidate_payload,
            inferred_target_role=inferred_target_role,
            create_if_missing=create_if_missing,
        )
        return {
            "assetId": result["assetId"],
            "sessionId": result["sessionId"],
            "profileUserId": result["profileUserId"],
            "artifactId": result["artifactId"],
            "extractedText": result["extractedText"],
            "structuredResume": result["structuredResume"],
            "pendingUpdates": result["pendingUpdates"],
            "appliedProfileUpdates": result.get("appliedProfileUpdates", []),
            "profileWriteEnabled": result.get("profileWriteEnabled", False),
            "trace": self.build_persist_trace(result),
            "warnings": [],
            "persistStatus": "completed",
        }

    def complete_background_persist(
        self,
        upload_task_id: str,
        *,
        extracted_text: str,
        structured: dict[str, Any],
        file_name: str | None,
        target_role_form: str | None,
        session_id: int | None,
        candidate_payload: dict[str, Any],
    ) -> None:
        from ..upload_tasks import complete_upload_task

        try:
            result = self.persist_with_response(
                extracted_text=extracted_text,
                structured=structured,
                file_name=file_name,
                target_role_form=target_role_form,
                session_id=session_id,
                candidate_payload=candidate_payload,
            )
            complete_upload_task(upload_task_id, status="completed", asset_id=result.get("assetId"))
        except Exception as exc:
            logging.getLogger(__name__).exception("upload.background_persist_failed taskId=%s", upload_task_id)
            complete_upload_task(upload_task_id, status="failed", error=str(exc))


def get_upload_service() -> UploadService:
    return UploadService()
