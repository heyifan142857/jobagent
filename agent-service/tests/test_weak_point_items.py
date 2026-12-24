from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app import backend_store as backend_store_module

    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


def test_old_string_weak_points_migrate_to_items(temp_store) -> None:
    store = temp_store
    store.save_user_profile({"interviewWeakPoints": ["回答缺乏具体细节", "架构权衡表达不足"]})
    profile = store.read_user_profile()
    items = profile.get("interviewWeakPointItems") or []
    assert len(items) == 2
    labels = {item["label"] for item in items}
    assert "回答缺乏具体细节" in labels
    assert "架构权衡表达不足" in labels
    for item in items:
        assert item["status"] == "active"
        assert item["id"].startswith("wp_")


def test_active_weak_point_labels_only_returns_active_and_improving(temp_store) -> None:
    from app.profile_update_quality import active_weak_point_labels

    items = [
        {"id": "wp_1", "label": "量化不足", "status": "active", "severity": "medium"},
        {"id": "wp_2", "label": "复盘不清", "status": "improving", "severity": "medium"},
        {"id": "wp_3", "label": "旧弱点", "status": "resolved", "severity": "low"},
        {"id": "wp_4", "label": "老问题", "status": "stale", "severity": "low"},
    ]
    labels = active_weak_point_labels(items)
    assert "量化不足" in labels
    assert "复盘不清" in labels
    assert "旧弱点" not in labels
    assert "老问题" not in labels


def test_merge_weak_point_items_no_duplicate(temp_store) -> None:
    from app.profile_update_quality import merge_interview_weak_point_items, weak_point_id

    wid = weak_point_id("量化不足")
    existing = [
        {
            "id": wid, "label": "量化结果表达不足", "status": "active",
            "severity": "medium", "evidenceCount": 1, "evidence": [],
        },
    ]
    result = merge_interview_weak_point_items(
        existing, ["量化不足", "缺少量化结果"],
        session_id=10, score=65, evidence_summary="测试证据",
    )
    assert len(result) == 1
    assert result[0]["evidenceCount"] >= 2
    assert result[0]["status"] == "active"


def test_resolve_weak_point_items_high_score(temp_store) -> None:
    from app.profile_update_quality import resolve_or_improve_weak_point_items

    existing = [
        {"id": "wp_a", "label": "量化不足", "status": "active", "severity": "medium"},
        {"id": "wp_b", "label": "复盘不清", "status": "active", "severity": "medium"},
    ]
    result = resolve_or_improve_weak_point_items(
        existing, ["量化结果表达不足"],
        session_id=10, score=90,
    )
    assert result[0]["status"] == "resolved"
    assert result[1]["status"] == "active"


def test_accept_interview_weak_point_items_auto_syncs_labels(temp_store) -> None:
    from app.profile_update_quality import active_weak_point_labels

    store = temp_store
    saved_profile = store.save_user_profile({"interviewWeakPoints": ["旧弱点1", "旧弱点2"]})
    current_items = saved_profile["interviewWeakPointItems"]
    assert [item["label"] for item in current_items] == ["旧弱点1", "旧弱点2"]
    pid = store.create_pending_profile_update(
        source_type="interview_reflection",
        operation="update",
        path="interviewWeakPointItems",
        new_value=[{
            "id": "wp_new", "label": "新弱点", "status": "active",
            "severity": "medium", "evidenceCount": 1, "evidence": [],
        }],
        old_value=current_items,
        reason="test",
        evidence=["interview_session:1"],
        confidence=0.78,
    )["id"]
    store.accept_pending_profile_update(pid)
    profile = store.read_user_profile()
    labels = profile.get("interviewWeakPoints") or []
    assert "新弱点" in labels
    assert "旧弱点1" not in labels


def test_accept_pending_weak_point_update_rejects_stale_old_value(temp_store) -> None:
    from app.backend_store import ProfileConflict

    store = temp_store
    saved_profile = store.save_user_profile({"interviewWeakPoints": ["旧弱点1"]})
    pid = store.create_pending_profile_update(
        source_type="interview_reflection",
        operation="update",
        path="interviewWeakPointItems",
        new_value=[{
            "id": "wp_stale", "label": "过期建议弱点", "status": "active",
            "severity": "medium", "evidenceCount": 1, "evidence": [],
        }],
        old_value=saved_profile["interviewWeakPointItems"],
        reason="test stale proposal",
        evidence=["interview_session:stale"],
        confidence=0.78,
    )["id"]

    store.save_user_profile({"interviewWeakPoints": ["中途修改的弱点"]})
    with pytest.raises(ProfileConflict):
        store.accept_pending_profile_update(pid)

    profile = store.read_user_profile()
    assert profile.get("interviewWeakPoints") == ["中途修改的弱点"]


def test_commit_interview_weak_point_items_auto_syncs_labels(temp_store) -> None:
    store = temp_store
    store.save_user_profile({"interviewWeakPoints": ["旧弱点1", "旧弱点2"]})

    store.commit_profile_update(
        operation="update",
        path="interviewWeakPointItems",
        old_value=[],
        new_value=[{
            "id": "wp_manual", "label": "手动弱点", "status": "active",
            "severity": "medium", "evidenceCount": 0, "evidence": [],
        }],
        reason="manual test",
        evidence=["memory_management_page"],
        confidence=1.0,
    )

    profile = store.read_user_profile()
    labels = profile.get("interviewWeakPoints") or []
    items = profile.get("interviewWeakPointItems") or []
    assert labels == ["手动弱点"]
    assert [item["label"] for item in items] == ["手动弱点"]


def test_memory_summary_structured_render(temp_store) -> None:
    from app.profile_update_quality import build_memory_summary_structured, render_memory_summary

    profile = {"skills": ["Java"], "careerGoals": {"targetRoles": ["后端"]}}
    payload = {"overallScore": 85, "reflection": {"suggestions": "继续", "nextFocus": "系统设计"}}
    structured = build_memory_summary_structured(profile, payload)
    assert "stableFacts" in structured
    assert "rollingSummary" in structured
    assert "recentFocus" in structured
    assert structured["recentFocus"][0] == "系统设计"

    text = render_memory_summary(structured)
    assert len(text) <= 600
    assert "85" in text or "后端" in text


def test_old_profile_without_new_fields_still_works(temp_store) -> None:
    store = temp_store
    store.save_user_profile({"interviewWeakPoints": [], "memorySummary": ""})
    profile = store.read_user_profile()
    assert "interviewWeakPointItems" in profile
    assert "memorySummaryStructured" in profile
    assert isinstance(profile["interviewWeakPointItems"], list)
    assert isinstance(profile["memorySummaryStructured"], dict)
