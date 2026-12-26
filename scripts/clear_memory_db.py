from __future__ import annotations

import argparse
import os

import psycopg

TABLES = [
    "memory_note",
    "memory_history_boundary",
    "pending_profile_update",
    "user_profile_event",
    "user_profile",
    "user_portrait",
    "tool_call_log",
    "agent_tool_config",
    "user_memory_config",
]


def _dsn() -> str:
    url = os.environ.get(
        "DATABASE_ADMIN_URL",
        "postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent",
    )
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def main() -> int:
    parser = argparse.ArgumentParser(description="Clear JobAgent PostgreSQL memory/profile tables.")
    parser.add_argument("--dsn", default=None, help="PostgreSQL DSN (defaults to DATABASE_ADMIN_URL).")
    parser.add_argument("--user-id", default=None, help="Only clear memory rows belonging to one user_id.")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt.")
    args = parser.parse_args()

    dsn = args.dsn or _dsn()
    scope = f"user_id = {args.user_id}" if args.user_id else "ALL users"
    print(f"Target DSN: {dsn.split('@')[-1]} | scope: {scope}")
    if not args.yes:
        answer = input("This will erase memory data. Type YES to continue: ").strip()
        if answer != "YES":
            print("Cancelled.")
            return 0

    with psycopg.connect(dsn) as conn, conn.transaction():
        for table in TABLES:
            if args.user_id:
                conn.execute(f"DELETE FROM {table} WHERE user_id = %s", (args.user_id,))
            else:
                conn.execute(f"TRUNCATE {table} RESTART IDENTITY CASCADE")
    print("Database memory tables cleared.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
