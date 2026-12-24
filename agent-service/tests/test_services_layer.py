"""Tests for ContextFactory and ProfileService."""

import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import backend_store as backend_store_module
from app.agent.context import AgentContext
from app.domain.profile.summary import build_profile_summary, build_resume_memory_summary
from app.models import ChatRequest
from app.services.context_factory import ContextFactory
from app.services.profile_service import ProfileService


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.config import get_settings

    settings = get_settings().model_copy(update={"log_dir": str(tmp_path / "logs")})
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


def test_build_profile_summary_deduped():
    text = build_profile_summary({"basicInfo": {"name": "李婧怡"}, "skills": ["React"]}, fallback="x")
    assert "李婧怡" in text
    assert "React" in text


def test_context_factory_load_or_create_creates_session(temp_store):
    factory = ContextFactory(temp_store, ProfileService(temp_store))
    ctx = factory.load_or_create(None, create_if_missing=True)
    assert ctx.session_id is not None


def test_context_factory_load_for_chat_applies_profile_user_id(temp_store):
    store = temp_store
    profile_id = "person:%E6%9D%8E%E5%A9%A7%E6%80%A1"
    store.save_user_profile(
        {"basicInfo": {"name": "李婧怡"}, "skills": ["TypeScript"], "careerGoals": {"targetRoles": ["前端工程师"]}},
        profile_id,
    )
    session_id = store.create_conversation({"conversation_messages": [], "profile_user_id": profile_id})
    store.update_conversation(session_id, {"conversation_messages": [], "profile_user_id": profile_id, "working_memory": {"profileUserId": profile_id}})

    factory = ContextFactory(store, ProfileService(store))
    ctx = factory.load_for_chat(ChatRequest(message="你好", session_id=session_id))
    assert ctx.profile_user_id == profile_id
    assert ctx.user_profile.get("basicInfo", {}).get("name") == "李婧怡"


def test_build_resume_memory_summary():
    summary = build_resume_memory_summary({"skills": ["React"], "projects": ["项目A"]}, "raw")
    assert "React" in summary


def test_context_factory_save_after_chat_persists_dialogue(temp_store):
    store = temp_store
    factory = ContextFactory(store, ProfileService(store))
    ctx = AgentContext()
    ctx.add_user_message("你好")
    ctx.add_assistant_message("你好，我是求职助手。")
    ctx.candidate = {"name": "同学", "targetRole": "前端工程师", "skills": ["React"]}

    factory.save_after_chat(ctx)

    assert ctx.session_id is not None
    saved = store.get_conversation(ctx.session_id)
    assert saved is not None
    messages = saved["context"].get("conversation_messages") or []
    assert len(messages) >= 2
    portrait = store.read_portrait(session_id=ctx.session_id)
    assert portrait.get("skills") == ["React"]


def test_context_factory_save_after_chat_skips_empty_new_session(temp_store):
    store = temp_store
    factory = ContextFactory(store, ProfileService(store))
    ctx = AgentContext()

    factory.save_after_chat(ctx)

    assert ctx.session_id is None


def test_upload_service_persist_with_response_trace(temp_store):
    from app.services.upload_service import UploadService

    store = temp_store
    upload = UploadService(ProfileService(store), ContextFactory(store, ProfileService(store)))
    session_id = store.create_conversation({"conversation_messages": [], "session_id": None})
    result = upload.persist_with_response(
        extracted_text="张三\n前端工程师\nReact Vue",
        structured={"skills": ["React"], "projects": [], "headline": "前端工程师"},
        file_name="resume.md",
        target_role_form="前端工程师",
        session_id=session_id,
        candidate_payload={
            "name": "张三",
            "targetRole": "前端工程师",
            "summary": "前端",
            "skills": ["React"],
            "projects": [],
        },
        create_if_missing=False,
    )
    assert result["assetId"] is not None
    assert any(step.get("step") == "resume.parse_upload" for step in result["trace"])
    assert any(step.get("step") == "profile_update_auto_applied" for step in result["trace"])


