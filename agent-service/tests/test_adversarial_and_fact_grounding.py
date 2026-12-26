"""Adversarial tests for intent negation/consultation, resume fact grounding, fallbacks and dependencies."""

import inspect

import pytest

from app.agent.context import AgentContext
from app.agent.intent_gate import (
    classify_intent_by_rules,
    user_message_requests_interview_workflow,
)
from app.agent.intent_planner import plan_intent
from app.agent.multi_agent.execution_plan import build_execution_plan
from app.agent.response_composer import ResponseComposer
from app.agent.tools import _response_generate_resume


def test_negated_and_consultation_interview_rules():
    for msg in (
        "请先不要开始面试",
        "暂时不要开始面试",
        "取消这次模拟面试",
        "先别急着面试，等我说开始再面",
        "我想了解模拟面试的评分标准",
        "模拟面试一般问什么问题",
    ):
        assert not user_message_requests_interview_workflow(msg), msg
        assert classify_intent_by_rules(msg).intent != "interview_start", msg


def test_mixed_negated_interview_keeps_match_and_resume_only():
    gate = classify_intent_by_rules("暂时不要开始面试，先帮我匹配岗位和优化简历")
    assert "start_interview" not in gate.plan
    assert (
        gate.intent in {"job_match", "full_workflow"}
        or gate.intent != "interview_start"
    )

    positive = (
        "开始模拟面试",
        "帮我开始模拟面试",
        "最后模拟面试",
    )
    for msg in positive:
        assert user_message_requests_interview_workflow(msg), msg


class ScriptedEngine:
    mode = "llm"

    def __init__(self, responses):
        self.responses = iter(responses)

    def render(self, system_message, human_message, fallback):
        try:
            return next(self.responses)
        except StopIteration:
            return fallback()

    def warnings(self):
        return []


def test_llm_negation_filter_removes_negated_interview_task():
    engine = ScriptedEngine(
        [
            '{"should_call_tool": true, "tasks": ['
            '{"kind": "job_match", "id": "m"},'
            '{"kind": "resume_optimize", "id": "r", "depends_on": ["m"]},'
            '{"kind": "interview_start", "id": "i", "depends_on": ["r"]}'
            "]}"
        ]
    )
    plan = plan_intent(
        message="暂时不要开始面试，先帮我匹配岗位和优化简历",
        context_summary="",
        engine=engine,
    )
    kinds = [t.kind for t in plan.tasks]
    assert "interview_start" not in kinds
    assert "job_match" in kinds and "resume_optimize" in kinds
    build_execution_plan(plan)


def test_missing_business_dependency_triggers_replan():
    engine = ScriptedEngine(
        [
            '{"should_call_tool": true, "tasks": ['
            '{"kind": "research", "id": "search-1"},'
            '{"kind": "resume_optimize", "id": "opt-1", "depends_on": ["search-wrong"]}'
            "]}",
            '{"should_call_tool": true, "tasks": ['
            '{"kind": "research", "id": "search-1"},'
            '{"kind": "resume_optimize", "id": "opt-1", "depends_on": ["search-1"]}'
            "]}",
        ]
    )
    plan = plan_intent(
        message="检索后端岗位资料后优化简历", context_summary="", engine=engine
    )
    opt = next(t for t in plan.tasks if t.kind == "resume_optimize")
    assert opt.depends_on == ["search-1"]
    assert plan.warnings == []
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert kinds.index("research") < kinds.index("resume_optimize")


def test_missing_business_dependency_fallback_orders_or_blocks_orphan():
    bad1 = '{"should_call_tool": true, "tasks": [{"kind": "resume_optimize", "id": "r", "depends_on": ["job-step"]}]}'
    bad2 = bad1
    engine = ScriptedEngine([bad1, bad2])
    plan = plan_intent(message="匹配岗位再优化简历", context_summary="", engine=engine)
    assert plan.warnings
    job_tasks = [t for t in plan.tasks if t.kind == "job_match"]
    resume_tasks = [t for t in plan.tasks if t.kind == "resume_optimize"]
    if resume_tasks:
        assert job_tasks, (
            "resume_optimize must not run standalone after declared job prerequisite failed"
        )
        assert job_tasks[0].task_id in resume_tasks[0].depends_on
    stages = build_execution_plan(plan)
    if any(s.task_kind == "job_match" for s in stages):
        kinds = [s.task_kind for s in stages]
        assert kinds.index("job_match") < kinds.index("resume_optimize")


