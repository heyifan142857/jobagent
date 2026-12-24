from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.workflows.interview.reflection import (
    _parse_weak_points_line,
    parse_llm_reflection,
    review_answers_heuristic,
)
from app.models import InterviewTurn


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app import backend_store as backend_store_module

    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


def _turn(content="test answer", score=80):
    return InterviewTurn(speaker="candidate", content=content, score=score)


def test_heuristic_high_quality_no_weak_points() -> None:
    history = [
        _turn("我们在项目中负责微服务架构设计，推动了三项关键优化，QPS提升40%，延迟降低30%。", score=85),
        _turn("作为技术负责人，我带领团队完成了从单体到微服务的迁移，涉及5个系统、20个接口。", score=88),
    ]
    reflection = review_answers_heuristic(history)
    assert reflection.weak_points == []
    assert "进一步" in reflection.suggestions


def test_heuristic_low_quality_has_weak_points() -> None:
    history = [
        _turn("还可以吧", score=60),
        _turn("还行", score=62),
    ]
    reflection = review_answers_heuristic(history)
    assert len(reflection.weak_points) > 0


def test_parse_llm_reflection_no_weak_points() -> None:
    r = parse_llm_reflection("弱点：（无）\n建议：继续保持\n下一步：高难度练习")
    assert r.weak_points == []

    r2 = parse_llm_reflection("弱点：无\n建议：多做练习\n下一步：系统设计")
    assert r2.weak_points == []


def test_parse_llm_reflection_markers() -> None:
    assert _parse_weak_points_line("（无）") == []
    assert _parse_weak_points_line("无") == []
    assert _parse_weak_points_line("暂无") == []
    assert _parse_weak_points_line("暂无明显薄弱点") == []
    assert _parse_weak_points_line("") == []
    assert _parse_weak_points_line("概念错误, 缺少量化") == ["概念错误, 缺少量化"]


def test_parse_llm_reflection_structured_bullets() -> None:
    r = parse_llm_reflection(
        "弱点：\n"
        "- 量化结果表达不足：回答提到优化接口，但没有说明优化前后的耗时或吞吐量。\n"
        "- 个人贡献表述不明确：项目描述偏团队整体，没有说明自己负责的关键决策。\n"
        "建议：补充指标和个人决策。\n"
        "下一步：准备一个完整项目案例。"
    )
    assert r.weak_points == ["量化结果表达不足", "个人贡献表述不明确"]
    assert r.suggestions == "补充指标和个人决策。"
    assert r.next_focus == "准备一个完整项目案例。"


def test_is_actionable_weak_point() -> None:
    from app.profile_update_quality import is_actionable_weak_point

    assert not is_actionable_weak_point("整体回答基础较好，可进一步压缩开头")
    assert not is_actionable_weak_point("表达可更精炼")
    assert not is_actionable_weak_point("暂无明显薄弱点")
    assert not is_actionable_weak_point("")
    assert is_actionable_weak_point("项目贡献表述不明确")
    assert is_actionable_weak_point("概念错误，原理不清")


def test_high_score_skips_weak_pending(temp_store) -> None:
    from app.backend_api import _create_interview_pending_updates
    import app.backend_api as bapi

    store = temp_store
    store.save_user_profile({"interviewWeakPoints": [], "memorySummary": ""})

    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr(store, "is_profile_write_enabled", lambda: True)
    monkeypatch.setattr(bapi, "get_backend_store", lambda: store)

    payload = {
        "status": "completed",
        "overallScore": 90,
        "reflection": {"weakPoints": ["表达可更精炼"]},
    }
    _create_interview_pending_updates(30, payload, None)
    pending = store.list_pending_profile_updates(evidence="interview_session:30")
    assert all(p["path"] != "interviewWeakPoints" and p["path"] != "interviewWeakPointItems" for p in pending)

    monkeypatch.undo()


def test_low_score_still_generates_weak_pending(temp_store) -> None:
    from app.backend_api import _create_interview_pending_updates
    import app.backend_api as bapi

    store = temp_store
    store.save_user_profile({"interviewWeakPoints": [], "memorySummary": ""})

    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr(store, "is_profile_write_enabled", lambda: True)
    monkeypatch.setattr(bapi, "get_backend_store", lambda: store)

    payload = {
        "status": "completed",
        "overallScore": 65,
        "reflection": {"weakPoints": ["项目贡献表述不明确"]},
    }
    _create_interview_pending_updates(31, payload, None)
    pending = store.list_pending_profile_updates(evidence="interview_session:31")
    assert any(p["path"] == "interviewWeakPointItems" for p in pending)

    monkeypatch.undo()


def test_resolved_weak_points_pending(temp_store) -> None:
    from app.backend_api import _create_interview_pending_updates
    import app.backend_api as bapi

    store = temp_store
    store.save_user_profile({"interviewWeakPoints": ["量化结果表达不足"], "memorySummary": ""})

    monkeypatch = __import__("pytest").MonkeyPatch()
    monkeypatch.setattr(store, "is_profile_write_enabled", lambda: True)
    monkeypatch.setattr(bapi, "get_backend_store", lambda: store)

    payload = {
        "status": "completed",
        "overallScore": 90,
        "reflection": {"weakPoints": []},
        "interviewType": "project_deep_dive",
    }
    _create_interview_pending_updates(32, payload, None)
    pending = store.list_pending_profile_updates(evidence="interview_session:32")
    resolved = [p for p in pending if "改善" in (p.get("reason") or "")]
    assert len(resolved) >= 1, "should generate resolved weak point pending"
    r = resolved[0]
    assert r["path"] == "interviewWeakPointItems"
    assert "量化" in str(r["oldValue"])

    monkeypatch.undo()


def test_memory_summary_no_weak_for_high_score() -> None:
    from app.profile_update_quality import build_stable_memory_summary

    profile = {
        "interviewWeakPoints": [],
        "skills": ["Java"],
        "strengths": [],
    }
    payload = {
        "overallScore": 90,
        "reflection": {"weakPoints": [], "suggestions": "继续保持", "nextFocus": "练习系统设计"},
    }
    summary = build_stable_memory_summary(profile, payload)
    assert "较稳定" in summary
    assert "90" in summary


def test_memory_summary_soft_weak_not_written() -> None:
    from app.profile_update_quality import build_stable_memory_summary

    profile = {
        "interviewWeakPoints": [],
        "skills": ["Java"],
        "strengths": [],
    }
    payload = {
        "overallScore": 88,
        "reflection": {"weakPoints": ["表达可更精炼", "可以补充更多细节"], "suggestions": "继续保持", "nextFocus": "练习"},
    }
    summary = build_stable_memory_summary(profile, payload)
    assert "当前面试薄弱点" not in summary
