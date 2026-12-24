from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app import backend_store as backend_store_module

    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    store = backend_store_module.BackendStore()
    monkeypatch.setattr(backend_store_module, "_store", store)
    yield store


def test_propose_profile_update_rejects_unsupported_path() -> None:
    from app.agent.tools import _run_propose_profile_update

    result = _run_propose_profile_update(
        operation="update",
        path="interviewWeakPointItems",
        new_value=[],
        reason="test",
    )
    assert result.get("skipped") is True
    assert result.get("reason") == "unsupported_path"


def test_propose_profile_update_rejects_low_confidence() -> None:
    from app.agent.tools import _run_propose_profile_update

    result = _run_propose_profile_update(
        operation="update",
        path="skills",
        new_value=["Java"],
        confidence=0.5,
        reason="test",
    )
    assert result.get("skipped") is True
    assert result.get("reason") == "low_confidence"


def test_propose_profile_update_rejects_empty_value() -> None:
    from app.agent.tools import _run_propose_profile_update

    result = _run_propose_profile_update(
        operation="update",
        path="memorySummary",
        new_value="",
        reason="test",
    )
    assert result.get("skipped") is True
    assert result.get("reason") == "empty_value"


def test_propose_profile_update_rejects_task_instruction() -> None:
    from app.agent.tools import _run_propose_profile_update

    result = _run_propose_profile_update(
        operation="update",
        path="memorySummary",
        new_value="帮我看看这个岗位怎么样",
        reason="test",
    )
    assert result.get("skipped") is True
    assert result.get("reason") == "task_instruction"


def test_propose_profile_update_skips_when_write_disabled(temp_store) -> None:
    from app.agent.tools import _run_propose_profile_update

    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=False)

    result = _run_propose_profile_update(
        operation="update",
        path="careerGoals.targetRoles",
        new_value=["Java 后端开发"],
        confidence=0.9,
        reason="用户明确表达投递方向",
    )
    assert result.get("skipped") is True
    assert result.get("reason") == "profile_write_disabled"


def test_propose_profile_update_accepts_valid_update(temp_store) -> None:
    from app.agent.tools import _run_propose_profile_update

    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=True)

    result = _run_propose_profile_update(
        operation="update",
        path="careerGoals.targetRoles",
        new_value=["Java 后端开发"],
        confidence=0.9,
        reason="用户明确表达投递方向",
    )
    assert "eventId" in result
    assert result.get("path") == "careerGoals.targetRoles"
    assert "skipped" not in result


def test_propose_profile_update_hydrates_old_nested_profile_value(temp_store) -> None:
    from app.agent.tools import _run_propose_profile_update

    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=True)
    store.save_user_profile({"careerGoals": {"targetRoles": ["Backend"]}})

    result = _run_propose_profile_update(
        operation="merge",
        path="careerGoals.targetRoles",
        new_value=["Java Backend"],
        confidence=0.9,
        reason="user requested profile update",
        evidence=["unique-old-role-evidence"],
    )

    assert result.get("oldValue") == ["Backend"]
    assert result.get("autoApplied") is True
    assert store.list_pending_profile_updates(evidence="unique-old-role-evidence") == []
    assert store.read_user_profile()["careerGoals"]["targetRoles"] == ["Backend", "Java Backend"]


def test_propose_profile_update_hydrates_old_top_level_profile_value(temp_store) -> None:
    from app.agent.tools import _run_propose_profile_update

    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=True)
    store.save_user_profile({"skills": ["Python"]})

    result = _run_propose_profile_update(
        operation="merge",
        path="skills",
        new_value=["Spring Boot"],
        confidence=0.9,
        reason="user requested profile update",
        evidence=["unique-old-skill-evidence"],
    )

    assert result.get("oldValue") == ["Python"]
    assert result.get("autoApplied") is True
    assert store.list_pending_profile_updates(evidence="unique-old-skill-evidence") == []
    assert store.read_user_profile()["skills"] == ["Python", "Spring Boot"]


def test_propose_profile_update_accepts_target_companies(temp_store) -> None:
    from app.agent.tools import _run_propose_profile_update

    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=True)
    store.save_user_profile({"careerGoals": {"targetCompanies": ["阿里巴巴"]}})

    result = _run_propose_profile_update(
        operation="update",
        path="careerGoals.targetCompanies",
        new_value=["字节跳动", "美团"],
        confidence=0.9,
        reason="用户明确表达公司偏好",
    )
    assert "eventId" in result
    assert result.get("path") == "careerGoals.targetCompanies"
    assert result.get("oldValue") == ["阿里巴巴"]


def test_profile_update_planner_infers_more_supported_fields() -> None:
    from app.agent.profile_update_planner import infer_profile_update_arguments

    cases = [
        ("请更新我的画像，我的目标公司是字节跳动和美团", "careerGoals.targetCompanies", ["字节跳动", "美团"]),
        ("请更新我的画像，我的名字是张三", "basicInfo.name", "张三"),
        ("请更新我的画像，我的简历问题是项目描述太泛", "resumeIssues", ["项目描述太泛"]),
        ("请更新岗位画像：Java后端", "careerGoals.targetRoles", ["Java后端"]),
    ]

    for message, path, new_value in cases:
        args = infer_profile_update_arguments(message)
        assert args is not None
        assert args["path"] == path
        assert args["new_value"] == new_value


def test_profile_update_planner_uses_memory_summary_for_explicit_memory_request() -> None:
    from app.agent.profile_update_planner import infer_profile_update_arguments

    args = infer_profile_update_arguments("请加入长期记忆：我最近在准备银行科技岗面试")

    assert args is not None
    assert args["path"] == "memorySummary"
    assert args["new_value"] == "最近在准备银行科技岗面试"
    assert args["confidence"] == 0.9