def test_chat_rejects_stale_or_deleted_session_across_stores(temp_store):
    first = ContextFactory(temp_store)
    second = ContextFactory(backend_store_module.BackendStore())
    sid = temp_store.create_conversation({})
    request = ChatRequest(message="你好", session_id=sid)
    winner = first.load_for_chat(request)
    stale = second.load_for_chat(request)
    winner.add_user_message("先提交")
    stale.add_user_message("旧副本")
    first.save_after_chat(winner)
    with pytest.raises(backend_store_module.ConversationConflict):
        second.save_after_chat(stale)
    assert temp_store.get_conversation(sid)["context"]["history"][-1]["content"] == "先提交"
    temp_store.delete_conversation(sid)
    with pytest.raises(backend_store_module.ConversationConflict):
        second.load_for_chat(request)
    with pytest.raises(backend_store_module.ConversationConflict):
        first.save_after_chat(winner)
    assert temp_store.get_conversation(sid) is None


def test_chat_transaction_rolls_back_on_portrait_failure(temp_store, monkeypatch):
    factory = ContextFactory(temp_store)
    ctx = factory.load_or_create(None)
    before = temp_store.get_conversation(ctx.session_id)
    ctx.add_user_message("不会保存")
    ctx.user_profile = {"basicInfo": {"name": "Alice"}, "skills": ["Scala"]}

    def fail(**kwargs):
        raise RuntimeError("portrait failed")

    monkeypatch.setattr(temp_store, "update_portrait", fail)
    with pytest.raises(RuntimeError, match="portrait failed"):
        factory.save_after_chat(ctx)
    assert temp_store.get_conversation(ctx.session_id) == before
    assert "Scala" not in temp_store.read_user_profile()["skills"]
    assert ctx.chat_revision is None


def test_confirmation_claim_is_durable_and_single_use(temp_store):
    pending = {"tool": "apply", "confirmationId": "one"}
    sid = temp_store.create_conversation({"pending_tool_confirmation": pending})
    other = backend_store_module.BackendStore()
    with pytest.raises(backend_store_module.ConversationConflict):
        other.claim_confirmation(sid, 0, "apply", "wrong")
    temp_store.claim_confirmation(sid, 0, "apply", "one")
    saved = other.get_conversation(sid)
    assert saved["chatRevision"] == 1
    assert saved["context"]["pending_tool_confirmation"] is None
    for revision in (0, 1):
        with pytest.raises(backend_store_module.ConversationConflict):
            other.claim_confirmation(sid, revision, "apply", "one")


def test_concurrent_claims_have_one_winner(temp_store):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    stores = [temp_store, backend_store_module.BackendStore()]
    sid = temp_store.create_conversation({
        "pending_tool_confirmation": {"tool": "apply", "confirmationId": "only-once"},
    })
    barrier = Barrier(2)

    def compete(store):
        barrier.wait(timeout=5)
        try:
            store.claim_confirmation(sid, 0, "apply", "only-once")
            return True
        except backend_store_module.ConversationConflict:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(compete, stores)) == [False, True]
    assert temp_store.get_conversation(sid)["chatRevision"] == 1


def test_cancel_before_invocation_preserves_confirmation_and_retry_runs_once(temp_store, monkeypatch):
    from app.agent import ToolRegistry
    from app.workflows import chat

    pending = {"tool": "match_jobs", "confirmationId": "once", "arguments": {}}
    sid = temp_store.create_conversation({"pending_tool_confirmation": pending})
    request = ChatRequest(
        sessionId=sid, message="确认", crossSessionRetrievalEnabled=False,
        confirmedAction={"actionType": "confirm_tool:match_jobs", "confirmationId": "once"},
    )
    calls = []

    def match(**kwargs):
        calls.append(temp_store.get_conversation(sid)["context"]["pending_tool_confirmation"])
        return {"matches": [], "trace": []}

    registry = ToolRegistry()
    registry.register(name="match_jobs", description="匹配", parameters={}, handler=match, requires_confirmation=True)
    monkeypatch.setattr(chat, "get_global_registry", lambda: registry)
    monkeypatch.setattr(chat, "get_context_factory", lambda: ContextFactory(temp_store))
    monkeypatch.setattr(chat, "get_backend_store", lambda: temp_store)
    stream = chat.iter_chat_events(request)
    for event, step in stream:
        if event == "trace" and step.step == "agent.tool.match_jobs":
            break
    else:
        pytest.fail("missing tool progress")
    lock = chat._session_locks[sid]
    assert lock.locked()
    stream.close()
    assert not lock.locked()
    assert not calls
    assert temp_store.get_conversation(sid)["context"]["pending_tool_confirmation"] == pending

    retry = chat.iter_chat_events(request)
    for event, response in retry:
        if event == "result":
            break
    assert event == "result" and response.match is not None
    assert not lock.locked()
    assert temp_store.get_conversation(sid)["chatRevision"] == 2
    assert chat.run_chat(request).warnings
    assert calls == [None]


