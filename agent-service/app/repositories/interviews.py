from __future__ import annotations

import json
from typing import Any

from ..store_sql import RowProxy, StoreConnection, load_json
from .base import DEFAULT_USER_ID, _now


class InterviewsRepository:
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
            owner = connection.execute(
                "select user_id from interview_session where id = ?", (session_id,)
            ).fetchone()
            uid = str(owner["user_id"]) if owner else DEFAULT_USER_ID
        if user_id is None:
            connection.execute("delete from interview_turn where session_id = ?", (session_id,))
        else:
            connection.execute(
                "delete from interview_turn where session_id = ? and user_id = ?", (session_id, uid)
            )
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
                    json.dumps(turn.get("evaluation"), ensure_ascii=False)
                    if turn.get("evaluation") is not None
                    else None,
                    turn.get("duration_ms", turn.get("durationMs")),
                ),
            )

    def get_interview_session(self, session_id: int, *, user_id: str | None = None) -> RowProxy | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            return self._select_row(
                connection, "select * from interview_session where id = ?", (session_id,), user_id
            )

    def find_in_progress_interview_for_conversation(
        self, conversation_session_id: int, *, user_id: str | None = None
    ) -> int | None:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select id from interview_session where conversation_session_id = ? and status = 'in_progress'"
                + self._user_clause(user_id)
                + " order by id desc limit 1",
                self._params_with_user((conversation_session_id,), user_id),
            ).fetchone()
        return int(row["id"]) if row else None

    def find_active_chat_quick_interview_for_conversation(
        self, conversation_session_id: int, *, user_id: str | None = None
    ) -> int | None:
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

    def update_interview_session_metadata(
        self, session_id: int, metadata: dict[str, Any], *, user_id: str | None = None
    ) -> bool:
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

    def archive_interview_session(
        self, session_id: int, *, archived: bool = True, user_id: str | None = None
    ) -> bool:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            cursor = connection.execute(
                "update interview_session set archived_at = ?, updated_at = current_timestamp "
                "where id = ? and deleted_at is null" + self._user_clause(user_id),
                self._params_with_user((_now() if archived else None, session_id), user_id),
            )
            return cursor.rowcount > 0

    def count_interview_sessions(self, *, user_id: str | None = None) -> int:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select count(*) as c from interview_session where deleted_at is null"
                + self._user_clause(user_id),
                self._params_with_user((), user_id),
            ).fetchone()
            return int(row["c"])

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
