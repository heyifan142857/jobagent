"""Tests for Memory Context Agent."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import AgentContext
from app.agent.memory_context_agent import (
    MEMORY_TOOLS,
    MemoryContextPacket,
    apply_memory_context,
    fetch_memory_context,
)


@pytest.fixture(autouse=True)
def disable_real_llm_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    unconfigured = SimpleNamespace(
        llm_configured=False,
        llm_base_url=None,
        llm_api_key=None,
        llm_model=None,
        llm_enable_reasoning=False,
        llm_timeout_seconds=20.0,
        llm_max_retries=0,
        data_dir="../data",
        log_dir=str(Path(__file__).resolve().parents[1] / "logs"),
        log_level="DEBUG",
        log_backup_count=14,
        agent_execution_log_enabled=False,
        agent_react_on_empty_plan=True,
        agent_max_plan_steps=6,
        agent_max_iterations=8,
        agent_max_repair_attempts=2,
        agent_jobs_list_min_limit=5,
    )
    monkeypatch.setattr(llm_module, "get_settings", lambda: unconfigured)


def make_context(**kwargs) -> AgentContext:
    ctx = AgentContext()
    for key, value in kwargs.items():
        setattr(ctx, key, value)
    return ctx


def test_fetch_empty_context():
    ctx = make_context()
    packet = fetch_memory_context(ctx)
    assert isinstance(packet, MemoryContextPacket)
    assert packet.candidate_name == ""
    assert packet.target_role == ""


def test_fetch_from_candidate():
    ctx = make_context(
        candidate={"name": "Test User", "targetRole": "Backend Developer"},
    )
    packet = fetch_memory_context(ctx)
    assert packet.candidate_name == "Test User"
    assert packet.target_role == "Backend Developer"


def test_fetch_from_portrait():
    ctx = make_context(
        portrait={"name": "Portrait User", "targetRole": "Frontend"},
    )
    packet = fetch_memory_context(ctx)
    assert packet.candidate_name == "Portrait User"
    assert packet.target_role == "Frontend"


def test_fetch_from_user_profile():
    ctx = make_context(
        user_profile={
            "basicInfo": {"name": "Profile User"},
            "careerGoals": {"targetRoles": ["Data Engineer"]},
            "skills": ["Python", "SQL"],
            "strengths": ["Fast learner"],
            "interviewWeakPointItems": [{"id": "1", "label": "System design"}],
            "memorySummaryStructured": {"rollingSummary": "Good progress"},
        },
    )
    packet = fetch_memory_context(ctx)
    assert packet.candidate_name == "Profile User"
    assert packet.target_role == "Data Engineer"
    assert packet.skills == ["Python", "SQL"]
    assert packet.strengths == ["Fast learner"]
    assert len(packet.weak_point_items) == 1
    assert packet.memory_summary == {"rollingSummary": "Good progress"}


def test_fetch_from_user_profile_with_empty_target_roles():
    ctx = make_context(
        user_profile={
            "basicInfo": {"name": "Profile User"},
            "careerGoals": {"targetRoles": []},
        },
    )
    packet = fetch_memory_context(ctx)
    assert packet.candidate_name == "Profile User"
    assert packet.target_role == ""


def test_fetch_switches():
    ctx = make_context(profile_write_enabled=False, memory_sharing_enabled=False)
    packet = fetch_memory_context(ctx)
    assert packet.profile_write_enabled is False
    assert packet.memory_sharing_enabled is False


def test_fetch_active_resume_asset():
    ctx = make_context(active_resume_asset_id=42)
    packet = fetch_memory_context(ctx)
    assert packet.active_resume_asset_id == 42


def test_apply_memory_context():
    ctx = make_context()
    packet = MemoryContextPacket(
        candidate_name="Alice",
        target_role="SRE",
        active_resume_asset_id=7,
        skills=["Go", "K8s"],
        strengths=["Reliability"],
        profile_write_enabled=True,
        memory_sharing_enabled=True,
    )
    apply_memory_context(ctx, packet)
    wm = ctx.working_memory
    assert wm["candidateName"] == "Alice"
    assert wm["sessionTargetRole"] == "SRE"
    assert wm["activeResumeAssetId"] == 7
    assert wm["candidateSkills"] == ["Go", "K8s"]
    assert wm["candidateStrengths"] == ["Reliability"]
    assert wm["profileWriteEnabled"] is True
    assert wm["memorySharingEnabled"] is True


def test_apply_preserves_existing_target_role():
    ctx = make_context()
    ctx.working_memory["sessionTargetRole"] = "Existing Role"
    packet = MemoryContextPacket(target_role="New Role")
    apply_memory_context(ctx, packet)
    assert ctx.working_memory["sessionTargetRole"] == "Existing Role"


def test_tool_set_is_correct():
    assert "read_portrait" in MEMORY_TOOLS
    assert "read_user_profile" in MEMORY_TOOLS
    assert "list_artifacts" in MEMORY_TOOLS
    assert "read_artifact" in MEMORY_TOOLS
    assert "propose_profile_update" in MEMORY_TOOLS
    assert "commit_profile_update" not in MEMORY_TOOLS
    assert len(MEMORY_TOOLS) == 5
