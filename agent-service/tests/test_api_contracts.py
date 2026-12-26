"""API layer contract smoke tests — route inventory and key endpoint wiring."""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.api.router import router as api_router
from app.backend_api import router
from app.main import app


EXPECTED_ROUTE_PATHS = {
    "/api/runtime",
    "/api/tools/agent",
    "/api/jobs/search",
    "/api/jobs/match",
    "/api/resumes/parse-upload",
    "/api/resumes/generate",
    "/api/interviews/start",
    "/api/workflows/overview",
    "/api/chat/sessions",
    "/api/chat",
}


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_api_router_reexported_from_backend_api():
    assert router is api_router


def test_api_route_inventory():
    paths = {route.path for route in api_router.routes if hasattr(route, "path")}
    assert len(paths) >= 35
    for expected in EXPECTED_ROUTE_PATHS:
        assert expected in paths


def test_runtime_endpoint(client: TestClient):
    response = client.get("/api/runtime")
    assert response.status_code == 200
    body = response.json()
    assert "llmConfigured" in body
    assert "zizaiJobsEnabled" in body


def test_jobs_search_endpoint(client: TestClient):
    response = client.get("/api/jobs/search")
    assert response.status_code == 200
    assert isinstance(response.json(), list)


def test_workflows_overview_endpoint(client: TestClient):
    response = client.get("/api/workflows/overview")
    assert response.status_code == 200
    body = response.json()
    assert "totalJobs" in body
    assert "recentMatches" in body


def test_create_chat_session_endpoint(client: TestClient):
    response = client.post("/api/chat/sessions")
    assert response.status_code == 200
    body = response.json()
    assert body.get("sessionId") == body.get("id")
    assert body.get("title") == "新会话"
    assert "portrait" in body


def test_get_chat_session_returns_agent_preferences(client: TestClient):
    created = client.post("/api/chat/sessions").json()
    session_id = created["sessionId"]
    store = __import__("app.backend_store", fromlist=["get_backend_store"]).get_backend_store()
    saved = store.get_conversation(session_id)
    ctx = saved["context"]
    ctx["working_memory"] = {"crossSessionRetrievalEnabled": False}
    store.update_conversation(session_id, ctx)

    detail = client.get(f"/api/chat/sessions/{session_id}").json()
    assert detail["agentPreferences"]["crossSessionRetrievalEnabled"] is False


def test_unique_route_registrations():
    registered = [(method, route.path) for route in api_router.routes for method in route.methods]
    assert len(registered) == len(set(registered))
    assert ("DELETE", "/api/chat/sessions") in registered
    assert ("GET", "/api/resumes/upload-status/{upload_task_id}") in registered


def test_delete_all_conversations(client, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app import backend_store

    monkeypatch.setattr(backend_store, "get_settings", lambda: SimpleNamespace(log_dir=tmp_path / "logs"))
    store = backend_store.BackendStore()
    monkeypatch.setattr(backend_store, "_store", store)
    ids = [store.create_conversation({}) for _ in range(35)]
    store.archive_conversation(ids[0])
    with store._connect("default-user") as db:
        db.execute("update conversation_session set pinned_at = current_timestamp where id = ?", (ids[1],))
        db.execute("insert into user_portrait(session_id) values (?)", (ids[0],))
        db.execute("insert into resume_asset(session_id) values (?)", (ids[0],))
        for status in ("in_progress", "completed"):
            db.execute("insert into interview_session(conversation_session_id,status) values (?,?)", (ids[1], status))
    assert client.delete("/api/chat/sessions").json() == {"deletedCount": 35}
    assert store.list_conversations(include_archived=True) == []
    assert client.delete("/api/chat/sessions").json() == {"deletedCount": 0}
    with store._connect("default-user") as db:
        assert db.execute("select count(*) from user_portrait").fetchone()[0] == 0
        assert db.execute("select session_id from resume_asset").fetchone()[0] is None
        assert [tuple(r) for r in db.execute("select conversation_session_id,status from interview_session order by id")] == [
            (None, "abandoned"), (None, "completed"),
        ]


def test_delete_all_rolls_back_related_updates(tmp_path, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError
    from types import SimpleNamespace
    from app import backend_store

    monkeypatch.setattr(backend_store, "get_settings", lambda: SimpleNamespace(log_dir=tmp_path / "logs"))
    store = backend_store.BackendStore()
    session_id = store.create_conversation({})
    with store._connect_admin() as db:
        db.execute("insert into resume_asset(session_id) values (?)", (session_id,))
        db.execute("""create or replace function fail_delete_fn() returns trigger as $fn$
                      begin raise exception 'failed delete'; end;
                      $fn$ language plpgsql""")
        db.execute("""create trigger fail_delete before delete on conversation_session
                      for each row execute function fail_delete_fn()""")
    try:
        with pytest.raises(SQLAlchemyError, match="failed delete"):
            store.delete_all_conversations()
        assert store.get_conversation(session_id)
        with store._connect("default-user") as db:
            assert db.execute("select session_id from resume_asset").fetchone()[0] == session_id
    finally:
        with store._connect_admin() as db:
            db.execute("drop trigger if exists fail_delete on conversation_session")
            db.execute("drop function if exists fail_delete_fn()")
