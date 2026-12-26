from __future__ import annotations

import json
import logging
import os
import threading
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from .config import Settings, get_settings
from .db import get_engine, request_user_id_var
from .store_sql import RowProxy, StoreConnection, load_json

logger = logging.getLogger(__name__)

DEFAULT_USER_ID = "default-user"


class ProfileConflict(RuntimeError):
    pass


class ConversationConflict(RuntimeError):
    def __init__(self):
        super().__init__("会话已变更或被删除，请刷新后重试。")


class BackendStore:
    """PostgreSQL-backed store. Public return shapes match the legacy SQLite store."""

    def __init__(self, database_url: str | None = None) -> None:
        settings = get_settings()
        self.database_url = (
            database_url
            or os.environ.get("DATABASE_URL")
            or getattr(settings, "database_url", None)
            or Settings().database_url
        )
        self._engine = get_engine(self.database_url)
        self._local = threading.local()

    @contextmanager
    def _tx(self, user_id: str | None = None, *, bypass: bool = False):
        active: Any = getattr(self._local, "conn", None)
        if active is not None:
            prev_bypass = None
            if bypass:
                prev_bypass = active.execute(text("select current_setting('app.bypass_rls', true)")).scalar()
                active.execute(text("select set_config('app.bypass_rls', 'true', true)"))
            try:
                yield StoreConnection(active)
            finally:
                if bypass:
                    active.execute(
                        text("select set_config('app.bypass_rls', :val, true)"),
                        {"val": prev_bypass if prev_bypass is not None else "false"},
                    )
            return
        conn = self._engine.connect()
        tx = conn.begin()
        try:
            uid = str(user_id) if user_id is not None else ""
            bypass_val = "true" if (bypass or user_id is None) else "false"
            conn.execute(
                text("select set_config('app.user_id', :uid, true), set_config('app.bypass_rls', :bypass, true)"),
                {"uid": uid, "bypass": bypass_val},
            )
            self._local.conn = conn
            self._local.user_id = user_id
            yield StoreConnection(conn)
            tx.commit()
        except Exception:
            if tx.is_active:
                tx.rollback()
            raise
        finally:
            self._local.conn = None
            self._local.user_id = None
            conn.close()

    def _connect(self, user_id: str | None = None):
        return self._tx(user_id)

    def _connect_admin(self):
        from .db import get_admin_engine

        @contextmanager
        def _run():
            conn = get_admin_engine().connect()
            tx = conn.begin()
            try:
                conn.execute(text("select set_config('app.bypass_rls', 'true', true)"))
                yield StoreConnection(conn)
                tx.commit()
            except Exception:
                if tx.is_active:
                    tx.rollback()
                raise
            finally:
                conn.close()

        return _run()

    def chat_transaction(self, session_id: int | None, revision: int | None, *, user_id: str | None = None, bypass: bool = False):
        user_id = self._scope_uid(user_id)
        @contextmanager
        def _run():
            with self._tx(user_id=user_id if session_id is not None else None, bypass=bypass or session_id is None) as db:
                if session_id is not None:
                    if user_id is not None:
                        changed = db.execute(
                            "update conversation_session set chat_revision = chat_revision + 1 "
                            "where id = ? and user_id = ? and chat_revision = ?",
                            (session_id, str(user_id), revision),
                        )
                    else:
                        changed = db.execute(
                            "update conversation_session set chat_revision = chat_revision + 1 "
                            "where id = ? and chat_revision = ?",
                            (session_id, revision),
                        )
                    if changed.rowcount != 1:
                        raise ConversationConflict()
                yield db

        return _run()

    def update_chat_context(self, session_id: int, payload: dict[str, Any], *, user_id: str | None = None) -> None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id=user_id) as db:
            row = self._select_row(db, "select context_json from conversation_session where id = ?", (session_id,), user_id)
            if not row:
                raise ConversationConflict()
            current = load_json(row["context_json"], {}) or {}
            if "interview_state" in current:
                payload["interview_state"] = current["interview_state"]
            key = "interview_opening_question_history"
            if current.get(key):
                payload[key] = list(dict.fromkeys([*(payload.get(key) or []), *current[key]]))[-12:]
            self.update_conversation(session_id, payload, user_id=user_id)

    def claim_confirmation(self, session_id: int, revision: int, tool: str, token: str, *, user_id: str | None = None) -> None:
        user_id = self._scope_uid(user_id)
        with self.chat_transaction(session_id, revision, user_id=user_id) as db:
            row = self._select_row(db, "select context_json from conversation_session where id = ?", (session_id,), user_id)
            if not row:
                raise ConversationConflict()
            payload = load_json(row["context_json"], {}) or {}
            pending = payload.get("pending_tool_confirmation") or {}
            if not token or pending.get("confirmationId") != token or pending.get("tool") != tool:
                raise ConversationConflict()
            payload["pending_tool_confirmation"] = None
            db.execute(
                "update conversation_session set context_json = ? where id = ?",
                (json.dumps(payload, ensure_ascii=False), session_id),
            )

    @staticmethod
    def _user_clause(user_id: str | None) -> str:
        return "" if user_id is None else " and user_id = ?"

    @staticmethod
    def _params_with_user(params: tuple[Any, ...] | list[Any], user_id: str | None) -> tuple[Any, ...]:
        return tuple(params) if user_id is None else tuple(params) + (str(user_id),)

    @staticmethod
    def _select_row(db: StoreConnection, sql: str, params: tuple[Any, ...], user_id: str | None) -> RowProxy | None:
        if user_id is not None:
            sql = sql + " and user_id = ?"
        return db.execute(sql, tuple(params) + ((str(user_id),) if user_id is not None else ())).fetchone()

    def _request_uid(self, user_id: str | None) -> str:
        """Resolve account owner: explicit arg > request context user > default local user."""
        if user_id is not None:
            return str(user_id)
        return request_user_id_var.get() or DEFAULT_USER_ID

    def _scope_uid(self, user_id: str | None) -> str | None:
        """Resolve scope for by-ID lookups: explicit arg > request context user > None (unscoped internal)."""
        if user_id is not None:
            return str(user_id)
        return request_user_id_var.get()

    # ── per-user feature toggles ──────────────────────────────────────

    def get_agent_tool_config(self, *, user_id: str | None = None) -> dict[str, bool]:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            rows = connection.execute(
                "select tool_name, enabled from agent_tool_config where user_id = ?",
                (str(user_id),),
            ).fetchall()
        return {str(row["tool_name"]): bool(row["enabled"]) for row in rows}

    def set_agent_tool_enabled(self, *, tool_name: str, enabled: bool, user_id: str | None = None) -> None:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into agent_tool_config(user_id, tool_name, enabled, updated_at)
                values (?, ?, ?, current_timestamp)
                on conflict(user_id, tool_name) do update set
                    enabled = excluded.enabled,
                    updated_at = current_timestamp
                """,
                (str(user_id), tool_name, bool(enabled)),
            )

    def get_memory_config(self, *, user_id: str | None = None) -> dict[str, bool]:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            rows = connection.execute(
                "select config_key, enabled from user_memory_config where user_id = ?",
                (str(user_id),),
            ).fetchall()
        return {str(row["config_key"]): bool(row["enabled"]) for row in rows}

    def set_memory_config_enabled(self, *, config_key: str, enabled: bool, user_id: str | None = None) -> None:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into user_memory_config(user_id, config_key, enabled, updated_at)
                values (?, ?, ?, current_timestamp)
                on conflict(user_id, config_key) do update set
                    enabled = excluded.enabled,
                    updated_at = current_timestamp
                """,
                (str(user_id), config_key, bool(enabled)),
            )

    def get_rag_collection_config(self, *, user_id: str | None = None) -> dict[str, bool]:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            rows = connection.execute(
                "select collection_name, enabled from rag_collection_config where user_id = ?",
                (str(user_id),),
            ).fetchall()
        return {str(row["collection_name"]): bool(row["enabled"]) for row in rows}

    def set_rag_collection_enabled(
        self,
        *,
        collection_name: str,
        enabled: bool,
        user_id: str | None = None,
    ) -> None:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into rag_collection_config(user_id, collection_name, enabled, updated_at)
                values (?, ?, ?, current_timestamp)
                on conflict(user_id, collection_name) do update set
                    enabled = excluded.enabled,
                    updated_at = current_timestamp
                """,
                (str(user_id), collection_name, bool(enabled)),
            )

    def delete_rag_collection_config(
        self,
        *,
        collection_name: str,
        user_id: str | None = None,
    ) -> None:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                "delete from rag_collection_config where user_id = ? and collection_name = ?",
                (str(user_id), collection_name),
            )

    # ── RAG import tasks ──────────────────────────────────────────────

    def create_rag_import_task(
        self,
        *,
        task_id: str,
        collection_name: str,
        source_type: str,
        total_items: int,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into rag_import_task(
                    user_id, task_id, collection_name, source_type, status, total_items,
                    processed_items, document_count, chunk_count, updated_at
                ) values (?, ?, ?, ?, 'queued', ?, 0, 0, 0, current_timestamp)
                """,
                (str(user_id), task_id, collection_name, source_type, max(0, int(total_items))),
            )
        task = self.get_rag_import_task(task_id, user_id=user_id)
        if task is None:
            raise RuntimeError(f"Failed to create RAG import task: {task_id}")
        return task

    def update_rag_import_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        processed_items: int | None = None,
        document_count: int | None = None,
        chunk_count: int | None = None,
        error: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        updates = ["updated_at = current_timestamp"]
        params: list[Any] = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if processed_items is not None:
            updates.append("processed_items = ?")
            params.append(max(0, int(processed_items)))
        if document_count is not None:
            updates.append("document_count = ?")
            params.append(max(0, int(document_count)))
        if chunk_count is not None:
            updates.append("chunk_count = ?")
            params.append(max(0, int(chunk_count)))
        if error is not None:
            updates.append("error = ?")
            params.append(error)
        params.append(task_id)
        sql = f"update rag_import_task set {', '.join(updates)} where task_id = ?"
        sql += self._user_clause(user_id)
        params = list(self._params_with_user(params, user_id))
        with self._tx(user_id) as connection:
            connection.execute(sql, tuple(params))
        return self.get_rag_import_task(task_id, user_id=user_id)

    def get_rag_import_task(self, task_id: str, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = self._select_row(connection, "select * from rag_import_task where task_id = ?", (task_id,), user_id)
        return self._rag_import_task_row_to_dict(row) if row else None

    def list_rag_import_tasks(self, *, limit: int = 10, user_id: str | None = None) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            rows = connection.execute(
                """
                select * from rag_import_task
                where user_id = ?
                order by created_at desc, task_id desc
                limit ?
                """,
                (str(user_id), max(1, min(50, int(limit)))),
            ).fetchall()
        return [self._rag_import_task_row_to_dict(row) for row in rows]

    def _rag_import_task_row_to_dict(self, row: RowProxy) -> dict[str, Any]:
        return {
            "taskId": row["task_id"],
            "userId": row["user_id"],
            "status": row["status"],
            "collectionName": row["collection_name"],
            "sourceType": row["source_type"],
            "totalItems": int(row["total_items"] or 0),
            "processedItems": int(row["processed_items"] or 0),
            "documentCount": int(row["document_count"] or 0),
            "chunkCount": int(row["chunk_count"] or 0),
            "error": row["error"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    # ── candidates / resumes / match reports ──────────────────────────

    def save_candidate(self, payload: dict[str, Any] | None, *, user_id: str | None = None) -> int | None:
        user_id = self._request_uid(user_id)
        if not payload:
            return None
        with self._tx(user_id) as connection:
            row = connection.execute(
                "insert into candidate_profile(user_id, payload_json) values (?, ?) returning id",
                (str(user_id), json.dumps(payload, ensure_ascii=False)),
            ).fetchone()
            return int(row["id"])

    def save_resume_asset(
        self,
        *,
        candidate_id: int | None,
        source_type: str,
        session_id: int | None = None,
        target_job_id: str | None = None,
        title: str | None = None,
        target_role: str | None = None,
        file_name: str | None = None,
        original_content: str | None = None,
        structured_content: dict[str, Any] | None = None,
        rendered_markdown: str | None = None,
        is_default: bool = False,
        user_id: str | None = None,
    ) -> int:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        with self._tx(uid) as connection:
            if is_default and candidate_id is not None:
                connection.execute(
                    "update resume_asset set is_default = false, updated_at = current_timestamp "
                    "where user_id = ? and candidate_profile_id = ?",
                    (uid, candidate_id),
                )
            row = connection.execute(
                """
                insert into resume_asset(
                    user_id, candidate_profile_id, session_id, target_job_id, title, target_role,
                    source_type, file_name, original_content, structured_content,
                    rendered_markdown, is_default, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, current_timestamp)
                returning id
                """,
                (
                    uid,
                    candidate_id,
                    session_id,
                    target_job_id,
                    title or file_name,
                    target_role,
                    source_type,
                    file_name,
                    original_content,
                    json.dumps(structured_content, ensure_ascii=False) if structured_content is not None else None,
                    rendered_markdown,
                    bool(is_default),
                ),
            ).fetchone()
            return int(row["id"])

    def save_match_report(
        self,
        *,
        candidate_id: int | None,
        job_id: str,
        score: int,
        summary: str,
        strengths: list[str],
        gap_analysis: list[str],
        trace: list[dict[str, Any]],
        job_snapshot: dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> None:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                """
                insert into match_report(
                    user_id, candidate_profile_id, job_posting_id, score, summary,
                    strengths_json, gap_analysis_json, trace_json, job_snapshot_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(user_id),
                    candidate_id,
                    job_id,
                    score,
                    summary,
                    json.dumps(strengths, ensure_ascii=False),
                    json.dumps(gap_analysis, ensure_ascii=False),
                    json.dumps(trace, ensure_ascii=False),
                    json.dumps(job_snapshot, ensure_ascii=False) if job_snapshot is not None else None,
                ),
            )

    def recent_matches(self, limit: int = 10, *, user_id: str | None = None) -> list[RowProxy]:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            sql = "select * from match_report"
            params: tuple[Any, ...] = ()
            if user_id is not None:
                sql += " where user_id = ?"
                params = (str(user_id),)
            sql += " order by created_at desc, id desc limit ?"
            params = tuple(params) + (limit,)
            return connection.execute(sql, params).fetchall()

    def append_tool_call(
        self,
        *,
        session_id: int | None,
        user_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None,
        result: Any,
        success: bool,
        error: str | None,
        duration_ms: int,
        max_json_chars: int = 48000,
    ) -> None:
        uid = str(user_id or DEFAULT_USER_ID)

        def dumps_trunc(obj: Any) -> str | None:
            if obj is None:
                return None
            try:
                raw = json.dumps(obj, ensure_ascii=False, default=str)
            except TypeError:
                raw = json.dumps(str(obj), ensure_ascii=False)
            if len(raw) > max_json_chars:
                return raw[: max_json_chars - 24] + '...(truncated)"'
            return raw

        try:
            with self._tx(uid) as connection:
                connection.execute(
                    """
                    insert into tool_call_log(
                        session_id, user_id, tool_name, arguments_json, result_json,
                        success, error, duration_ms
                    ) values (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        uid,
                        tool_name,
                        dumps_trunc(arguments or {}),
                        dumps_trunc(result),
                        bool(success),
                        error,
                        duration_ms,
                    ),
                )
        except Exception:
            logger.exception("backend_store.append_tool_call failed tool=%s", tool_name)

    # ── interview sessions ────────────────────────────────────────────

    def create_interview_session(
        self,
        *,
        candidate_id: int | None,
        target_job_id: str | None,
        conversation_session_id: int | None = None,
        resume_asset_id: int | None = None,
        title: str | None = None,
        status: str,
        plan_summary: str,
        current_question: str | None,
        overall_score: int | None,
        resume_text: str | None,
        candidate: dict[str, Any] | None,
        turns: list[dict[str, Any]],
        reflection: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> int:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        with self._tx(uid) as connection:
            row = connection.execute(
                """
                insert into interview_session(
                    user_id, candidate_profile_id, conversation_session_id, resume_asset_id, job_posting_id, title, status, plan_summary,
                    current_question, overall_score, resume_text, candidate_json,
                    reflection_json, tags_json, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                returning id
                """,
                (
                    uid,
                    candidate_id,
                    conversation_session_id,
                    resume_asset_id,
                    target_job_id,
                    title,
                    status,
                    plan_summary,
                    current_question,
                    overall_score,
                    resume_text,
                    json.dumps(candidate, ensure_ascii=False) if candidate is not None else None,
                    json.dumps(reflection, ensure_ascii=False) if reflection is not None else None,
                    json.dumps(tags or [], ensure_ascii=False),
                    json.dumps(metadata or {}, ensure_ascii=False),
                ),
            ).fetchone()
            session_id = int(row["id"])
            self._replace_turns(connection, session_id, turns, user_id=uid)
            return session_id

    def update_interview_session(
        self,
        session_id: int,
        *,
        status: str,
        plan_summary: str,
        current_question: str | None,
        overall_score: int | None,
        turns: list[dict[str, Any]],
        reflection: dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                "update interview_session set status = ?, plan_summary = ?, current_question = ?, "
                "overall_score = ?, reflection_json = ?, updated_at = current_timestamp where id = ?"
                + self._user_clause(user_id),
                self._params_with_user(
                    (
                        status,
                        plan_summary,
                        current_question,
                        overall_score,
                        json.dumps(reflection, ensure_ascii=False) if reflection is not None else None,
                        session_id,
                    ),
                    user_id,
                ),
            )
            self._replace_turns(connection, session_id, turns, user_id=user_id)

    def _replace_turns(
        self,
        connection: StoreConnection,
        session_id: int,
        turns: list[dict[str, Any]],
        *,
        user_id: str | None = None,
    ) -> None:
        uid = user_id
        if uid is None:
            owner = connection.execute("select user_id from interview_session where id = ?", (session_id,)).fetchone()
            uid = str(owner["user_id"]) if owner else DEFAULT_USER_ID
        if user_id is None:
            connection.execute("delete from interview_turn where session_id = ?", (session_id,))
        else:
            connection.execute("delete from interview_turn where session_id = ? and user_id = ?", (session_id, uid))
        for index, turn in enumerate(turns):
            connection.execute(
                """
                insert into interview_turn(user_id, session_id, turn_index, speaker, content, score, feedback, evaluation_json, duration_ms)
                values (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    session_id,
                    index,
                    turn.get("speaker"),
                    turn.get("content"),
                    turn.get("score"),
                    turn.get("feedback"),
                    json.dumps(turn.get("evaluation"), ensure_ascii=False) if turn.get("evaluation") is not None else None,
                    turn.get("duration_ms", turn.get("durationMs")),
                ),
            )

    def get_interview_session(self, session_id: int, *, user_id: str | None = None) -> RowProxy | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            return self._select_row(connection, "select * from interview_session where id = ?", (session_id,), user_id)

    def find_in_progress_interview_for_conversation(self, conversation_session_id: int, *, user_id: str | None = None) -> int | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select id from interview_session where conversation_session_id = ? and status = 'in_progress'"
                + self._user_clause(user_id)
                + " order by id desc limit 1",
                self._params_with_user((conversation_session_id,), user_id),
            ).fetchone()
        return int(row["id"]) if row else None

    def find_active_chat_quick_interview_for_conversation(self, conversation_session_id: int, *, user_id: str | None = None) -> int | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            rows = connection.execute(
                "select id, metadata_json from interview_session where conversation_session_id = ? and status = 'in_progress'"
                + self._user_clause(user_id)
                + " order by id desc",
                self._params_with_user((conversation_session_id,), user_id),
            ).fetchall()
        for row in rows:
            metadata = load_json(row["metadata_json"], {}) or {}
            if metadata.get("deliveryMode") == "chat_quick":
                return int(row["id"])
        return None

    def find_interview_by_launch_id(self, launch_id: str, *, user_id: str | None = None) -> int | None:
        user_id = self._scope_uid(user_id)
        if not launch_id:
            return None
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select id from interview_session where deleted_at is null and metadata_json->>'launchId' = ?"
                + self._user_clause(user_id)
                + " order by id desc limit 1",
                self._params_with_user((launch_id,), user_id),
            ).fetchone()
        return int(row["id"]) if row else None

    def mark_interview_session_abandoned(self, session_id: int, *, user_id: str | None = None) -> None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            connection.execute(
                "update interview_session set status = 'abandoned', current_question = NULL, updated_at = current_timestamp "
                "where id = ? and status = 'in_progress'" + self._user_clause(user_id),
                self._params_with_user((session_id,), user_id),
            )

    def get_interview_turns(self, session_id: int, *, user_id: str | None = None) -> list[dict[str, Any]]:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            rows = connection.execute(
                "select speaker, content, score, feedback, evaluation_json, duration_ms from interview_turn "
                "where session_id = ?" + self._user_clause(user_id) + " order by turn_index asc",
                self._params_with_user((session_id,), user_id),
            ).fetchall()
        return [
            {
                "speaker": row["speaker"],
                "content": row["content"],
                "score": row["score"],
                "feedback": row["feedback"],
                "evaluation": load_json(row["evaluation_json"]),
                "duration_ms": row["duration_ms"],
            }
            for row in rows
        ]

    def list_interview_sessions(
        self,
        candidate_id: int | None = None,
        *,
        status: str | None = None,
        limit: int = 20,
        include_archived: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        filters = ["deleted_at is null", "user_id = ?"]
        params: list[Any] = [str(user_id)]
        if candidate_id is not None:
            filters.append("candidate_profile_id = ?")
            params.append(candidate_id)
        if status:
            filters.append("status = ?")
            params.append(status)
        if not include_archived:
            filters.append("archived_at is null")
        query = f"select * from interview_session where {' and '.join(filters)} order by updated_at desc, id desc limit ?"
        params.append(limit)
        with self._tx(user_id) as connection:
            rows = connection.execute(query, tuple(params)).fetchall()
        return [self._interview_session_row_to_dict(row, include_turns=False) for row in rows]

    def update_interview_session_metadata(self, session_id: int, metadata: dict[str, Any], *, user_id: str | None = None) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            cursor = connection.execute(
                "update interview_session set metadata_json = ?, updated_at = current_timestamp where id = ?"
                + self._user_clause(user_id),
                self._params_with_user((json.dumps(metadata, ensure_ascii=False), session_id), user_id),
            )
            return cursor.rowcount > 0

    def update_interview_metadata(
        self,
        session_id: int,
        *,
        title: str | None = None,
        tags: list[str] | None = None,
        user_id: str | None = None,
    ) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select title, tags_json from interview_session where id = ? and deleted_at is null"
                + self._user_clause(user_id),
                self._params_with_user((session_id,), user_id),
            ).fetchone()
            if row is None:
                return False
            next_title = title if title is not None else row["title"]
            next_tags_json = json.dumps(tags, ensure_ascii=False) if tags is not None else row["tags_json"]
            cursor = connection.execute(
                "update interview_session set title = ?, tags_json = ?, updated_at = current_timestamp "
                "where id = ? and deleted_at is null" + self._user_clause(user_id),
                self._params_with_user((next_title, next_tags_json, session_id), user_id),
            )
            return cursor.rowcount > 0

    def archive_interview_session(self, session_id: int, *, archived: bool = True, user_id: str | None = None) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            cursor = connection.execute(
                "update interview_session set archived_at = ?, updated_at = current_timestamp "
                "where id = ? and deleted_at is null" + self._user_clause(user_id),
                self._params_with_user((_now() if archived else None, session_id), user_id),
            )
            return cursor.rowcount > 0

    def count_candidates(self, *, user_id: str | None = None) -> int:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select count(*) as c from candidate_profile" + (" where user_id = ?" if user_id is not None else ""),
                (str(user_id),) if user_id is not None else (),
            ).fetchone()
            return int(row["c"])

    def count_interview_sessions(self, *, user_id: str | None = None) -> int:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select count(*) as c from interview_session where deleted_at is null"
                + self._user_clause(user_id),
                self._params_with_user((), user_id),
            ).fetchone()
            return int(row["c"])

    # ── resume assets ─────────────────────────────────────────────────

    def get_resume_asset(self, asset_id: int, *, include_deleted: bool = False, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        where = "id = ?" if include_deleted else "id = ? and deleted_at is null"
        with self._tx(user_id) as connection:
            row = connection.execute(
                f"select * from resume_asset where {where}" + self._user_clause(user_id),
                self._params_with_user((asset_id,), user_id),
            ).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def get_default_resume_asset(self, candidate_id: int | None, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        if candidate_id is None:
            return None
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select * from resume_asset where candidate_profile_id = ? and is_default = true "
                "and archived_at is null and deleted_at is null"
                + self._user_clause(user_id)
                + " order by updated_at desc, id desc limit 1",
                self._params_with_user((candidate_id,), user_id),
            ).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def get_default_or_latest_resume_asset(self, candidate_id: int | None = None, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        if candidate_id is not None:
            default_asset = self.get_default_resume_asset(candidate_id, user_id=user_id)
            if default_asset is not None:
                return default_asset
            return self.get_latest_resume_asset(candidate_id, user_id=user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select * from resume_asset where is_default = true and archived_at is null and deleted_at is null"
                + self._user_clause(user_id)
                + " order by updated_at desc, id desc limit 1",
                self._params_with_user((), user_id),
            ).fetchone()
        if row is not None:
            return self._resume_asset_row_to_dict(row)
        return self.get_latest_resume_asset(None, user_id=user_id)

    def get_latest_resume_asset(
        self,
        candidate_id: int | None = None,
        *,
        include_archived: bool = False,
        user_id: str | None = None,
    ) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        filters = ["deleted_at is null"]
        params: list[Any] = []
        if user_id is not None:
            filters.append("user_id = ?")
            params.append(str(user_id))
        if candidate_id is not None:
            filters.append("candidate_profile_id = ?")
            params.append(candidate_id)
        if not include_archived:
            filters.append("archived_at is null")
        query = f"select * from resume_asset where {' and '.join(filters)} order by created_at desc, id desc limit 1"
        with self._tx(user_id) as connection:
            row = connection.execute(query, tuple(params)).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def get_latest_resume_asset_for_session(self, session_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select * from resume_asset where session_id = ? and deleted_at is null"
                + self._user_clause(user_id)
                + " order by created_at desc, id desc limit 1",
                self._params_with_user((session_id,), user_id),
            ).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def list_resume_assets(
        self,
        candidate_id: int | None = None,
        limit: int = 10,
        *,
        include_archived: bool = False,
        user_id: str | None = None,
    ) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        filters = ["deleted_at is null", "user_id = ?"]
        params: list[Any] = [str(user_id)]
        if candidate_id is not None:
            filters.append("candidate_profile_id = ?")
            params.append(candidate_id)
        if not include_archived:
            filters.append("archived_at is null")
        query = f"select * from resume_asset where {' and '.join(filters)} order by created_at desc, id desc limit ?"
        params.append(limit)
        with self._tx(user_id) as connection:
            rows = connection.execute(query, tuple(params)).fetchall()
        return [self._resume_asset_row_to_dict(row) for row in rows]

    def soft_delete_all_resume_assets(self, *, user_id: str | None = None) -> int:
        user_id = self._request_uid(user_id)
        with self._tx(user_id) as connection:
            cursor = connection.execute(
                "update resume_asset set is_default = false, deleted_at = current_timestamp, "
                "updated_at = current_timestamp where user_id = ? and deleted_at is null",
                (str(user_id),),
            )
            return int(cursor.rowcount)

    def update_resume_asset_metadata(
        self,
        asset_id: int,
        *,
        title: str | None = None,
        target_role: str | None = None,
        markdown: str | None = None,
        user_id: str | None = None,
    ) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select title, target_role, rendered_markdown from resume_asset where id = ? and deleted_at is null"
                + self._user_clause(user_id),
                self._params_with_user((asset_id,), user_id),
            ).fetchone()
            if row is None:
                return False
            next_title = title if title is not None else row["title"]
            next_target_role = target_role if target_role is not None else row["target_role"]
            next_markdown = markdown if markdown is not None else row["rendered_markdown"]
            cursor = connection.execute(
                "update resume_asset set title = ?, target_role = ?, rendered_markdown = ?, updated_at = current_timestamp "
                "where id = ? and deleted_at is null" + self._user_clause(user_id),
                self._params_with_user((next_title, next_target_role, next_markdown, asset_id), user_id),
            )
            return cursor.rowcount > 0

    def set_default_resume_asset(self, asset_id: int, *, user_id: str | None = None) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select user_id, candidate_profile_id from resume_asset where id = ? and deleted_at is null"
                + self._user_clause(user_id),
                self._params_with_user((asset_id,), user_id),
            ).fetchone()
            if row is None:
                return False
            candidate_id = row["candidate_profile_id"]
            owner_uid = str(row["user_id"])
            if candidate_id is not None:
                connection.execute(
                    "update resume_asset set is_default = false, updated_at = current_timestamp "
                    "where user_id = ? and candidate_profile_id = ?",
                    (owner_uid, candidate_id),
                )
            cursor = connection.execute(
                "update resume_asset set is_default = true, archived_at = null, updated_at = current_timestamp "
                "where id = ? and deleted_at is null and user_id = ?",
                (asset_id, owner_uid),
            )
            return cursor.rowcount > 0

    def archive_resume_asset(self, asset_id: int, *, archived: bool = True, user_id: str | None = None) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select is_default from resume_asset where id = ? and deleted_at is null"
                + self._user_clause(user_id),
                self._params_with_user((asset_id,), user_id),
            ).fetchone()
            if row is None:
                return False
            ts = _now() if archived else None
            next_default = False if archived else bool(row["is_default"])
            cursor = connection.execute(
                "update resume_asset set archived_at = ?, is_default = ?, "
                "updated_at = current_timestamp where id = ? and deleted_at is null"
                + self._user_clause(user_id),
                self._params_with_user((ts, next_default, asset_id), user_id),
            )
            return cursor.rowcount > 0

    # ── chat conversations ────────────────────────────────────────────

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
            context_payload.setdefault("account_user_id", uid)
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
                "where id = ? and archived_at is null"
                + self._user_clause(user_id)
                + " for update",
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
                "title_manually_set = ?, updated_at = current_timestamp where id = ?" + self._user_clause(user_id),
                self._params_with_user((next_title, next_pinned_at, next_stage, next_tags_json, next_manual, session_id), user_id),
            )
            return True

    def get_conversation(self, session_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = self._select_row(connection, "select * from conversation_session where id = ?", (session_id,), user_id)
        if row is None:
            return None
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

    def archive_conversation(self, session_id: int, *, archived: bool = True, user_id: str | None = None) -> bool:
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
            connection.execute(f"delete from user_portrait where user_id = ? and session_id in ({conv_sub})"
                               if scope_uid is not None else f"delete from user_portrait where session_id in ({conv_sub})",
                               tuple(uid_param + sub_params) if scope_uid is not None else tuple(sub_params))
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
            return connection.execute(f"delete from conversation_session where {outer_where}", outer_params).rowcount

    def list_conversations(self, limit: int = 20, *, include_archived: bool = False, user_id: str | None = None) -> list[dict[str, Any]]:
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

    # ── portrait & memory ─────────────────────────────────────────────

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
                f"select * from user_portrait where {clause}" + self._user_clause(user_id)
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

    def load_memory_snapshot(
        self,
        session_id: int | None = None,
        candidate_id: int | None = None,
        user_id: str | None = None,
        *,
        account_user_id: str | None = None,
    ) -> dict[str, Any]:
        from .profile_identity import resolve_profile_user_id

        if account_user_id is None:
            account_user_id = request_user_id_var.get()
        conv_owner = str(account_user_id) if account_user_id is not None else None
        conversation = self.get_conversation(session_id, user_id=conv_owner) if session_id is not None else None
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
            profile_write_enabled = bool(conversation["context"].get("profile_write_enabled", profile_write_enabled))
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
        from .domain.resume.binding import get_resume_binding_mode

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

    def profile_memory_trace(self, stage: str, summary: str, payload: dict[str, Any] | None = None) -> list[dict[str, Any]]:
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
        with self._tx(bypass=True) as db:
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
        with self._tx(bypass=True) as db:
            db.execute("delete from memory_note where user_id=? and expires_at<=?", (str(user_id), now))
            if note_id is None and content:
                db.execute(
                    "insert into memory_note(user_id,content,expires_at,updated_at) values(?,?,?,?)",
                    (str(user_id), content, expires_at, now),
                )
                return
            if content is None:
                changed = db.execute("delete from memory_note where id=? and user_id=?", (note_id, str(user_id)))
            else:
                changed = db.execute(
                    "update memory_note set content=?, expires_at=?, updated_at=? where id=? and user_id=?",
                    (content, expires_at, now, note_id, str(user_id)),
                )
            if not changed.rowcount:
                raise ProfileConflict("记忆已失效，请刷新后重试")

    def history_boundary(self, user_id: str) -> tuple[int, int]:
        with self._tx(bypass=True) as db:
            row = db.execute(
                "select conversation_id, interview_id from memory_history_boundary where user_id=?",
                (str(user_id),),
            ).fetchone()
        return (row["conversation_id"], row["interview_id"]) if row else (0, 0)

    def clear_long_term_memory(self, user_id: str, *, owner_user_id: str | None = None) -> None:
        """Keep original chats, files, interviews, identity bindings and preferences."""
        uid = str(user_id)
        with self.chat_transaction(None, None, user_id=owner_user_id) as db:
            db.execute(
                """insert into memory_history_boundary(user_id,conversation_id,interview_id)
                   values (?, (select coalesce(max(id),0) from conversation_session),
                              (select coalesce(max(id),0) from interview_session))
                   on conflict(user_id) do update set conversation_id = excluded.conversation_id, interview_id = excluded.interview_id""",
                (uid,),
            )
            for table in ("memory_note", "pending_profile_update", "user_profile_event", "user_profile"):
                db.execute(f"delete from {table} where user_id=?", (uid,))
            from .profile_identity import resolve_profile_user_id

            conv_sql = "select id, user_id, context_json from conversation_session"
            conv_params: tuple[Any, ...] = ()
            if owner_user_id is not None:
                conv_sql += " where user_id = ?"
                conv_params = (str(owner_user_id),)
            for row in db.execute(conv_sql, conv_params).fetchall():
                ctx = load_json(row["context_json"], {}) or {}
                belongs = str(row["user_id"]) == uid if owner_user_id is not None else (
                    resolve_profile_user_id(context=ctx, candidate=ctx.get("candidate")) == uid
                )
                if not belongs:
                    continue
                cached_profile = ctx.pop("user_profile", None) or {}
                ctx.pop("profile_summary", None)
                ctx.pop("retrieved_history_chunks", None)
                ctx.pop("portrait", None)
                db.execute("delete from user_portrait where session_id=? and user_id=?", (row["id"], uid))
                if cached_profile and not (ctx.get("active_resume_asset_id") or ctx.get("resume_text") or
                                           (ctx.get("active_artifacts") or {}).get("resume")):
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
                for key in ("memorySummary", "weakPointItems", "candidateStrengths", "candidateSkills",
                            "crossSessionHistoryLatch", "candidateName"):
                    wm.pop(key, None)
                db.execute(
                    "update conversation_session set context_json=?, chat_revision=chat_revision+1 where id=?",
                    (json.dumps(ctx, ensure_ascii=False), row["id"]),
                )

    def read_user_profile(self, user_id: str | None = None) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        profile = self._default_user_profile(uid)
        with self._tx(bypass=True) as connection:
            row = connection.execute("select profile_json from user_profile where user_id = ?", (uid,)).fetchone()
        if row is not None:
            loaded = load_json(row["profile_json"])
            if isinstance(loaded, dict):
                profile = self._merge_profile(profile, loaded)
        profile["userId"] = uid
        return self._sanitize_profile(profile)

    def save_user_profile(self, profile: dict[str, Any], user_id: str | None = None) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        normalized = self._merge_profile(self._default_user_profile(uid), profile)
        normalized["userId"] = uid
        with self._tx(bypass=True) as connection:
            connection.execute(
                """
                insert into user_profile(user_id, profile_json, updated_at)
                values (?, ?, current_timestamp)
                on conflict(user_id) do update set profile_json = excluded.profile_json, updated_at = current_timestamp
                """,
                (uid, json.dumps(normalized, ensure_ascii=False)),
            )
        return self.read_user_profile(uid)

    def propose_profile_update(
        self,
        *,
        operation: str,
        path: str,
        new_value: Any = None,
        old_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "eventId": f"profile_evt_{uuid4().hex}",
            "userId": user_id,
            "sessionId": session_id,
            "toolCallId": tool_call_id,
            "operation": operation,
            "path": path,
            "oldValue": old_value,
            "newValue": new_value,
            "reason": reason or "",
            "evidence": evidence or [],
            "confidence": confidence,
        }

    def create_pending_profile_update(
        self,
        *,
        source_type: str,
        operation: str,
        path: str,
        new_value: Any = None,
        old_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        proposal = self.propose_profile_update(
            operation=operation,
            path=path,
            new_value=new_value,
            old_value=old_value,
            reason=reason,
            evidence=evidence,
            confidence=confidence,
            user_id=user_id,
            session_id=session_id,
        )
        payload = {
            "userId": user_id,
            "sessionId": session_id,
            "sourceType": source_type,
            "operation": operation,
            "path": path,
            "oldValue": old_value,
            "newValue": new_value,
            "reason": reason or "",
            "evidence": evidence or [],
            "confidence": confidence,
            "status": "pending",
        }
        with self._tx(bypass=True) as connection:
            row = connection.execute(
                """
                insert into pending_profile_update(
                    user_id, session_id, source_type, operation, path,
                    old_value_json, new_value_json, reason, evidence_json, confidence, status, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', current_timestamp)
                returning id
                """,
                (
                    str(user_id),
                    session_id,
                    source_type,
                    operation,
                    path,
                    json.dumps(old_value, ensure_ascii=False),
                    json.dumps(new_value, ensure_ascii=False),
                    reason,
                    json.dumps(evidence or [], ensure_ascii=False),
                    confidence,
                ),
            ).fetchone()
            payload["id"] = int(row["id"])
            payload["eventId"] = proposal["eventId"]
        return payload

    @staticmethod
    def _pending_row_to_dict(row: RowProxy) -> dict[str, Any]:
        return {
            "id": row["id"],
            "userId": row["user_id"],
            "sessionId": row["session_id"],
            "sourceType": row["source_type"],
            "operation": row["operation"],
            "path": row["path"],
            "oldValue": load_json(row["old_value_json"]),
            "newValue": load_json(row["new_value_json"]),
            "reason": row["reason"] or "",
            "evidence": load_json(row["evidence_json"], []) or [],
            "confidence": row["confidence"],
            "status": row["status"],
            "decidedAt": row["decided_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def find_pending_update_by_evidence(
        self, evidence_0: str, *, user_id: str | None = None, path: str | None = None
    ) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        clauses = ["status = 'pending'", "evidence_json->>0 = ?", "user_id = ?"]
        params: list[Any] = [evidence_0, str(user_id)]
        if path:
            clauses.append("path = ?")
            params.append(path)
        with self._tx(bypass=True) as connection:
            row = connection.execute(
                f"select * from pending_profile_update where {' and '.join(clauses)} order by id desc limit 1",
                tuple(params),
            ).fetchone()
        return self._pending_row_to_dict(row) if row else None

    def list_pending_profile_updates(
        self, *, user_id: str | None = None, evidence: str | None = None, source_type: str | None = None
    ) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        clauses = ["user_id = ?", "status = 'pending'"]
        params: list[Any] = [str(user_id)]
        if evidence:
            clauses.append("evidence_json->>0 = ?")
            params.append(evidence)
        if source_type:
            clauses.append("source_type = ?")
            params.append(source_type)
        with self._tx(bypass=True) as connection:
            rows = connection.execute(
                f"select * from pending_profile_update where {' and '.join(clauses)} order by id desc",
                tuple(params),
            ).fetchall()
        return [self._pending_row_to_dict(row) for row in rows]

    def accept_pending_profile_update(self, update_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        uid = str(user_id)
        with self.chat_transaction(None, None, bypass=True) as connection:
            row = connection.execute(
                "select * from pending_profile_update where id = ? and user_id = ? for update",
                (update_id, uid),
            ).fetchone()
            if row is None:
                return None
            if row["status"] != "pending":
                raise ProfileConflict("这条建议已处理，请刷新页面")
            current = self.read_user_profile(uid)
            old_value = load_json(row["old_value_json"])
            new_value = load_json(row["new_value_json"])
            actual = current
            for key in row["path"].split("."):
                actual = actual.get(key) if isinstance(actual, dict) else None
            if row["operation"] != "merge" and actual != old_value:
                raise ProfileConflict("该字段已修改，请刷新并核对当前画像，再决定是否忽略旧建议")
            self._commit_profile_update(
                operation=row["operation"], path=row["path"], new_value=new_value,
                old_value=actual, reason=row["reason"], evidence=load_json(row["evidence_json"], []) or [],
                confidence=row["confidence"], user_id=uid, session_id=row["session_id"],
            )
            connection.execute(
                """
                update pending_profile_update
                set status = 'accepted', decided_at = current_timestamp, updated_at = current_timestamp
                where id = ? and user_id = ?
                """,
                (update_id, uid),
            )
        return self.get_pending_profile_update(update_id, user_id=uid)

    def reject_pending_profile_update(self, update_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        with self._tx(bypass=True) as connection:
            changed = connection.execute(
                """
                update pending_profile_update
                set status = 'rejected', decided_at = current_timestamp, updated_at = current_timestamp
                where id = ? and user_id = ? and status = 'pending'
                """,
                (update_id, str(user_id)),
            )
            if not changed.rowcount:
                return None
        return self.get_pending_profile_update(update_id, user_id=user_id)

    def get_pending_profile_update(self, update_id: int, *, user_id: str | None = None) -> dict[str, Any] | None:
        user_id = self._request_uid(user_id)
        with self._tx(bypass=True) as connection:
            row = connection.execute(
                "select * from pending_profile_update where id = ? and user_id = ?",
                (update_id, str(user_id)),
            ).fetchone()
        return self._pending_row_to_dict(row) if row else None

    def list_user_profile_events(self, *, user_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        user_id = self._request_uid(user_id)
        bounded_limit = max(1, min(200, int(limit or 50)))
        with self._tx(bypass=True) as connection:
            rows = connection.execute(
                "select * from user_profile_event where user_id = ? order by id desc limit ?",
                (str(user_id), bounded_limit),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "eventId": row["event_id"],
                "userId": row["user_id"],
                "sessionId": row["session_id"],
                "toolCallId": row["tool_call_id"],
                "operation": row["operation"],
                "path": row["path"],
                "oldValue": load_json(row["old_value_json"]),
                "newValue": load_json(row["new_value_json"]),
                "reason": row["reason"] or "",
                "evidence": load_json(row["evidence_json"], []) or [],
                "confidence": row["confidence"],
                "createdAt": row["created_at"],
            }
            for row in rows
        ]

    def edit_profile_fields(self, user_id: str, changes: list[dict[str, Any]], session_id: int | None) -> dict[str, Any]:
        if not changes or len(changes) > len(self._ALLOWED_PROFILE_PATHS):
            raise ValueError("请提交有效的画像字段")
        with self.chat_transaction(None, None, bypass=True):
            profile = self.read_user_profile(user_id)
            seen = set()
            events = []
            for change in changes:
                if not isinstance(change, dict):
                    raise ValueError("画像字段格式有误")
                path = change.get("path")
                if (not isinstance(path, str) or path in seen or "value" not in change
                        or path in {"updatedAt", "memorySummaryStructured"}):
                    raise ValueError("画像字段缺失或重复")
                self._validate_profile_path(path)
                seen.add(path)
                original = profile
                for key in path.split("."):
                    original = original.get(key) if isinstance(original, dict) else None
                if "expectedValue" not in change or original != change["expectedValue"]:
                    raise ProfileConflict("画像已在其他地方修改，请刷新并核对后再保存")
                value = change["value"]
                if path == "interviewWeakPointItems":
                    if not isinstance(value, list) or not all(isinstance(v, dict) and v.get("label") for v in value):
                        raise ValueError("面试薄弱点格式不正确")
                elif isinstance(original, list):
                    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                        raise ValueError("列表字段需要填写文本")
                elif not isinstance(original, str) or not isinstance(value, str):
                    raise ValueError("画像字段类型不匹配")
                result = self._commit_profile_update(
                    user_id=user_id, operation="update", path=path, new_value=value,
                    session_id=session_id, reason=str(change.get("reason") or "手动编辑画像"),
                    evidence=["memory_management_page"], confidence=1.0,
                )
                profile = result["profile"]
                events.append(result["event"])
            return {"profile": profile, "events": events}

    def commit_profile_update(self, **kwargs: Any) -> dict[str, Any]:
        with self.chat_transaction(None, None, bypass=True):
            return self._commit_profile_update(**kwargs)

    def commit_profile_update_if_changed(
        self,
        *,
        operation: str,
        path: str,
        new_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        with self.chat_transaction(None, None, bypass=True):
            current = self.read_user_profile(user_id)
            old_value = current
            for key in path.split("."):
                old_value = old_value.get(key) if isinstance(old_value, dict) else None
            projected = self._apply_profile_operation(current, operation, path, new_value)
            next_value = projected
            for key in path.split("."):
                next_value = next_value.get(key) if isinstance(next_value, dict) else None
            if next_value == old_value:
                return {
                    "applied": False,
                    "reason": "no_change",
                    "path": path,
                    "oldValue": old_value,
                    "newValue": next_value,
                }
            result = self._commit_profile_update(
                operation=operation, path=path, new_value=new_value,
                old_value=old_value, reason=reason, evidence=evidence,
                confidence=confidence, user_id=user_id, session_id=session_id,
                tool_call_id=tool_call_id,
            )
            return {**result["event"], "applied": True, "autoApplied": True}

    def has_profile_event_by_evidence(
        self, evidence_0: str, *, user_id: str | None = None, path: str | None = None
    ) -> bool:
        user_id = self._request_uid(user_id)
        clauses = ["user_id = ?", "evidence_json->>0 = ?"]
        params: list[Any] = [str(user_id), evidence_0]
        if path:
            clauses.append("path = ?")
            params.append(path)
        with self._tx(bypass=True) as connection:
            row = connection.execute(
                f"select 1 from user_profile_event where {' and '.join(clauses)} limit 1",
                tuple(params),
            ).fetchone()
        return row is not None

    def accept_all_pending_profile_updates(self, *, user_id: str | None = None) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        pending = self.list_pending_profile_updates(user_id=user_id)
        accepted_count = 0
        conflict_ids: list[int] = []
        for item in pending:
            try:
                if self.accept_pending_profile_update(item["id"], user_id=user_id) is not None:
                    accepted_count += 1
            except ProfileConflict:
                conflict_ids.append(int(item["id"]))
        return {"acceptedCount": accepted_count, "conflictIds": conflict_ids}

    def _commit_profile_update(
        self,
        *,
        operation: str,
        path: str,
        new_value: Any = None,
        old_value: Any = None,
        reason: str | None = None,
        evidence: list[str] | None = None,
        confidence: float | None = None,
        user_id: str | None = None,
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        user_id = self._request_uid(user_id)
        current = self.read_user_profile(user_id)
        old_value = current
        for key in path.split("."):
            old_value = old_value.get(key) if isinstance(old_value, dict) else None
        updated = self._apply_profile_operation(current, operation, path, new_value)
        updated["updatedAt"] = _now()
        updated.setdefault("sourceMap", {})[path] = (evidence or ["profile_update"])[0]
        if path == "interviewWeakPointItems":
            from .profile_update_quality import active_weak_point_labels

            updated["interviewWeakPoints"] = active_weak_point_labels(
                updated.get("interviewWeakPointItems") or [],
            )
        if path == "memorySummary":
            updated["memorySummaryStructured"] = {
                "stableFacts": [], "rollingSummary": updated.get("memorySummary") or "",
                "recentFocus": [], "lastCompactedAt": None,
            }
        if path == "memorySummaryStructured":
            from .profile_update_quality import render_memory_summary

            updated["memorySummary"] = render_memory_summary(
                updated.get("memorySummaryStructured") or {},
            )
        self.save_user_profile(updated, user_id)
        event = self.propose_profile_update(
            operation=operation,
            path=path,
            new_value=new_value,
            old_value=old_value,
            reason=reason,
            evidence=evidence,
            confidence=confidence,
            user_id=user_id,
            session_id=session_id,
            tool_call_id=tool_call_id,
        )
        with self._tx(bypass=True) as connection:
            connection.execute(
                """
                insert into user_profile_event(
                    event_id, user_id, session_id, tool_call_id, operation, path,
                    old_value_json, new_value_json, reason, evidence_json, confidence
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["eventId"],
                    str(user_id),
                    session_id,
                    tool_call_id,
                    operation,
                    path,
                    json.dumps(old_value, ensure_ascii=False),
                    json.dumps(new_value, ensure_ascii=False),
                    reason,
                    json.dumps(evidence or [], ensure_ascii=False),
                    confidence,
                ),
            )
        return {
            "profile": self.read_user_profile(user_id),
            "event": event,
        }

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

    def _conversation_title(self, context: dict[str, Any]) -> str:
        history = context.get("conversation_messages") or context.get("history") or []
        for item in history:
            if item.get("role") == "user" and item.get("content"):
                return str(item["content"])[:40]
        candidate = context.get("candidate") or {}
        return candidate.get("targetRole") or "新会话"

    def _default_user_profile(self, user_id: str) -> dict[str, Any]:
        return {
            "userId": user_id,
            "basicInfo": {"name": "同学", "education": [], "experienceLevel": ""},
            "careerGoals": {"targetRoles": [], "targetCompanies": [], "preferredCities": [], "preferredIndustries": []},
            "skills": [],
            "strengths": [],
            "weaknesses": [],
            "interviewWeakPoints": [],
            "interviewWeakPointItems": [],
            "resumeIssues": [],
            "memorySummary": "",
            "memorySummaryStructured": {
                "stableFacts": [],
                "rollingSummary": "",
                "recentFocus": [],
                "lastCompactedAt": None,
            },
            "sourceMap": {},
            "updatedAt": None,
        }

    def _sanitize_profile(self, profile: dict[str, Any]) -> dict[str, Any]:
        from .profile_update_quality import (
            active_weak_point_labels,
            sanitize_memory_summary_structured,
            sanitize_weak_point_items,
        )

        sanitized = deepcopy(self._default_user_profile(profile.get("userId", DEFAULT_USER_ID)))
        sanitized = self._merge_profile(sanitized, profile)
        sanitized["basicInfo"]["name"] = self._sanitize_name(sanitized["basicInfo"].get("name"))
        sanitized["careerGoals"]["targetRoles"] = self._sanitize_target_roles(sanitized["careerGoals"].get("targetRoles") or [])
        sanitized["skills"] = self._merge_list([], sanitized.get("skills"))
        sanitized["strengths"] = self._merge_list([], sanitized.get("strengths"))
        sanitized["weaknesses"] = self._merge_list([], sanitized.get("weaknesses"))
        sanitized["interviewWeakPoints"] = self._merge_list([], sanitized.get("interviewWeakPoints"))
        sanitized["resumeIssues"] = self._merge_list([], sanitized.get("resumeIssues"))
        sanitized["interviewWeakPointItems"] = sanitize_weak_point_items(
            sanitized.get("interviewWeakPointItems"),
            fallback_labels=sanitized.get("interviewWeakPoints") or [],
        )
        existing_labels = active_weak_point_labels(
            sanitized.get("interviewWeakPointItems") or [],
        )
        if existing_labels != sanitized["interviewWeakPoints"] and sanitized.get("interviewWeakPointItems"):
            sanitized["interviewWeakPointItems"] = sanitize_weak_point_items(
                [],
                fallback_labels=sanitized["interviewWeakPoints"] or [],
            )
            existing_labels = active_weak_point_labels(
                sanitized.get("interviewWeakPointItems") or [],
            )
        sanitized["interviewWeakPoints"] = existing_labels
        sanitized["memorySummaryStructured"] = sanitize_memory_summary_structured(
            sanitized.get("memorySummaryStructured"),
        )
        structured = sanitized.get("memorySummaryStructured") or {}
        explicit_summary = profile.get("memorySummary") if isinstance(profile, dict) else None
        if (structured.get("rollingSummary") or structured.get("stableFacts") or structured.get("recentFocus")) and not explicit_summary:
            from .profile_update_quality import render_memory_summary

            sanitized["memorySummary"] = render_memory_summary(structured)
        return sanitized

    def is_meaningful_profile(self, profile: dict[str, Any] | None) -> bool:
        if not isinstance(profile, dict):
            return False
        basics = profile.get("basicInfo") or {}
        if str(basics.get("name") or "").strip() not in {"", "同学"}:
            return True
        if any((profile.get(key) or []) for key in ("skills", "strengths", "weaknesses", "interviewWeakPoints", "resumeIssues")):
            return True
        goals = profile.get("careerGoals") or {}
        if any(self._sanitize_target_roles(goals.get(key) or []) for key in ("targetRoles",)):
            return True
        if any(goals.get(key) for key in ("preferredCities", "preferredIndustries")):
            return True
        if str(profile.get("memorySummary") or "").strip():
            return True
        return False

    def _merge_profile(self, base: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
        merged = deepcopy(base)
        for key, value in incoming.items():
            if key == "skills":
                from .domain_tools.resume import clean_skill_list
                merged[key] = clean_skill_list(self._merge_list(merged.get(key), value))
            elif key in {"strengths", "weaknesses", "interviewWeakPoints", "resumeIssues"}:
                merged[key] = self._merge_list(merged.get(key), value)
            elif key == "careerGoals" and isinstance(value, dict):
                merged[key].update({k: self._merge_list(merged[key].get(k), v) for k, v in value.items() if isinstance(v, list)})
            elif key == "basicInfo" and isinstance(value, dict):
                merged[key].update({k: v for k, v in value.items() if v is not None})
            elif key == "sourceMap" and isinstance(value, dict):
                merged[key].update(value)
            elif key not in {"updatedAt"}:
                merged[key] = value
        merged["updatedAt"] = incoming.get("updatedAt") or _now()
        return merged

    _ALLOWED_PROFILE_PATHS: frozenset[str] = frozenset({
        "basicInfo.name",
        "basicInfo.education",
        "basicInfo.email",
        "basicInfo.phone",
        "careerGoals.targetRoles",
        "careerGoals.targetCompanies",
        "careerGoals.preferredCities",
        "careerGoals.preferredIndustries",
        "skills",
        "strengths",
        "weaknesses",
        "interviewWeakPoints",
        "interviewWeakPointItems",
        "resumeIssues",
        "memorySummary",
        "memorySummaryStructured",
        "updatedAt",
    })

    def _validate_profile_path(self, path: str) -> None:
        if not path:
            raise ValueError("path must not be empty")
        if path not in self._ALLOWED_PROFILE_PATHS:
            raise ValueError(
                f"profile path {path!r} is not allowed; "
                f"valid paths: {', '.join(sorted(self._ALLOWED_PROFILE_PATHS))}"
            )

    def _apply_profile_operation(self, profile: dict[str, Any], operation: str, path: str, new_value: Any) -> dict[str, Any]:
        self._validate_profile_path(path)
        updated = deepcopy(profile)
        segments = [segment for segment in path.split(".") if segment]
        if not segments:
            return updated
        target = updated
        for segment in segments[:-1]:
            if isinstance(target, dict):
                target = target.setdefault(segment, {})
            else:
                return updated
        leaf = segments[-1]
        if operation == "remove":
            if isinstance(target, dict):
                target.pop(leaf, None)
        elif operation == "merge":
            if isinstance(target, dict):
                existing_value = target.get(leaf)
                if isinstance(existing_value, list) or isinstance(new_value, list):
                    target[leaf] = self._merge_list(existing_value or [], new_value or [])
                elif isinstance(existing_value, dict) and isinstance(new_value, dict):
                    target[leaf] = {**existing_value, **new_value}
                else:
                    target[leaf] = new_value
        elif operation in {"add", "update", "confirm"}:
            if isinstance(target, dict):
                target[leaf] = new_value
        return updated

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

    def _resume_asset_row_to_dict(self, row: RowProxy) -> dict[str, Any]:
        return {
            "id": row["id"],
            "userId": row["user_id"],
            "candidateId": row["candidate_profile_id"],
            "sessionId": row["session_id"],
            "targetJobId": row["target_job_id"],
            "title": row["title"],
            "targetRole": row["target_role"],
            "sourceType": row["source_type"],
            "fileName": row["file_name"],
            "originalContent": row["original_content"],
            "structuredContent": load_json(row["structured_content"]),
            "renderedMarkdown": row["rendered_markdown"],
            "isDefault": bool(row["is_default"]),
            "archivedAt": row["archived_at"],
            "deletedAt": row["deleted_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def _interview_session_row_to_dict(self, row: RowProxy, *, include_turns: bool = False) -> dict[str, Any]:
        reflection = load_json(row["reflection_json"])
        tags = load_json(row["tags_json"], []) or []
        metadata = load_json(row["metadata_json"], {}) or {}
        payload = {
            "sessionId": row["id"],
            "candidateId": row["candidate_profile_id"],
            "conversationSessionId": row["conversation_session_id"],
            "resumeAssetId": row["resume_asset_id"],
            "targetJobId": row["job_posting_id"],
            "title": row["title"],
            "status": row["status"],
            "planSummary": row["plan_summary"],
            "nextQuestion": row["current_question"],
            "overallScore": row["overall_score"],
            "resumeText": row["resume_text"],
            "candidate": load_json(row["candidate_json"]),
            "reflection": reflection,
            "tags": tags,
            "metadata": metadata,
            "archivedAt": row["archived_at"],
            "deletedAt": row["deleted_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }
        if include_turns:
            payload["turns"] = self.get_interview_turns(int(row["id"]), user_id=row["user_id"])
        return payload

    def profile_to_candidate(
        self,
        profile: dict[str, Any] | None,
        *,
        latest_asset: dict[str, Any] | None = None,
        portrait: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not profile:
            return None
        basic = profile.get("basicInfo") or {}
        goals = profile.get("careerGoals") or {}
        skills = self._merge_list([], profile.get("skills") or [])
        if portrait:
            skills = self._merge_list(skills, portrait.get("skills") or [])
        if latest_asset and latest_asset.get("structuredContent"):
            structured = latest_asset["structuredContent"]
            if isinstance(structured, dict) and structured.get("skills"):
                from .domain_tools.resume import clean_skill_list

                asset_skills = clean_skill_list(structured.get("skills") or [])
                if asset_skills:
                    skills = asset_skills
        if skills:
            from .domain_tools.resume import clean_skill_list as _csl
            skills = _csl(skills)
        target_roles = self._sanitize_target_roles(self._merge_list([], goals.get("targetRoles") or []))
        if portrait:
            target_roles = self._sanitize_target_roles(self._merge_list(target_roles, portrait.get("targetRoles") or portrait.get("target_roles") or []))
        summary = str(profile.get("memorySummary") or "").strip()
        if not summary and latest_asset and latest_asset.get("renderedMarkdown"):
            summary = str(latest_asset.get("renderedMarkdown") or "")[:400]
        if not summary and portrait:
            summary = str(portrait.get("summary") or "")
        preferred_cities = self._merge_list([], goals.get("preferredCities") or [])
        candidate = {
            "name": str(basic.get("name") or "同学").strip() or "同学",
            "targetRole": target_roles[0] if target_roles else "",
            "summary": summary,
            "skills": skills,
            "projects": [],
            "preferredCity": preferred_cities[0] if preferred_cities else None,
            "experienceLevel": basic.get("experienceLevel") or None,
        }
        if latest_asset and latest_asset.get("structuredContent"):
            structured = latest_asset["structuredContent"]
            if isinstance(structured, dict):
                candidate["projects"] = self._merge_list([], structured.get("projects") or [])
        return candidate

    def _sanitize_name(self, value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return "同学"
        if any(marker in text for marker in ("性别:", "出生年月", "教育背景", "个人主⻚", "个人主页", "简历", "项目", "实习", "工作经历")):
            return "同学"
        return text[:20]

    def _sanitize_target_roles(self, values: list[str] | None) -> list[str]:
        from .target_role_normalize import REJECT_MARKERS

        result: list[str] = []
        for item in values or []:
            text = str(item).strip()
            if not text:
                continue
            if len(text) > 50:
                continue
            if any(marker in text for marker in REJECT_MARKERS):
                continue
            if text not in result:
                result.append(text)
        return result[:5]

    def _merge_list(self, existing: Any, incoming: list[str] | None) -> list[str]:
        result = []
        for item in [*(existing or []), *(incoming or [])]:
            text = str(item).strip()
            if text and text not in result:
                result.append(text)
        return result[:20]


_store: BackendStore | None = None
_store_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_backend_store() -> BackendStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = BackendStore()
    return _store
