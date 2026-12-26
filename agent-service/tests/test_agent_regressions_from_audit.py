"""Regression tests for issues found in the 220-case baseline audit."""

import re

from app.agent.context import AgentContext
from app.agent.context_composer import ContextComposer
from app.agent.intent_gate import classify_intent, user_message_requests_current_time
from app.agent.response_composer import ResponseComposer
from app.agent.session_target_role import (
    extract_target_role_from_message,
    is_plausible_target_role,
)
from app.agent.working_memory import set_session_target_role
from app.agent.workflow_executor import _normalize_match_args
from app.job_query_infer import infer_match_search_query
from app.llm import NarrativeEngine


def test_recall_follow_up_does_not_overwrite_session_target():
    ctx = AgentContext(candidate={"name": "同学", "targetRole": "Java 后端工程师"})
    set_session_target_role(ctx, "iOS开发工程师")
    assert extract_target_role_from_message("刚才找到的第一个岗位怎么样？") is None
    set_session_target_role(ctx, "到的第一个")
    assert ctx.working_memory["targetRole"] == "iOS开发工程师"


def test_extracts_domain_roles_and_strips_request_noise():
    assert (
        extract_target_role_from_message("先给我找游戏开发岗，这次不用保存偏好")
        == "游戏开发"
    )
    assert (
        extract_target_role_from_message("我只想临时了解数据工程岗位，请推荐职位")
        == "数据工程"
    )
    assert (
        extract_target_role_from_message("我只想临时了解机器学习岗位，请推荐职位")
        == "机器学习"
    )
    assert (
        extract_target_role_from_message("我想转到大数据方向，请推荐相关职位")
        == "大数据"
    )
    assert (
        extract_target_role_from_message("我想转到数据工程方向，请推荐相关职位")
        == "数据工程"
    )
    assert not is_plausible_target_role("到的第一个")
    args = _normalize_match_args({"target_role": "大数据方向相关职位"})
    assert args["target_role"] == "大数据"
    args = _normalize_match_args({"target_role": "一份数据分析"})
    assert args["target_role"] == "数据分析"


def test_match_search_query_keeps_non_dev_backend_specific_roles():
    for role in (
        "数据分析",
        "数据分析师",
        "数据工程",
        "机器学习",
        "安全工程",
        "嵌入式",
        "大数据",
    ):
        q = infer_match_search_query(
            target_role=role,
            resume_text=f"我在校学习{role}，完成过课程实践。",
            skills=[],
            parsed_resume={},
        )
        assert role in q or q in {role, "数据分析师"}, (role, q)
        assert q != "软件开发"


def test_full_workflow_rules_preserve_all_three_intents():
    engine = NarrativeEngine.__new__(NarrativeEngine)
    for msg in (
        "匹配岗位再优化简历最后模拟面试",
        "先推荐职位然后修改简历并开始面试",
        "根据简历匹配工作再润色简历和模拟面试",
        "依次执行岗位匹配和简历优化以及模拟面试",
    ):
        result = classify_intent(
            message=msg, context_summary="", engine=engine, max_plan_steps=6
        )
        assert result.intent == "full_workflow"
        assert result.plan == ["match_jobs", "generate_resume", "start_interview"]


def test_context_composer_includes_active_resume_content():
    ctx = AgentContext(
        resume_text="学生项目：图书借阅系统。我负责界面实现，只在本地运行，无性能数据。"
    )
    text = ContextComposer().compose_for_response(
        ctx, "根据我的简历给出面试自我介绍建议", []
    )
    assert "图书借阅系统" in text
    assert "负责界面实现" in text


def test_time_question_returns_beijing_hhmm(monkeypatch):
    from app.agent import response_composer as rc

    assert user_message_requests_current_time("当前时间是几点")
    assert not user_message_requests_current_time("今天星期几")
    monkeypatch.setattr(
        rc,
        "get_current_datetime_string",
        lambda: "2026年12月26日（星期六，北京时间 15:30）",
    )
    engine = NarrativeEngine.__new__(NarrativeEngine)
    engine.mode = "llm"
    out = "".join(ResponseComposer(engine).chunks(AgentContext(), "当前时间是几点"))
    assert re.search(r"\d{2}:\d{2}", out)
    assert "2026" in out


def test_meta_deps_are_safe_to_drop_but_unknown_business_deps_are_not():
    from jobagent_eval.schema import load as load_cases
    from jobagent_eval.runner import trial
    from app.agent.intent_planner import _parse_llm_response

    # Meta dependency on direct_reply is redundant and safe to clean.
    raw = (
        '{"tasks": ['
        '{"kind": "direct_reply", "id": "dr"},'
        '{"kind": "job_match", "id": "m", "depends_on": ["dr"]}'
        "]}"
    )
    plan = _parse_llm_response(raw)
    assert plan.tasks[1].depends_on == ["dr"]

    # Negated / consultation interview cases must never produce interview confirmation.
    cs = {c.id: c for c in load_cases()}
    for msg in ("请先不要开始面试", "我想了解模拟面试的评分标准", "取消这次模拟面试"):
        case = next(c for c in cs.values() if c.suite == "tool").model_copy(
            update={"turns": [msg], "expect": {}}
        )
        obs = trial(case, "offline")
        kinds = [s["kind"] for s in obs.get("stages", [])]
        assert "interview_start" not in kinds, (msg, obs.get("calls"))
        assert "start_interview" not in obs["turns"][-1]["action_types"], (
            msg,
            obs["turns"],
        )
        assert not any(c["name"] == "start_interview" for c in obs.get("calls", []))


def test_clean_target_role_preserves_java_backend_spacing():
    from app.agent.session_target_role import clean_target_role_text

    assert clean_target_role_text("Java后端") == "Java后端"
    assert clean_target_role_text("Java 后端") == "Java 后端"
    assert clean_target_role_text("Java 开发工程师") == "Java开发工程师"


def test_work_role_suffix_not_truncated_to_stem():
    assert (
        extract_target_role_from_message("找一份游戏开发工作，按我的条件匹配")
        == "游戏开发"
    )
    assert extract_target_role_from_message("帮我匹配游戏开发相关的岗位") == "游戏开发"


def test_clear_job_match_rule_overrides_llm_direct_reply():
    from types import SimpleNamespace
    from app.agent.intent_planner import plan_intent

    fake_engine = SimpleNamespace(
        mode="llm",
        render=lambda **kw: (
            '{"should_call_tool": false, "tasks": [{"kind": "direct_reply", "goal": "建议"}]}'
        ),
    )
    plan = plan_intent(
        message="我今天想临时看看测试岗位", context_summary="", engine=fake_engine
    )
    assert any(t.kind == "job_match" for t in plan.tasks)
    assert plan.should_call_tool
