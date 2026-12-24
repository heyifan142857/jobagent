"""Tests for per-person profile isolation on resume upload."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import backend_store as backend_store_module
from app.profile_identity import profile_user_id_for_name


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


def test_upload_profiles_isolated_by_name(temp_store):
    store = backend_store_module.BackendStore()
    store.save_user_profile(
        {
            "basicInfo": {"name": "张三"},
            "skills": ["Java", "Spring"],
            "careerGoals": {"targetRoles": ["后端工程师"]},
        },
        profile_user_id_for_name("张三"),
    )
    store.save_user_profile(
        {
            "basicInfo": {"name": "李婧怡"},
            "skills": ["React", "TypeScript"],
            "careerGoals": {"targetRoles": ["前端工程师"]},
        },
        profile_user_id_for_name("李婧怡"),
    )

    zhang = store.read_user_profile(profile_user_id_for_name("张三"))
    li = store.read_user_profile(profile_user_id_for_name("李婧怡"))
    assert "Java" in zhang["skills"]
    assert "React" in li["skills"]
    assert "Java" not in li["skills"]


def test_new_resume_does_not_inherit_previous_person(temp_store):
    from app.services.upload_service import UploadService
    from app.services.profile_service import ProfileService
    from app.services.context_factory import ContextFactory

    upload = UploadService(ProfileService(temp_store), ContextFactory(temp_store))
    previous = temp_store.create_conversation({
        "profile_user_id": profile_user_id_for_name("李婧怡"),
        "candidate": {"name": "李婧怡", "skills": ["Vue"]},
    })
    result = upload.persist_with_response(
        session_id=previous, extracted_text="张三\n技能：Java", file_name="java.md",
        structured={"headline": "后端工程师", "skills": ["Java"]}, target_role_form=None,
    )
    assert result["profileUserId"] == profile_user_id_for_name("张三")
    assert result["pendingUpdates"] == []
    applied = result["appliedProfileUpdates"]
    assert applied and all(item["userId"] == result["profileUserId"] for item in applied)
    assert "Java" in temp_store.read_user_profile(result["profileUserId"])["skills"]
    assert "Java" not in (temp_store.read_user_profile(profile_user_id_for_name("李婧怡")).get("skills") or [])
