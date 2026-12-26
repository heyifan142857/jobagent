import os
import socket
import re
from types import SimpleNamespace

import pytest
from sqlalchemy import text

# Unit tests must never spend real LLM API quota; LLM behavior is tested via mocks.
os.environ["LLM_API_KEY"] = ""

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://jobagent_app:jobagent_app_pw@127.0.0.1:15432/jobagent_test",
)
os.environ.setdefault(
    "DATABASE_ADMIN_URL",
    "postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent_test",
)

_DOMAIN_TABLES = (
    "interview_turn",
    "interview_session",
    "match_report",
    "resume_asset",
    "conversation_session",
    "candidate_profile",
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
    "users",
)


@pytest.fixture(scope="session", autouse=True)
def pg_test_schema_setup():
    from app.db import get_admin_engine
    from app.db_migrate import ensure_pg_ready

    admin_url = os.environ["DATABASE_ADMIN_URL"]
    from sqlalchemy.engine import make_url

    db = make_url(admin_url).database or ""
    if db != "jobagent_test" and not re.fullmatch(r"jobagent_demo_[0-9a-f]{32}", db):
        raise RuntimeError("Tests require an isolated database")
    for key in ("DATABASE_ADMIN_URL", "DATABASE_URL"):
        url = make_url(os.environ[key])
        if url.database != db or url.host != "127.0.0.1" or url.port != 15432 or url.query:
            raise RuntimeError("Tests require matching local test database URLs")
    ensure_pg_ready(admin_url, "jobagent_app_pw")
    engine = get_admin_engine(admin_url)
    with engine.begin() as conn:
        for table in _DOMAIN_TABLES:
            conn.execute(text(f"ALTER TABLE {table} SET UNLOGGED"))
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def pg_clean_database(monkeypatch, pg_test_schema_setup):
    from app import backend_store
    from app.config import get_settings
    from app.db import get_admin_engine

    backend_store._store = None
    get_settings.cache_clear()
    engine = get_admin_engine(os.environ["DATABASE_ADMIN_URL"])
    with engine.begin() as conn:
        conn.execute(text("set local synchronous_commit = off"))
        conn.execute(text("DROP TRIGGER IF EXISTS fail_delete ON conversation_session"))
        conn.execute(text("DROP FUNCTION IF EXISTS fail_delete_fn()"))
        for table in _DOMAIN_TABLES:
            conn.execute(text(f"DELETE FROM {table}"))
    from app.auth.deps import get_current_user, make_current_user_override
    from app.auth.security import CurrentUser
    from app.main import app

    default_test_user = CurrentUser(
        id="default-user",
        username="default-user",
        display_name="测试用户",
        role="user",
        token_version=1,
        daily_llm_call_quota=-1,
        daily_token_quota=-1,
    )
    app.dependency_overrides[get_current_user] = make_current_user_override(default_test_user)
    yield
    app.dependency_overrides.clear()
    backend_store._store = None


@pytest.fixture
def public_test_dns(monkeypatch):
    """Keep mocked browser/HTTP requests independent of the local DNS proxy."""
    from app import ssrf_guard

    def resolve(host, port):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(ssrf_guard, "socket", SimpleNamespace(getaddrinfo=resolve, gaierror=socket.gaierror))
