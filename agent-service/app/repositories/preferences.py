from __future__ import annotations


class PreferencesRepository:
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

    def set_memory_config_enabled(
        self, *, config_key: str, enabled: bool, user_id: str | None = None
    ) -> None:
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
