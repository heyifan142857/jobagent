import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import backend_store as backend_store_module
from app.agent.context_composer import ContextComposer
from app.agent.cross_session_retrieval import (
    attach_cross_session_history,
    HistoryChunk,
    retrieve_cross_session_history,
    should_retrieve_cross_session,
    should_retrieve_for_message,
)
from app.agent.context import AgentContext


def _cross_session_settings():
    return SimpleNamespace(
        log_dir=".",
        agent_context_cross_session_enabled=True,
        agent_context_rag_chunks=5,
        agent_context_history_min_score=2.0,
        agent_context_history_source_limit=40,
    )


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


@pytest.fixture
def cross_session_settings(monkeypatch: pytest.MonkeyPatch):
    cfg = _cross_session_settings()
    monkeypatch.setattr("app.config.get_settings", lambda: cfg)
    return cfg


def test_should_retrieve_on_cross_session_phrases():
    assert should_retrieve_cross_session("上次那场面试我哪里薄弱？") is True
    assert should_retrieve_cross_session("帮我匹配岗位") is False


def test_should_retrieve_on_review_phrases_without_last_time():
    assert should_retrieve_cross_session("我的面试表现怎么样？") is True
    assert should_retrieve_cross_session("帮我看看薄弱点") is True


def test_retrieve_interview_weak_points(temp_store):
    store = temp_store
    interview_id = store.create_interview_session(
        candidate_id=None,
        target_job_id="job-1",
        conversation_session_id=None,
        status="completed",
        plan_summary="Java 后端模拟面试",
        current_question=None,
        overall_score=72,
        resume_text="resume",
        candidate={"targetRole": "Java 后端"},
        turns=[],
        reflection={
            "weakPoints": ["项目量化不足", "分布式经验表达偏弱"],
            "suggestions": "补充 QPS 和业务结果",
            "nextFocus": "项目复盘",
        },
    )

    chunks = retrieve_cross_session_history(
        store,
        "上次那场面试我哪里薄弱？",
        exclude_session_id=999,
        max_chunks=5,
        min_score=2.0,
        force=True,
    )

    assert chunks
    interview_hits = [c for c in chunks if c.source_type == "interview" and c.source_id == interview_id]
    assert interview_hits
    assert "项目量化不足" in interview_hits[0].text


def test_excludes_interviews_linked_to_current_conversation(temp_store):
    store = temp_store
    conv_id = store.create_conversation({"conversation_messages": [], "session_id": None})
    in_session_id = store.create_interview_session(
        candidate_id=None,
        target_job_id="job-1",
        conversation_session_id=conv_id,
        status="completed",
        plan_summary="当前会话内的面试",
        current_question=None,
        overall_score=70,
        resume_text="resume",
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["当前会话薄弱点"], "suggestions": "x", "nextFocus": "y"},
    )
    other_id = store.create_interview_session(
        candidate_id=None,
        target_job_id="job-2",
        conversation_session_id=None,
        status="completed",
        plan_summary="其他会话 Java 面试",
        current_question=None,
        overall_score=68,
        resume_text="resume",
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["其他会话薄弱点"], "suggestions": "x", "nextFocus": "y"},
    )

    chunks = retrieve_cross_session_history(
        store,
        "上次那场面试我哪里薄弱？",
        exclude_session_id=conv_id,
        max_chunks=5,
        min_score=2.0,
        force=True,
    )

    interview_ids = {c.source_id for c in chunks if c.source_type == "interview"}
    assert in_session_id not in interview_ids
    assert other_id in interview_ids
    assert all("当前会话薄弱点" not in c.text for c in chunks)


def test_irrelevant_sessions_not_retrieved(temp_store):
    store = temp_store
    store.create_conversation(
        {
            "conversation_messages": [{"role": "user", "content": "今天天气不错"}],
            "session_summary": "闲聊天气",
        }
    )
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=None,
        status="completed",
        plan_summary="Java 后端模拟面试",
        current_question=None,
        overall_score=72,
        resume_text=None,
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["项目量化不足"], "suggestions": "补充量化", "nextFocus": "复盘"},
    )

    chunks = retrieve_cross_session_history(
        store,
        "上次那场面试我哪里薄弱？",
        exclude_session_id=None,
        max_chunks=5,
        min_score=2.0,
        force=True,
    )
    assert all("天气" not in chunk.text for chunk in chunks)
    assert any("项目量化不足" in chunk.text for chunk in chunks)


