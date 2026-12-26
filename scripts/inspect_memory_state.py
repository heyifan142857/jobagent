from __future__ import annotations

import argparse
import json
import os
from typing import Any

import psycopg
from psycopg.rows import dict_row


def _dsn() -> str:
    url = os.environ.get(
        "DATABASE_ADMIN_URL",
        "postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent",
    )
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


def _pretty(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)
    if isinstance(value, str):
        try:
            return json.dumps(json.loads(value), ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _print_rows(title: str, rows: list[dict[str, Any]], columns: list[str]) -> None:
    print(f"\n=== {title} ({len(rows)}) ===")
    if not rows:
        print("<empty>")
        return
    for index, row in enumerate(rows, start=1):
        print(f"\n[{index}]")
        for col in columns:
            if col not in row:
                continue
            value = row[col]
            if col.endswith("_json") or col in {"profile_json", "context_json"}:
                value = _pretty(value)
            print(f"{col}: {value}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect JobAgent PostgreSQL memory state.")
    parser.add_argument("--dsn", default=None)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--session-id", type=int, default=None)
    args = parser.parse_args()

    with psycopg.connect(args.dsn or _dsn(), row_factory=dict_row) as conn:
        user_profiles = conn.execute(
            "select id, user_id, profile_json, created_at, updated_at from user_profile order by updated_at desc, id desc limit %s",
            (args.limit,),
        ).fetchall()
        resume_assets = conn.execute(
            "select id, candidate_profile_id, session_id, target_job_id, source_type, file_name, rendered_markdown, created_at from resume_asset order by created_at desc, id desc limit %s",
            (args.limit,),
        ).fetchall()
        conversations = conn.execute(
            "select id, candidate_profile_id, title, summary, context_json, created_at, updated_at from conversation_session order by updated_at desc, id desc limit %s",
            (args.limit,),
        ).fetchall()
        portraits = conn.execute(
            "select id, candidate_profile_id, session_id, summary, skills_json, strengths_json, weak_points_json, target_roles_json, updated_at from user_portrait order by updated_at desc, id desc limit %s",
            (args.limit,),
        ).fetchall()
        events = conn.execute(
            "select id, event_id, user_id, session_id, tool_call_id, operation, path, old_value_json, new_value_json, reason, evidence_json, confidence, created_at from user_profile_event order by created_at desc, id desc limit %s",
            (args.limit,),
        ).fetchall()

        session_row = None
        session_resume: list[dict[str, Any]] = []
        session_portrait: list[dict[str, Any]] = []
        session_events: list[dict[str, Any]] = []
        if args.session_id is not None:
            session_row = conn.execute("select * from conversation_session where id = %s", (args.session_id,)).fetchone()
            session_resume = conn.execute("select * from resume_asset where session_id = %s order by created_at desc, id desc", (args.session_id,)).fetchall()
            session_portrait = conn.execute("select * from user_portrait where session_id = %s order by updated_at desc, id desc", (args.session_id,)).fetchall()
            session_events = conn.execute("select * from user_profile_event where session_id = %s order by created_at desc, id desc", (args.session_id,)).fetchall()

    _print_rows("user_profile", user_profiles, ["id", "user_id", "profile_json", "created_at", "updated_at"])
    _print_rows("resume_asset", resume_assets, ["id", "candidate_profile_id", "session_id", "target_job_id", "source_type", "file_name", "rendered_markdown", "created_at"])
    _print_rows("conversation_session", conversations, ["id", "candidate_profile_id", "title", "summary", "context_json", "created_at", "updated_at"])
    _print_rows("user_portrait", portraits, ["id", "candidate_profile_id", "session_id", "summary", "skills_json", "strengths_json", "weak_points_json", "target_roles_json", "updated_at"])
    _print_rows("user_profile_event", events, ["id", "event_id", "user_id", "session_id", "tool_call_id", "operation", "path", "old_value_json", "new_value_json", "reason", "evidence_json", "confidence", "created_at"])

    if args.session_id is not None:
        print(f"\n=== session {args.session_id} detail ===")
        if session_row is None:
            print("conversation_session: <not found>")
        else:
            print("conversation_session:")
            print(_pretty(dict(session_row)))
        _print_rows("resume_asset for session", session_resume, ["id", "candidate_profile_id", "session_id", "target_job_id", "source_type", "file_name", "rendered_markdown", "created_at"])
        _print_rows("user_portrait for session", session_portrait, ["id", "candidate_profile_id", "session_id", "summary", "skills_json", "strengths_json", "weak_points_json", "target_roles_json", "updated_at"])
        _print_rows("user_profile_event for session", session_events, ["id", "event_id", "user_id", "session_id", "tool_call_id", "operation", "path", "old_value_json", "new_value_json", "reason", "evidence_json", "confidence", "created_at"])

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
