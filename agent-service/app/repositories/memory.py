from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ..db import request_user_id_var
from ..store_sql import load_json
from .base import DEFAULT_USER_ID, ProfileConflict


class MemoryRepository:
    def load_memory_snapshot(
        self,
        session_id: int | None = None,
        candidate_id: int | None = None,
        user_id: str | None = None,
        *,
        account_user_id: str | None = None,
    ) -> dict[str, Any]:
        from ..profile_identity import resolve_profile_user_id

        if account_user_id is None:
            account_user_id = request_user_id_var.get()
        conv_owner = str(account_user_id) if account_user_id is not None else None
        conversation = (
            self.get_conversation(session_id, user_id=conv_owner) if session_id is not None else None
        )
        ctx = conversation.get("context") if isinstance(conversation, dict) else None
        if account_user_id is None and isinstance(ctx, dict) and ctx.get("account_user_id"):
            account_user_id = str(ctx["account_user_id"])
            conv_owner = account_user_id
        effective_candidate_id = candidate_id
        if effective_candidate_id is None and conversation is not None:
            effective_candidate_id = conversation.get("candidateId")
        latest_asset = self._select_resume_asset_for_memory(
            conversation, session_id, effective_candidate_id, owner_user_id=conv_owner
        )
        candidate_from_ctx = (ctx or {}).get("candidate") if isinstance(ctx, dict) else None
        if account_user_id is not None and str(account_user_id) != DEFAULT_USER_ID:
            resolved_user_id = str(account_user_id)
        else:
            resolved_user_id = resolve_profile_user_id(
                explicit_user_id=user_id,
                context=ctx,
                candidate=candidate_from_ctx if isinstance(candidate_from_ctx, dict) else None,
                extracted_text=(latest_asset or {}).get("renderedMarkdown") if latest_asset else None,
                structured=(latest_asset or {}).get("structuredContent") if latest_asset else None,
            )
        profile = self.read_user_profile(resolved_user_id)
        portrait = self.read_portrait(
            candidate_id=effective_candidate_id, session_id=session_id, user_id=conv_owner
        )
        config = self.get_memory_config(user_id=account_user_id or user_id)
        memory_enabled = bool(config.get("shared_memory", True))
        profile_write_enabled = bool(config.get("profile_write", True))
        if conversation and isinstance(conversation.get("context"), dict):
            memory_enabled = bool(conversation["context"].get("memory_sharing_enabled", memory_enabled))
            profile_write_enabled = bool(
                conversation["context"].get("profile_write_enabled", profile_write_enabled)
            )
        if not memory_enabled:
            profile = self._sanitize_profile(self._default_user_profile(resolved_user_id))
        candidate = self.profile_to_candidate(profile, latest_asset=latest_asset, portrait=portrait)
        if conversation and isinstance(conversation.get("context"), dict):
            context_candidate = conversation["context"].get("candidate")
            if isinstance(context_candidate, dict) and context_candidate:
                candidate = {**(candidate or {}), **context_candidate}
        return {
            "conversation": conversation,
            "userProfile": profile,
            "latestResumeAsset": latest_asset,
            "portrait": portrait,
            "candidate": candidate,
            "candidateId": effective_candidate_id,
            "userId": resolved_user_id,
            "accountUserId": str(account_user_id) if account_user_id is not None else None,
            "memoryEnabled": memory_enabled,
            "profileWriteEnabled": profile_write_enabled,
        }

    def _select_resume_asset_for_memory(
        self,
        conversation: dict[str, Any] | None,
        session_id: int | None,
        candidate_id: int | None,
        *,
        owner_user_id: str | None = None,
    ) -> dict[str, Any] | None:
        from ..domain.resume.binding import get_resume_binding_mode

        context = conversation.get("context") if conversation else None
        mode = get_resume_binding_mode(context)
        if mode == "none":
            return None

        if mode == "manual":
            active_asset_id = self._context_resume_asset_id(context)
            if active_asset_id is not None:
                asset = self.get_resume_asset(active_asset_id, user_id=owner_user_id)
                if asset is not None:
                    return asset
            if session_id is not None:
                asset = self.get_latest_resume_asset_for_session(session_id, user_id=owner_user_id)
                if asset is not None:
                    return asset

        default_asset = self.get_default_or_latest_resume_asset(candidate_id, user_id=owner_user_id)
        if default_asset is not None:
            return default_asset
        if session_id is not None:
            return self.get_latest_resume_asset_for_session(session_id, user_id=owner_user_id)
        return None

    def _context_resume_asset_id(self, context: dict[str, Any] | None) -> int | None:
        if not isinstance(context, dict):
            return None
        raw = context.get("active_resume_asset_id")
        if raw is None:
            active_artifacts = context.get("active_artifacts") or {}
            active_resume_id = active_artifacts.get("resume") if isinstance(active_artifacts, dict) else None
            artifacts = context.get("artifacts") or []
            if isinstance(artifacts, list):
                for artifact in artifacts:
                    if not isinstance(artifact, dict):
                        continue
                    if active_resume_id and artifact.get("id") != active_resume_id:
                        continue
                    if artifact.get("kind") != "resume":
                        continue
                    metadata = artifact.get("metadata") or {}
                    if isinstance(metadata, dict):
                        raw = metadata.get("resumeAssetId") or metadata.get("assetId")
                        if raw is not None:
                            break
        try:
            return int(raw) if raw is not None else None
        except (TypeError, ValueError):
            return None

    def read_memory_bundle(
        self,
        session_id: int | None = None,
        candidate_id: int | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        return self.load_memory_snapshot(session_id=session_id, candidate_id=candidate_id, user_id=user_id)

    def is_memory_enabled(self, *, user_id: str | None = None) -> bool:
        user_id = self._request_uid(user_id)
        config = self.get_memory_config(user_id=user_id)
        return config.get("shared_memory", True)

    def is_profile_write_enabled(self, *, user_id: str | None = None) -> bool:
        user_id = self._request_uid(user_id)
        config = self.get_memory_config(user_id=user_id)
        return config.get("profile_write", True)

    def profile_memory_trace(
        self, stage: str, summary: str, payload: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        trace = {
            "step": stage,
            "status": "completed",
            "summary": summary,
            "toolCalls": [],
            "warnings": [],
        }
        if payload is not None:
            trace["payload"] = payload
        return [trace]

    def memory_notes(self, user_id: str) -> list[dict[str, Any]]:
        with self._tx(user_id) as db:
            rows = db.execute(
                """select id, content, expires_at as expiresAt, updated_at as updatedAt
                   from memory_note where user_id = ? and
                   (expires_at is null or expires_at > (extract(epoch from current_timestamp))::bigint)
                   order by updated_at desc, id desc""",
                (str(user_id),),
            ).fetchall()
        return [dict((k, r[k]) for k in r.keys()) for r in rows]

    def change_memory_note(
        self,
        user_id: str,
        note_id: int | None,
        content: str | None,
        expires_at: int | None,
    ) -> None:
        now = int(datetime.now(timezone.utc).timestamp())
        with self._tx(user_id) as db:
            db.execute("delete from memory_note where user_id=? and expires_at<=?", (str(user_id), now))
            if note_id is None and content:
                db.execute(
                    "insert into memory_note(user_id,content,expires_at,updated_at) values(?,?,?,?)",
                    (str(user_id), content, expires_at, now),
                )
                return
            if content is None:
                changed = db.execute(
                    "delete from memory_note where id=? and user_id=?", (note_id, str(user_id))
                )
            else:
                changed = db.execute(
                    "update memory_note set content=?, expires_at=?, updated_at=? where id=? and user_id=?",
                    (content, expires_at, now, note_id, str(user_id)),
                )
            if not changed.rowcount:
                raise ProfileConflict("记忆已失效，请刷新后重试")

    def history_boundary(self, user_id: str) -> tuple[int, int]:
        with self._tx(user_id) as db:
            row = db.execute(
                "select conversation_id, interview_id from memory_history_boundary where user_id=?",
                (str(user_id),),
            ).fetchone()
        return (row["conversation_id"], row["interview_id"]) if row else (0, 0)

    def clear_long_term_memory(self, user_id: str, *, owner_user_id: str | None = None) -> None:
        """Keep original chats, files, interviews, identity bindings and preferences."""
        uid = str(user_id)
        legacy = uid.startswith("person:") and request_user_id_var.get() in (None, DEFAULT_USER_ID)
        if (
            owner_user_id is not None
            and owner_user_id != uid
            and not (legacy and owner_user_id == DEFAULT_USER_ID)
        ):
            raise PermissionError("Invalid memory owner")
        with self.chat_transaction(None, None, user_id=uid) as db:
            for table in ("memory_note", "pending_profile_update", "user_profile_event", "user_profile"):
                db.execute(f"delete from {table} where user_id=?", (uid,))
            from ..profile_identity import resolve_profile_user_id

            # Legacy local profiles own notes under person:* but share local chat storage.
            if legacy:
                db.execute("select set_config('app.user_id', ?, true)", (DEFAULT_USER_ID,))
            chat_owner = DEFAULT_USER_ID if legacy else uid
            limits = db.execute(
                "select (select coalesce(max(id),0) from conversation_session where user_id=?) as last_chat, "
                "(select coalesce(max(id),0) from interview_session where user_id=?)",
                (chat_owner, chat_owner),
            ).fetchone()
            for row in db.execute(
                "select id, context_json from conversation_session where user_id=?", (chat_owner,)
            ).fetchall():
                ctx = load_json(row["context_json"], {}) or {}
                belongs = chat_owner != DEFAULT_USER_ID or (
                    resolve_profile_user_id(context=ctx, candidate=ctx.get("candidate")) == uid
                )
                if not belongs:
                    continue
                cached_profile = ctx.pop("user_profile", None) or {}
                ctx.pop("profile_summary", None)
                ctx.pop("retrieved_history_chunks", None)
                ctx.pop("portrait", None)
                db.execute(
                    "delete from user_portrait where session_id=? and user_id=?", (row["id"], chat_owner)
                )
                if cached_profile and not (
                    ctx.get("active_resume_asset_id")
                    or ctx.get("resume_text")
                    or (ctx.get("active_artifacts") or {}).get("resume")
                ):
                    candidate = ctx.get("candidate") or {}
                    derived = self.profile_to_candidate(cached_profile) or {}
                    for key, value in derived.items():
                        if candidate.get(key) == value and key != "projects":
                            candidate.pop(key, None)
                    ctx["profile_user_id"] = uid
                wm = ctx.get("working_memory") or {}
                wm.pop("constraints", None)
                if not wm.get("sessionTargetRoleOverride"):
                    wm.pop("sessionTargetRole", None)
                    wm.pop("targetRole", None)
                for key in (
                    "memorySummary",
                    "weakPointItems",
                    "candidateStrengths",
                    "candidateSkills",
                    "crossSessionHistoryLatch",
                    "candidateName",
                ):
                    wm.pop(key, None)
                db.execute(
                    "update conversation_session set context_json=?, chat_revision=chat_revision+1 where id=?",
                    (json.dumps(ctx, ensure_ascii=False), row["id"]),
                )

            if legacy:
                db.execute("select set_config('app.user_id', ?, true)", (uid,))
            db.execute(
                """insert into memory_history_boundary(user_id,conversation_id,interview_id)
                   values (?, ?, ?) on conflict(user_id) do update set
                   conversation_id = excluded.conversation_id, interview_id = excluded.interview_id""",
                (uid, limits[0], limits[1]),
            )

    def update_portrait(
        self,
        *,
        candidate_id: int | None = None,
        session_id: int | None = None,
        summary: str | None = None,
        skills: list[str] | None = None,
        strengths: list[str] | None = None,
        weak_points: list[str] | None = None,
        target_roles: list[str] | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        existing = self.read_portrait(candidate_id, session_id, user_id=user_id)
        merged = {
            "summary": summary or existing.get("summary") or "",
            "skills": skills if skills else (existing.get("skills") or []),
            "strengths": self._merge_list(existing.get("strengths"), strengths),
            "weakPoints": self._merge_list(existing.get("weakPoints"), weak_points),
            "targetRoles": target_roles if target_roles else (existing.get("targetRoles") or []),
        }
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into user_portrait(
                    user_id, candidate_profile_id, session_id, summary, skills_json,
                    strengths_json, weak_points_json, target_roles_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(user_id),
                    candidate_id,
                    session_id,
                    merged["summary"],
                    json.dumps(merged["skills"], ensure_ascii=False),
                    json.dumps(merged["strengths"], ensure_ascii=False),
                    json.dumps(merged["weakPoints"], ensure_ascii=False),
                    json.dumps(merged["targetRoles"], ensure_ascii=False),
                ),
            )
        return self.read_portrait(candidate_id, session_id, user_id=user_id)

    def _empty_portrait(self, candidate_id: int | None, session_id: int | None) -> dict[str, Any]:
        return {
            "candidateId": candidate_id,
            "sessionId": session_id,
            "summary": "",
            "skills": [],
            "strengths": [],
            "weakPoints": [],
            "targetRoles": [],
        }