def test_chat_exception_releases_session_lock(monkeypatch):
    from app.workflows import chat

    def interrupted(request, execution):
        yield "delta", "partial"
        raise RuntimeError("interrupted")

    monkeypatch.setattr(chat, "_session_events", interrupted)
    events = chat.iter_chat_events(ChatRequest(sessionId=42, message="继续"))
    assert next(events) == ("delta", "partial")
    lock = chat._session_locks[42]
    with pytest.raises(RuntimeError, match="interrupted"):
        next(events)
    assert not lock.locked()


@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled", "waiting_confirmation"])
def test_chat_diagnostic_lifecycle(tmp_path, monkeypatch, outcome):
    import json
    from app.agent import chat_execution
    from app.config import get_settings
    from app.logging_config import request_id_var
    from app.models import ChatResponse, TraceStep
    from app.workflows import chat

    config = get_settings().model_copy(update={"log_dir": str(tmp_path), "agent_execution_log_enabled": True})
    monkeypatch.setattr(chat_execution, "get_settings", lambda: config)
    token = request_id_var.set("test-request")
    secret = "should-not-appear"

    def events(request, execution):
        execution.phase = "execute"
        stage = {"taskId": "task-1", "taskKind": "job_match", "owner": "workflow"}
        yield "trace", TraceStep(step="agent.stage.workflow", status="running", summary=secret,
                                 metadata={**stage, "stageStatus": "running", "arguments": secret})
        terminal = TraceStep(step="agent.stage.workflow", status="completed", summary=secret, metadata={
            **stage, "durationMs": 42, "toolCount": 1,
            "stageStatus": "waiting_confirmation" if outcome == "waiting_confirmation" else "success",
        })
        yield "trace", terminal
        execution.phase = "save"
        if outcome == "failed":
            raise RuntimeError(secret)
        yield "result", ChatResponse(message=secret, trace=[terminal])

    monkeypatch.setattr(chat, "_session_events", events)
    try:
        stream = chat.iter_chat_events(ChatRequest(message=secret))
        assert next(stream)[1].metadata["requestId"] == "test-request"
        if outcome == "cancelled":
            stream.close()
        elif outcome == "failed":
            with pytest.raises(RuntimeError):
                list(stream)
        else:
            response = list(stream)[-1][1]
            assert response.trace[0].metadata["requestId"] == "test-request"
    finally:
        request_id_var.reset(token)

    raw = (tmp_path / "agent-execution.jsonl").read_text()
    assert secret not in raw
    entries = [json.loads(line) for line in raw.splitlines()]
    assert {e["task_id"] for e in entries} == {"test-request"}
    assert [e["stage"] for e in entries] == [
        "task_start", "stage_start", *([] if outcome == "cancelled" else ["stage_end"]), "task_end",
    ]
    end = entries[-1]["data"]
    assert end["status"] == outcome
    assert end["durationMs"] >= end["lockWaitMs"] >= 0
    if outcome == "cancelled":
        assert end["activeStage"] == "task-1"
    else:
        assert entries[-2]["data"]["durationMs"] == 42
    if outcome == "failed":
        assert end["phase"] == "save" and end["failureCode"] == "RuntimeError"


def test_confirmed_tool_failure_without_plan_is_logged_as_failure(monkeypatch):
    from app.agent import chat_execution
    from app.config import get_settings
    from app.models import ChatResponse, TraceStep

    config = get_settings().model_copy(update={"log_dir": None, "agent_execution_log_enabled": True})
    monkeypatch.setattr(chat_execution, "get_settings", lambda: config)
    execution = chat_execution.ChatExecution()
    execution.observe(TraceStep(step="agent.tool.match_jobs", status="warning", summary="失败",
                                metadata={"toolStatus": "failed"}))
    execution.complete(ChatResponse(message="失败", warnings=["失败"]))
    execution.finish(None)
    end = execution.log.get_buffer()[-1].data
    assert end["status"] == "failed"
    assert end["failureCode"] == "tool_error"
