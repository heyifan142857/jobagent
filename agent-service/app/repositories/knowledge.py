from __future__ import annotations

from typing import Any

from ..store_sql import RowProxy


class KnowledgeRepository:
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
            row = self._select_row(
                connection, "select * from rag_import_task where task_id = ?", (task_id,), user_id
            )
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
