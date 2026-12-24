"""POST /api/chat/sessions/{id}/abandon-interview 清除助手侧进行中面试。"""

from fastapi.testclient import TestClient

from app.main import app


def test_abandon_interview_requires_existing_chat_session():
    client = TestClient(app)
    r = client.post("/api/chat/sessions/999999999/abandon-interview", json={})
    assert r.status_code == 404


def test_abandon_interview_clears_active_binding(monkeypatch):
    from app.backend_store import get_backend_store
    from app.agent.context import AgentContext

    store = get_backend_store()
    ctx = AgentContext()
    ctx.active_interview_session_id = 42
    sid = store.create_conversation(ctx.to_dict())

    client = TestClient(app)
    r = client.post(f"/api/chat/sessions/{sid}/abandon-interview", json={})
    assert r.status_code == 200
    assert r.json().get("ok") is True

    saved = store.get_conversation(sid)
    assert saved is not None
    restored = AgentContext.from_dict(saved["context"])
    assert restored.active_interview_session_id is None


def test_abandon_interview_preserves_page_structured_sessions():
    from app.backend_store import get_backend_store
    from app.agent.context import AgentContext

    store = get_backend_store()
    ctx = AgentContext()
    sid = store.create_conversation(ctx.to_dict())
    page_iid = store.create_interview_session(
        candidate_id=None,
        conversation_session_id=sid,
        resume_asset_id=None,
        target_job_id=None,
        title="面试专页练习",
        status="in_progress",
        plan_summary="计划",
        current_question="问题",
        overall_score=None,
        resume_text=None,
        candidate=None,
        turns=[],
        metadata={"source": "interview_page", "deliveryMode": "page_structured", "interviewType": "simple"},
    )
    chat_iid = store.create_interview_session(
        candidate_id=None,
        conversation_session_id=sid,
        resume_asset_id=None,
        target_job_id=None,
        title="Chat 快速练习",
        status="in_progress",
        plan_summary="计划",
        current_question="问题",
        overall_score=None,
        resume_text=None,
        candidate=None,
        turns=[],
        metadata={"source": "chat", "deliveryMode": "chat_quick", "interviewType": "simple"},
    )

    client = TestClient(app)
    r = client.post(f"/api/chat/sessions/{sid}/abandon-interview", json={})
    assert r.status_code == 200

    assert store.get_interview_session(page_iid)["status"] == "in_progress"
    assert store.get_interview_session(chat_iid)["status"] == "abandoned"
