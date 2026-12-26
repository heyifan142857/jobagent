from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Connection
from sqlalchemy.sql import bindparam

JSONB_COLUMNS: dict[str, frozenset[str]] = {
    "candidate_profile": frozenset({"payload_json"}),
    "resume_asset": frozenset({"structured_content"}),
    "match_report": frozenset({"strengths_json", "gap_analysis_json", "trace_json", "job_snapshot_json"}),
    "interview_session": frozenset({"candidate_json", "reflection_json", "tags_json", "metadata_json"}),
    "interview_turn": frozenset({"evaluation_json"}),
    "conversation_session": frozenset({"context_json", "tags_json"}),
    "user_portrait": frozenset({"skills_json", "strengths_json", "weak_points_json", "target_roles_json"}),
    "user_profile": frozenset({"profile_json"}),
    "user_profile_event": frozenset({"old_value_json", "new_value_json", "evidence_json"}),
    "tool_call_log": frozenset({"arguments_json", "result_json"}),
    "pending_profile_update": frozenset({"old_value_json", "new_value_json", "evidence_json"}),
}

_TABLE_RE = re.compile(r"\b(?:insert\s+into|update)\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)
_INSERT_VALUES_RE = re.compile(r"\(([^()]*)\)\s*values\s*\(([^()]*)\)", re.IGNORECASE)
_ASSIGN_PARAM_RE = re.compile(r"\b([a-z_][a-z0-9_]*)\s*=\s*:p(\d+)\b", re.IGNORECASE)


def _replace_placeholders(sql: str) -> tuple[str, int]:
    out: list[str] = []
    index = 0
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append("'")
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == '"':
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == '"':
                    i += 1
                    break
                i += 1
            continue
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            end = sql.find("\n", i)
            end = n if end == -1 else end
            out.append(sql[i:end])
            i = end
            continue
        if ch == "?":
            out.append(f":p{index}")
            index += 1
        else:
            out.append(ch)
        i += 1
    return "".join(out), index


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        return json.loads(stripped)
    return value


def _prepare_statement(sql: str, params: tuple[Any, ...] | list[Any]) -> tuple[Any, dict[str, Any]]:
    converted, count = _replace_placeholders(sql)
    if count != len(params):
        raise ValueError(f"SQL placeholder count {count} != params length {len(params)}: {sql[:160]}")
    param_map: dict[str, Any] = {f"p{i}": params[i] for i in range(count)}

    json_keys: set[str] = set()
    table_match = _TABLE_RE.search(converted)
    if table_match:
        table = table_match.group(1).lower()
        json_cols = JSONB_COLUMNS.get(table)
        if json_cols:
            if converted.lstrip().lower().startswith("insert"):
                ins = _INSERT_VALUES_RE.search(converted)
                if ins:
                    columns = [c.strip() for c in ins.group(1).split(",") if c.strip()]
                    items = [v.strip() for v in ins.group(2).split(",") if v.strip()]
                    if len(columns) == len(items):
                        for col, item in zip(columns, items):
                            match = re.fullmatch(r":p(\d+)", item)
                            if col in json_cols and match:
                                json_keys.add(f"p{match.group(1)}")
            else:
                for col, pnum in _ASSIGN_PARAM_RE.findall(converted):
                    if col.lower() in json_cols:
                        json_keys.add(f"p{pnum}")

    statement = text(converted)
    json_list = sorted(json_keys)
    if json_list:
        statement = statement.bindparams(*(bindparam(key, type_=JSONB()) for key in json_list))
        for key in json_list:
            param_map[key] = _json_value(param_map[key])
    return statement, param_map


def _convert_value(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


class RowProxy:
    """sqlite3.Row-like view: supports row['col'], row[0], tuple(row), dict(row), keys()."""

    __slots__ = ("_index", "_keys", "_values")

    def __init__(self, mapping: dict[str, Any]) -> None:
        self._keys = list(mapping.keys())
        self._index = {key: idx for idx, key in enumerate(self._keys)}
        self._values = [mapping[key] for key in self._keys]

    def __getitem__(self, key: int | slice | str) -> Any:
        if isinstance(key, str):
            return _convert_value(self._values[self._index[key]])
        if isinstance(key, slice):
            return tuple(_convert_value(v) for v in self._values[key])
        return _convert_value(self._values[key])

    def keys(self) -> list[str]:
        return list(self._keys)

    def __contains__(self, key: object) -> bool:
        return key in self._index

    def __iter__(self):
        return (_convert_value(value) for value in self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return repr({k: self[k] for k in self._keys})


class StoreResult:
    def __init__(self, rows: list[RowProxy], rowcount: int = 0) -> None:
        self._rows = rows
        self._pos = 0
        self.rowcount = rowcount

    def fetchone(self) -> RowProxy | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    def fetchall(self) -> list[RowProxy]:
        out = self._rows[self._pos :]
        self._pos = len(self._rows)
        return out

    def __iter__(self):
        return iter(self.fetchall())


class StoreConnection:
    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> StoreResult:
        statement, param_map = _prepare_statement(sql, params or ())
        result = self._conn.execute(statement, param_map)
        if result.returns_rows:
            rows = [RowProxy(dict(m)) for m in result.mappings().all()]
            return StoreResult(rows, rowcount=len(rows))
        return StoreResult([], rowcount=max(0, result.rowcount if result.rowcount is not None else 0))


def load_json(value: Any, default: Any = None) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return default
