from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from typing import Any

from .config import Settings, get_settings
from .db import get_engine, request_user_id_var
from .repositories.base import (
    DEFAULT_USER_ID,
    ConversationConflict,
    ProfileConflict,
    _now,
    logger,
)
from .repositories.candidates import CandidatesRepository
from .repositories.conversations import ConversationsRepository
from .repositories.interviews import InterviewsRepository
from .repositories.knowledge import KnowledgeRepository
from .repositories.memory import MemoryRepository
from .repositories.preferences import PreferencesRepository
from .repositories.profiles import ProfilesRepository
from .repositories.resumes import ResumesRepository
from .store_sql import RowProxy, StoreConnection, load_json


class BackendStore(
    PreferencesRepository,
    KnowledgeRepository,
    CandidatesRepository,
    ResumesRepository,
    InterviewsRepository,
    ConversationsRepository,
    MemoryRepository,
    ProfilesRepository,
):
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
    def _tx(self, user_id: str | None = None):
        from .db import require_owner, session_scope

        require_owner(user_id)
        active = getattr(self._local, "conn", None)
        if active is not None:
            if self._local.user_id != user_id:
                raise PermissionError("Cannot change owner within a transaction")
            yield StoreConnection(active)
            return
        with session_scope(user_id, engine=self._engine) as conn:
            self._local.conn = conn
            self._local.user_id = user_id
            try:
                yield StoreConnection(conn)
            finally:
                self._local.conn = None
                self._local.user_id = None

    def _connect(self, user_id: str | None = None):
        return self._tx(user_id)

    @contextmanager
    def _connect_admin(self):
        from .db import session_scope

        with session_scope(admin=True) as conn:
            yield StoreConnection(conn)

    def chat_transaction(self, session_id: int | None, revision: int | None, *, user_id: str | None = None):
        user_id = self._scope_uid(user_id)

        @contextmanager
        def _run():
            with self._tx(user_id) as db:
                if session_id is not None:
                    changed = db.execute(
                        "update conversation_session set chat_revision = chat_revision + 1 "
                        "where id = ? and user_id = ? and chat_revision = ?",
                        (session_id, user_id, revision),
                    )
                    if changed.rowcount != 1:
                        raise ConversationConflict()
                yield db

        return _run()

    def update_chat_context(
        self, session_id: int, payload: dict[str, Any], *, user_id: str | None = None
    ) -> None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id=user_id) as db:
            row = self._select_row(
                db, "select context_json from conversation_session where id = ?", (session_id,), user_id
            )
            if not row:
                raise ConversationConflict()
            current = load_json(row["context_json"], {}) or {}
            if "interview_state" in current:
                payload["interview_state"] = current["interview_state"]
            key = "interview_opening_question_history"
            if current.get(key):
                payload[key] = list(dict.fromkeys([*(payload.get(key) or []), *current[key]]))[-12:]
            self.update_conversation(session_id, payload, user_id=user_id)

    def claim_confirmation(
        self, session_id: int, revision: int, tool: str, token: str, *, user_id: str | None = None
    ) -> None:
        user_id = self._scope_uid(user_id)
        with self.chat_transaction(session_id, revision, user_id=user_id) as db:
            row = self._select_row(
                db, "select context_json from conversation_session where id = ?", (session_id,), user_id
            )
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
    def _select_row(
        db: StoreConnection, sql: str, params: tuple[Any, ...], user_id: str | None
    ) -> RowProxy | None:
        if user_id is not None:
            sql = sql + " and user_id = ?"
        return db.execute(sql, tuple(params) + ((str(user_id),) if user_id is not None else ())).fetchone()

    def _request_uid(self, user_id: str | None) -> str:
        """Resolve account owner: explicit arg > request context user > default local user."""
        if user_id is not None:
            return str(user_id)
        return request_user_id_var.get() or DEFAULT_USER_ID

    def _scope_uid(self, user_id: str | None) -> str:
        return self._request_uid(user_id)


_store: BackendStore | None = None

_store_lock = threading.Lock()


def get_backend_store() -> BackendStore:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = BackendStore()
    return _store
