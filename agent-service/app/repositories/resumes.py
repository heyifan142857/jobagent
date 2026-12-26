from __future__ import annotations

import json
from typing import Any

from ..store_sql import RowProxy, load_json
from .base import _now


class ResumesRepository:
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
                    json.dumps(structured_content, ensure_ascii=False)
                    if structured_content is not None
                    else None,
                    rendered_markdown,
                    bool(is_default),
                ),
            ).fetchone()
            return int(row["id"])

    def get_resume_asset(
        self, asset_id: int, *, include_deleted: bool = False, user_id: str | None = None
    ) -> dict[str, Any] | None:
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

    def get_default_resume_asset(
        self, candidate_id: int | None, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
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

    def get_default_or_latest_resume_asset(
        self, candidate_id: int | None = None, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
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

    def get_latest_resume_asset_for_session(
        self, session_id: int, *, user_id: str | None = None
    ) -> dict[str, Any] | None:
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

    def archive_resume_asset(
        self, asset_id: int, *, archived: bool = True, user_id: str | None = None
    ) -> bool:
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
