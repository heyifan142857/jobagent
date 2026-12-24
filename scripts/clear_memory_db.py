from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

TABLES = [
    "tool_call_log",
    "user_profile_event",
    "user_profile",
    "user_portrait",
    "resume_asset",
    "conversation_session",
    "interview_turn",
    "interview_session",
    "match_report",
    "candidate_profile",
]


def _connect(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    return connection


def clear_tables(db_path: Path) -> None:
    with _connect(db_path) as connection:
        for table in TABLES:
            try:
                connection.execute(f"delete from {table}")
            except sqlite3.OperationalError:
                continue
        connection.commit()


def drop_database_file(db_path: Path) -> None:
    if db_path.exists():
        db_path.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(db_path) + suffix)
        if sidecar.exists():
            sidecar.unlink()


def main() -> int:
    parser = argparse.ArgumentParser(description="Clear JobAgent SQLite database data.")
    parser.add_argument("--db", type=Path, default=Path("agent-service") / "jobagent-python.db", help="SQLite database path.")
    parser.add_argument("--drop-file", action="store_true", help="Delete the database file instead of truncating tables.")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt.")
    args = parser.parse_args()

    db_path = args.db.resolve()
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return 1

    print(f"Target database: {db_path}")
    if not args.yes:
        answer = input("This will erase data. Type YES to continue: ").strip()
        if answer != "YES":
            print("Cancelled.")
            return 0

    if args.drop_file:
        drop_database_file(db_path)
        print("Database file deleted.")
    else:
        clear_tables(db_path)
        print("Database tables cleared.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