def test_attach_cross_session_history_injects_composer(temp_store, cross_session_settings):
    store = temp_store
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=None,
        status="completed",
        plan_summary="Spring 面试",
        current_question=None,
        overall_score=65,
        resume_text=None,
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["Spring 原理表达不清"], "suggestions": "复习 IOC", "nextFocus": "基础"},
    )

    ctx = AgentContext(session_id=1)
    attach_cross_session_history(ctx, "上次面试我哪里薄弱？", store=store)

    assert ctx.retrieved_history_chunks
    text = ContextComposer().compose_for_plan(ctx, "上次面试我哪里薄弱？")
    assert "Relevant past sessions (retrieved):" in text
    assert "Spring 原理表达不清" in text


def test_attach_on_review_phrase_without_last_time(temp_store, cross_session_settings):
    store = temp_store
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=None,
        status="completed",
        plan_summary="Redis 面试",
        current_question=None,
        overall_score=60,
        resume_text=None,
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["缓存一致性表达不清"], "suggestions": "复习", "nextFocus": "基础"},
    )

    ctx = AgentContext(session_id=2)
    attach_cross_session_history(ctx, "我的面试表现怎么样？", store=store)

    assert ctx.retrieved_history_chunks
    assert any("缓存一致性" in str(c.get("text") or "") for c in ctx.retrieved_history_chunks)


def test_no_retrieval_without_trigger(temp_store, cross_session_settings):
    store = temp_store
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=None,
        status="completed",
        plan_summary="Spring 面试",
        current_question=None,
        overall_score=65,
        resume_text=None,
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["Spring 原理表达不清"], "suggestions": "复习 IOC", "nextFocus": "基础"},
    )

    ctx = AgentContext(session_id=1)
    attach_cross_session_history(ctx, "帮我匹配 Java 岗位", store=store)

    assert ctx.retrieved_history_chunks == []


def test_cross_session_disabled(temp_store, monkeypatch: pytest.MonkeyPatch):
    store = temp_store
    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: SimpleNamespace(
            agent_context_cross_session_enabled=False,
            agent_context_rag_chunks=5,
            agent_context_history_min_score=2.0,
            agent_context_history_source_limit=40,
        ),
    )
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=None,
        status="completed",
        plan_summary="Spring 面试",
        current_question=None,
        overall_score=65,
        resume_text=None,
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["Spring 原理表达不清"], "suggestions": "复习", "nextFocus": "基础"},
    )

    ctx = AgentContext(session_id=1)
    attach_cross_session_history(ctx, "上次面试我哪里薄弱？", store=store)
    assert ctx.retrieved_history_chunks == []


def test_user_cross_session_opt_out_via_working_memory(temp_store, cross_session_settings):
    store = temp_store
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=None,
        status="completed",
        plan_summary="Java 后端模拟面试",
        current_question=None,
        overall_score=70,
        resume_text=None,
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["项目量化不足"], "suggestions": "补充数据", "nextFocus": "项目"},
    )
    ctx = AgentContext(session_id=1, working_memory={"crossSessionRetrievalEnabled": False})
    attach_cross_session_history(ctx, "上次那场面试我哪里薄弱？", store=store)
    assert ctx.retrieved_history_chunks == []


def test_retrieve_prefers_more_recent_when_scores_tie():
    older = HistoryChunk(
        source_type="interview",
        source_id=1,
        title="旧面试",
        text="薄弱点：分布式经验",
        weak_points=["分布式经验"],
        updated_at="2024-01-01T00:00:00",
    )
    newer = HistoryChunk(
        source_type="interview",
        source_id=2,
        title="新面试",
        text="薄弱点：项目量化不足",
        weak_points=["项目量化不足"],
        updated_at="2026-06-01T00:00:00",
    )
    scored = [older, newer]
    for chunk in scored:
        chunk.score = 4.0
    scored.sort(key=lambda item: (-item.score, item.updated_at or ""), reverse=True)
    assert scored[0].source_id == 2


def test_follow_up_latch_after_initial_review_question(temp_store, cross_session_settings):
    store = temp_store
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=None,
        status="completed",
        plan_summary="Java 后端模拟面试",
        current_question=None,
        overall_score=70,
        resume_text=None,
        candidate=None,
        turns=[],
        reflection={"weakPoints": ["项目量化不足"], "suggestions": "补充数据", "nextFocus": "项目"},
    )
    ctx = AgentContext(session_id=99)
    attach_cross_session_history(ctx, "上次面试我哪里薄弱？", store=store)
    assert ctx.retrieved_history_chunks
    attach_cross_session_history(ctx, "还有哪些需要改进？", store=store)
    assert ctx.retrieved_history_chunks
    assert ctx.working_memory.get("crossSessionHistoryLatch")


def test_should_retrieve_for_message_follow_up_only_with_latch():
    ctx = AgentContext(session_id=1, working_memory={"crossSessionHistoryLatch": True})
    assert should_retrieve_for_message(ctx, "还有哪些薄弱点？")
    ctx2 = AgentContext(session_id=1)
    assert not should_retrieve_for_message(ctx2, "还有哪些具体建议？")
