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
        file_name="resume.txt",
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
    assert any(step.get("step") == "profile_update_committed" for step in result["trace"])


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
