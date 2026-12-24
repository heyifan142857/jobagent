import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import backend_store as backend_store_module
from app.main import app
from app.config import get_settings


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    get_settings.cache_clear()
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")

    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None
    get_settings.cache_clear()


def _create_interview_session(store):
    candidate_id = store.save_candidate({"name": "测试", "targetRole": "后端工程师", "skills": ["Java"]})
    session_id = store.create_interview_session(
        candidate_id=candidate_id,
        target_job_id=None,
        status="in_progress",
        plan_summary="后端面试 · 共3轮",
        current_question="请先做一个简短自我介绍。",
        overall_score=None,
        resume_text="Java Spring Boot 项目经验",
        candidate={"name": "测试", "targetRole": "后端工程师"},
        turns=[{"speaker": "agent", "content": "请先做一个简短自我介绍。"}],
        metadata={"interviewType": "simple"},
    )
    return session_id


def test_reply_endpoint_saves_state_to_session_metadata(temp_store):
    store = temp_store
    conv_id = store.create_conversation({"test": True})
    session_id = _create_interview_session(store)

    client = TestClient(app)
    resp = client.post(
        f"/api/interviews/{session_id}/reply",
        json={
            "answer": "我是后端工程师，有3年Java Spring Boot开发经验。",
            "conversationSessionId": conv_id,
        },
    )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["sessionId"] == session_id
    assert data["status"] in ("in_progress", "completed")
    assert len(data["turns"]) >= 2

    row = store.get_interview_session(session_id)
    assert row is not None
    metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    assert "interview_state" in metadata, f"metadata keys: {list(metadata.keys())}"
    is_data = metadata["interview_state"]
    assert "competency_states" in is_data
    assert "current_competency_id" in is_data
    assert is_data["answered_rounds"] >= 1


def test_reply_stream_endpoint_saves_state_to_session_metadata(temp_store):
    store = temp_store
    conv_id = store.create_conversation({"test": True})
    session_id = _create_interview_session(store)

    client = TestClient(app)
    resp = client.post(
        f"/api/interviews/{session_id}/reply/stream",
        json={
            "answer": "Java + Spring Boot 微服务架构。",
            "conversationSessionId": conv_id,
        },
    )

    assert resp.status_code == 200, resp.text
    assert "result" in resp.text

    row = store.get_interview_session(session_id)
    assert row is not None
    metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    assert "interview_state" in metadata, f"metadata keys: {list(metadata.keys())}"
    is_data = metadata["interview_state"]
    assert "competency_states" in is_data
    assert "current_competency_id" in is_data


def test_conversation_state_not_written_when_using_session_ref(temp_store):
    store = temp_store
    conv_id = store.create_conversation({"test": True})
    session_id = _create_interview_session(store)

    client = TestClient(app)
    resp = client.post(
        f"/api/interviews/{session_id}/reply",
        json={
            "answer": "后端开发，微服务和分布式系统。",
            "conversationSessionId": conv_id,
        },
    )
    assert resp.status_code == 200, resp.text

    saved_conv = store.get_conversation(conv_id)
    assert saved_conv is not None
    conv_context = saved_conv["context"]
    assert "interview_state" not in conv_context


def test_start_persists_execution_plan_to_session_metadata(temp_store, monkeypatch):
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")

    store = temp_store
    conv_id = store.create_conversation({"test": True})
    session_id = store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        status="in_progress",
        plan_summary="",
        current_question=None,
        overall_score=None,
        resume_text="Python Django 项目经验",
        candidate={"name": "API测试", "targetRole": "后端工程师"},
        turns=[],
        metadata={},
    )
    client = TestClient(app)
    resp = client.post(
        f"/api/interviews/{session_id}/reply",
        json={
            "answer": "我是后端工程师，有3年Python Django开发经验。",
            "conversationSessionId": conv_id,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "executionPlan" in data
    execution_plan = data["executionPlan"]
    assert execution_plan is not None
    assert "steps" in execution_plan
    assert len(execution_plan["steps"]) > 0

    get_resp = client.get(f"/api/interviews/{session_id}")
    assert get_resp.status_code == 200
    get_data = get_resp.json()
    assert "executionPlan" in get_data
    assert get_data["executionPlan"] is not None

    row = store.get_interview_session(session_id)
    meta = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    assert "interview_state" in meta
    assert "execution_plan" in meta["interview_state"]
