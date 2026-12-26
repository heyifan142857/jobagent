"""Bind domain policies to the transaction owner only."""
from alembic import op

revision = "0002_strict_rls"
down_revision = "0001_initial_schema"

TABLES = (
    "candidate_profile", "resume_asset", "match_report", "interview_session",
    "interview_turn", "conversation_session", "user_portrait", "memory_history_boundary",
    "memory_note", "user_profile", "user_profile_event", "tool_call_log",
    "agent_tool_config", "user_memory_config", "pending_profile_update",
    "rag_collection_config", "rag_import_task", "user_llm_usage",
)
OWNER = "user_id = NULLIF(current_setting('app.user_id', true), '')"


def _apply(predicate):
    for table in TABLES:
        op.execute(
            f"ALTER POLICY {table}_user_isolation ON {table} "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )


def upgrade():
    _apply(OWNER)


def downgrade():
    _apply(f"current_setting('app.bypass_rls', true) = 'true' OR {OWNER}")
