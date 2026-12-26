from __future__ import annotations

import json
from typing import Any

from ..store_sql import RowProxy
from .base import logger


class CandidatesRepository:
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
        uid = self._request_uid(user_id)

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

    def count_candidates(self, *, user_id: str | None = None) -> int:
        user_id = self._scope_uid(user_id)
        with self._tx(user_id) as connection:
            row = connection.execute(
                "select count(*) as c from candidate_profile"
                + (" where user_id = ?" if user_id is not None else ""),
                (str(user_id),) if user_id is not None else (),
            ).fetchone()
            return int(row["c"])