def test_profile_update_planner_uses_llm_before_rule_fallback() -> None:
    from app.agent.profile_update_planner import infer_profile_update_arguments

    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return """
            {
              "supported": true,
              "operation": "merge",
              "path": "careerGoals.targetCompanies",
              "new_value": ["腾讯", "蚂蚁"],
              "confidence": 0.86,
              "reason": "用户表达了目标公司偏好"
            }
            """

    args = infer_profile_update_arguments("请更新我的画像：之后重点看腾讯和蚂蚁", engine=FakeEngine())

    assert args is not None
    assert args["path"] == "careerGoals.targetCompanies"
    assert args["new_value"] == ["腾讯", "蚂蚁"]
    assert args["confidence"] == 0.86


def test_profile_update_planner_does_not_default_generic_profile_to_summary() -> None:
    from app.agent.profile_update_planner import infer_profile_update_arguments

    args = infer_profile_update_arguments("请更新我的画像，我最近在准备银行科技岗面试")

    assert args is None


def test_profile_update_planner_uses_context_for_generic_update() -> None:
    from app.agent.profile_update_planner import infer_profile_update_arguments

    args = infer_profile_update_arguments(
        "更新画像",
        recent_messages=[
            {"role": "user", "content": "我想关注量化开发岗位"},
            {"role": "assistant", "content": "好的，已记录当前会话关注方向。"},
            {"role": "user", "content": "更新画像"},
        ],
        working_memory={"targetRole": "量化开发"},
    )

    assert args is not None
    assert args["path"] == "careerGoals.targetRoles"
    assert args["new_value"] == ["量化开发"]


def test_profile_update_planner_uses_active_company_for_generic_update() -> None:
    from app.agent.profile_update_planner import infer_profile_update_arguments

    class LiteralCompanyEngine:
        mode = "llm"

        def render(self, **_kwargs):
            return (
                '{"supported": true, "operation": "merge", "path": "careerGoals.targetCompanies", '
                '"new_value": ["排名第一岗位的公司"], "confidence": 0.9, "reason": "literal"}'
            )

    args = infer_profile_update_arguments(
        "把排名第一岗位的公司更新到画像",
        engine=LiteralCompanyEngine(),
        working_memory={
            "activeCompany": "Acme",
            "topMatchedJob": {"company": "Acme", "title": "Backend Engineer"},
            "lastStageResult": {"taskKind": "job_match", "company": "Acme"},
        },
    )

    assert args is not None
    assert args["path"] == "careerGoals.targetCompanies"
    assert args["new_value"] == ["Acme"]


def test_profile_update_planner_uses_active_job_ref_company() -> None:
    from app.agent.profile_update_planner import infer_profile_update_arguments

    class LiteralCompanyEngine:
        mode = "llm"

        def render(self, **_kwargs):
            return (
                '{"supported": true, "operation": "merge", "path": "careerGoals.targetCompanies", '
                '"new_value": ["画像"], "confidence": 0.9, "reason": "literal"}'
            )

    args = infer_profile_update_arguments(
        "把这家公司加入我的目标公司画像",
        engine=LiteralCompanyEngine(),
        working_memory={
            "activeJobRef": {"company": "Acme", "title": "Backend Engineer", "jobId": "job-1"},
        },
    )

    assert args is not None
    assert args["path"] == "careerGoals.targetCompanies"
    assert args["new_value"] == ["Acme"]


def test_session_target_role_extracts_focus_role() -> None:
    from app.agent.session_target_role import extract_target_role_from_message

    assert extract_target_role_from_message("我想关注量化开发岗位") == "量化开发"


def test_profile_update_tool_schema_lists_supported_profile_paths() -> None:
    from app.agent.tools.schemas import PROPOSE_PROFILE_UPDATE_SCHEMA

    description = PROPOSE_PROFILE_UPDATE_SCHEMA["properties"]["path"]["description"]

    assert "basicInfo.education" in description
    assert "careerGoals.targetCompanies" in description
    assert "memorySummaryStructured" in description



def test_propose_profile_update_respects_session_write_switch(temp_store) -> None:
    from app.agent.tools import _run_propose_profile_update

    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=True)
    session_id = store.create_conversation({"profile_write_enabled": False})
    result = _run_propose_profile_update(
        operation="update", path="skills", new_value=["Rust"],
        confidence=0.95, evidence=["session-disabled-evidence"], session_id=session_id,
    )
    assert result.get("skipped") is True and result.get("reason") == "profile_write_disabled"
    assert store.list_user_profile_events() == []


def test_propose_profile_update_deduplicates_same_evidence_and_noop(temp_store) -> None:
    from app.agent.tools import _run_propose_profile_update

    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=True)
    first = _run_propose_profile_update(
        operation="update", path="careerGoals.preferredCities", new_value=["杭州"],
        confidence=0.9, evidence=["msg-1"],
    )
    assert first.get("autoApplied") is True
    repeat = _run_propose_profile_update(
        operation="update", path="careerGoals.preferredCities", new_value=["杭州"],
        confidence=0.9, evidence=["msg-1"],
    )
    assert repeat.get("skipped") is True
    noop = _run_propose_profile_update(
        operation="update", path="careerGoals.preferredCities", new_value=["杭州"],
        confidence=0.9, evidence=["msg-2"],
    )
    assert noop.get("reason") == "no_change"
    assert len(store.list_user_profile_events()) == 1
