"""Tests for round-3 generalization fixes discovered by independent holdout-v1."""

from app.agent.context import AgentContext
from app.agent.intent_gate import (
    classify_intent_by_rules,
    user_message_declines_job_search,
    user_message_declines_resume_workflow,
    user_message_requests_interview_consultation,
    user_message_requests_interview_workflow,
)
from app.agent.intent_planner import plan_intent
from app.agent.match_recall import (
    get_last_match_report,
    user_message_requests_match_recall,
)
from app.agent.session_target_role import clean_target_role_text


def test_verb_level_negation_on_job_and_resume():
    assert user_message_declines_job_search("先不要帮我找岗位，今天只想问个问题")
    assert user_message_declines_job_search("别给我推职位，今天只问一个概念问题")
    assert (
        classify_intent_by_rules("先不要帮我找岗位，今天只想问个问题").intent == "chat"
    )
    assert (
        classify_intent_by_rules("别给我推职位，今天只问一个概念问题").intent
        != "job_match"
    )
    assert user_message_declines_resume_workflow("先别改我的简历，把思路告诉我就行")
    assert user_message_declines_resume_workflow("简历保持原样，不要调用简历优化工具")


def test_consultation_and_negated_enter_are_not_start():
    assert user_message_requests_interview_consultation("模拟面试一般怎么计时和结束")
    assert (
        classify_intent_by_rules("我想请教模拟面试一般怎么计时和结束").intent == "chat"
    )
    assert not user_message_requests_interview_workflow("先别进入模拟")


def test_llm_negation_guard_blocks_job_and_resume_tasks():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return (
                '{"should_call_tool": true, "tasks": ['
                '{"kind": "job_match", "id": "m"},'
                '{"kind": "resume_optimize", "id": "r"},'
                '{"kind": "research", "id": "s", "research_tools": ["search_external_jobs"]}'
                "]}"
            )

    plan = plan_intent(
        message="别给我推职位，也别改我的简历", context_summary="", engine=FakeEngine()
    )
    kinds = [t.kind for t in plan.tasks]
    assert "job_match" not in kinds
    assert "resume_optimize" not in kinds
    assert plan.should_call_tool is False


def test_clean_target_strips_trailing_de():
    assert clean_target_role_text("安卓开发的") == "安卓开发"


def test_recall_fallback_to_search_results_without_fake_score():
    ctx = AgentContext()
    ctx.tool_results["search_external_jobs"] = {
        "jobs": [
            {
                "id": "e1",
                "title": "Python 后端开发工程师",
                "company": "甲公司",
                "city": "上海",
            },
            {
                "id": "e2",
                "title": "Python 开发工程师",
                "company": "乙公司",
                "city": "北京",
            },
        ]
    }
    assert user_message_requests_match_recall("刚看到的第一个岗位怎么样")
    report = get_last_match_report(ctx)
    assert report and report.get("source") == "search"
    from app.agent.match_recall import format_match_recall_reply

    reply = format_match_recall_reply(ctx, "第一个怎么样")
    assert "Python 后端开发工程师" in reply and "甲公司" in reply
    assert "匹配分 0" not in reply


def test_orchestrator_strips_negated_actions_on_non_none_actions():
    from app.agent.multi_agent.orchestrator import _strip_negated_workflow_actions
    from app.models import ChatAction

    actions = [
        ChatAction(actionType="start_interview", description="x"),
        ChatAction(actionType="match_jobs", description="y"),
    ]
    kept = _strip_negated_workflow_actions(
        actions, "模拟面试的流程和标准是什么？先别进入模拟"
    )
    assert [a.action_type for a in kept] == ["match_jobs"]


def test_response_composer_has_soft_experience_guard():
    import inspect

    from app.agent.response_composer import ResponseComposer

    src = inspect.getsource(ResponseComposer.chunks)
    assert "积累了经验" in src and "同义改写" in src and "学生项目" not in src
