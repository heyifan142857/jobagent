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