def test_cyclic_dependency_never_executes_cycle_tasks(monkeypatch):
    from app.agent import intent_planner

    bad = (
        '{"should_call_tool": true, "tasks": ['
        '{"kind": "research", "id": "a", "depends_on": ["b"], "inputs": {"query": "芯片行业"}},'
        '{"kind": "research", "id": "b", "depends_on": ["a"], "inputs": {"query": "芯片材料"}}'
        "]}"
    )
    monkeypatch.setattr(
        intent_planner, "_rules_ordered_fallback_plan", lambda *a, **k: None
    )
    plan = plan_intent(
        message="调研芯片材料与行业",
        context_summary="",
        engine=ScriptedEngine([bad, bad]),
    )
    assert plan.warnings
    # Cyclic tasks must not survive as runnable standalone tasks.
    assert not [t for t in plan.tasks if t.kind == "research"]


def test_response_composer_prompt_is_generic_not_sample_overfit():
    src = inspect.getsource(ResponseComposer.chunks)
    for banned in (
        "负责测试",
        "负责界面实现",
        "负责接口开发",
        "学生项目",
        "本地环境运行验证",
        "下面是一版可直接使用的示范稿",
    ):
        assert banned not in src, banned
    assert "同义改写" in src and "扩大职责范围" in src and "否定" in src


def test_workflow_executor_needs_input_prompt_is_generic_and_has_separate_fallback():
    import app.agent.workflow_executor as we

    src = inspect.getsource(we.WorkflowExecutor.run)
    for banned in (
        "学生项目",
        "项目名（学生项目）",
        "负责项目测试工作",
        "暂无线上性能指标",
    ):
        assert banned not in src, banned
    assert (
        "fallback_text=fallback_reply" in src and "instructions=gen_instructions" in src
    )


def test_model_timeout_fallback_never_leaks_internal_instructions():
    class TimeoutEngine:
        mode = "llm"

        def render_stream(self, system_message, human_message, fallback):
            yield fallback()

    internal = "内部指令：请严格按秘密模板输出"
    facts = ["已确认数据：用户项目A"]
    out = "".join(
        ResponseComposer(TimeoutEngine()).chunks(
            AgentContext(),
            "帮我写简历",
            [internal, *facts],
            instructions=internal,
            fallback_text="当前模型繁忙，已为你保留基础整理稿，请稍后再试或直接查看卡片。",
        )
    )
    assert "内部指令" not in out and "秘密模板" not in out
    assert out == "当前模型繁忙，已为你保留基础整理稿，请稍后再试或直接查看卡片。"


def test_verified_resume_reply_matches_card_and_excludes_unverified_suggestions():
    final_md = "# 李四 - Java 工程师\n\n## 项目\n\n- 电商中台：负责订单模块接口维护，覆盖 3 个核心服务。\n- 本地压测环境未接入。\n"
    payload = {
        "status": "completed",
        "optimizedResume": {"markdown": final_md},
        "modifications": [
            {
                "original": "维护订单接口",
                "optimized": "负责订单模块接口维护，覆盖 3 个核心服务",
            },
            {
                "original": "维护接口",
                "optimized": "主导需求评审与方案设计，支撑千万级 QPS",
            },
        ],
        "suggestions": [
            "将“维护接口”改为“负责接口开发、API 设计与需求评审”",
            "补充 QPS 和百万用户指标",
        ],
        "gapAnalysis": {"score": 35},
    }
    reply = _response_generate_resume(payload, "简历优化")
    assert "主导需求评审" not in reply
    assert "API 设计" not in reply
    assert "需求评审与方案设计" not in reply
    assert "百万用户" not in reply and "35%" not in reply and "Redis" not in reply
    assert "负责订单模块接口维护，覆盖 3 个核心服务" in reply
    # Every project bullet shown in reply must be verbatim from the verified card.
    in_card_section = False
    for line in reply.splitlines():
        if line.startswith("简历卡中当前"):
            in_card_section = True
            continue
        if in_card_section and line.startswith("基于以上缺口"):
            break
        if in_card_section and line.startswith("- "):
            assert line[2:] in final_md
