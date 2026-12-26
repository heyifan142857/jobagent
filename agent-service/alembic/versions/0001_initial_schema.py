"""Initial PostgreSQL schema with per-user ownership and RLS.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-26
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0001_initial_schema"
down_revision: str | None = None
branch_labels = None
depends_on = None

RlsTables = [
    "candidate_profile",
    "resume_asset",
    "match_report",
    "interview_session",
    "interview_turn",
    "conversation_session",
    "user_portrait",
    "memory_history_boundary",
    "memory_note",
    "user_profile",
    "user_profile_event",
    "tool_call_log",
    "agent_tool_config",
    "user_memory_config",
    "pending_profile_update",
    "rag_collection_config",
    "rag_import_task",
    "user_llm_usage",
]


def _ts(name: str, *, nullable: bool = True, default: bool = False):
    return sa.Column(name, sa.TIMESTAMP(timezone=True), nullable=nullable, server_default=sa.func.now() if default else None)


def _enable_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {table}_user_isolation ON {table} "
        f"USING (current_setting('app.bypass_rls', true) = 'true' "
        f"OR user_id = NULLIF(current_setting('app.user_id', true), '')) "
        f"WITH CHECK (current_setting('app.bypass_rls', true) = 'true' "
        f"OR user_id = NULLIF(current_setting('app.user_id', true), ''))"
    )


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=False), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("username", sa.dialects.postgresql.CITEXT(), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("role", sa.Text(), nullable=False, server_default="user"),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("daily_llm_call_quota", sa.Integer(), nullable=True),
        sa.Column("daily_token_quota", sa.BigInteger(), nullable=True),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
        sa.CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
    )

    op.create_table(
        "candidate_profile",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("payload_json", JSONB(), nullable=False),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
    )
    op.create_index("ix_candidate_profile_user", "candidate_profile", ["user_id", "id"])

    op.create_table(
        "resume_asset",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=True),
        sa.Column("session_id", sa.BigInteger(), nullable=True),
        sa.Column("target_job_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("target_role", sa.Text(), nullable=True),
        sa.Column("source_type", sa.Text(), nullable=True),
        sa.Column("file_name", sa.Text(), nullable=True),
        sa.Column("original_content", sa.Text(), nullable=True),
        sa.Column("structured_content", JSONB(), nullable=True),
        sa.Column("rendered_markdown", sa.Text(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("archived_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
    )
    op.create_index("ix_resume_asset_user_deleted", "resume_asset", ["user_id", "deleted_at", "archived_at"])

    op.create_table(
        "match_report",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=True),
        sa.Column("job_posting_id", sa.Text(), nullable=True),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("strengths_json", JSONB(), nullable=True),
        sa.Column("gap_analysis_json", JSONB(), nullable=True),
        sa.Column("trace_json", JSONB(), nullable=True),
        sa.Column("job_snapshot_json", JSONB(), nullable=True),
        _ts("created_at", nullable=False, default=True),
    )
    op.create_index("ix_match_report_user_created", "match_report", ["user_id", "id"])

    op.create_table(
        "interview_session",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=True),
        sa.Column("conversation_session_id", sa.BigInteger(), nullable=True),
        sa.Column("resume_asset_id", sa.BigInteger(), nullable=True),
        sa.Column("job_posting_id", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("plan_summary", sa.Text(), nullable=True),
        sa.Column("current_question", sa.Text(), nullable=True),
        sa.Column("overall_score", sa.Integer(), nullable=True),
        sa.Column("resume_text", sa.Text(), nullable=True),
        sa.Column("candidate_json", JSONB(), nullable=True),
        sa.Column("reflection_json", JSONB(), nullable=True),
        sa.Column("archived_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("tags_json", JSONB(), nullable=True),
        sa.Column("metadata_json", JSONB(), nullable=True),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
    )
    op.create_index("ix_interview_session_user", "interview_session", ["user_id", "archived_at", "id"])

    op.create_table(
        "interview_turn",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("session_id", sa.BigInteger(), nullable=False),
        sa.Column("turn_index", sa.Integer(), nullable=False),
        sa.Column("speaker", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("feedback", sa.Text(), nullable=True),
        sa.Column("evaluation_json", JSONB(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        _ts("created_at", nullable=False, default=True),
    )
    op.create_index("ix_interview_turn_session", "interview_turn", ["session_id", "turn_index"])

    op.create_table(
        "conversation_session",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("context_json", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("chat_revision", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("archived_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("pinned_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("tags_json", JSONB(), nullable=True),
        sa.Column("title_manually_set", sa.Boolean(), nullable=False, server_default=sa.false()),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
    )
    op.create_index("ix_conversation_session_user", "conversation_session", ["user_id", "archived_at", "pinned_at", "id"])

    op.create_table(
        "user_portrait",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("candidate_profile_id", sa.BigInteger(), nullable=True),
        sa.Column("session_id", sa.BigInteger(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("skills_json", JSONB(), nullable=True),
        sa.Column("strengths_json", JSONB(), nullable=True),
        sa.Column("weak_points_json", JSONB(), nullable=True),
        sa.Column("target_roles_json", JSONB(), nullable=True),
        _ts("updated_at", nullable=False, default=True),
    )
    op.create_index("ix_user_portrait_user", "user_portrait", ["user_id", "session_id", "candidate_profile_id"])

    op.create_table(
        "memory_history_boundary",
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("conversation_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("interview_id", sa.BigInteger(), nullable=False, server_default="0"),
    )

    op.create_table(
        "memory_note",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.BigInteger(), nullable=False),
    )
    op.create_index("memory_note_owner", "memory_note", ["user_id", "expires_at"])

    op.create_table(
        "user_profile",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, unique=True),
        sa.Column("profile_json", JSONB(), nullable=False),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
    )

    op.create_table(
        "user_profile_event",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("event_id", sa.Text(), nullable=False, unique=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.BigInteger(), nullable=True),
        sa.Column("tool_call_id", sa.Text(), nullable=True),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=True),
        sa.Column("old_value_json", JSONB(), nullable=True),
        sa.Column("new_value_json", JSONB(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("evidence_json", JSONB(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        _ts("created_at", nullable=False, default=True),
    )
    op.create_index("ix_user_profile_event_user", "user_profile_event", ["user_id", "id"])

    op.create_table(
        "tool_call_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("session_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("arguments_json", JSONB(), nullable=True),
        sa.Column("result_json", JSONB(), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        _ts("created_at", nullable=False, default=True),
    )

    op.create_table(
        "agent_tool_config",
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("tool_name", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts("updated_at", nullable=False, default=True),
        sa.PrimaryKeyConstraint("user_id", "tool_name"),
    )

    op.create_table(
        "user_memory_config",
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("config_key", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts("updated_at", nullable=False, default=True),
        sa.PrimaryKeyConstraint("user_id", "config_key"),
    )

    op.create_table(
        "pending_profile_update",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("session_id", sa.BigInteger(), nullable=True),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("old_value_json", JSONB(), nullable=True),
        sa.Column("new_value_json", JSONB(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("evidence_json", JSONB(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default="pending"),
        sa.Column("decided_at", sa.TIMESTAMP(timezone=True), nullable=True),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
    )
    op.create_index("ix_pending_profile_update_user", "pending_profile_update", ["user_id", "status", "id"])

    op.create_table(
        "rag_collection_config",
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("collection_name", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts("updated_at", nullable=False, default=True),
        sa.PrimaryKeyConstraint("user_id", "collection_name"),
    )

    op.create_table(
        "rag_import_task",
        sa.Column("task_id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False, server_default="default-user"),
        sa.Column("collection_name", sa.Text(), nullable=False),
        sa.Column("source_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("total_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("processed_items", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("document_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        _ts("created_at", nullable=False, default=True),
        _ts("updated_at", nullable=False, default=True),
    )
    op.create_index("ix_rag_import_task_user", "rag_import_task", ["user_id", "created_at"])

    op.create_table(
        "user_llm_usage",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("usage_date", sa.Date(), nullable=False),
        sa.Column("llm_calls", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("user_id", "usage_date"),
    )

    for table in RlsTables:
        _enable_rls(table)


def downgrade() -> None:
    for table in reversed(RlsTables):
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    for table in [
        "user_llm_usage",
        "rag_import_task",
        "rag_collection_config",
        "pending_profile_update",
        "user_memory_config",
        "agent_tool_config",
        "tool_call_log",
        "user_profile_event",
        "user_profile",
        "memory_note",
        "memory_history_boundary",
        "user_portrait",
        "conversation_session",
        "interview_turn",
        "interview_session",
        "match_report",
        "resume_asset",
        "candidate_profile",
        "users",
    ]:
        op.drop_table(table)
