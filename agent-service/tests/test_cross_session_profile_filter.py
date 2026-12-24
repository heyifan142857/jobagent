import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import backend_store as backend_store_module
from app.agent.cross_session_retrieval import retrieve_cross_session_history
from app.profile_identity import profile_user_id_for_name


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


def test_cross_session_respects_profile_user_id(temp_store):
    store = temp_store
    li_id = profile_user_id_for_name("李婧怡")
    wang_id = profile_user_id_for_name("王明")

    store.save_user_profile({"basicInfo": {"name": "李婧怡"}, "skills": ["React"]}, li_id)
    store.save_user_profile({"basicInfo": {"name": "王明"}, "skills": ["Java"]}, wang_id)

    li_conv = store.create_conversation(
        {
            "conversation_messages": [{"role": "user", "content": "前端面试复盘"}],
            "session_summary": "李婧怡的前端面试总结",
            "profile_user_id": li_id,
            "working_memory": {"profileUserId": li_id},
        }
    )
    store.create_conversation(
        {
            "conversation_messages": [{"role": "user", "content": "后端面试复盘"}],
            "session_summary": "王明的后端面试总结",
            "profile_user_id": wang_id,
            "working_memory": {"profileUserId": wang_id},
        }
    )
    store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=li_conv,
        status="completed",
        plan_summary="前端面试",
        current_question=None,
        overall_score=80,
        resume_text=None,
        candidate={"name": "李婧怡"},
        turns=[],
        reflection={"weakPoints": ["李婧怡薄弱点"], "suggestions": "", "nextFocus": ""},
    )

    chunks = retrieve_cross_session_history(
        store,
        "上次面试薄弱点",
        profile_user_id=wang_id,
        min_score=0.0,
        force=True,
    )
    all_text = " ".join(c.text for c in chunks)
    assert "李婧怡" not in all_text and "李婧怡薄弱点" not in all_text
    assert any("王明" in c.text for c in chunks)


def test_clear_excludes_old_sources_but_preserves_originals_and_new_sessions(temp_store):
    from app.agent.cross_session_retrieval import load_history_chunks

    store = temp_store
    owner = "person:Lin"

    def chat(name, **kwargs):
        return store.create_conversation({"profile_user_id": name, "session_summary": "面试复盘", **kwargs})

    old = chat(owner)
    other = chat("person:Yan")
    interview = store.create_interview_session(
        candidate_id=None, target_job_id=None, conversation_session_id=old,
        status="completed", plan_summary="面试", current_question=None, overall_score=80,
        resume_text=None, candidate=None, turns=[], reflection={"weakPoints": ["项目介绍"]},
    )
    assert {c.source_type for c in load_history_chunks(store, profile_user_id=owner)} == {"conversation", "interview"}
    store.clear_long_term_memory(owner)
    assert store.get_conversation(old)["context"]["session_summary"] == "面试复盘"
    assert store.get_interview_session(interview) is not None
    assert [c.source_id for c in load_history_chunks(store, profile_user_id="person:Yan")] == [other]
    fresh = chat(owner)
    chat(owner, memory_sharing_enabled=False)
    assert [(c.source_type, c.source_id) for c in load_history_chunks(store, profile_user_id=owner)] == [
        ("conversation", fresh)
    ]


def test_unlinked_interview_does_not_leak_to_named_profile(temp_store):
    from app.agent.cross_session_retrieval import load_history_chunks

    temp_store.create_interview_session(
        candidate_id=None, target_job_id=None, conversation_session_id=None,
        status="completed", plan_summary="Java", current_question=None, overall_score=75,
        resume_text=None, candidate=None, turns=[], reflection={"weakPoints": ["并发"]},
    )
    assert not load_history_chunks(temp_store, profile_user_id="person:Lin")
    assert load_history_chunks(temp_store, profile_user_id="default-user")


def test_retrieval_ranks_strongest_match_and_respects_disabled_sharing(temp_store):
    from app.agent.context import AgentContext
    from app.agent.cross_session_retrieval import attach_cross_session_history

    best = temp_store.create_conversation({"session_summary": "Redis 项目面试复盘"})
    temp_store.create_conversation({"session_summary": "Java"})
    hits = retrieve_cross_session_history(temp_store, "Redis 项目面试复盘", force=True, min_score=0, max_chunks=1)
    assert hits[0].source_id == best
    temp_store.clear_long_term_memory("default-user")
    assert not retrieve_cross_session_history(temp_store, "Redis", force=True, min_score=0)
    temp_store.create_conversation({"session_summary": "Redis 面试复盘"})
    ctx = AgentContext(memory_sharing_enabled=False)
    ctx.retrieved_history_chunks = [{"text": "old"}]
    assert not attach_cross_session_history(ctx, "上次面试薄弱点", store=temp_store)
    assert not ctx.retrieved_history_chunks
