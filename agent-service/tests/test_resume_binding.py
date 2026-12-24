from pathlib import Path

import pytest
from fastapi import HTTPException

from app import backend_api, backend_store as backend_store_module
from app.models import ChatRequest
from app.services.context_factory import ContextFactory
from app.services.profile_service import ProfileService


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.config import get_settings

    settings = get_settings().model_copy(update={"log_dir": str(tmp_path / "logs")})
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr(backend_store_module, "_store", None)
    instance = backend_store_module.BackendStore()
    monkeypatch.setattr(backend_store_module, "_store", instance)
    monkeypatch.setattr(backend_api, "get_backend_store", lambda: instance)
    return instance


def _save_asset(store, markdown: str, *, file_name: str, is_default: bool = False) -> int:
    return store.save_resume_asset(
        candidate_id=None,
        session_id=None,
        source_type="UPLOAD",
        file_name=file_name,
        title=file_name,
        rendered_markdown=markdown,
        is_default=is_default,
    )


def test_library_prefers_default_resume_and_new_chat_context_auto_mounts_it(store) -> None:
    default_id = _save_asset(store, "默认简历正文 Python", file_name="default.txt", is_default=True)
    _save_asset(store, "较新但未设默认", file_name="newer.txt", is_default=False)

    fresh_snapshot = store.load_memory_snapshot(session_id=None)
    assert fresh_snapshot["latestResumeAsset"]["id"] == default_id

    ctx = ContextFactory(store, ProfileService(store)).load_for_chat(ChatRequest(message="按我的简历匹配岗位"))
    assert ctx.resume_text == "默认简历正文 Python"
    assert ctx.active_resume_asset_id == default_id
    assert ctx.active_resume_text() == "默认简历正文 Python"
    assert ctx.working_memory.get("resumeBindingMode") == "auto"


def test_bind_manual_unbind_and_restore_auto_via_handler(store) -> None:
    default_id = _save_asset(store, "默认简历", file_name="default.txt", is_default=True)
    other_id = _save_asset(store, "另一个岗位简历", file_name="other.txt")
    session_id = store.create_conversation({"history": [], "conversation_messages": []})

    bound = backend_api.bind_chat_session_resume(session_id, {"mode": "manual", "assetId": other_id})
    assert bound["activeResumeAssetId"] == other_id
    assert bound["resumeText"] == "另一个岗位简历"
    assert bound["resumeBindingMode"] == "manual"
    assert bound["displayProfile"]["resumeUploaded"] is True
    assert store.load_memory_snapshot(session_id=session_id)["latestResumeAsset"]["id"] == other_id

    unbound = backend_api.bind_chat_session_resume(session_id, {"mode": "none"})
    assert unbound["resumeText"] is None
    assert unbound["activeResumeAssetId"] is None
    assert unbound["resumeBindingMode"] == "none"
    assert unbound["displayProfile"]["resumeUploaded"] is False
    assert store.load_memory_snapshot(session_id=session_id)["latestResumeAsset"] is None

    # Even a new AgentContext load must not reattach a default resume while unbound.
    ctx = ContextFactory(store, ProfileService(store)).load_for_chat(
        ChatRequest(message="继续", session_id=session_id)
    )
    assert not (ctx.resume_text or "").strip()

    restored = backend_api.bind_chat_session_resume(session_id, {"mode": "auto"})
    assert restored["activeResumeAssetId"] == default_id
    assert restored["resumeText"] == "默认简历"
    assert restored["resumeBindingMode"] == "auto"

    with pytest.raises(HTTPException) as bad_asset:
        backend_api.bind_chat_session_resume(session_id, {"mode": "manual", "assetId": 999999})
    assert bad_asset.value.status_code == 400

    with pytest.raises(HTTPException) as missing_session:
        backend_api.bind_chat_session_resume(999999, {"mode": "none"})
    assert missing_session.value.status_code == 404


def test_delete_all_resumes_endpoint_clears_library_defaults_and_archived_items(store) -> None:
    default_id = _save_asset(store, "默认简历正文", file_name="default.txt", is_default=True)
    _save_asset(store, "普通简历正文", file_name="other.txt")
    assert store.archive_resume_asset(default_id) is True

    result = backend_api.delete_all_resumes()
    assert result["deletedCount"] == 2
    assert store.list_resume_assets() == []
    assert store.get_default_or_latest_resume_asset(None) is None
    assert store.get_resume_asset(default_id) is None

    assert backend_api.delete_all_resumes() == {"deletedCount": 0}
    new_id = _save_asset(store, "重新上传", file_name="new.txt", is_default=True)
    assert [item["id"] for item in store.list_resume_assets()] == [new_id]


def test_create_chat_session_initializes_default_resume(store) -> None:
    default_id = _save_asset(store, "默认简历正文", file_name="default.txt", is_default=True)
    created = backend_api.create_chat_session()
    assert created["resumeText"] == "默认简历正文"
    assert created["activeResumeAssetId"] == default_id
    assert created["resumeBindingMode"] == "auto"
    assert created["displayProfile"]["resumeUploaded"] is True
