from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

DOMAIN_TABLES = [
    "candidate_profile",
    "conversation_session",
    "resume_asset",
    "match_report",
    "interview_session",
    "interview_turn",
    "user_portrait",
    "memory_note",
    "user_profile",
    "user_profile_event",
    "pending_profile_update",
    "tool_call_log",
    "agent_tool_config",
    "user_memory_config",
    "rag_collection_config",
    "rag_import_task",
    "memory_history_boundary",
]


def _pg_dsn() -> str:
    url = os.environ.get(
        "DATABASE_ADMIN_URL",
        "postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent",
    )
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate legacy SQLite data into one specified PostgreSQL account.")
    parser.add_argument("--sqlite", type=Path, default=Path("jobagent-python.db"))
    parser.add_argument("--owner-username", default=None, help="Existing account username that will own imported data.")
    parser.add_argument("--dsn", default=None, help="PostgreSQL admin DSN (defaults to DATABASE_ADMIN_URL).")
    parser.add_argument("--apply", action="store_true", help="Actually write rows (default is dry-run counts only).")
    args = parser.parse_args()

    if not args.sqlite.exists():
        print(f"SQLite file not found: {args.sqlite}")
        return 1

    lite = sqlite3.connect(args.sqlite)
    lite.row_factory = sqlite3.Row
    lite_tables = {r[0] for r in lite.execute("select name from sqlite_master where type='table'").fetchall()}

    if not args.apply:
        for table in DOMAIN_TABLES:
            if table not in lite_tables:
                continue
            count = lite.execute(f"select count(*) from {table}").fetchone()[0]
            print(f"{table}: {count} rows")
        print("\nDry-run only. Pass --apply --owner-username <existing_user> to import.")
        return 0

    if not args.owner_username:
        parser.error("--owner-username is required with --apply")

    with psycopg.connect(args.dsn or _pg_dsn()) as conn, conn.transaction():
        row = conn.execute("select id from users where lower(username) = lower(%s)", (args.owner_username,)).fetchone()
        if row is None:
            print(f"Account not found: {args.owner_username}")
            return 1
        owner_id = str(row[0])

        for table in DOMAIN_TABLES:
            if table not in lite_tables:
                continue
            pg_cols_info = conn.execute(
                "select column_name, data_type from information_schema.columns where table_schema='public' and table_name=%s",
                (table,),
            ).fetchall()
            pg_cols = {c[0]: c[1] for c in pg_cols_info}
            lite_cols = {r[1] for r in lite.execute(f"PRAGMA table_info({table})").fetchall()}
            cols = [c for c in pg_cols if c in lite_cols or c == "user_id"]
            if not cols:
                continue
            rows = lite.execute(f"select * from {table}").fetchall()
            col_list = ", ".join(f'"{c}"' for c in cols)
            placeholders = ", ".join(["%s"] * len(cols))
            insert_sql = f'INSERT INTO {table} ({col_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING'
            values = []
            for r in rows:
                item = dict(r)
                item["user_id"] = owner_id
                converted = []
                for c in cols:
                    v = item.get(c)
                    if v is None:
                        converted.append(None)
                    elif pg_cols[c] == "jsonb":
                        parsed = json.loads(v) if isinstance(v, str) and v.strip() else (None if v is None else v)
                        converted.append(Jsonb(parsed))
                    elif pg_cols[c] == "boolean":
                        converted.append(bool(v))
                    else:
                        converted.append(v)
                values.append(tuple(converted))
            if values:
                conn.cursor().executemany(insert_sql, values)
            if "id" in pg_cols:
                conn.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), COALESCE(MAX(id), 1), true) FROM {table}"
                )
            print(f"{table}: imported {len(values)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
