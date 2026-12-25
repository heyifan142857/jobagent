from __future__ import annotations

import json
import logging
import sqlite3
import threading
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from .config import get_settings

logger = logging.getLogger(__name__)


class ProfileConflict(RuntimeError):
    pass


class ConversationConflict(RuntimeError):
    def __init__(self):
        super().__init__("会话已变更或被删除，请刷新后重试。")


class BackendStore:
    def __init__(self) -> None:
        settings = get_settings()
        self.db_path = Path(settings.log_dir).resolve().parent / "jobagent-python.db"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.RLock()
        self._chat_transaction = threading.local()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("pragma busy_timeout = 5000")
        return connection

    def _chat_connection(self):
        # The synchronous save path must never yield while this connection is bound.
        current = getattr(self._chat_transaction, "connection", None)
        return nullcontext(current) if current is not None else self._connect()

    @contextmanager
    def chat_transaction(self, session_id: int | None, revision: int | None):
        """Serialize the short commit only, never the model or tool calls."""
        with self._write_lock, self._connect() as db:
            db.execute("begin immediate")
            if session_id is not None:
                changed = db.execute(
                    "update conversation_session set chat_revision = chat_revision + 1 "
                    "where id = ? and chat_revision = ?",
                    (session_id, revision),
                )
                if changed.rowcount != 1:
                    raise ConversationConflict()
            self._chat_transaction.connection = db
            try:
                yield db
            finally:
                del self._chat_transaction.connection

    def update_chat_context(self, session_id: int, payload: dict[str, Any]) -> None:
        """Preserve interview state written by the interview service during this turn."""
        with self._chat_connection() as db:
            row = db.execute("select context_json from conversation_session where id = ?", (session_id,)).fetchone()
            if not row:
                raise ConversationConflict()
            current = json.loads(row["context_json"])
            if "interview_state" in current:
                payload["interview_state"] = current["interview_state"]
            key = "interview_opening_question_history"
            if current.get(key):
                payload[key] = list(dict.fromkeys([*(payload.get(key) or []), *current[key]]))[-12:]
            self.update_conversation(session_id, payload)

    def claim_confirmation(self, session_id: int, revision: int, tool: str, token: str) -> None:
        """Consume a specific confirmation durably before invoking a side-effecting tool."""
        with self.chat_transaction(session_id, revision) as db:
            row = db.execute("select context_json from conversation_session where id = ?", (session_id,)).fetchone()
            payload = json.loads(row["context_json"])
            pending = payload.get("pending_tool_confirmation") or {}
            if not token or pending.get("confirmationId") != token or pending.get("tool") != tool:
                raise ConversationConflict()
            payload["pending_tool_confirmation"] = None
            db.execute("update conversation_session set context_json = ? where id = ?",
                       (json.dumps(payload, ensure_ascii=False), session_id))

    def _init_schema(self) -> None:
        with self._write_lock, self._connect() as connection:
            connection.executescript(
                """
                create table if not exists candidate_profile (
                    id integer primary key autoincrement,
                    payload_json text not null,
                    created_at text default current_timestamp,
                    updated_at text default current_timestamp
                );

                create table if not exists resume_asset (
                    id integer primary key autoincrement,
                    candidate_profile_id integer,
                    session_id integer,
                    target_job_id text,
                    title text,
                    target_role text,
                    source_type text,
                    file_name text,
                    original_content text,
                    structured_content text,
                    rendered_markdown text,
                    is_default integer not null default 0,
                    archived_at text,
                    deleted_at text,
                    created_at text default current_timestamp,
                    updated_at text default current_timestamp
                );

                create table if not exists match_report (
                    id integer primary key autoincrement,
                    candidate_profile_id integer,
                    job_posting_id text,
                    score integer,
                    summary text,
                    strengths_json text,
                    gap_analysis_json text,
                    trace_json text,
                    created_at text default current_timestamp
                );

                create table if not exists interview_session (
                    id integer primary key autoincrement,
                    candidate_profile_id integer,
                    conversation_session_id integer,
                    resume_asset_id integer,
                    job_posting_id text,
                    title text,
                    status text,
                    plan_summary text,
                    current_question text,
                    overall_score integer,
                    resume_text text,
                    candidate_json text,
                    reflection_json text,
                    archived_at text,
                    deleted_at text,
                    tags_json text,
                    metadata_json text,
                    created_at text default current_timestamp,
                    updated_at text default current_timestamp
                );

                create table if not exists interview_turn (
                    id integer primary key autoincrement,
                    session_id integer not null,
                    turn_index integer not null,
                    speaker text not null,
                    content text not null,
                    score integer,
                    feedback text,
                    evaluation_json text,
                    duration_ms integer,
                    created_at text default current_timestamp
                );

                create table if not exists conversation_session (
                    id integer primary key autoincrement,
                    candidate_profile_id integer,
                    title text,
                    summary text,
                    context_json text not null,
                    archived_at text,
                    pinned_at text,
                    stage text,
                    tags_json text,
                    title_manually_set integer not null default 0,
                    created_at text default current_timestamp,
                    updated_at text default current_timestamp
                );

                create table if not exists user_portrait (
                    id integer primary key autoincrement,
                    candidate_profile_id integer,
                    session_id integer,
                    summary text,
                    skills_json text,
                    strengths_json text,
                    weak_points_json text,
                    target_roles_json text,
                    updated_at text default current_timestamp
                );

                create table if not exists memory_history_boundary (
                    user_id text primary key,
                    conversation_id integer not null,
                    interview_id integer not null
                );

                create table if not exists memory_note (
                    id integer primary key autoincrement,
                    user_id text not null,
                    content text not null,
                    expires_at integer,
                    updated_at integer not null
                );
                create index if not exists memory_note_owner on memory_note(user_id, expires_at);

                create table if not exists user_profile (
                    id integer primary key autoincrement,
                    user_id text not null unique,
                    profile_json text not null,
                    created_at text default current_timestamp,
                    updated_at text default current_timestamp
                );

                create table if not exists user_profile_event (
                    id integer primary key autoincrement,
                    event_id text not null unique,
                    user_id text not null,
                    session_id integer,
                    tool_call_id text,
                    operation text not null,
                    path text,
                    old_value_json text,
                    new_value_json text,
                    reason text,
                    evidence_json text,
                    confidence real,
                    created_at text default current_timestamp
                );

                create table if not exists tool_call_log (
                    id integer primary key autoincrement,
                    session_id integer,
                    user_id text not null default 'default-user',
                    tool_name text not null,
                    arguments_json text,
                    result_json text,
                    success integer not null,
                    error text,
                    duration_ms integer,
                    created_at text default current_timestamp
                );

                create table if not exists agent_tool_config (
                    user_id text not null default 'default-user',
                    tool_name text not null,
                    enabled integer not null default 1,
                    updated_at text default current_timestamp,
                    primary key(user_id, tool_name)
                );

                create table if not exists user_memory_config (
                    user_id text not null default 'default-user',
                    config_key text not null,
                    enabled integer not null default 1,
                    updated_at text default current_timestamp,
                    primary key(user_id, config_key)
                );

                create table if not exists pending_profile_update (
                    id integer primary key autoincrement,
                    user_id text not null default 'default-user',
                    session_id integer,
                    source_type text not null,
                    operation text not null,
                    path text not null,
                    old_value_json text,
                    new_value_json text,
                    reason text,
                    evidence_json text,
                    confidence real,
                    status text not null default 'pending',
                    decided_at text,
                    created_at text default current_timestamp,
                    updated_at text default current_timestamp
                );

                create table if not exists rag_collection_config (
                    user_id text not null default 'default-user',
                    collection_name text not null,
                    enabled integer not null default 1,
                    updated_at text default current_timestamp,
                    primary key(user_id, collection_name)
                );

                create table if not exists rag_import_task (
                    task_id text primary key,
                    collection_name text not null,
                    source_type text not null,
                    status text not null,
                    total_items integer not null default 0,
                    processed_items integer not null default 0,
                    document_count integer not null default 0,
                    chunk_count integer not null default 0,
                    error text,
                    created_at text default current_timestamp,
                    updated_at text default current_timestamp
                );
                """
            )
            # Recheck migrations under SQLite's writer lock when workers start together.
            if not connection.in_transaction:
                connection.execute("begin immediate")
            self._ensure_column(connection, "resume_asset", "session_id", "integer")
            self._ensure_column(connection, "resume_asset", "title", "text")
            self._ensure_column(connection, "resume_asset", "target_role", "text")
            self._ensure_column(connection, "resume_asset", "is_default", "integer not null default 0")
            self._ensure_column(connection, "resume_asset", "archived_at", "text")
            self._ensure_column(connection, "resume_asset", "deleted_at", "text")
            self._ensure_column(connection, "resume_asset", "updated_at", "text")
            self._ensure_column(connection, "interview_session", "conversation_session_id", "integer")
            self._ensure_column(connection, "interview_session", "resume_asset_id", "integer")
            self._ensure_column(connection, "interview_session", "title", "text")
            self._ensure_column(connection, "interview_session", "archived_at", "text")
            self._ensure_column(connection, "interview_session", "deleted_at", "text")
            self._ensure_column(connection, "interview_session", "tags_json", "text")
            self._ensure_column(connection, "interview_session", "metadata_json", "text")
            self._ensure_column(connection, "interview_turn", "evaluation_json", "text")
            self._ensure_column(connection, "interview_turn", "duration_ms", "integer")
            self._ensure_column(connection, "match_report", "job_snapshot_json", "text")
            self._ensure_column(connection, "conversation_session", "chat_revision", "integer not null default 0")
            self._ensure_column(connection, "conversation_session", "archived_at", "text")
            self._ensure_column(connection, "conversation_session", "pinned_at", "text")
            self._ensure_column(connection, "conversation_session", "stage", "text")
            self._ensure_column(connection, "conversation_session", "tags_json", "text")
            self._ensure_column(connection, "conversation_session", "title_manually_set", "integer not null default 0")
            self._ensure_column(connection, "pending_profile_update", "session_id", "integer")
            self._ensure_column(connection, "pending_profile_update", "source_type", "text")
            self._ensure_column(connection, "pending_profile_update", "operation", "text")
            self._ensure_column(connection, "pending_profile_update", "path", "text")
            self._ensure_column(connection, "pending_profile_update", "status", "text not null default 'pending'")
            self._ensure_column(connection, "pending_profile_update", "decided_at", "text")
            connection.execute(
                """
                update rag_import_task
                set status = 'failed',
                    error = coalesce(error, 'Import task was interrupted by service restart.'),
                    updated_at = current_timestamp
                where status in ('queued', 'running')
                """
            )

    def get_agent_tool_config(self, *, user_id: str = "default-user") -> dict[str, bool]:
        with self._connect() as connection:
            rows = connection.execute(
                "select tool_name, enabled from agent_tool_config where user_id = ?",
                (user_id,),
            ).fetchall()
        return {str(row["tool_name"]): bool(row["enabled"]) for row in rows}

    def set_agent_tool_enabled(self, *, tool_name: str, enabled: bool, user_id: str = "default-user") -> None:
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                insert into agent_tool_config(user_id, tool_name, enabled, updated_at)
                values (?, ?, ?, current_timestamp)
                on conflict(user_id, tool_name) do update set
                    enabled = excluded.enabled,
                    updated_at = current_timestamp
                """,
                (user_id, tool_name, 1 if enabled else 0),
            )

    def get_memory_config(self, *, user_id: str = "default-user") -> dict[str, bool]:
        with self._connect() as connection:
            rows = connection.execute(
                "select config_key, enabled from user_memory_config where user_id = ?",
                (user_id,),
            ).fetchall()
        return {str(row["config_key"]): bool(row["enabled"]) for row in rows}

    def set_memory_config_enabled(self, *, config_key: str, enabled: bool, user_id: str = "default-user") -> None:
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                insert into user_memory_config(user_id, config_key, enabled, updated_at)
                values (?, ?, ?, current_timestamp)
                on conflict(user_id, config_key) do update set
                    enabled = excluded.enabled,
                    updated_at = current_timestamp
                """,
                (user_id, config_key, 1 if enabled else 0),
            )

    def get_rag_collection_config(self, *, user_id: str = "default-user") -> dict[str, bool]:
        with self._connect() as connection:
            rows = connection.execute(
                "select collection_name, enabled from rag_collection_config where user_id = ?",
                (user_id,),
            ).fetchall()
        return {str(row["collection_name"]): bool(row["enabled"]) for row in rows}

    def set_rag_collection_enabled(
        self,
        *,
        collection_name: str,
        enabled: bool,
        user_id: str = "default-user",
    ) -> None:
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                insert into rag_collection_config(user_id, collection_name, enabled, updated_at)
                values (?, ?, ?, current_timestamp)
                on conflict(user_id, collection_name) do update set
                    enabled = excluded.enabled,
                    updated_at = current_timestamp
                """,
                (user_id, collection_name, 1 if enabled else 0),
            )

    def delete_rag_collection_config(
        self,
        *,
        collection_name: str,
        user_id: str = "default-user",
    ) -> None:
        with self._write_lock, self._connect() as connection:
            connection.execute(
                "delete from rag_collection_config where user_id = ? and collection_name = ?",
                (user_id, collection_name),
            )

    def create_rag_import_task(
        self,
        *,
        task_id: str,
        collection_name: str,
        source_type: str,
        total_items: int,
    ) -> dict[str, Any]:
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                insert into rag_import_task(
                    task_id, collection_name, source_type, status, total_items,
                    processed_items, document_count, chunk_count, updated_at
                ) values (?, ?, ?, 'queued', ?, 0, 0, 0, current_timestamp)
                """,
                (task_id, collection_name, source_type, max(0, int(total_items))),
            )
        task = self.get_rag_import_task(task_id)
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
    ) -> dict[str, Any] | None:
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
        with self._write_lock, self._connect() as connection:
            connection.execute(
                f"update rag_import_task set {', '.join(updates)} where task_id = ?",
                tuple(params),
            )
        return self.get_rag_import_task(task_id)

    def get_rag_import_task(self, task_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "select * from rag_import_task where task_id = ?",
                (task_id,),
            ).fetchone()
        return self._rag_import_task_row_to_dict(row) if row else None

    def list_rag_import_tasks(self, *, limit: int = 10) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                select * from rag_import_task
                order by datetime(created_at) desc, rowid desc
                limit ?
                """,
                (max(1, min(50, int(limit))),),
            ).fetchall()
        return [self._rag_import_task_row_to_dict(row) for row in rows]

    def _rag_import_task_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "taskId": row["task_id"],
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

    def _ensure_column(self, connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        columns = {row["name"] for row in connection.execute(f"pragma table_info({table})").fetchall()}
        if column not in columns:
            connection.execute(f"alter table {table} add column {column} {definition}")

    def save_candidate(self, payload: dict[str, Any] | None) -> int | None:
        if not payload:
            return None
        with self._write_lock, self._connect() as connection:
            cursor = connection.execute(
                "insert into candidate_profile(payload_json) values (?)",
                (json.dumps(payload, ensure_ascii=False),),
            )
            return int(cursor.lastrowid)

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
    ) -> int:
        with self._write_lock, self._connect() as connection:
            if is_default and candidate_id is not None:
                connection.execute(
                    "update resume_asset set is_default = 0, updated_at = current_timestamp where candidate_profile_id = ?",
                    (candidate_id,),
                )
            cursor = connection.execute(
                """
                insert into resume_asset(
                    candidate_profile_id, session_id, target_job_id, title, target_role,
                    source_type, file_name, original_content, structured_content,
                    rendered_markdown, is_default, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, current_timestamp)
                """,
                (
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
                    1 if is_default else 0,
                ),
            )
            return int(cursor.lastrowid)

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
    ) -> None:
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                insert into match_report(
                    candidate_profile_id, job_posting_id, score, summary,
                    strengths_json, gap_analysis_json, trace_json, job_snapshot_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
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

    def recent_matches(self, limit: int = 10) -> list[sqlite3.Row]:
        with self._connect() as connection:
            return list(
                connection.execute(
                    "select * from match_report order by created_at desc, id desc limit ?",
                    (limit,),
                )
            )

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
        """Persist one Agent tool invocation for trace / debugging / audit."""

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
            with self._write_lock, self._connect() as connection:
                connection.execute(
                    """
                    insert into tool_call_log(
                        session_id, user_id, tool_name, arguments_json, result_json,
                        success, error, duration_ms
                    ) values (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        user_id,
                        tool_name,
                        dumps_trunc(arguments or {}),
                        dumps_trunc(result),
                        1 if success else 0,
                        error,
                        duration_ms,
                    ),
                )
        except Exception:
            logger.exception("backend_store.append_tool_call failed tool=%s", tool_name)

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
    ) -> int:
        with self._write_lock, self._connect() as connection:
            cursor = connection.execute(
                """
                insert into interview_session(
                    candidate_profile_id, conversation_session_id, resume_asset_id, job_posting_id, title, status, plan_summary,
                    current_question, overall_score, resume_text, candidate_json,
                    reflection_json, tags_json, metadata_json
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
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
            )
            session_id = int(cursor.lastrowid)
            self._replace_turns(connection, session_id, turns)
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
    ) -> None:
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                update interview_session
                set status = ?, plan_summary = ?, current_question = ?,
                    overall_score = ?, reflection_json = ?, updated_at = current_timestamp
                where id = ?
                """,
                (
                    status,
                    plan_summary,
                    current_question,
                    overall_score,
                    json.dumps(reflection, ensure_ascii=False) if reflection is not None else None,
                    session_id,
                ),
            )
            self._replace_turns(connection, session_id, turns)

    def _replace_turns(self, connection: sqlite3.Connection, session_id: int, turns: list[dict[str, Any]]) -> None:
        connection.execute("delete from interview_turn where session_id = ?", (session_id,))
        for index, turn in enumerate(turns):
            connection.execute(
                """
                insert into interview_turn(session_id, turn_index, speaker, content, score, feedback, evaluation_json, duration_ms)
                values (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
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

    def get_interview_session(self, session_id: int) -> sqlite3.Row | None:
        with self._connect() as connection:
            return connection.execute("select * from interview_session where id = ?", (session_id,)).fetchone()

    def find_in_progress_interview_for_conversation(self, conversation_session_id: int) -> int | None:
        """Latest backend interview_session.id tied to this chat and still in progress (for reply routing)."""
        with self._connect() as connection:
            row = connection.execute(
                """
                select id from interview_session
                where conversation_session_id = ? and status = 'in_progress'
                order by id desc limit 1
                """,
                (conversation_session_id,),
            ).fetchone()
        return int(row["id"]) if row else None

    def find_active_chat_quick_interview_for_conversation(self, conversation_session_id: int) -> int | None:
        """Latest in-progress interview owned by the chat quick flow for this conversation."""
        with self._connect() as connection:
            rows = connection.execute(
                """
                select id, metadata_json from interview_session
                where conversation_session_id = ? and status = 'in_progress'
                order by id desc
                """,
                (conversation_session_id,),
            ).fetchall()
        for row in rows:
            try:
                metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            except (json.JSONDecodeError, TypeError):
                metadata = {}
            if metadata.get("deliveryMode") == "chat_quick":
                return int(row["id"])
        return None

    def find_interview_by_launch_id(self, launch_id: str) -> int | None:
        """Find an interview created from the same frontend launch request."""
        if not launch_id:
            return None
        with self._connect() as connection:
            rows = connection.execute(
                """
                select id, metadata_json from interview_session
                where deleted_at is null
                order by id desc
                """
            ).fetchall()
        for row in rows:
            try:
                metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            except (json.JSONDecodeError, TypeError):
                metadata = {}
            if metadata.get("launchId") == launch_id:
                return int(row["id"])
        return None

    def mark_interview_session_abandoned(self, session_id: int) -> None:
        """End a stale in-chat interview so a new start_interview can bind; excluded from in_progress recovery."""
        with self._write_lock, self._connect() as connection:
            connection.execute(
                """
                update interview_session
                set status = 'abandoned', current_question = NULL, updated_at = current_timestamp
                where id = ? and status = 'in_progress'
                """,
                (session_id,),
            )

    def get_interview_turns(self, session_id: int) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "select speaker, content, score, feedback, evaluation_json, duration_ms from interview_turn where session_id = ? order by turn_index asc",
                (session_id,),
            ).fetchall()
        return [
            {
                "speaker": row["speaker"],
                "content": row["content"],
                "score": row["score"],
                "feedback": row["feedback"],
                "evaluation": json.loads(row["evaluation_json"]) if row["evaluation_json"] else None,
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
    ) -> list[dict[str, Any]]:
        filters = ["deleted_at is null"]
        params: list[Any] = []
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
        with self._connect() as connection:
            rows = connection.execute(query, tuple(params)).fetchall()
        return [self._interview_session_row_to_dict(row, include_turns=False) for row in rows]

    def update_interview_session_metadata(
        self,
        session_id: int,
        metadata: dict[str, Any],
    ) -> bool:
        with self._write_lock, self._connect() as connection:
            cursor = connection.execute(
                "update interview_session set metadata_json = ?, updated_at = current_timestamp where id = ?",
                (json.dumps(metadata, ensure_ascii=False), session_id),
            )
            return cursor.rowcount > 0

    def update_interview_metadata(
        self,
        session_id: int,
        *,
        title: str | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        with self._write_lock, self._connect() as connection:
            row = connection.execute("select title, tags_json from interview_session where id = ? and deleted_at is null", (session_id,)).fetchone()
            if row is None:
                return False
            next_title = title if title is not None else row["title"]
            next_tags_json = json.dumps(tags, ensure_ascii=False) if tags is not None else row["tags_json"]
            cursor = connection.execute(
                """
                update interview_session
                set title = ?, tags_json = ?, updated_at = current_timestamp
                where id = ? and deleted_at is null
                """,
                (next_title, next_tags_json, session_id),
            )
            return cursor.rowcount > 0

    def archive_interview_session(self, session_id: int, *, archived: bool = True) -> bool:
        with self._write_lock, self._connect() as connection:
            cursor = connection.execute(
                """
                update interview_session
                set archived_at = ?, updated_at = current_timestamp
                where id = ? and deleted_at is null
                """,
                (_now() if archived else None, session_id),
            )
            return cursor.rowcount > 0

    def count_candidates(self) -> int:
        with self._connect() as connection:
            return int(connection.execute("select count(*) from candidate_profile").fetchone()[0])

    def count_interview_sessions(self) -> int:
        with self._connect() as connection:
            return int(connection.execute("select count(*) from interview_session").fetchone()[0])

    def get_resume_asset(self, asset_id: int, *, include_deleted: bool = False) -> dict[str, Any] | None:
        where = "id = ?" if include_deleted else "id = ? and deleted_at is null"
        with self._connect() as connection:
            row = connection.execute(f"select * from resume_asset where {where}", (asset_id,)).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def get_default_resume_asset(self, candidate_id: int | None) -> dict[str, Any] | None:
        if candidate_id is None:
            return None
        with self._connect() as connection:
            row = connection.execute(
                """
                select * from resume_asset
                where candidate_profile_id = ?
                  and is_default = 1
                  and archived_at is null
                  and deleted_at is null
                order by updated_at desc, id desc
                limit 1
                """,
                (candidate_id,),
            ).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def get_default_or_latest_resume_asset(self, candidate_id: int | None = None) -> dict[str, Any] | None:
        if candidate_id is not None:
            default_asset = self.get_default_resume_asset(candidate_id)
            if default_asset is not None:
                return default_asset
            return self.get_latest_resume_asset(candidate_id)
        with self._connect() as connection:
            row = connection.execute(
                """
                select * from resume_asset
                where is_default = 1 and archived_at is null and deleted_at is null
                order by updated_at desc, id desc
                limit 1
                """
            ).fetchone()
        if row is not None:
            return self._resume_asset_row_to_dict(row)
        return self.get_latest_resume_asset(None)

    def get_latest_resume_asset(self, candidate_id: int | None = None, *, include_archived: bool = False) -> dict[str, Any] | None:
        filters = ["deleted_at is null"]
        params: list[Any] = []
        if candidate_id is not None:
            filters.append("candidate_profile_id = ?")
            params.append(candidate_id)
        if not include_archived:
            filters.append("archived_at is null")
        query = f"select * from resume_asset where {' and '.join(filters)} order by created_at desc, id desc limit 1"
        with self._connect() as connection:
            row = connection.execute(query, tuple(params)).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def get_latest_resume_asset_for_session(self, session_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                select * from resume_asset
                where session_id = ?
                  and deleted_at is null
                order by created_at desc, id desc
                limit 1
                """,
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return self._resume_asset_row_to_dict(row)

    def list_resume_assets(self, candidate_id: int | None = None, limit: int = 10, *, include_archived: bool = False) -> list[dict[str, Any]]:
        filters = ["deleted_at is null"]
        params: list[Any] = []
        if candidate_id is not None:
            filters.append("candidate_profile_id = ?")
            params.append(candidate_id)
        if not include_archived:
            filters.append("archived_at is null")
        query = f"select * from resume_asset where {' and '.join(filters)} order by created_at desc, id desc limit ?"
        params.append(limit)
        with self._connect() as connection:
            rows = connection.execute(query, tuple(params)).fetchall()
        return [self._resume_asset_row_to_dict(row) for row in rows]

    def soft_delete_all_resume_assets(self) -> int:
        """Mark all non-deleted resume assets deleted and unset defaults; return affected count."""
        with self._write_lock, self._chat_connection() as connection:
            cursor = connection.execute(
                "update resume_asset set is_default = 0, deleted_at = current_timestamp, "
                "updated_at = current_timestamp where deleted_at is null"
            )
            return int(cursor.rowcount)

    def update_resume_asset_metadata(
        self,
        asset_id: int,
        *,
        title: str | None = None,
        target_role: str | None = None,
        markdown: str | None = None,
    ) -> bool:
        with self._write_lock, self._connect() as connection:
            row = connection.execute("select title, target_role, rendered_markdown from resume_asset where id = ? and deleted_at is null", (asset_id,)).fetchone()
            if row is None:
                return False
            next_title = title if title is not None else row["title"]
            next_target_role = target_role if target_role is not None else row["target_role"]
            next_markdown = markdown if markdown is not None else row["rendered_markdown"]
            cursor = connection.execute(
                """
                update resume_asset
                set title = ?, target_role = ?, rendered_markdown = ?, updated_at = current_timestamp
                where id = ? and deleted_at is null
                """,
                (next_title, next_target_role, next_markdown, asset_id),
            )
            return cursor.rowcount > 0

    def set_default_resume_asset(self, asset_id: int) -> bool:
        with self._write_lock, self._connect() as connection:
            row = connection.execute("select candidate_profile_id from resume_asset where id = ? and deleted_at is null", (asset_id,)).fetchone()
            if row is None:
                return False
            candidate_id = row["candidate_profile_id"]
            if candidate_id is not None:
                connection.execute(
                    "update resume_asset set is_default = 0, updated_at = current_timestamp where candidate_profile_id = ?",
                    (candidate_id,),
                )
            cursor = connection.execute(
                """
                update resume_asset
                set is_default = 1, archived_at = null, updated_at = current_timestamp
                where id = ? and deleted_at is null
                """,
                (asset_id,),
            )
            return cursor.rowcount > 0

    def archive_resume_asset(self, asset_id: int, *, archived: bool = True) -> bool:
        with self._write_lock, self._connect() as connection:
            cursor = connection.execute(
                """
                update resume_asset
                set archived_at = ?,
                    is_default = case when ? is not null then 0 else is_default end,
                    updated_at = current_timestamp
                where id = ? and deleted_at is null
                """,
                (_now() if archived else None, _now() if archived else None, asset_id),
            )
            return cursor.rowcount > 0

    def create_conversation(self, context: dict[str, Any], candidate_id: int | None = None, title: str | None = None) -> int:
        context_payload = dict(context)
        summary = self._conversation_summary(context_payload)
        with self._write_lock, self._chat_connection() as connection:
            cursor = connection.execute(
                """
                insert into conversation_session(candidate_profile_id, title, summary, context_json)
                values (?, ?, ?, ?)
                """,
                (
                    candidate_id,
                    title or self._conversation_title(context_payload),
                    summary,
                    json.dumps(context_payload, ensure_ascii=False),
                ),
            )
            session_id = int(cursor.lastrowid)
            if context_payload.get("session_id") is None:
                context_payload["session_id"] = session_id
                connection.execute(
                    "update conversation_session set context_json = ? where id = ?",
                    (json.dumps(context_payload, ensure_ascii=False), session_id),
                )
            return session_id

    def update_conversation(self, session_id: int, context: dict[str, Any], candidate_id: int | None = None) -> None:
        with self._write_lock, self._chat_connection() as connection:
            connection.execute(
                """
                update conversation_session
                set candidate_profile_id = coalesce(?, candidate_profile_id),
                    title = case when title_manually_set = 1 then title else ? end,
                    summary = ?, context_json = ?, updated_at = current_timestamp
                where id = ?
                """,
                (
                    candidate_id,
                    self._conversation_title(context),
                    self._conversation_summary(context),
                    json.dumps(context, ensure_ascii=False),
                    session_id,
                ),
            )

    def update_conversation_context_flags(
        self,
        session_id: int,
        *,
        memory_sharing_enabled: bool | None = None,
        profile_write_enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        with self._write_lock, self._connect() as connection:
            connection.execute("begin immediate")
            row = connection.execute(
                "select context_json from conversation_session where id = ? and archived_at is null",
                (session_id,),
            ).fetchone()
            if row is None:
                return None
            context = json.loads(row["context_json"])
            if memory_sharing_enabled is not None:
                context["memory_sharing_enabled"] = bool(memory_sharing_enabled)
            if profile_write_enabled is not None:
                context["profile_write_enabled"] = bool(profile_write_enabled)
            connection.execute(
                """
                update conversation_session
                set context_json = ?, chat_revision = chat_revision + 1, updated_at = current_timestamp
                where id = ?
                """,
                (json.dumps(context, ensure_ascii=False), session_id),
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
    ) -> bool:
        with self._write_lock, self._connect() as connection:
            row = connection.execute(
                "select title, pinned_at, stage, tags_json from conversation_session where id = ? and archived_at is null",
                (session_id,),
            ).fetchone()
            if row is None:
                return False
            next_title = title.strip() if title is not None else row["title"]
            if not next_title:
                next_title = row["title"] or f"Session {session_id}"
            if pinned is None:
                next_pinned_at = row["pinned_at"]
            else:
                next_pinned_at = _now() if pinned else None
            next_stage = stage.strip() if stage is not None else row["stage"]
            next_tags_json = json.dumps(tags, ensure_ascii=False) if tags is not None else row["tags_json"]
            connection.execute(
                """
                update conversation_session
                set title = ?,
                    pinned_at = ?,
                    stage = ?,
                    tags_json = ?,
                    title_manually_set = case when ? is not null then 1 else title_manually_set end,
                    updated_at = current_timestamp
                where id = ?
                """,
                (next_title, next_pinned_at, next_stage, next_tags_json, title, session_id),
            )
            return True

    def get_conversation(self, session_id: int) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("select * from conversation_session where id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "candidateId": row["candidate_profile_id"],
            "title": row["title"],
            "summary": row["summary"],
            "context": json.loads(row["context_json"]),
            "chatRevision": row["chat_revision"],
            "archivedAt": row["archived_at"],
            "pinnedAt": row["pinned_at"],
            "stage": row["stage"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def archive_conversation(self, session_id: int, *, archived: bool = True) -> bool:
        with self._write_lock, self._connect() as connection:
            cursor = connection.execute(
                """
                update conversation_session
                set archived_at = ?,
                    pinned_at = case when ? is not null then null else pinned_at end,
                    updated_at = current_timestamp
                where id = ?
                """,
                (_now() if archived else None, _now() if archived else None, session_id),
            )
            return cursor.rowcount > 0

    def delete_conversation(self, session_id: int) -> bool:
        if session_id is None:
            raise ValueError("A session ID is required for single deletion")
        return self._delete_conversations(session_id) > 0

    def delete_all_conversations(self) -> int:
        """Clear the single-user workspace, including archived conversations."""
        return self._delete_conversations(None)

    def _delete_conversations(self, session_id: int | None) -> int:
        if session_id is None:
            predicate = "in (select id from conversation_session)"
            params = ()
        else:
            predicate = "= ?"
            params = (session_id,)
        with self._write_lock, self._connect() as connection:
            connection.execute(f"delete from user_portrait where session_id {predicate}", params)
            connection.execute(
                f"update resume_asset set session_id = null, updated_at = current_timestamp where session_id {predicate}",
                params,
            )
            connection.execute(
                f"""
                update interview_session
                set conversation_session_id = null,
                    status = case when status = 'in_progress' then 'abandoned' else status end,
                    updated_at = current_timestamp
                where conversation_session_id {predicate}
                """,
                params,
            )
            return connection.execute(f"delete from conversation_session where id {predicate}", params).rowcount

    def list_conversations(self, limit: int = 20, *, include_archived: bool = False) -> list[dict[str, Any]]:
        where = "" if include_archived else "where archived_at is null"
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                select id, candidate_profile_id, title, summary, archived_at, pinned_at, stage, tags_json, created_at, updated_at
                from conversation_session
                {where}
                order by pinned_at is not null desc, pinned_at desc, updated_at desc, id desc
                limit ?
                """,
                (limit,),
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
                "tags": json.loads(row["tags_json"] or "[]"),
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }
            for row in rows
        ]

    def read_portrait(self, candidate_id: int | None = None, session_id: int | None = None) -> dict[str, Any]:
        clause = "candidate_profile_id = ?" if candidate_id is not None else "session_id = ?"
        value = candidate_id if candidate_id is not None else session_id
        if value is None:
            return self._empty_portrait(candidate_id, session_id)
        with self._chat_connection() as connection:
            row = connection.execute(
                f"select * from user_portrait where {clause} order by updated_at desc, id desc limit 1",
                (value,),
            ).fetchone()
        if row is None:
            return self._empty_portrait(candidate_id, session_id)
        return {
            "candidateId": row["candidate_profile_id"],
            "sessionId": row["session_id"],
            "summary": row["summary"] or "",
            "skills": json.loads(row["skills_json"] or "[]"),
            "strengths": json.loads(row["strengths_json"] or "[]"),
            "weakPoints": json.loads(row["weak_points_json"] or "[]"),
            "targetRoles": json.loads(row["target_roles_json"] or "[]"),
        }

    def load_memory_snapshot(self, session_id: int | None = None, candidate_id: int | None = None, user_id: str = "default-user") -> dict[str, Any]:
        from .profile_identity import resolve_profile_user_id

        conversation = self.get_conversation(session_id) if session_id is not None else None
        effective_candidate_id = candidate_id
        if effective_candidate_id is None and conversation is not None:
            effective_candidate_id = conversation.get("candidateId")
        ctx = conversation.get("context") if isinstance(conversation, dict) else None
        latest_asset = self._select_resume_asset_for_memory(conversation, session_id, effective_candidate_id)
        candidate_from_ctx = (ctx or {}).get("candidate") if isinstance(ctx, dict) else None
        resolved_user_id = resolve_profile_user_id(
            explicit_user_id=user_id,
            context=ctx,
            candidate=candidate_from_ctx if isinstance(candidate_from_ctx, dict) else None,
            extracted_text=(latest_asset or {}).get("renderedMarkdown") if latest_asset else None,
            structured=(latest_asset or {}).get("structuredContent") if latest_asset else None,
        )
        profile = self.read_user_profile(resolved_user_id)
        portrait = self.read_portrait(candidate_id=effective_candidate_id, session_id=session_id)
        config = self.get_memory_config(user_id=user_id)
        memory_enabled = bool(config.get("shared_memory", True))
        profile_write_enabled = bool(config.get("profile_write", True))
        if conversation and isinstance(conversation.get("context"), dict):
            memory_enabled = bool(conversation["context"].get("memory_sharing_enabled", memory_enabled))
            profile_write_enabled = bool(conversation["context"].get("profile_write_enabled", profile_write_enabled))
        if not memory_enabled:
            profile = self._sanitize_profile(self._default_user_profile(user_id))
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
            "memoryEnabled": memory_enabled,
            "profileWriteEnabled": profile_write_enabled,
        }

    def _select_resume_asset_for_memory(
        self,
        conversation: dict[str, Any] | None,
        session_id: int | None,
        candidate_id: int | None,
    ) -> dict[str, Any] | None:
        from .domain.resume.binding import get_resume_binding_mode

        context = conversation.get("context") if conversation else None
        mode = get_resume_binding_mode(context)
        if mode == "none":
            return None

        if mode == "manual":
            active_asset_id = self._context_resume_asset_id(context)
            if active_asset_id is not None:
                asset = self.get_resume_asset(active_asset_id)
                if asset is not None:
                    return asset
            if session_id is not None:
                asset = self.get_latest_resume_asset_for_session(session_id)
                if asset is not None:
                    return asset

        default_asset = self.get_default_or_latest_resume_asset(candidate_id)
        if default_asset is not None:
            return default_asset
        if session_id is not None:
            return self.get_latest_resume_asset_for_session(session_id)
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

    def read_memory_bundle(self, session_id: int | None = None, candidate_id: int | None = None, user_id: str = "default-user") -> dict[str, Any]:
        return self.load_memory_snapshot(session_id=session_id, candidate_id=candidate_id, user_id=user_id)

    def is_memory_enabled(self, *, user_id: str = "default-user") -> bool:
        config = self.get_memory_config(user_id=user_id)
        return config.get("shared_memory", True)

    def is_profile_write_enabled(self, *, user_id: str = "default-user") -> bool:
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
        with self._chat_connection() as db:
            rows = db.execute(
                """select id, content, expires_at as expiresAt, updated_at as updatedAt
                   from memory_note where user_id = ? and
                   (expires_at is null or expires_at > cast(strftime('%s','now') as integer))
                   order by updated_at desc, id desc""", (user_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def change_memory_note(self, user_id: str, note_id: int | None, content: str | None,
                           expires_at: int | None) -> None:
        now = int(datetime.now(timezone.utc).timestamp())
        with self._write_lock, self._connect() as db:
            db.execute("delete from memory_note where user_id=? and expires_at<=?", (user_id, now))
            if note_id is None and content:
                db.execute("insert into memory_note(user_id,content,expires_at,updated_at) values(?,?,?,?)",
                           (user_id, content, expires_at, now))
                return
            if content is None:
                changed = db.execute("delete from memory_note where id=? and user_id=?", (note_id, user_id))
            else:
                changed = db.execute(
                    "update memory_note set content=?, expires_at=?, updated_at=? where id=? and user_id=?",
                    (content, expires_at, now, note_id, user_id),
                )
            if not changed.rowcount:
                raise ProfileConflict("记忆已失效，请刷新后重试")

    def history_boundary(self, user_id: str) -> tuple[int, int]:
        with self._chat_connection() as db:
            row = db.execute(
                "select conversation_id, interview_id from memory_history_boundary where user_id=?",
                (user_id,),
            ).fetchone()
        return (row[0], row[1]) if row else (0, 0)

    def clear_long_term_memory(self, user_id: str) -> None:
        """Keep original chats, files, interviews, identity bindings and preferences."""
        with self.chat_transaction(None, None) as db:
            # IDs are monotonic even if an old session is subsequently renamed or reopened.
            db.execute(
                """insert or replace into memory_history_boundary(user_id,conversation_id,interview_id)
                   values (?, (select coalesce(max(id),0) from conversation_session),
                              (select coalesce(max(id),0) from interview_session))""", (user_id,),
            )
            for table in ("memory_note", "pending_profile_update", "user_profile_event", "user_profile"):
                db.execute(f"delete from {table} where user_id=?", (user_id,))
            # Invalidate cached profile data and in-flight saves for the same owner.
            from .profile_identity import resolve_profile_user_id

            for row in db.execute("select id, context_json from conversation_session"):
                ctx = json.loads(row["context_json"])
                if resolve_profile_user_id(context=ctx, candidate=ctx.get("candidate")) != user_id:
                    continue
                cached_profile = ctx.pop("user_profile", None) or {}
                ctx.pop("profile_summary", None)
                ctx.pop("retrieved_history_chunks", None)
                ctx.pop("portrait", None)
                db.execute("delete from user_portrait where session_id=?", (row["id"],))
                # Remove only values copied from the profile. Keep standalone candidate inputs.
                if cached_profile and not (ctx.get("active_resume_asset_id") or ctx.get("resume_text") or
                                           (ctx.get("active_artifacts") or {}).get("resume")):
                    candidate = ctx.get("candidate") or {}
                    derived = self.profile_to_candidate(cached_profile) or {}
                    for key, value in derived.items():
                        if candidate.get(key) == value and key != "projects":
                            candidate.pop(key, None)
                    # Preserve the identity even when the cached candidate name is cleared.
                    ctx["profile_user_id"] = user_id
                wm = ctx.get("working_memory") or {}
                wm.pop("constraints", None)
                if not wm.get("sessionTargetRoleOverride"):
                    wm.pop("sessionTargetRole", None)
                    wm.pop("targetRole", None)
                for key in ("memorySummary", "weakPointItems", "candidateStrengths", "candidateSkills",
                            "crossSessionHistoryLatch", "candidateName"):
                    wm.pop(key, None)
                db.execute("update conversation_session set context_json=?, chat_revision=chat_revision+1 where id=?",
                           (json.dumps(ctx, ensure_ascii=False), row["id"]))

    def read_user_profile(self, user_id: str = "default-user") -> dict[str, Any]:
        profile = self._default_user_profile(user_id)
        with self._chat_connection() as connection:
            row = connection.execute("select profile_json from user_profile where user_id = ?", (user_id,)).fetchone()
        if row is not None:
            try:
                loaded = json.loads(row["profile_json"])
            except json.JSONDecodeError:
                loaded = None
            if isinstance(loaded, dict):
                profile = self._merge_profile(profile, loaded)
        profile["userId"] = user_id
        return self._sanitize_profile(profile)

    def save_user_profile(self, profile: dict[str, Any], user_id: str = "default-user") -> dict[str, Any]:
        normalized = self._merge_profile(self._default_user_profile(user_id), profile)
        normalized["userId"] = user_id
        with self._write_lock, self._chat_connection() as connection:
            connection.execute("delete from user_profile where user_id = ?", (user_id,))
            connection.execute(
                """
                insert into user_profile(user_id, profile_json)
                values (?, ?)
                """,
                (user_id, json.dumps(normalized, ensure_ascii=False)),
            )
        return self.read_user_profile(user_id)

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
        user_id: str = "default-user",
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        proposal = {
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
        return proposal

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
        user_id: str = "default-user",
        session_id: int | None = None,
    ) -> dict[str, Any]:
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
        with self._write_lock, self._connect() as connection:
            cursor = connection.execute(
                """
                insert into pending_profile_update(
                    user_id, session_id, source_type, operation, path,
                    old_value_json, new_value_json, reason, evidence_json, confidence, status, updated_at
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', current_timestamp)
                """,
                (
                    user_id,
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
            )
            payload["id"] = int(cursor.lastrowid)
            payload["eventId"] = proposal["eventId"]
        return payload

    def find_pending_update_by_evidence(self, evidence_0: str, *, user_id: str = "default-user", path: str | None = None) -> dict[str, Any] | None:
        """Return an existing pending update whose first evidence element matches, or None."""
        clauses = ["status = 'pending'", "json_extract(evidence_json, '$[0]') = ?"]
        clauses.append("user_id = ?")
        params: list = [evidence_0, user_id]
        if path:
            clauses.append("path = ?")
            params.append(path)
        with self._connect() as connection:
            row = connection.execute(
                f"select * from pending_profile_update where {' and '.join(clauses)} order by id desc limit 1",
                params,
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "userId": row["user_id"],
            "sessionId": row["session_id"],
            "sourceType": row["source_type"],
            "operation": row["operation"],
            "path": row["path"],
            "oldValue": json.loads(row["old_value_json"]) if row["old_value_json"] else None,
            "newValue": json.loads(row["new_value_json"]) if row["new_value_json"] else None,
            "reason": row["reason"] or "",
            "evidence": json.loads(row["evidence_json"] or "[]"),
            "confidence": row["confidence"],
            "status": row["status"],
            "decidedAt": row["decided_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_pending_profile_updates(self, *, user_id: str = "default-user", evidence: str | None = None, source_type: str | None = None) -> list[dict[str, Any]]:
        clauses = ["user_id = ?", "status = 'pending'"]
        params: list = [user_id]
        if evidence:
            clauses.append("json_extract(evidence_json, '$[0]') = ?")
            params.append(evidence)
        if source_type:
            clauses.append("source_type = ?")
            params.append(source_type)
        with self._connect() as connection:
            rows = connection.execute(
                f"select * from pending_profile_update where {' and '.join(clauses)} order by id desc",
                params,
            ).fetchall()
        return [
            {
                "id": row["id"],
                "userId": row["user_id"],
                "sessionId": row["session_id"],
                "sourceType": row["source_type"],
                "operation": row["operation"],
                "path": row["path"],
                "oldValue": json.loads(row["old_value_json"]) if row["old_value_json"] else None,
                "newValue": json.loads(row["new_value_json"]) if row["new_value_json"] else None,
                "reason": row["reason"] or "",
                "evidence": json.loads(row["evidence_json"] or "[]"),
                "confidence": row["confidence"],
                "status": row["status"],
                "decidedAt": row["decided_at"],
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }
            for row in rows
        ]

    def accept_pending_profile_update(self, update_id: int, *, user_id: str = "default-user") -> dict[str, Any] | None:
        with self.chat_transaction(None, None) as connection:
            row = connection.execute(
                "select * from pending_profile_update where id = ? and user_id = ?",
                (update_id, user_id),
            ).fetchone()
            if row is None:
                return None
            if row["status"] != "pending":
                raise ProfileConflict("这条建议已处理，请刷新页面")
            current = self.read_user_profile(user_id)
            old_value = json.loads(row["old_value_json"]) if row["old_value_json"] else None
            new_value = json.loads(row["new_value_json"]) if row["new_value_json"] else None
            actual = current
            for key in row["path"].split("."):
                actual = actual.get(key) if isinstance(actual, dict) else None
            if row["operation"] != "merge" and actual != old_value:
                raise ProfileConflict("该字段已修改，请刷新并核对当前画像，再决定是否忽略旧建议")
            self._commit_profile_update(
                operation=row["operation"], path=row["path"], new_value=new_value,
                old_value=actual, reason=row["reason"], evidence=json.loads(row["evidence_json"] or "[]"),
                confidence=row["confidence"], user_id=user_id, session_id=row["session_id"],
            )
            connection.execute(
                """
                update pending_profile_update
                set status = 'accepted', decided_at = current_timestamp, updated_at = current_timestamp
                where id = ? and user_id = ?
                """,
                (update_id, user_id),
            )
        return self.get_pending_profile_update(update_id, user_id=user_id)

    def reject_pending_profile_update(self, update_id: int, *, user_id: str = "default-user") -> dict[str, Any] | None:
        with self._write_lock, self._connect() as connection:
            changed = connection.execute(
                """
                update pending_profile_update
                set status = 'rejected', decided_at = current_timestamp, updated_at = current_timestamp
                where id = ? and user_id = ? and status = 'pending'
                """,
                (update_id, user_id),
            )
            if not changed.rowcount:
                return None
        return self.get_pending_profile_update(update_id, user_id=user_id)

    def get_pending_profile_update(self, update_id: int, *, user_id: str = "default-user") -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "select * from pending_profile_update where id = ? and user_id = ?",
                (update_id, user_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "userId": row["user_id"],
            "sessionId": row["session_id"],
            "sourceType": row["source_type"],
            "operation": row["operation"],
            "path": row["path"],
            "oldValue": json.loads(row["old_value_json"]) if row["old_value_json"] else None,
            "newValue": json.loads(row["new_value_json"]) if row["new_value_json"] else None,
            "reason": row["reason"] or "",
            "evidence": json.loads(row["evidence_json"] or "[]"),
            "confidence": row["confidence"],
            "status": row["status"],
            "decidedAt": row["decided_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_user_profile_events(self, *, user_id: str = "default-user", limit: int = 50) -> list[dict[str, Any]]:
        bounded_limit = max(1, min(200, int(limit or 50)))
        with self._connect() as connection:
            rows = connection.execute(
                """
                select * from user_profile_event
                where user_id = ?
                order by id desc
                limit ?
                """,
                (user_id, bounded_limit),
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
                "oldValue": json.loads(row["old_value_json"]) if row["old_value_json"] else None,
                "newValue": json.loads(row["new_value_json"]) if row["new_value_json"] else None,
                "reason": row["reason"] or "",
                "evidence": json.loads(row["evidence_json"] or "[]"),
                "confidence": row["confidence"],
                "createdAt": row["created_at"],
            }
            for row in rows
        ]

    def edit_profile_fields(self, user_id: str, changes: list[dict[str, Any]],
                            session_id: int | None) -> dict[str, Any]:
        """Check each original value inside the same transaction as the audit writes."""
        if not changes or len(changes) > len(self._ALLOWED_PROFILE_PATHS):
            raise ValueError("请提交有效的画像字段")
        with self.chat_transaction(None, None):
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
        with self.chat_transaction(None, None):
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
        user_id: str = "default-user",
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
        with self.chat_transaction(None, None):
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

    def has_profile_event_by_evidence(self, evidence_0: str, *, user_id: str = "default-user", path: str | None = None) -> bool:
        clauses = ["user_id = ?", "json_extract(evidence_json, '$[0]') = ?"]
        params: list[Any] = [user_id, evidence_0]
        if path:
            clauses.append("path = ?")
            params.append(path)
        with self._connect() as connection:
            row = connection.execute(
                f"select 1 from user_profile_event where {' and '.join(clauses)} limit 1",
                params,
            ).fetchone()
        return row is not None

    def accept_all_pending_profile_updates(self, *, user_id: str = "default-user") -> dict[str, Any]:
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
        user_id: str = "default-user",
        session_id: int | None = None,
        tool_call_id: str | None = None,
    ) -> dict[str, Any]:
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
            # A plain-text replacement must also supersede the previous structured version.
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
        with self._chat_connection() as connection:
            connection.execute(
                """
                insert into user_profile_event(
                    event_id, user_id, session_id, tool_call_id, operation, path,
                    old_value_json, new_value_json, reason, evidence_json, confidence
                ) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["eventId"],
                    user_id,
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
    ) -> dict[str, Any]:
        existing = self.read_portrait(candidate_id, session_id)
        # skills 和 target_roles 用新值覆盖（而不是累积合并），
        # 避免历史脏数据（如 "18"、"React 18" 等版本号 token）长期残留在画像中。
        # 只有当 incoming 为 None/空时才回退到 existing，保持幂等。
        merged = {
            "summary": summary or existing.get("summary") or "",
            "skills": skills if skills else (existing.get("skills") or []),
            "strengths": self._merge_list(existing.get("strengths"), strengths),
            "weakPoints": self._merge_list(existing.get("weakPoints"), weak_points),
            "targetRoles": target_roles if target_roles else (existing.get("targetRoles") or []),
        }
        with self._write_lock, self._chat_connection() as connection:
            connection.execute(
                """
                insert into user_portrait(
                    candidate_profile_id, session_id, summary, skills_json,
                    strengths_json, weak_points_json, target_roles_json
                ) values (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    candidate_id,
                    session_id,
                    merged["summary"],
                    json.dumps(merged["skills"], ensure_ascii=False),
                    json.dumps(merged["strengths"], ensure_ascii=False),
                    json.dumps(merged["weakPoints"], ensure_ascii=False),
                    json.dumps(merged["targetRoles"], ensure_ascii=False),
                ),
            )
        return self.read_portrait(candidate_id, session_id)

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

        sanitized = deepcopy(self._default_user_profile(profile.get("userId", "default-user")))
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

    # Whitelist of allowed paths for profile operations.
    # Any path NOT in this set is rejected to prevent arbitrary key injection.
    _ALLOWED_PROFILE_PATHS: frozenset[str] = frozenset({
        # basicInfo
        "basicInfo.name",
        "basicInfo.education",
        "basicInfo.email",
        "basicInfo.phone",
        # careerGoals
        "careerGoals.targetRoles",
        "careerGoals.targetCompanies",
        "careerGoals.preferredCities",
        "careerGoals.preferredIndustries",
        # top-level lists (merge semantics)
        "skills",
        "strengths",
        "weaknesses",
        "interviewWeakPoints",
        "interviewWeakPointItems",
        "resumeIssues",
        # top-level scalars
        "memorySummary",
        "memorySummaryStructured",
        "updatedAt",
    })

    def _validate_profile_path(self, path: str) -> None:
        """Raise ValueError if *path* is not in the allowed whitelist."""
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

    def _resume_asset_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "candidateId": row["candidate_profile_id"],
            "sessionId": row["session_id"],
            "targetJobId": row["target_job_id"],
            "title": row["title"],
            "targetRole": row["target_role"],
            "sourceType": row["source_type"],
            "fileName": row["file_name"],
            "originalContent": row["original_content"],
            "structuredContent": json.loads(row["structured_content"]) if row["structured_content"] else None,
            "renderedMarkdown": row["rendered_markdown"],
            "isDefault": bool(row["is_default"]),
            "archivedAt": row["archived_at"],
            "deletedAt": row["deleted_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def _interview_session_row_to_dict(self, row: sqlite3.Row, *, include_turns: bool = False) -> dict[str, Any]:
        reflection = json.loads(row["reflection_json"]) if row["reflection_json"] else None
        tags = json.loads(row["tags_json"]) if row["tags_json"] else []
        metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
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
            "candidate": json.loads(row["candidate_json"]) if row["candidate_json"] else None,
            "reflection": reflection,
            "tags": tags,
            "metadata": metadata,
            "archivedAt": row["archived_at"],
            "deletedAt": row["deleted_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }
        if include_turns:
            payload["turns"] = self.get_interview_turns(int(row["id"]))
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
        # 无论来源如何，最终都过一遍 clean_skill_list，清除版本号 token（如 "18"）
        # 和合并 "React 18" → "React" 等 versioned 名称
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
