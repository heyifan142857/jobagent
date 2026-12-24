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
