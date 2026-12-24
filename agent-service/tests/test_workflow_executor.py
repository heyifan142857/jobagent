"""Tests for WorkflowExecutor."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import AgentContext
from app.agent.workflow_executor import (
    WORKFLOW_TOOL_NAMES,
    WorkflowExecutor,
    _extract_job_id_from_working_memory,
    _extract_job_snapshot_from_working_memory,
    _extract_target_role,
    build_workflow_args,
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


def test_workflow_tool_names():
    assert "match_jobs" in WORKFLOW_TOOL_NAMES
    assert "generate_resume" in WORKFLOW_TOOL_NAMES
    assert "start_interview" in WORKFLOW_TOOL_NAMES
    assert len(WORKFLOW_TOOL_NAMES) == 3


# ── build_workflow_args() tests ─────────────────────────────────────


def test_build_args_match_jobs():
    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = "Backend Developer"
    ctx.working_memory["activeJobRef"] = {"jobId": "sha256:abc", "title": "Dev"}

    args = build_workflow_args("match_jobs", ctx)
    assert args["target_role"] == "Backend Developer"
    assert args["target_job_id"] == "sha256:abc"


def test_build_args_match_jobs_minimal():
    ctx = AgentContext()
    args = build_workflow_args("match_jobs", ctx)
    assert args == {}


def test_build_args_generate_resume():
    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = "Data Engineer"
    ctx.working_memory["activeResumeAssetId"] = 42
    ctx.working_memory["activeJobRef"] = {"jobId": "sha256:xyz"}
    ctx.working_memory["activeJobJD"] = {"title": "JD", "content": "Skills: Python", "company": "Acme"}

    args = build_workflow_args("generate_resume", ctx)
    assert args["target_role"] == "Data Engineer"
    assert args["resume_asset_id"] == 42
    assert args["target_job_id"] == "sha256:xyz"
    assert args["job_snapshot"]["title"] == "JD"
    assert args["job_snapshot"]["content"] == "Skills: Python"
    assert args["job_snapshot"]["company"] == "Acme"


def test_build_args_generate_resume_fallback_to_context():
    ctx = AgentContext()
    ctx.active_resume_asset_id = 99
    args = build_workflow_args("generate_resume", ctx)
    assert args["resume_asset_id"] == 99


def test_build_args_start_interview():
    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = "SRE"
    ctx.working_memory["activeJobRef"] = {"jobId": "sha256:789"}
    ctx.candidate = {"name": "Alice"}

    args = build_workflow_args("start_interview", ctx)
    assert args["target_role"] == "SRE"
    assert args["target_job_id"] == "sha256:789"
    assert args["candidate_name"] == "Alice"


def test_build_args_start_interview_fallback_to_portrait():
    ctx = AgentContext()
    ctx.portrait = {"name": "Bob"}
    args = build_workflow_args("start_interview", ctx)
    assert args["candidate_name"] == "Bob"


def test_build_args_empty_values_filtered():
    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = ""
    ctx.working_memory["activeResumeAssetId"] = None
    args = build_workflow_args("generate_resume", ctx)
    assert args == {}


# ── working memory sync tests ───────────────────────────────────────


def test_extract_target_role_syncs_targetRole():
    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = "Backend"

    role = _extract_target_role(ctx)
    assert role == "Backend"
    assert ctx.working_memory["targetRole"] == "Backend"
    assert ctx.candidate["targetRole"] == "Backend"


def test_extract_target_role_falls_back_to_targetRole():
    ctx = AgentContext()
    ctx.working_memory["targetRole"] = "Data Engineer"

    role = _extract_target_role(ctx)
    assert role == "Data Engineer"


def test_extract_job_id_from_jobId():
    wm = {"activeJobRef": {"jobId": "sha256:abc123", "title": "Dev"}}
    assert _extract_job_id_from_working_memory(wm) == "sha256:abc123"


def test_extract_job_id_from_canonicalJobId():
    wm = {"activeJobRef": {"canonicalJobId": "canon:xyz", "jobId": ""}}
    assert _extract_job_id_from_working_memory(wm) == "canon:xyz"


def test_extract_job_id_empty_when_missing():
    assert _extract_job_id_from_working_memory({}) == ""
    assert _extract_job_id_from_working_memory({"activeJobRef": None}) == ""


def test_extract_job_snapshot_from_jd():
    wm = {"activeJobJD": {"title": "Backend Dev", "content": "Java/Spring", "company": "Acme", "skills": ["Java"]}}
    snapshot = _extract_job_snapshot_from_working_memory(wm)
    assert snapshot is not None
    assert snapshot["title"] == "Backend Dev"
    assert snapshot["content"] == "Java/Spring"
    assert snapshot["company"] == "Acme"
    assert snapshot["skills"] == ["Java"]


def test_extract_job_snapshot_none_when_empty():
    assert _extract_job_snapshot_from_working_memory({}) is None
    assert _extract_job_snapshot_from_working_memory({"activeJobJD": {}}) is None


# ── build_workflow_args() wm sync tests ──────────────────────────────


def test_build_args_match_jobs_syncs_target_role():
    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = "Frontend"
    build_workflow_args("match_jobs", ctx)
    assert ctx.working_memory["targetRole"] == "Frontend"
    assert ctx.candidate["targetRole"] == "Frontend"


def test_build_args_generate_resume_writes_wm_back():
    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = "Full Stack"
    ctx.working_memory["activeResumeAssetId"] = 10
    ctx.working_memory["activeJobRef"] = {"jobId": "sha256:resume"}
    ctx.working_memory["activeJobJD"] = {"title": "JD Title", "content": "Requirements", "url": "https://x.com"}

    args = build_workflow_args("generate_resume", ctx)
    assert args["target_role"] == "Full Stack"
    assert args["target_job_id"] == "sha256:resume"
    assert args["job_snapshot"]["title"] == "JD Title"
    assert args["job_snapshot"]["url"] == "https://x.com"
    # wm sync
    assert ctx.working_memory["targetRole"] == "Full Stack"


# ── compound test from test_multi_agent.py ───────────────────────────


def test_workflow_executor_injects_args_before_run():
    from app.agent.registry import ToolRegistry

    ctx = AgentContext()
    ctx.working_memory["sessionTargetRole"] = "Backend Dev"
    ctx.working_memory["activeJobRef"] = {"jobId": "sha256:123", "title": "Dev"}
    ctx.working_memory["activeJobJD"] = {"title": "JD", "content": "Requirements"}
    ctx.active_resume_asset_id = 7

    resume_args = build_workflow_args("generate_resume", ctx)
    assert resume_args["target_role"] == "Backend Dev"
    assert resume_args["resume_asset_id"] == 7
    assert resume_args["target_job_id"] == "sha256:123"
    assert resume_args["job_snapshot"]["title"] == "JD"

    interview_args = build_workflow_args("start_interview", ctx)
    assert interview_args["target_role"] == "Backend Dev"
    assert interview_args["target_job_id"] == "sha256:123"


# ── WorkflowExecutor.run() execution tests ───────────────────────────


def test_workflow_executor_run_import_does_not_crash():
    """Verify the import fix: .tool_scopes not ..tool_scopes."""
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import get_global_registry

    registry = get_global_registry()
    executor = WorkflowExecutor(llm_module.NarrativeEngine(), registry)
    assert executor is not None


def test_workflow_executor_run_does_not_raise_name_error():
    """Verify dummy_intent is defined (no NameError)."""
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import get_global_registry

    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    registry = get_global_registry()
    executor = WorkflowExecutor(llm_module.NarrativeEngine(), registry)

    events = list(executor.run("match_jobs", ctx, "test"))
    assert any(event == "result" for event, _ in events)


def test_workflow_executor_run_produces_result_for_generate_resume():
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import get_global_registry

    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    ctx.resume_text = "Python 3 years"
    registry = get_global_registry()
    executor = WorkflowExecutor(llm_module.NarrativeEngine(), registry)

    events = list(executor.run("generate_resume", ctx, "optimize resume"))
    results = [p for e, p in events if e == "result"]
    assert len(results) >= 1


def test_workflow_executor_run_emits_trace():
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import get_global_registry

    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    registry = get_global_registry()
    executor = WorkflowExecutor(llm_module.NarrativeEngine(), registry)

    events = list(executor.run("match_jobs", ctx, "test"))
    traces = [p for e, p in events if e == "trace"]
    assert len(traces) >= 1
