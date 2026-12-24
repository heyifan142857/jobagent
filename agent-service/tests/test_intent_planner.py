"""Tests for IntentPlanner - multi-task intent planning.

These tests exercise convert_rules_to_intent_plan() (the rules fallback)
and plan_intent() with non-Chinese messages.  Chinese-message tests are
covered in test_multi_agent.py via classify_intent_by_rules().
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent.intent_planner import (
    IntentPlan,
    PlannedTask,
    TASK_KINDS,
    convert_rules_to_intent_plan,
    infer_research_tools_from_message,
    plan_intent,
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


# plan_intent() basic rules fallback tests


def test_plan_empty_message():
    plan = plan_intent(message="")
    assert plan.source == "rules"
    assert len(plan.tasks) == 1
    assert plan.tasks[0].kind == "direct_reply"
    assert not plan.should_call_tool


def test_plan_simple_chat():
    plan = plan_intent(message="hello")
    assert plan.source == "rules"
    assert any(t.kind == "direct_reply" for t in plan.tasks)
    assert not plan.should_call_tool


def test_plan_with_none_engine():
    plan = plan_intent(message="I need a job", engine=None)
    assert plan.source == "rules"
    # Without Chinese keywords, this falls to direct_reply or ambiguous
    assert len(plan.tasks) >= 1


def test_plan_confidence_in_range():
    plan = plan_intent(message="test message")
    assert 0.0 <= plan.confidence <= 1.0
    for task in plan.tasks:
        assert 0.0 <= task.confidence <= 1.0


def test_plan_uses_source_field():
    plan = plan_intent(message="hello")
    assert plan.source in {"rules", "llm"}


def test_plan_returns_intent_plan_type():
    plan = plan_intent(message="test")
    assert isinstance(plan, IntentPlan)
    assert isinstance(plan.tasks, list)
    assert isinstance(plan.missing_slots, list)


# convert_rules_to_intent_plan() tests


def test_convert_full_workflow_to_three_tasks():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "full_workflow",
        0.92,
        True,
        ["match_jobs", "generate_resume", "start_interview"],
        reasoning="Full workflow request.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert len(plan.tasks) == 3
    kinds = {t.kind for t in plan.tasks}
    assert kinds == {"job_match", "resume_optimize", "interview_start"}
    interview_task = next(t for t in plan.tasks if t.kind == "interview_start")
    assert interview_task.requires_confirmation is True
    assert plan.source == "rules"


def test_convert_job_match_to_single_task():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "job_match",
        0.9,
        True,
        ["match_jobs"],
        reasoning="Job match request.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert len(plan.tasks) == 1
    assert plan.tasks[0].kind == "job_match"
    assert plan.tasks[0].confidence == 0.9
    assert plan.should_call_tool


def test_convert_resume_optimize_to_single_task():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "resume_optimize",
        0.9,
        True,
        ["search_external_jobs", "generate_resume"],
        reasoning="Resume optimization.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert len(plan.tasks) == 1
    assert plan.tasks[0].kind == "resume_optimize"
    assert plan.should_call_tool


def test_convert_match_recall_no_tools():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "match_recall",
        0.93,
        False,
        reasoning="Match recall.",
        reply_hint="match_recall",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert len(plan.tasks) == 1
    assert plan.tasks[0].kind == "match_recall"
    assert not plan.should_call_tool


def test_convert_chat_to_direct_reply():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "chat",
        0.95,
        False,
        reasoning="Chat.",
        reply_hint="direct_reply",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert len(plan.tasks) == 1
    assert plan.tasks[0].kind == "direct_reply"
    assert not plan.should_call_tool


def test_convert_interview_start_marks_confirmation():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "interview_start",
        0.9,
        True,
        ["start_interview"],
        reasoning="Start interview.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert plan.tasks[0].kind == "interview_start"
    assert plan.tasks[0].requires_confirmation is True


def test_interview_start_variants_plan_interview_start():
    cases = [
        "帮我进行Java后端模拟面试",
        "发起一个面试",
        "开启一场项目面试",
    ]
    for message in cases:
        plan = plan_intent(message=message)
        assert plan.tasks[0].kind == "interview_start"
        assert plan.tasks[0].requires_confirmation is True


def test_interview_question_search_still_routes_to_research():
    plan = plan_intent(message="帮我检索Java面试题")
    assert plan.tasks[0].kind == "research"
    assert plan.tasks[0].research_tools == ["search_interview_questions"]


def test_explicit_profile_update_takes_priority_over_research_and_match():
    cases = [
        "请更新我的画像，我的目标岗位是Java后端",
        "把我的目标岗位更新到画像：Java后端",
        "更新用户画像：我想找后端工程师岗位",
        "把这条信息加入长期记忆：我会React",
    ]
    for message in cases:
        plan = plan_intent(message=message, rag_catalog_text="profile docs")
        assert plan.tasks[0].kind == "profile_update"
        assert plan.should_call_tool is True


def test_convert_web_search_to_research():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "web_search",
        0.92,
        True,
        ["web_search"],
        reasoning="Web search needed.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert plan.tasks[0].kind == "research"


def test_convert_knowledge_search_to_research():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "knowledge_search",
        0.88,
        True,
        ["search_knowledge"],
        reasoning="Knowledge search.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert plan.tasks[0].kind == "research"


def test_explicit_knowledge_request_does_not_override_llm_direct_reply():
    class DirectReplyEngine:
        mode = "llm"

        def render(self, **_kwargs):
            return (
                '{"primary_goal":"reply","tasks":[{"kind":"direct_reply","goal":"reply"}],'
                '"should_call_tool":false,"confidence":0.9}'
            )

    plan = plan_intent(
        message="use knowledge base to explain malloc and calloc differences",
        engine=DirectReplyEngine(),
    )

    assert plan.source == "llm"
    assert plan.should_call_tool is False
    assert plan.tasks[0].kind == "direct_reply"


@pytest.mark.parametrize("message", [
    "用知识库查一下 malloc 和 calloc 的区别",
    "从RAG里查 malloc calloc",
    "请参考已导入文档检索 malloc calloc",
])
def test_explicit_knowledge_source_phrases_infer_knowledge_tool(message: str):
    assert infer_research_tools_from_message(message) == ["search_knowledge"]


def test_convert_job_search_to_research():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "job_search",
        0.82,
        True,
        ["search_external_jobs"],
        reasoning="Job search.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert plan.tasks[0].kind == "research"


def test_convert_career_planning_to_research():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "career_planning",
        0.75,
        True,
        ["search_external_jobs"],
        reasoning="Career planning.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert plan.tasks[0].kind == "research"


def test_convert_ambiguous_to_direct_reply():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "ambiguous",
        0.45,
        False,
        reasoning="Unclear intent.",
        reply_hint="clarify",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert plan.tasks[0].kind == "direct_reply"
    assert not plan.should_call_tool


def test_convert_current_date_to_direct_reply():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "current_date",
        0.99,
        True,
        ["get_current_date"],
        reasoning="Date query.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert plan.tasks[0].kind == "direct_reply"


def test_convert_preserves_primary_goal():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "job_match",
        0.9,
        True,
        ["match_jobs"],
        reasoning="User wants a backend job.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert "backend" in plan.primary_goal.lower() or "job" in plan.primary_goal.lower()


def test_convert_no_tool_calls_chat():
    from app.agent.intent_gate import IntentGateResult

    gate = IntentGateResult(
        "chat",
        0.95,
        False,
        reasoning="Small talk.",
    )
    plan = convert_rules_to_intent_plan(gate)
    assert not plan.should_call_tool


# Task kind validation


def test_task_kinds_are_valid():
    valid = TASK_KINDS
    assert "memory_context" in valid
    assert "research" in valid
    assert "job_match" in valid
    assert "resume_optimize" in valid
    assert "interview_start" in valid
    assert "profile_update" in valid
    assert "match_recall" in valid
    assert "direct_reply" in valid
    assert len(valid) == 8


# PlannnedTask validation


def test_planned_task_defaults():
    task = PlannedTask(kind="research", goal="Find jobs")
    assert task.confidence == 0.8
    assert task.inputs == {}
    assert task.requires_confirmation is False


def test_planned_task_custom():
    task = PlannedTask(
        kind="interview_start",
        goal="Start mock interview",
        confidence=0.9,
        inputs={"type": "technical"},
        requires_confirmation=True,
    )
    assert task.kind == "interview_start"
    assert task.confidence == 0.9
    assert task.inputs == {"type": "technical"}
    assert task.requires_confirmation is True


# IntentPlan validation


def test_intent_plan_defaults():
    plan = IntentPlan(primary_goal="Test")
    assert plan.tasks == []
    assert plan.missing_slots == []
    assert plan.should_call_tool is True
    assert plan.confidence == 0.8
    assert plan.reasoning == ""
    assert plan.source == "llm"
