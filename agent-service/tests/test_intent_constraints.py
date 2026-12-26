from __future__ import annotations


from app.agent.context import AgentContext
from app.agent.intent_constraints import (
    IntentConstraints,
    build_intent_constraints,
    filter_actions_by_constraints,
)
from app.agent.intent_gate import (
    user_message_declines_interview,
    user_message_declines_resume_workflow,
    user_message_requests_resume_workflow,
)
from app.agent.intent_planner import plan_intent
from app.models import ChatAction


def test_structured_json_matches_user_examples():
    ic1 = build_intent_constraints("不要虚构数据帮我改简历。")
    assert ic1.to_dict() == {
        "requestedActions": ["generate_resume"],
        "forbiddenActions": [],
        "constraints": ["禁止虚构数据", "仅使用已有事实"],
    }

    ic2 = build_intent_constraints("只给我修改建议，不要直接生成简历。")
    d2 = ic2.to_dict()
    assert d2["requestedActions"] == ["resume_review"]
    assert d2["forbiddenActions"] == ["generate_resume"]

    ic3 = build_intent_constraints("简历暂时别生成新版本，把建议告诉我就行")
    assert "resume_review" in ic3.requested_actions
    assert "generate_resume" in ic3.forbidden_actions

    ic4 = build_intent_constraints("撤销这次模拟面试的安排，别再弹确认了")
    assert "start_interview" in ic4.forbidden_actions

    ic5 = build_intent_constraints("不允许现在启动面试，除非我后面明确确认")
    assert "start_interview" in ic5.forbidden_actions
    assert "start_interview" not in ic5.requested_actions

    assert IntentConstraints.from_dict(ic1.to_dict()) == ic1


def test_decline_functions_do_not_confuse_constraint_with_resume_negation():
    assert user_message_declines_resume_workflow("不要虚构数据帮我改简历。") is False
    assert user_message_requests_resume_workflow("不要虚构数据帮我改简历。") is True
    assert user_message_declines_resume_workflow("简历暂时别生成新版本，把建议告诉我就行") is True
    assert user_message_declines_interview("撤销这次模拟面试的安排，别再弹确认了") is True
    assert user_message_declines_interview("不允许现在启动面试，除非我后面明确确认") is True
    # Positive controls never get misread as declines.
    assert user_message_declines_interview("确认现在开始模拟面试") is False
    assert user_message_declines_resume_workflow("帮我改简历，不要虚构数据") is False


def test_planner_drops_forbidden_tasks_from_llm_plan():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return (
                '{"should_call_tool": true, "tasks": ['
                '{"kind": "resume_optimize", "id": "r"},'
                '{"kind": "direct_reply", "id": "d"}'
                "]}"
            )

    plan = plan_intent(message="简历暂时别生成新版本，把建议告诉我就行", engine=FakeEngine())
    kinds = [t.kind for t in plan.tasks]
    assert "resume_optimize" not in kinds
    assert "direct_reply" in kinds
    assert plan.should_call_tool is False

    class ResumeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return '{"should_call_tool": true, "tasks": [{"kind": "resume_optimize", "id": "r"}]}'

    plan2 = plan_intent(message="不要虚构数据帮我改简历", engine=ResumeEngine())
    assert "resume_optimize" in [t.kind for t in plan2.tasks]
    assert plan2.should_call_tool is True


def test_tool_executor_stage_blocks_forbidden_tools(monkeypatch):
    from app.agent.chat_tool_runtime import ChatToolRuntime
    from app.tool_execution import ToolExecutor

    calls = []

    def fake_execute(self, registry, config):
        calls.append(config.tool_name)
        yield "result", {"status": "ok"}

    monkeypatch.setattr(ToolExecutor, "execute_registry_events", fake_execute)
    ctx = AgentContext()
    ctx.intent_constraints = build_intent_constraints("只给我修改建议，不要直接生成简历。")
    from types import SimpleNamespace
    runtime = ChatToolRuntime.__new__(ChatToolRuntime)
    runtime.registry = SimpleNamespace()
    runtime._execution_config = lambda name, args, context, confirmed=False: SimpleNamespace(tool_name=name)

    # execute_events guard
    events = runtime.execute_events("generate_resume", {}, ctx)
    out = list(events)
    assert out == []
    assert calls == []

    # run_tool guard (no running trace, no execute_events, no tool_calls recorded)
    result = runtime.run_tool("generate_resume", {}, ctx, metadata={})
    assert list(result) == []
    assert calls == []
    assert ctx.tool_calls == []

    # Also accepts camelCase dict stored on context directly.
    ctx2 = AgentContext()
    ctx2.intent_constraints = {
        "requestedActions": [],
        "forbiddenActions": ["start_interview"],
        "constraints": [],
    }
    list(runtime.execute_events("start_interview", {}, ctx2))
    list(runtime.execute_events("match_jobs", {}, ctx2))
    assert calls == ["match_jobs"]


def test_ui_action_filtering_and_transient_turn_scope():
    actions = [
        ChatAction(actionType="start_interview", description="开始面试"),
        ChatAction(actionType="confirm_tool:generate_resume", description="确认生成"),
        ChatAction(actionType="match_jobs", description="匹配岗位"),
    ]
    ic = build_intent_constraints("简历别改，面试也别开")
    kept = filter_actions_by_constraints(actions, ic)
    assert [a.action_type for a in kept] == ["match_jobs"]

    from app.agent.multi_agent.orchestrator import _strip_negated_workflow_actions

    stripped = _strip_negated_workflow_actions(actions, "不允许现在启动面试，除非我后面明确确认")
    assert all(a.action_type != "start_interview" for a in stripped)

    ctx = AgentContext()
    ctx.intent_constraints = ic
    assert "intent_constraints" not in ctx.to_dict()
    # Next turn recomputes fresh constraints instead of inheriting old forbids.
    next_ic = build_intent_constraints("现在确认开始模拟面试")
    assert "start_interview" not in next_ic.forbidden_actions
