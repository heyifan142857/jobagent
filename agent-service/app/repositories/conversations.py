from __future__ import annotations

import json
from typing import Any

from ..store_sql import load_json
from .base import DEFAULT_USER_ID, _now


class ConversationsRepository:
    def create_conversation(
        self,
        context: dict[str, Any],
        candidate_id: int | None = None,
        title: str | None = None,
        *,
        user_id: str | None = None,
    ) -> int:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        context_payload = dict(context)
        if uid != DEFAULT_USER_ID:
            context_payload["account_user_id"] = uid
        summary = self._conversation_summary(context_payload)
        with self._tx(uid) as connection:
            row = connection.execute(
                """
                insert into conversation_session(user_id, candidate_profile_id, title, summary, context_json)
                values (?, ?, ?, ?, ?)
                returning id
                """,
                (
                    uid,
                    candidate_id,
                    title or self._conversation_title(context_payload),
                    summary,
                    json.dumps(context_payload, ensure_ascii=False),
                ),
            ).fetchone()
            session_id = int(row["id"])
            if context_payload.get("session_id") is None:
                context_payload["session_id"] = session_id
                connection.execute(
                    "update conversation_session set context_json = ? where id = ?",
                    (json.dumps(context_payload, ensure_ascii=False), session_id),
                )
            return session_id

    def update_conversation(
        self,
        session_id: int,
        context: dict[str, Any],
        candidate_id: int | None = None,
        *,
        user_id: str | None = None,
    ) -> None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                """
                update conversation_session
                set candidate_profile_id = coalesce(?, candidate_profile_id),
                    title = case when title_manually_set = true then title else ? end,
                    summary = ?, context_json = ?, updated_at = current_timestamp
                where id = ?
                """
                + self._user_clause(user_id),
                self._params_with_user(
                    (
                        candidate_id,
                        self._conversation_title(context),
                        self._conversation_summary(context),
                        json.dumps(context, ensure_ascii=False),
                        session_id,
                    ),
                    user_id,
                ),
            )

    def update_conversation_context_flags(
        self,
        session_id: int,
        *,
        memory_sharing_enabled: bool | None = None,
        profile_write_enabled: bool | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select context_json from conversation_session where id = ? and archived_at is null"
                + self._user_clause(user_id)
                + " for update",
                self._params_with_user((session_id,), user_id),
            ).fetchone()
            if row is None:
                return None
            context = load_json(row["context_json"], {}) or {}
            if memory_sharing_enabled is not None:
                context["memory_sharing_enabled"] = bool(memory_sharing_enabled)
            if profile_write_enabled is not None:
                context["profile_write_enabled"] = bool(profile_write_enabled)
            connection.execute(
                "update conversation_session set context_json = ?, chat_revision = chat_revision + 1, "
                "updated_at = current_timestamp where id = ?" + self._user_clause(user_id),
                self._params_with_user((json.dumps(context, ensure_ascii=False), session_id), user_id),
            )
            return context

    def update_conversation_metadata(
        self,
        session_id: int,
        *,
        title: str | None = None,
        pinned: bool | None = None,
        stage: str | None = None,
        tags: list[str] | None = None,
        user_id: str | None = None,
    ) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select title, pinned_at, stage, tags_json, title_manually_set from conversation_session "
                "where id = ? and archived_at is null" + self._user_clause(user_id) + " for update",
                self._params_with_user((session_id,), user_id),
            ).fetchone()
            if row is None:
                return False
            next_title = title.strip() if title is not None else row["title"]
            if not next_title:
                next_title = row["title"] or f"Session {session_id}"
            next_pinned_at = row["pinned_at"] if pinned is None else (_now() if pinned else None)
            next_stage = stage.strip() if stage is not None else row["stage"]
            next_tags_json = json.dumps(tags, ensure_ascii=False) if tags is not None else row["tags_json"]
            next_manual = True if title is not None else bool(row["title_manually_set"])
            connection.execute(
                "update conversation_session set title = ?, pinned_at = ?, stage = ?, tags_json = ?, "
                "title_manually_set = ?, updated_at = current_timestamp where id = ?"
                + self._user_clause(user_id),
                self._params_with_user(
                    (next_title, next_pinned_at, next_stage, next_tags_json, next_manual, session_id), user_id
                ),
            )
            return True

    @staticmethod
    def _conversation_row_to_dict(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "userId": row["user_id"],
            "candidateId": row["candidate_profile_id"],
            "title": row["title"],
            "summary": row["summary"],
            "context": load_json(row["context_json"], {}) or {},
            "chatRevision": row["chat_revision"],
            "archivedAt": row["archived_at"],
            "pinnedAt": row["pinned_at"],
            "stage": row["stage"],
            "tags": load_json(row["tags_json"], []) or [],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def get_conversation(self, session_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = self._select_row(
                connection, "select * from conversation_session where id = ?", (session_id,), user_id
            )
        if row is None:
            return None
        return self._conversation_row_to_dict(row)

    def get_conversations_by_ids(
        self, session_ids: list[int], *, user_id: str | None = None
    ) -> dict[int, dict[str, Any]]:
        unique_ids = sorted({int(sid) for sid in session_ids if sid is not None})
        if not unique_ids:
            return {}
        user_id = self._scope_uid(user_id)
        placeholders = ", ".join("?" for _ in unique_ids)
        params = [*unique_ids, str(user_id)] if user_id is not None else list(unique_ids)
        sql = (
            f"select * from conversation_session where id in ({placeholders})"
            + self._user_clause(user_id)
        )
        with self._tx(user_id) as connection:
            rows = connection.execute(sql, tuple(params)).fetchall()
        result: dict[int, dict[str, Any]] = {}
        for row in rows:
            item = self._conversation_row_to_dict(row)
            result[int(item["id"])] = item
        return result

    def archive_conversation(
        self, session_id: int, *, archived: bool = True, user_id: str | None = None
    ) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            ts = _now() if archived else None
            cursor = connection.execute(
                "update conversation_session set archived_at = ?, "
                "pinned_at = case when ? then null else pinned_at end, "
                "updated_at = current_timestamp where id = ?" + self._user_clause(user_id),
                self._params_with_user((ts, bool(archived), session_id), user_id),
            )
            return cursor.rowcount > 0

    def delete_conversation(self, session_id: int, *, user_id: str | None = None) -> bool:
        user_id = self._scope_uid(user_id)
        if session_id is None:
            raise ValueError("A session ID is required for single deletion")
        return self._delete_conversations(session_id, user_id) > 0

    def delete_all_conversations(self, *, user_id: str | None = None) -> int:
        user_id = self._request_uid(user_id)
        return self._delete_conversations(None, str(user_id))

    def _delete_conversations(self, session_id: int | None, user_id: str | None) -> int:
        scope_uid = user_id
        with self._tx(scope_uid) as connection:
            uid_param: list[Any] = [str(scope_uid)] if scope_uid is not None else []
            conv_sub = "select id from conversation_session"
            sub_conds: list[str] = []
            if session_id is not None:
                sub_conds.append("id = ?")
            if scope_uid is not None:
                sub_conds.append("user_id = ?")
            if sub_conds:
                conv_sub += " where " + " and ".join(sub_conds)
            sub_params: list[Any] = ([session_id] if session_id is not None else []) + (
                [str(scope_uid)] if scope_uid is not None else []
            )
            connection.execute(
                f"delete from user_portrait where user_id = ? and session_id in ({conv_sub})"
                if scope_uid is not None
                else f"delete from user_portrait where session_id in ({conv_sub})",
                tuple(uid_param + sub_params) if scope_uid is not None else tuple(sub_params),
            )
            connection.execute(
                f"update resume_asset set session_id = null, updated_at = current_timestamp "
                f"where session_id in ({conv_sub})" + self._user_clause(scope_uid),
                tuple(sub_params + ([str(scope_uid)] if scope_uid is not None else [])),
            )
            connection.execute(
                f"""
                update interview_session
                set conversation_session_id = null,
                    status = case when status = 'in_progress' then 'abandoned' else status end,
                    updated_at = current_timestamp
                where conversation_session_id in ({conv_sub})
                """
                + self._user_clause(scope_uid),
                tuple(sub_params + ([str(scope_uid)] if scope_uid is not None else [])),
            )
            outer_where = "id in (" + conv_sub + ")" + self._user_clause(scope_uid)
            outer_params = tuple(sub_params + ([str(scope_uid)] if scope_uid is not None else []))
            return connection.execute(
                f"delete from conversation_session where {outer_where}", outer_params
            ).rowcount

    def list_conversations(
        self, limit: int = 20, *, include_archived: bool = False, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        where = "user_id = ?" if include_archived else "user_id = ? and archived_at is null"
        with self._tx(user_id) as connection:
            rows = connection.execute(
                f"""
                select id, user_id, candidate_profile_id, title, summary, archived_at, pinned_at, stage, tags_json, created_at, updated_at
                from conversation_session
                where {where}
                order by pinned_at is not null desc, pinned_at desc, updated_at desc, id desc
                limit ?
                """,
                (str(user_id), limit),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "candidateId": row["candidate_profile_id"],
                "title": row["title"],
                "summary": row["summary"],
                "archivedAt": row["archived_at"],
                "pinnedAt": row["pinned_at"],
                "stage": row["stage"],
                "tags": load_json(row["tags_json"], []) or [],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }
            for row in rows
        ]

    def list_conversations_with_details(
        self, limit: int = 20, *, include_archived: bool = False, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        where = "s.user_id = ?" if include_archived else "s.user_id = ? and s.archived_at is null"
        with self._tx(user_id) as connection:
            rows = connection.execute(
                f"""
                select s.id, s.candidate_profile_id, s.title, s.summary, s.archived_at, s.pinned_at,
                       s.stage, s.tags_json, s.created_at, s.updated_at, s.context_json,
                       p.id as portrait_row_id, p.candidate_profile_id as portrait_candidate_id,
                       p.session_id as portrait_session_id, p.summary as portrait_summary,
                       p.skills_json as portrait_skills_json, p.strengths_json as portrait_strengths_json,
                       p.weak_points_json as portrait_weak_points_json, p.target_roles_json as portrait_target_roles_json
                from conversation_session s
                left join lateral (
                    select up.id, up.candidate_profile_id, up.session_id, up.summary, up.skills_json,
                           up.strengths_json, up.weak_points_json, up.target_roles_json
                    from user_portrait up
                    where up.session_id = s.id and up.user_id = s.user_id
                    order by up.updated_at desc, up.id desc
                    limit 1
                ) p on true
                where {where}
                order by s.pinned_at is not null desc, s.pinned_at desc, s.updated_at desc, s.id desc
                limit ?
                """,
                (str(user_id), limit),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            if row["portrait_row_id"] is not None:
                portrait = {
                    "candidateId": row["portrait_candidate_id"],
                    "sessionId": row["portrait_session_id"],
                    "summary": row["portrait_summary"] or "",
                    "skills": load_json(row["portrait_skills_json"], []) or [],
                    "strengths": load_json(row["portrait_strengths_json"], []) or [],
                    "weakPoints": load_json(row["portrait_weak_points_json"], []) or [],
                    "targetRoles": load_json(row["portrait_target_roles_json"], []) or [],
                }
            else:
                portrait = self._empty_portrait(None, row["id"])
            items.append(
                {
                    "session": {
                        "id": row["id"],
                        "candidateId": row["candidate_profile_id"],
                        "title": row["title"],
                        "summary": row["summary"],
                        "archivedAt": row["archived_at"],
                        "pinnedAt": row["pinned_at"],
                        "stage": row["stage"],
                        "tags": load_json(row["tags_json"], []) or [],
                        "createdAt": row["created_at"],
                        "updatedAt": row["updated_at"],
                    },
                    "context": load_json(row["context_json"], {}) or {},
                    "storedPortrait": portrait,
                }
            )
        return items

    def read_portrait(
        self,
        candidate_id: int | None = None,
        session_id: int | None = None,
        *,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = self._scope_uid(user_id)
        clause = "candidate_profile_id = ?" if candidate_id is not None else "session_id = ?"
        value = candidate_id if candidate_id is not None else session_id
        if value is None:
            return self._empty_portrait(candidate_id, session_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                f"select * from user_portrait where {clause}"
                + self._user_clause(user_id)
                + " order by updated_at desc, id desc limit 1",
                self._params_with_user((value,), user_id),
            ).fetchone()
        if row is None:
            return self._empty_portrait(candidate_id, session_id)
        return {
            "candidateId": row["candidate_profile_id"],
            "sessionId": row["session_id"],
            "summary": row["summary"] or "",
            "skills": load_json(row["skills_json"], []) or [],
            "strengths": load_json(row["strengths_json"], []) or [],
            "weakPoints": load_json(row["weak_points_json"], []) or [],
            "targetRoles": load_json(row["target_roles_json"], []) or [],
        }

    def _conversation_title(self, context: dict[str, Any]) -> str:
        history = context.get("conversation_messages") or context.get("history") or []
        for item in history:
            if item.get("role") == "user" and item.get("content"):
                return str(item["content"])[:40]
        candidate = context.get("candidate") or {}
        return candidate.get("targetRole") or "新会话"

    def _conversation_summary(self, context: dict[str, Any]) -> str:
        session_summary = str(context.get("session_summary") or "").strip()
        if session_summary:
            return session_summary[:240]
        completed = context.get("completed_workflows") or []
        target_job_id = context.get("target_job_id")
        parts = []
        if target_job_id:
            parts.append(f"target job: {target_job_id}")
        if completed:
            parts.append(f"completed: {', '.join(completed)}")
        history = context.get("conversation_messages") or context.get("history") or []
        for msg in reversed(history):
            if msg.get("role") == "user":
                content = str(msg.get("content") or "").strip()
                if content:
                    parts.append(content[:80])
                    break
        if not parts and history:
            parts.append(str(history[-1].get("content", ""))[:80])
        return " | ".join(parts)[:240]
