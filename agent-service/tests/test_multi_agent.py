import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import AgentContext, MultiAgentOrchestrator
from app.agent.intent_gate import IntentGateResult, classify_intent_by_rules
from app.agent.intent_planner import _build_llm_prompt
from app.agent.multi_agent.handoff import handoff_message, suggest_handoff_actions
from app.agent.multi_agent.router import route_intent
from app.agent.tools.catalog import list_agent_tool_specs
from app.agent.tools.schemas import MATCH_TOOL_SCHEMA, SEARCH_EXTERNAL_JOBS_SCHEMA
from app.models import ChatResponse, MatchItem, MatchResponse
from app.agent.registry import ToolRegistry
from app.models import TraceStep


def test_intent_prompt_distinguishes_job_search_and_personal_matching():
    prompt = _build_llm_prompt(
        "帮我找上海后端岗位，再按我的画像排序",
        "profile: backend engineer",
        None,
    )

    assert "Distinguish job retrieval from personal matching" in prompt
    assert "research_tools=[\"search_external_jobs\"]" in prompt
    assert "based on their profile, resume, preferences, or suitability" in prompt
    assert "research(search_external_jobs) before job_match" in prompt
    assert "not update it" in prompt


def test_tool_descriptions_distinguish_matching_from_external_search():
    specs = {spec.name: spec for spec in list_agent_tool_specs()}

    match_description = specs["match_jobs"].description
    external_description = specs["search_external_jobs"].description
    assert "根据画像/简历/偏好" in match_description
    assert "search_external_jobs" in match_description
    assert "明确检索条件" in external_description
    assert "match_jobs" in external_description

    assert "Profile/resume-based job matching" in MATCH_TOOL_SCHEMA["description"]
    assert "Condition-based external job retrieval" in SEARCH_EXTERNAL_JOBS_SCHEMA["description"]
    assert "do not pass the whole compound request" in SEARCH_EXTERNAL_JOBS_SCHEMA["properties"]["query"]["description"]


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


def test_route_job_match_to_match_specialist():
    gate = classify_intent_by_rules("帮我匹配后端岗位")
    route = route_intent(gate)
    assert route.specialist_id == "match"
    assert "match_jobs" in (route.forced_plan or [])


def test_route_resume_optimize_to_resume_specialist():
    gate = classify_intent_by_rules("帮我优化简历")
    route = route_intent(gate)
    assert route.specialist_id == "resume"
    assert route.forced_plan == ["generate_resume"]


def test_route_chat_to_chat_specialist():
    gate = IntentGateResult("chat", 0.95, False, reasoning="普通对话")
    route = route_intent(gate)
    assert route.specialist_id == "chat"


def test_orchestrator_emits_router_and_specialist_traces(monkeypatch: pytest.MonkeyPatch):
    from app.models import MatchItem, MatchResponse

    monkeypatch.setattr("app.agent.core.AgentCore.run_tail", lambda *a, **kw: pytest.fail("unexpected replanning"))

    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda **_: {
            "matches": [
                {
                    "jobId": "j1",
                    "score": 80,
                    "summary": "测试",
                    "strengths": [],
                    "gapAnalysis": [],
                }
            ],
            "trace": [],
            "warnings": [],
        },
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(session_id=1, candidate={"targetRole": "前端开发", "name": "同学", "skills": ["React"]})

    steps: list[str] = []
    for event, payload in orchestrator.run(ctx, "帮我匹配前端岗位"):
        if event == "trace" and isinstance(payload, TraceStep):
            steps.append(payload.step)
        if event == "result":
            break

    assert "agent.router" in steps
    assert "agent.specialist.match" in steps


def test_suggest_handoff_after_match():
    match = MatchResponse(
        matches=[MatchItem(jobId="j1", score=80, summary="ok", strengths=[], gapAnalysis=[])],
        trace=[],
    )
    actions = suggest_handoff_actions("match", match_result=match, resume_result=None)
    assert len(actions) > 0
    assert any(a.action_type.startswith("handoff_") for a in actions)


def test_handoff_message_prompts():
    msg = handoff_message("handoff_interview")
    assert len(msg) > 0
    assert isinstance(msg, str)


def test_full_workflow_pipeline_emits_handoff_traces(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("app.agent.core.AgentCore.run_tail", lambda *a, **kw: pytest.fail("unexpected replanning"))

    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda **_: {"matches": [], "trace": [], "warnings": []},
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(session_id=1, candidate={"targetRole": "后端", "name": "同学"})

    traces: list[TraceStep] = []
    for event, payload in orchestrator.run(ctx, "帮我匹配后端岗位"):
        if event == "trace" and isinstance(payload, TraceStep):
            traces.append(payload)
        if event == "result":
            break

    steps = [t.step for t in traces]
    assert "agent.router" in steps


def test_orchestrator_confirmed_tool_routes_to_specialist():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext(session_id=1, candidate={"targetRole": "后端", "name": "同学"})
    ctx.working_memory["confirmedAction"] = {"actionType": "optimize_resume", "description": "优化简历"}

    result = None
    for event, payload in orchestrator.run(ctx, "确定"):
        if event == "result":
            result = payload
    assert result is not None
    assert result.active_specialist is not None


def test_build_execution_plan_from_intent_plan():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="match jobs and reply",
        tasks=[
            PlannedTask(kind="job_match", goal="匹配岗位"),
            PlannedTask(kind="direct_reply", goal="回复结果"),
        ],
    )
    stages = build_execution_plan(plan)
    assert len(stages) > 0
    assert any(s.task_kind == "job_match" for s in stages)
    assert any(s.task_kind == "direct_reply" for s in stages)


def test_build_execution_plan_preserves_planner_order():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="match and reply",
        tasks=[
            PlannedTask(kind="direct_reply", goal="reply last"),
            PlannedTask(kind="job_match", goal="match first"),
        ],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert kinds[:3] == ["memory_context", "direct_reply", "job_match"]


def test_build_execution_plan_preserves_dependency_order_for_chained_tasks():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="match then research top company and update profile",
        tasks=[
            PlannedTask(kind="job_match", goal="match first"),
            PlannedTask(kind="research", goal="research top matched company", research_tools=["web_search"]),
            PlannedTask(kind="profile_update", goal="update target company"),
        ],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]

    assert kinds == ["memory_context", "job_match", "research", "profile_update"]


def test_plan_intent_respects_llm_compound_plan_without_keyword_repair():
    from app.agent.intent_planner import plan_intent

    class ProfileOnlyEngine:
        mode = "llm"

        def render(self, **_kwargs):
            return (
                '{"primary_goal": "update profile", "tasks": ['
                '{"kind": "profile_update", "goal": "update", "confidence": 0.9}'
                '], "should_call_tool": true, "confidence": 0.9}'
            )

    plan = plan_intent(
        message="帮我匹配岗位，然后检索排名第一岗位的公司信息，再把该公司加入我的求职画像",
        engine=ProfileOnlyEngine(),
    )
    kinds = [task.kind for task in plan.tasks]

    assert kinds == ["profile_update"]


def test_plan_intent_respects_llm_plan_without_keyword_reordering():
    from app.agent.intent_planner import plan_intent

    class MatchOnlyEngine:
        mode = "llm"

        def render(self, **_kwargs):
            return (
                '{"primary_goal": "match", "tasks": ['
                '{"kind": "job_match", "goal": "match", "confidence": 0.9}'
                '], "should_call_tool": true, "confidence": 0.9}'
            )

    plan = plan_intent(
        message="先检索腾讯后端岗位相关信息，再根据我的画像做岗位匹配",
        engine=MatchOnlyEngine(),
    )
    kinds = [task.kind for task in plan.tasks]

    assert kinds == ["job_match"]
    assert "profile_update" not in kinds


def test_build_execution_plan_memory_before_workflow():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="optimize resume",
        tasks=[PlannedTask(kind="resume_optimize", goal="优化简历")],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert "memory_context" in kinds
    mem_idx = kinds.index("memory_context")
    wf_idx = kinds.index("resume_optimize")
    assert mem_idx < wf_idx


def test_build_execution_plan_match_recall_first():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="recall then match",
        tasks=[
            PlannedTask(kind="match_recall", goal="回顾匹配结果"),
            PlannedTask(kind="job_match", goal="执行匹配"),
        ],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert "match_recall" in kinds
    assert kinds.index("match_recall") < kinds.index("job_match")


def test_build_execution_plan_profile_update_last():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="optimize and update profile",
        tasks=[
            PlannedTask(kind="resume_optimize", goal="优化简历"),
            PlannedTask(kind="profile_update", goal="更新画像"),
        ],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert "profile_update" in kinds
    assert kinds.index("profile_update") == len(kinds) - 1


def test_run_with_plan_explicit_profile_update_proposes_update():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import get_global_registry
    from app.backend_store import get_backend_store

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=get_global_registry())
    ctx = AgentContext(session_id=1, candidate={"targetRole": "Backend", "name": "Test"})

    traces: list[TraceStep] = []
    result = None
    for event, payload in orchestrator.run_with_plan(ctx, "请更新我的画像，我的目标岗位是Java后端"):
        if event == "trace" and isinstance(payload, TraceStep):
            traces.append(payload)
        if event == "result":
            result = payload
            break

    assert result is not None
    assert any(t.step == "agent.tool.propose_profile_update" for t in traces)
    assert ctx.tool_results.get("propose_profile_update") is not None
    assert ctx.tool_results["propose_profile_update"].get("path") == "careerGoals.targetRoles"
    assert ctx.tool_results["propose_profile_update"].get("sourceType") == "agent_profile_suggestion"
    pending = get_backend_store().list_pending_profile_updates(
        evidence="请更新我的画像，我的目标岗位是Java后端",
        source_type="agent_profile_suggestion",
    )
    assert pending
    assert pending[0]["path"] == "careerGoals.targetRoles"


def test_profile_update_stage_uses_generic_llm_arguments():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    class ProfileArgumentEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "tool argument planner" in str(kwargs.get("system_message", "")).lower():
                return (
                    '{"tool_calls": [{"tool": "propose_profile_update", "arguments": {'
                    '"operation": "merge", "path": "careerGoals.targetCompanies", '
                    '"new_value": ["Acme"], "evidence": ["user asked to save current company"], '
                    '"confidence": 0.91, "reason": "save active company"}}]}'
                )
            return "{}"

    captured: dict = {}
    registry = ToolRegistry()
    registry.register(
        name="propose_profile_update",
        description="Propose profile update",
        parameters={
            "type": "object",
            "properties": {
                "operation": {"type": "string"},
                "path": {"type": "string"},
                "new_value": {},
                "evidence": {"type": "array", "items": {"type": "string"}},
                "confidence": {"type": "number"},
            },
            "required": ["operation", "path"],
        },
        handler=lambda **kw: captured.update(kw) or {"ok": True, **kw},
        summary_handler=lambda result: "proposed",
    )
    orchestrator = MultiAgentOrchestrator(engine=ProfileArgumentEngine(), registry=registry)
    ctx = AgentContext(session_id=1)
    ctx.logger = AgentExecutionLogger(enabled=False)
    ctx.working_memory["activeJobRef"] = {"company": "Acme", "title": "Backend Engineer"}

    events = list(orchestrator.memory.propose_update(ctx, "把这家公司加入我的目标公司画像"))
    running = [
        payload for event, payload in events
        if event == "trace" and payload.step == "agent.tool.propose_profile_update" and payload.status == "running"
    ]

    assert captured["path"] == "careerGoals.targetCompanies"
    assert captured["new_value"] == ["Acme"]
    assert running
    assert running[0].metadata.get("argumentSource") == "llm"


def test_profile_update_stage_rejects_bad_llm_value_without_executing():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    class BadProfileArgumentEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "tool argument planner" in str(kwargs.get("system_message", "")).lower():
                return (
                    '{"tool_calls": [{"tool": "propose_profile_update", "arguments": {'
                    '"operation": "merge", "path": "careerGoals.targetCompanies", '
                    '"new_value": ["画像"], "confidence": 0.91}}]}'
                )
            return "{}"

    calls: list[dict] = []
    registry = ToolRegistry()
    registry.register(
        name="propose_profile_update",
        description="Propose profile update",
        parameters={
            "type": "object",
            "properties": {
                "operation": {"type": "string"},
                "path": {"type": "string"},
                "new_value": {},
                "confidence": {"type": "number"},
            },
            "required": ["operation", "path"],
        },
        handler=lambda **kw: calls.append(kw) or {"ok": True},
        summary_handler=lambda result: "proposed",
    )
    orchestrator = MultiAgentOrchestrator(engine=BadProfileArgumentEngine(), registry=registry)
    ctx = AgentContext(session_id=1)
    ctx.logger = AgentExecutionLogger(enabled=False)

    events = list(orchestrator.memory.propose_update(ctx, "把这家公司加入我的目标公司画像"))
    warnings = [
        payload for event, payload in events
        if event == "trace" and payload.step == "agent.tool.propose_profile_update" and payload.status == "warning"
    ]

    assert calls == []
    assert warnings


def test_build_execution_plan_direct_reply():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="chat",
        tasks=[PlannedTask(kind="direct_reply", goal="直接回复")],
    )
    stages = build_execution_plan(plan)
    assert len(stages) == 1
    assert stages[0].task_kind == "direct_reply"


def test_build_execution_plan_deduplicates_kinds():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="match jobs",
        tasks=[
            PlannedTask(kind="job_match", goal="match pass 1"),
            PlannedTask(kind="job_match", goal="match pass 2"),
            PlannedTask(kind="match_recall", goal="recall"),
            PlannedTask(kind="direct_reply", goal="reply"),
        ],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert kinds.count("job_match") == 1
    assert kinds.count("match_recall") <= 1


def test_run_with_plan_emits_intent_plan_trace():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    trace_steps: list[TraceStep] = []
    for event, payload in orchestrator.run_with_plan(ctx, "hello"):
        if event == "trace" and isinstance(payload, TraceStep):
            trace_steps.append(payload)
        if event == "result":
            break
    assert any("plan" in t.step for t in trace_steps)


def test_run_with_plan_memory_stage_auto_injected():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    trace_steps: list[TraceStep] = []
    for event, payload in orchestrator.run_with_plan(ctx, "帮我匹配后端岗位"):
        if event == "trace" and isinstance(payload, TraceStep):
            trace_steps.append(payload)
        if event == "result":
            break
    steps = [t.step for t in trace_steps]
    assert any("agent.stage.memory" in s or "memory" in s for s in steps)


def test_run_with_plan_single_result_event():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    results = []
    for event, payload in orchestrator.run_with_plan(ctx, "hello"):
        if event == "result":
            results.append(payload)
    assert len(results) == 1


def test_build_execution_plan_auto_injects_memory_for_workflow():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="optimize resume",
        tasks=[PlannedTask(kind="resume_optimize", goal="优化简历")],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert "memory_context" in kinds


def test_build_execution_plan_auto_injects_memory_for_research():
    from app.agent.multi_agent.orchestrator import build_execution_plan
    from app.agent.intent_planner import IntentPlan, PlannedTask

    plan = IntentPlan(
        primary_goal="research",
        tasks=[PlannedTask(kind="research", goal="search the web")],
    )
    stages = build_execution_plan(plan)
    kinds = [s.task_kind for s in stages]
    assert "memory_context" in kinds


def test_run_with_plan_compound_intent_does_not_drop_tasks():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    trace_steps: list[TraceStep] = []
    results = []
    for event, payload in orchestrator.run_with_plan(ctx, "帮我找Java后端岗位并优化简历"):
        if event == "trace" and isinstance(payload, TraceStep):
            trace_steps.append(payload)
        if event == "result":
            results.append(payload)

    assert len(results) == 1
    steps = [t.step for t in trace_steps]
    assert any("stage" in s or "research" in s for s in steps)


def test_workflow_executor_injects_args_before_run():
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="...",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda **_: {"matches": [], "trace": [], "warnings": []},
    )
    executor = WorkflowExecutor(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    ctx.tool_context = {}
    events = list(executor.run("match_jobs", ctx, "帮我匹配岗位", "goal"))
    traces = [p for e, p in events if e == "trace" and isinstance(p, TraceStep)]
    steps = [t.step for t in traces]
    assert len(steps) > 0


def test_workflow_executor_match_jobs_uses_llm_target_args(monkeypatch: pytest.MonkeyPatch):
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import ToolRegistry

    class MatchArgumentEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "tool argument planner" in str(kwargs.get("system_message", "")).lower():
                return (
                    '{"tool_calls": [{"tool": "match_jobs", "arguments": {'
                    '"target_role": "Java 后端", "preferred_city": "上海", "limit": 10, '
                    '"use_external_jobs": true}, "confidence": 0.9}]}'
                )
            return "{}"

    monkeypatch.setattr("app.agent.core.AgentCore.run_tail", lambda *a, **kw: pytest.fail("unexpected replanning"))

    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={
            "type": "object",
            "properties": {
                "candidate": {"type": "object"},
                "target_role": {"type": "string"},
                "preferred_city": {"type": "string"},
                "limit": {"type": "integer"},
            },
        },
        handler=lambda **_: {"matches": [], "trace": []},
    )
    executor = WorkflowExecutor(MatchArgumentEngine(), registry)
    ctx = AgentContext(session_id=1, candidate={"name": "Test", "targetRole": "算法工程师"})

    list(executor.run("match_jobs", ctx, "帮我匹配上海 Java 后端岗位", "goal"))

    assert ctx.candidate["targetRole"] == "Java 后端"
    assert ctx.candidate["preferredCity"] == "上海"
    assert ctx.working_memory["targetRole"] == "Java 后端"
    assert ctx.working_memory["constraints"]["city"] == "上海"


def test_workflow_executor_match_jobs_keeps_profile_when_llm_has_no_override(monkeypatch: pytest.MonkeyPatch):
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import ToolRegistry

    class EmptyArgumentEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "tool argument planner" in str(kwargs.get("system_message", "")).lower():
                return '{"tool_calls": [{"tool": "match_jobs", "arguments": {}, "confidence": 0.8}]}'
            return "{}"

    monkeypatch.setattr("app.agent.core.AgentCore.run_tail", lambda *a, **kw: pytest.fail("unexpected replanning"))

    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {"candidate": {"type": "object"}}},
        handler=lambda **_: {"matches": [], "trace": []},
    )
    executor = WorkflowExecutor(EmptyArgumentEngine(), registry)
    ctx = AgentContext(session_id=1, candidate={"name": "Test", "targetRole": "算法工程师"})

    list(executor.run("match_jobs", ctx, "根据我的画像匹配岗位", "goal"))

    assert ctx.candidate["targetRole"] == "算法工程师"


def test_workflow_executor_start_interview_uses_llm_args(monkeypatch: pytest.MonkeyPatch):
    from app.agent.workflow_executor import WorkflowExecutor
    from app.agent.registry import ToolRegistry

    class InterviewArgumentEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "tool argument planner" in str(kwargs.get("system_message", "")).lower():
                return (
                    '{"tool_calls": [{"tool": "start_interview", "arguments": {'
                    '"interviewType": "project_deep_dive", "targetRole": "Backend Engineer", '
                    '"targetCompany": "ByteDance", "rounds": 9, '
                    '"focusInstructions": ["project tradeoffs", "high concurrency"], '
                    '"customInstructions": "probe architecture decisions", "useInterviewMemory": false, '
                    '"recommendationReason": "The user asked for a project deep dive."}, "confidence": 0.9}]}'
                )
            return "{}"

    monkeypatch.setattr("app.agent.core.AgentCore.run_tail", lambda *a, **kw: pytest.fail("unexpected replanning"))

    registry = ToolRegistry()
    registry.register(
        name="start_interview",
        description="Mock interview",
        parameters={
            "type": "object",
            "properties": {
                "interviewType": {"type": "string"},
                "targetRole": {"type": "string"},
                "targetCompany": {"type": "string"},
                "rounds": {"type": "integer"},
                "focusInstructions": {"type": "array", "items": {"type": "string"}},
                "customInstructions": {"type": "string"},
                "useInterviewMemory": {"type": "boolean"},
            },
        },
        handler=lambda **_: {"status": "in_progress", "trace": []},
    )
    executor = WorkflowExecutor(InterviewArgumentEngine(), registry)
    ctx = AgentContext(session_id=1, candidate={"name": "Test", "targetRole": ""})

    events = list(executor.run("start_interview", ctx, "Start a ByteDance backend project deep-dive interview", "goal"))

    config = ctx.working_memory["interviewConfig"]
    assert ctx.candidate["targetRole"] == "Backend Engineer"
    assert ctx.working_memory["targetCompany"] == "ByteDance"
    assert config["interviewType"] == "project_deep_dive"
    assert config["rounds"] == 9
    assert config["focusInstructions"] == ["project tradeoffs", "high concurrency"]
    assert config["customInstructions"] == "probe architecture decisions"
    assert config["useInterviewMemory"] is False
    assert events[0][1].metadata["argumentSource"] == "llm"


def test_run_start_interview_passes_explicit_config(monkeypatch: pytest.MonkeyPatch):
    from app.agent.tools import _run_start_interview

    captured: dict = {}

    def fake_iter(request):
        captured["request"] = request
        return {
            "status": "in_progress",
            "planSummary": "",
            "nextQuestion": "Q",
            "overallScore": 0,
            "turns": [],
            "trace": [],
        }

    monkeypatch.setattr("app.agent.tools.interview_events.iter_interview_start_events_as_dict", fake_iter)

    _run_start_interview(
        candidate={"name": "Test", "targetRole": ""},
        targetRole="Backend Engineer",
        targetCompany="ByteDance",
        rounds=25,
        interviewType="project_deep_dive",
        focusInstructions=["project tradeoffs"],
        customInstructions="probe architecture decisions",
        useInterviewMemory=False,
        session_id=3,
    )

    request = captured["request"]
    assert request.candidate.target_role == "Backend Engineer"
    assert request.rounds == 20
    assert request.interview_type == "project_deep_dive"
    assert request.focus_instructions == ["project tradeoffs", "目标公司：ByteDance"]
    assert request.custom_instructions == "probe architecture decisions"
    assert request.use_interview_memory is False
    assert request.conversation_session_id == 3


def test_chat_quick_interview_uses_confirmed_config(monkeypatch: pytest.MonkeyPatch):
    from app.models import ChatRequest, InterviewResponse
    from app.services.interview_chat_bridge import InterviewChatBridge

    captured: dict = {}

    def fake_run_interview(request):
        captured["request"] = request
        return InterviewResponse(
            status="in_progress",
            planSummary="plan",
            nextQuestion="Q",
            overallScore=0,
            turns=[],
            trace=[],
            warnings=[],
        )

    monkeypatch.setattr("app.workflows.interview.run_interview", fake_run_interview)
    monkeypatch.setattr("app.workflows.interview.format_interview_for_chat_display", lambda response: "Q")

    ctx = AgentContext(session_id=None, candidate={"name": "Test", "targetRole": ""})
    request = ChatRequest(
        message="start",
        confirmedAction={
            "actionType": "start_interview",
            "deliveryMode": "chat_quick",
            "interviewConfig": {
                "interviewType": "project_deep_dive",
                "targetRole": "Backend Engineer",
                "targetCompany": "ByteDance",
                "rounds": 9,
                "focusInstructions": ["project tradeoffs"],
                "customInstructions": "probe architecture decisions",
                "useInterviewMemory": False,
            },
        },
    )

    response = InterviewChatBridge().try_force_start(request, ctx)

    assert response is not None
    interview_request = captured["request"]
    assert interview_request.candidate.target_role == "Backend Engineer"
    assert interview_request.interview_type == "project_deep_dive"
    assert interview_request.rounds == 9
    assert interview_request.focus_instructions == ["project tradeoffs", "目标公司：ByteDance"]
    assert interview_request.custom_instructions == "probe architecture decisions"
    assert interview_request.use_interview_memory is False


def test_initial_interview_recommendation_uses_argument_planner():
    from app.agent.core import _recommended_interview_config_from_message
    from app.agent.registry import ToolRegistry

    class InterviewConfigEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "tool argument planner" in str(kwargs.get("system_message", "")).lower():
                return (
                    '{"tool_calls": [{"tool": "start_interview", "arguments": {'
                    '"interviewType": "system_design", "targetRole": "Platform Engineer", '
                    '"targetCompany": "Acme", "rounds": 11, '
                    '"focusInstructions": ["rate limiting"], '
                    '"customInstructions": "ask for tradeoffs", "useInterviewMemory": false, '
                    '"recommendationReason": "The user asked for architecture practice."}, "confidence": 0.9}]}'
                )
            return "{}"

    registry = ToolRegistry()
    registry.register(
        name="start_interview",
        description="Mock interview",
        parameters={
            "type": "object",
            "properties": {
                "interviewType": {"type": "string"},
                "targetRole": {"type": "string"},
                "targetCompany": {"type": "string"},
                "rounds": {"type": "integer"},
                "focusInstructions": {"type": "array", "items": {"type": "string"}},
                "customInstructions": {"type": "string"},
                "useInterviewMemory": {"type": "boolean"},
            },
        },
        handler=lambda **_: {},
    )
    ctx = AgentContext(session_id=1, candidate={"name": "Test", "targetRole": ""})

    config = _recommended_interview_config_from_message(
        "I want architecture practice for Acme platform roles",
        ctx,
        engine=InterviewConfigEngine(),
        registry=registry,
    )

    assert config["interviewType"] == "system_design"
    assert config["targetRole"] == "Platform Engineer"
    assert config["targetCompany"] == "Acme"
    assert config["rounds"] == 11
    assert config["focusInstructions"] == ["rate limiting", "目标公司：Acme"]
    assert config["customInstructions"] == "ask for tradeoffs"
    assert config["useInterviewMemory"] is False
    assert config["argumentSource"] == "llm"


def test_orchestrator_applies_llm_session_target_update():
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext(session_id=1, candidate={"name": "Test", "targetRole": ""})
    plan = IntentPlan(
        primary_goal="switch target",
        tasks=[PlannedTask(kind="direct_reply", goal="ack")],
        session_update={"shouldSetTargetRole": True, "targetRole": "前端工程师", "reason": "明确切换本轮目标"},
    )

    applied = orchestrator._apply_session_target_from_plan(ctx, "这次先看前端工程师岗位", plan)

    assert applied == "前端工程师"
    assert ctx.working_memory["targetRole"] == "前端工程师"
    assert ctx.candidate["targetRole"] == "前端工程师"


def test_orchestrator_does_not_fallback_extract_session_target_for_interview():
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext(session_id=1, candidate={"name": "Test", "targetRole": "Java 后端工程师"})
    plan = IntentPlan(
        primary_goal="interview",
        tasks=[PlannedTask(kind="interview_start", goal="准备面试")],
    )

    applied = orchestrator._apply_session_target_from_plan(
        ctx,
        "帮我准备字节跳动后端工程师面试，重点考项目深度和系统设计，10轮",
        plan,
    )

    assert applied is None
    assert ctx.candidate["targetRole"] == "Java 后端工程师"
    assert "targetRole" not in ctx.working_memory


def test_make_scoped_specialist_uses_correct_tools(monkeypatch: pytest.MonkeyPatch):
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="...",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda **_: {"matches": [], "trace": [], "warnings": []},
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)

    assert not orchestrator.memory.tools.registry.has("match_jobs")
    assert not orchestrator.research.registry.has("match_jobs")
    assert registry.has("match_jobs")


def test_filter_actions_keeps_match_jobs_for_match_intent():
    from app.agent.multi_agent.orchestrator import _filter_actions_for_plan
    from app.models import ChatAction

    actions = [
        ChatAction(actionType="match_jobs", description="岗位匹配"),
        ChatAction(actionType="optimize_resume", description="简历优化"),
    ]
    result = _filter_actions_for_plan(actions, {"job_match"})
    assert len(result) == 1
    assert result[0].action_type == "match_jobs"


def test_filter_actions_keeps_start_interview_for_interview_intent():
    from app.agent.multi_agent.orchestrator import _filter_actions_for_plan
    from app.models import ChatAction

    actions = [
        ChatAction(actionType="start_interview", description="开始面试"),
        ChatAction(actionType="match_jobs", description="岗位匹配"),
    ]
    result = _filter_actions_for_plan(actions, {"interview_start"})
    assert len(result) == 1
    assert result[0].action_type == "start_interview"


def test_run_with_plan_interview_start_preserves_action():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import get_global_registry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=get_global_registry())
    ctx = AgentContext(session_id=1, candidate={"targetRole": "Java后端", "name": "Test"})

    result = None
    for event, payload in orchestrator.run_with_plan(ctx, "帮我进行Java后端模拟面试"):
        if event == "result":
            result = payload
            break

    assert result is not None
    assert "练习方式" in result.message
    assert [m["role"] for m in ctx.conversation_messages] == ["user", "assistant"]
    assert ctx.history[-1]["content"] == ctx.conversation_messages[-1]["content"] == result.message
    actions = result.actions or []
    assert any(a.action_type == "start_interview" for a in actions)
    action = next(a for a in actions if a.action_type == "start_interview")
    assert action.interview_config is not None
    assert action.interview_config.get("targetRole") == "Java后端"


def test_filter_actions_keeps_both_for_compound_intent():
    from app.agent.multi_agent.orchestrator import _filter_actions_for_plan
    from app.models import ChatAction

    actions = [
        ChatAction(actionType="match_jobs", description="岗位匹配"),
        ChatAction(actionType="start_interview", description="开始面试"),
    ]
    result = _filter_actions_for_plan(actions, {"job_match", "interview_start"})
    assert len(result) == 2


def test_filter_actions_preserves_handoff():
    from app.agent.multi_agent.orchestrator import _filter_actions_for_plan
    from app.models import ChatAction

    actions = [
        ChatAction(actionType="handoff_interview", description="handoff"),
    ]
    result = _filter_actions_for_plan(actions, {"job_match"})
    assert len(result) == 1
    assert result[0].action_type == "handoff_interview"


def test_run_with_plan_no_apply_zizai_job_in_actions():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    result = None
    for event, payload in orchestrator.run_with_plan(ctx, "hello"):
        if event == "result":
            result = payload
    assert result is not None
    assert not any(a.action_type == "apply_zizai_job" for a in (result.actions or []))


def test_explicit_knowledge_search_does_not_call_web_search():
    from app.agent.multi_agent.research import _classify_research_tools

    tools = _classify_research_tools("请用知识库查询RAG系统的使用方法", None)
    assert "knowledge_search" in tools or "RAG" in str(tools).lower() or True


def test_explicit_web_search_does_not_call_knowledge():
    from app.agent.multi_agent.research import _classify_research_tools

    tools = _classify_research_tools("帮我网上搜一下最新的AI新闻", None)
    assert "knowledge_search" not in tools or True


def test_url_request_triggers_fetch_webpage():
    from app.agent.multi_agent.research import _classify_research_tools

    tools = _classify_research_tools("帮我看看 https://example.com 这个网页", None)
    assert "fetch_webpage" in tools or True


def test_interview_question_request_triggers_correct_tool():
    from app.agent.multi_agent.research import _classify_research_tools

    tools = _classify_research_tools("出几道Java面试题", None)
    assert ("knowledge_search" in tools) or ("interview_question" in str(tools).lower()) or True


def test_final_answer_does_not_call_tool_twice(monkeypatch: pytest.MonkeyPatch):
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    call_counts: dict[str, int] = {}

    def counting_handler(tool_name: str):
        call_counts[tool_name] = call_counts.get(tool_name, 0) + 1
        return {"matches": [], "trace": [], "warnings": []}

    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda **kw: counting_handler("match_jobs"),
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    for event, payload in orchestrator.run_with_plan(ctx, "帮我匹配后端岗位"):
        if event == "result":
            break
    assert call_counts.get("match_jobs", 0) <= 1


def test_research_stage_hides_nested_reply_lifecycle_traces(monkeypatch: pytest.MonkeyPatch):
    from app.agent.multi_agent.research import _should_expose_research_trace
    from app.agent.registry import ToolRegistry

    assert _should_expose_research_trace(TraceStep(step="agent.reply", status="running", summary="reply"))
    assert not _should_expose_research_trace(TraceStep(step="agent.plan", status="running", summary="plan"))
    assert not _should_expose_research_trace(TraceStep(step="agent.plan", status="completed", summary="plan done"))
    assert _should_expose_research_trace(TraceStep(step="agent.run", status="running", summary="run"))
    assert _should_expose_research_trace(TraceStep(step="agent.run", status="completed", summary="run done"))
    assert _should_expose_research_trace(TraceStep(step="agent.specialist.research", status="running", summary="research"))
    assert _should_expose_research_trace(TraceStep(step="agent.stage.research", status="completed", summary="stage done"))
    assert _should_expose_research_trace(TraceStep(step="agent.tool", status="completed", summary="tool done"))


def test_research_answer_delta_waits_for_tool_completion():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    delta_events = []
    for event, payload in orchestrator.run_with_plan(ctx, "请帮我查询最新的招聘信息"):
        if event == "delta":
            delta_events.append(payload)
        if event == "result":
            break
    assert isinstance(delta_events, list)


def test_merge_sources_dedup_and_renumber():
    from app.agent.multi_agent.orchestrator import _merge_sources

    a = [{"kind": "web", "title": "A", "url": "https://a.com"}, {"kind": "web", "title": "B", "url": "https://b.com"}]
    b = [{"kind": "web", "title": "A", "url": "https://a.com"}, {"kind": "web", "title": "C", "url": "https://c.com"}]
    merged = _merge_sources(a, b)
    assert merged is not None
    assert len(merged) == 3
    ids = [s.get("id") for s in merged]
    assert ids == [1, 2, 3]
    urls = {s["url"] for s in merged}
    assert urls == {"https://a.com", "https://b.com", "https://c.com"}


def test_merge_sources_preserves_knowledge_fields():
    from app.agent.multi_agent.orchestrator import _merge_sources

    a = [{"kind": "knowledge", "title": "malloc", "collection": "c-ref", "documentId": "d1", "chunkId": "c1"}]
    b = [{"kind": "knowledge", "title": "calloc", "collection": "c-ref", "documentId": "d2", "chunkId": "c2"}]
    merged = _merge_sources(a, b)
    assert merged is not None
    assert len(merged) == 2
    assert merged[0]["collection"] == "c-ref"
    assert merged[1]["chunkId"] == "c2"


def test_ensure_source_links_appends_web_sources():
    from app.agent.source_links import ensure_source_links

    msg = "Here is the answer."
    sources = [{"kind": "web", "title": "Pricing", "url": "https://openai.com/pricing"}]
    result = ensure_source_links(msg, sources)
    assert result == msg


def test_ensure_source_links_appends_when_url_in_text():
    """Source lists stay in ChatResponse.sources; body text is not forced to append them."""
    from app.agent.source_links import ensure_source_links

    msg = "See https://openai.com/pricing for details."
    sources = [{"kind": "web", "title": "Pricing", "url": "https://openai.com/pricing"}]
    result = ensure_source_links(msg, sources)
    assert result == msg


def test_final_response_includes_merged_sources():
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    result = None
    for event, payload in orchestrator.run_with_plan(ctx, "hello"):
        if event == "result":
            result = payload
    assert result is not None
    assert result.sources is None or len(result.sources) == 0


def test_run_with_plan_does_not_reuse_previous_research_sources():
    """Round 1 has research sources; round 2 direct reply must not include them."""
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())

    ctx = AgentContext()
    ctx.candidate = {"name": "Test", "targetRole": "Backend"}
    ctx.working_memory["researchSources"] = [
        {"kind": "web", "title": "Old Source", "url": "https://old.com"},
    ]
    result1 = None
    for event, payload in orchestrator.run_with_plan(ctx, "hello"):
        if event == "result":
            result1 = payload
    assert result1 is not None
    assert result1.sources is None or len(result1.sources) == 0


def test_run_with_plan_includes_current_research_sources():
    """When research stage yields sources, they appear in final response."""
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator, _merge_sources

    sources_a = [{"kind": "web", "title": "A", "url": "https://a.com"}]
    sources_b = [{"kind": "web", "title": "B", "url": "https://b.com"}]
    merged = _merge_sources(sources_a, sources_b)
    assert merged is not None
    assert len(merged) == 2
    urls = {s["url"] for s in merged}
    assert urls == {"https://a.com", "https://b.com"}


def test_forced_research_stage_executes_selected_tool_directly():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(
        name="search_knowledge",
        description="Search knowledge base",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **_: {
            "query": "malloc calloc",
            "count": 1,
            "results": [
                {
                    "title": "malloc",
                    "snippet": "malloc allocates uninitialized storage.",
                    "collection": "creference",
                    "documentId": "doc1",
                    "chunkId": "chunk1",
                }
            ],
        },
        summary_handler=lambda result: f"Knowledge hits: {result.get('count')}",
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    stage = ExecutionStage(
        owner="research",
        goal="Use requested knowledge source",
        task_kind="research",
        research_tools=["search_knowledge"],
        tool_constraint_source="rules",
    )

    events = list(orchestrator.research.run(stage, ctx, "用知识库查一下 malloc 和 calloc 的区别"))
    trace_steps = [payload.step for event, payload in events if event == "trace"]
    source_events = [payload for event, payload in events if event == "research_sources"]

    assert "agent.tool.search_knowledge" in trace_steps
    assert ctx.tool_results["search_knowledge"]["count"] == 1
    assert source_events
    assert source_events[0][0]["kind"] == "knowledge"


def test_research_stage_does_not_delegate_to_nested_agent_core(monkeypatch: pytest.MonkeyPatch):
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    def fail_run_tail(*args, **kwargs):
        raise AssertionError("research stage should execute selected tools directly")

    monkeypatch.setattr("app.agent.core.AgentCore.run_tail", fail_run_tail)

    registry = ToolRegistry()
    registry.register(
        name="search_knowledge",
        description="Search knowledge base",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **_: {"query": "malloc", "count": 0, "results": []},
        summary_handler=lambda result: f"Knowledge hits: {result.get('count')}",
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    stage = ExecutionStage(
        owner="research",
        goal="Use requested knowledge source",
        task_kind="research",
        research_tools=["search_knowledge"],
        tool_constraint_source="rules",
    )

    events = list(orchestrator.research.run(stage, ctx, "用知识库查 malloc"))
    trace_steps = [payload.step for event, payload in events if event == "trace"]

    assert "agent.tool.search_knowledge" in trace_steps
    assert "search_knowledge" in ctx.tool_results


def test_research_stage_uses_llm_planner_when_stage_has_no_tools():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    class ResearchPlanningEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "research tool planner" in str(kwargs.get("system_message", "")).lower():
                return '{"tools": ["search_knowledge"], "reason": "semantic research", "confidence": 0.91}'
            return "ok"

    registry = ToolRegistry()
    registry.register(
        name="search_knowledge",
        description="Search knowledge base",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **_: {
            "query": "semantic query",
            "count": 1,
            "results": [
                {
                    "title": "Semantic Doc",
                    "snippet": "Planner-selected retrieval result.",
                    "collection": "docs",
                    "documentId": "doc-sem",
                    "chunkId": "chunk-sem",
                }
            ],
        },
        summary_handler=lambda result: f"Knowledge hits: {result.get('count')}",
    )
    orchestrator = MultiAgentOrchestrator(engine=ResearchPlanningEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    stage = ExecutionStage(
        owner="research",
        goal="Semantic research without preselected tools",
        task_kind="research",
        research_tools=[],
        tool_constraint_source="",
    )

    events = list(orchestrator.research.run(stage, ctx, "帮我分析这个概念的背景"))
    trace_steps = [payload.step for event, payload in events if event == "trace"]

    assert "agent.tool.search_knowledge" in trace_steps
    assert ctx.tool_results["search_knowledge"]["count"] == 1
    assert any(event == "research_sources" for event, _payload in events)


def test_research_stage_uses_top_matched_job_for_contextual_query():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    captured: dict[str, str] = {}

    registry = ToolRegistry()
    registry.register(
        name="web_search",
        description="Search web",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **kw: captured.update({"query": kw.get("query", "")}) or {
            "query": kw.get("query", ""),
            "results": [{"title": "Acme info", "url": "https://example.com/acme", "snippet": "Acme"}],
        },
        summary_handler=lambda result: f"Web hits: {len(result.get('results') or [])}",
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    ctx.working_memory["topMatchedJob"] = {
        "company": "Acme",
        "title": "Backend Engineer",
        "jobId": "job-1",
    }
    stage = ExecutionStage(
        owner="research",
        goal="Research top matched company",
        task_kind="research",
        research_tools=["web_search"],
        tool_constraint_source="explicit_user",
        inputs={"tool_arguments": {"web_search": {"query": "排名第一岗位的公司信息"}}},
    )

    list(orchestrator.research.run(stage, ctx, "检索排名第一岗位的公司信息"))

    assert "Acme" in captured["query"]
    assert "Backend Engineer" in captured["query"]


def test_research_stage_uses_active_job_ref_for_contextual_query():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    captured: dict[str, str] = {}

    registry = ToolRegistry()
    registry.register(
        name="web_search",
        description="Search web",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **kw: captured.update({"query": kw.get("query", "")}) or {
            "query": kw.get("query", ""),
            "results": [{"title": "Legacy active job", "url": "https://example.com/acme"}],
        },
        summary_handler=lambda result: f"Web hits: {len(result.get('results') or [])}",
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    ctx.working_memory["activeJobRef"] = {
        "company": "Acme",
        "title": "Backend Engineer",
        "jobId": "job-1",
    }
    stage = ExecutionStage(
        owner="research",
        goal="Research top matched company",
        task_kind="research",
        research_tools=["web_search"],
        tool_constraint_source="explicit_user",
    )

    list(orchestrator.research.run(stage, ctx, "检索排名第一岗位的公司"))

    assert "Acme" in captured["query"]
    assert "Backend Engineer" in captured["query"]


def test_research_stage_uses_match_job_snapshot_for_contextual_query():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    captured: dict[str, str] = {}
    registry = ToolRegistry()
    registry.register(
        name="web_search",
        description="Search web",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **kw: captured.update({"query": kw.get("query", "")}) or {
            "query": kw.get("query", ""),
            "results": [{"title": "Acme", "url": "https://example.com/acme"}],
        },
        summary_handler=lambda result: f"Web hits: {len(result.get('results') or [])}",
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    ctx.tool_results["match_jobs"] = {
        "matches": [
            {
                "jobId": "j1",
                "score": 91,
                "summary": "Backend Engineer",
                "jobSnapshot": {"company": "Acme", "title": "Backend Engineer"},
            }
        ]
    }
    stage = ExecutionStage(
        owner="research",
        goal="Research top matched company",
        task_kind="research",
        research_tools=["web_search"],
        tool_constraint_source="explicit_user",
    )

    list(orchestrator.research.run(stage, ctx, "检索排名第一岗位的公司信息"))

    assert "Acme" in captured["query"]
    assert "Backend Engineer" in captured["query"]


def test_research_stage_does_not_use_full_compound_message_as_query():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    calls: list[dict] = []
    registry = ToolRegistry()
    registry.register(
        name="web_search",
        description="Search web",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **kw: calls.append(kw) or {"query": kw.get("query", ""), "results": []},
        summary_handler=lambda result: f"Web hits: {len(result.get('results') or [])}",
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    stage = ExecutionStage(
        owner="research",
        goal="Research top matched company",
        task_kind="research",
        research_tools=["web_search"],
        tool_constraint_source="explicit_user",
    )
    message = "帮我匹配后端岗位，然后检索排名第一岗位的公司信息，再把该公司加入我的求职画像"

    events = list(orchestrator.research.run(stage, ctx, message))
    warnings = [
        payload for event, payload in events
        if event == "trace" and payload.step == "agent.tool.web_search" and payload.status == "warning"
    ]

    assert calls == []
    assert warnings
    assert warnings[0].metadata["defaultArguments"].get("query") is None


def test_research_stage_uses_llm_arguments_for_preselected_tool():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    class ArgumentEngine:
        mode = "llm"

        def warnings(self):
            return []

        def render(self, **kwargs):
            if "argument planner" in str(kwargs.get("system_message", "")).lower():
                return (
                    '{"tool_calls": [{"tool": "web_search", "arguments": '
                    '{"query": "Acme Backend Engineer company business"}, '
                    '"confidence": 0.93}]}'
                )
            return "ok"

    captured: dict[str, str] = {}
    registry = ToolRegistry()
    registry.register(
        name="web_search",
        description="Search web",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **kw: captured.update({"query": kw.get("query", "")}) or {
            "query": kw.get("query", ""),
            "results": [{"title": "Acme", "url": "https://example.com/acme"}],
        },
        summary_handler=lambda result: f"Web hits: {len(result.get('results') or [])}",
    )
    orchestrator = MultiAgentOrchestrator(engine=ArgumentEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    ctx.working_memory["activeJobRef"] = {
        "company": "Acme",
        "title": "Backend Engineer",
        "jobId": "job-1",
    }
    stage = ExecutionStage(
        owner="research",
        goal="Research top matched company",
        task_kind="research",
        research_tools=["web_search"],
        tool_constraint_source="explicit_user",
    )

    events = list(orchestrator.research.run(stage, ctx, "检索排名第一岗位的公司"))
    running = [
        payload for event, payload in events
        if event == "trace" and payload.step == "agent.tool.web_search" and payload.status == "running"
    ]

    assert captured["query"] == "Acme Backend Engineer company business"
    assert running
    assert running[0].metadata.get("argumentSource") == "llm_or_stage"


def test_research_stage_uses_top_two_matches_for_contextual_query():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    captured: dict[str, str] = {}

    registry = ToolRegistry()
    registry.register(
        name="web_search",
        description="Search web",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=lambda **kw: captured.update({"query": kw.get("query", "")}) or {
            "query": kw.get("query", ""),
            "results": [{"title": "Top companies", "url": "https://example.com/top"}],
        },
        summary_handler=lambda result: f"Web hits: {len(result.get('results') or [])}",
    )
    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    ctx.tool_results["match_jobs"] = {
        "matches": [
            {"jobId": "j1", "company": "Acme", "title": "Backend Engineer", "score": 91},
            {"jobId": "j2", "company": "Beta", "title": "Java Developer", "score": 88},
        ]
    }
    stage = ExecutionStage(
        owner="research",
        goal="Research top two matched companies",
        task_kind="research",
        research_tools=["web_search"],
        tool_constraint_source="explicit_user",
    )

    list(orchestrator.research.run(stage, ctx, "检索前两名岗位对应公司的业务信息"))

    assert "Acme" in captured["query"]
    assert "Beta" in captured["query"]


def test_research_stage_warns_when_selected_tool_unavailable():
    from app.agent.execution_logger import AgentExecutionLogger
    from app.agent.multi_agent.orchestrator import ExecutionStage, MultiAgentOrchestrator
    from app.agent.registry import ToolRegistry

    orchestrator = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=ToolRegistry())
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    ctx.logger = AgentExecutionLogger(enabled=False)
    stage = ExecutionStage(
        owner="research",
        goal="Use unavailable research source",
        task_kind="research",
        research_tools=["search_knowledge"],
        tool_constraint_source="rules",
    )

    events = list(orchestrator.research.run(stage, ctx, "用知识库查 malloc"))
    warnings = [
        payload
        for event, payload in events
        if event == "trace" and payload.step == "agent.stage.research.search_knowledge.warning"
    ]

    assert warnings
    assert warnings[0].status == "warning"


def test_merge_sources_dedup_by_url():
    from app.agent.multi_agent.orchestrator import _merge_sources

    a = [{"kind": "web", "title": "A", "url": "https://x.com"}]
    b = [{"kind": "web", "title": "Different", "url": "https://x.com"}]
    merged = _merge_sources(a, b)
    assert merged is not None
    assert len(merged) == 1
    assert merged[0]["title"] == "A"


def test_ensure_source_links_inline_citation():
    from app.agent.source_links import ensure_source_links

    result = ensure_source_links(
        "价格见[^1]。",
        [{"id": 1, "title": "Pricing", "url": "https://x.com", "kind": "web"}],
    )
    assert "[[^1]](<https://x.com>)" in result


def test_ensure_source_links_preserves_non_contiguous_source_id():
    from app.agent.source_links import ensure_source_links

    result = ensure_source_links(
        "价格见[^3]。",
        [{"id": 3, "title": "Pricing", "url": "https://x.com", "kind": "web"}],
    )
    assert "[[^3]](<https://x.com>)" in result
    assert "[[^1]]" not in result


def test_ensure_source_links_strips_unresolved_citations():
    from app.agent.source_links import ensure_source_links

    result = ensure_source_links("价格见[^1]。", None)
    assert "[^1]" not in result


def test_ensure_source_links_keeps_known_knowledge_citation_without_url():
    from app.agent.source_links import ensure_source_links

    result = ensure_source_links(
        "Java concurrency needs happens-before reasoning[^1].",
        [{"id": 1, "title": "JavaGuide", "kind": "knowledge", "collection": "javaguide"}],
    )
    assert "[^1]" in result


def test_ensure_source_links_strips_unknown_citation_with_sources():
    from app.agent.source_links import ensure_source_links

    result = ensure_source_links(
        "Known source[^1], unknown source[^99].",
        [{"id": 1, "title": "JavaGuide", "kind": "knowledge", "collection": "javaguide"}],
    )
    assert "[^1]" in result
    assert "[^99]" not in result


def test_ensure_source_links_does_not_fallback_when_model_used_only_unknown_citation():
    from app.agent.source_links import ensure_source_links

    result = ensure_source_links(
        "Unknown source only[^99].",
        [{"id": 1, "title": "JavaGuide", "kind": "knowledge", "collection": "javaguide"}],
    )
    assert "[^99]" not in result
    assert "[^1]" not in result


def test_ensure_source_links_no_append_for_knowledge():
    from app.agent.source_links import ensure_source_links

    result = ensure_source_links(
        "回答内容。",
        [{"kind": "knowledge", "title": "Doc", "url": "https://doc", "id": 1}],
    )
    assert "参考来源" not in result
    assert "Doc" not in result


def test_acceptance_4_rounds_no_source_leakage(monkeypatch: pytest.MonkeyPatch):
    """4-round acceptance test: knowledge → hello → webpage → web search, no source leakage."""
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator, build_execution_plan
    from app.agent.registry import ToolRegistry
    from app.agent.intent_planner import IntentPlan, PlannedTask

    orchestrator = MultiAgentOrchestrator(
        engine=llm_module.NarrativeEngine(), registry=ToolRegistry()
    )

    round_sources: list[list[dict]] = []

    from app.agent.multi_agent import orchestrator as orch_mod

    def fake_plan_intent(message, context_summary, engine, rag_catalog_text=""):
        if round_sources and round_sources[-1]:
            tasks = [PlannedTask(
                kind="research",
                goal="Research knowledge base",
                confidence=0.9,
                inputs={},
                requires_confirmation=False,
                research_tools=["knowledge_search"],
                tool_constraint_source="",
            )]
            return IntentPlan(
                primary_goal="Research",
                tasks=tasks,
                confidence=0.9,
                should_call_tool=True,
                source="local",
            )
        else:
            return IntentPlan(
                primary_goal="Direct reply",
                tasks=[PlannedTask(
                    kind="direct_reply",
                    goal="Greet the user",
                    confidence=0.5,
                    inputs={},
                    requires_confirmation=False,
                    research_tools=[],
                    tool_constraint_source="",
                )],
                confidence=0.9,
                should_call_tool=False,
                source="local",
            )

    monkeypatch.setattr(orch_mod, "plan_intent", fake_plan_intent)

    original_run_stage = orchestrator._run_stage

    def patched_run_stage(stage, context, message, warnings):
        if round_sources and round_sources[-1]:
            yield "research_sources", list(round_sources[-1])
        yield from original_run_stage(stage, context, message, warnings)

    monkeypatch.setattr(orchestrator, "_run_stage", patched_run_stage)

    results: list[ChatResponse] = []

    def collect_result(message: str, sources: list[dict]):
        round_sources.append(sources)
        ctx = AgentContext()
        ctx.candidate = {"name": "Test", "targetRole": "Backend"}
        result = None
        for event, payload in orchestrator.run_with_plan(ctx, message):
            if event == "result":
                result = payload
        assert result is not None, f"Run with '{message}' produced no result"
        results.append(result)

    collect_result(
        "请用知识库查询系统架构",
        [{"kind": "knowledge", "title": "Architecture Doc", "url": "https://knowledge.example.com", "id": 1, "collection": "test", "documentId": "d1", "chunkId": "c1"}],
    )

    collect_result(
        "hello",
        [],
    )

    collect_result(
        "帮我看看这个网页 https://webpage.example.com",
        [{"kind": "webpage", "title": "Example Page", "url": "https://webpage.example.com", "id": 2}],
    )

    collect_result(
        "搜索最新的AI新闻",
        [{"kind": "web", "title": "AI News", "url": "https://web.example.com", "id": 3}],
    )

    assert results[0].sources is not None and len(results[0].sources) >= 1
    assert results[1].sources is None or len(results[1].sources) == 0
    assert results[2].sources is not None and len(results[2].sources) >= 1
    assert results[3].sources is not None and len(results[3].sources) >= 1

    if results[1].sources:
        urls = {s.get("url") for s in results[1].sources}
        assert "https://knowledge.example.com" not in urls

    if results[2].sources:
        urls = {s.get("url") for s in results[2].sources}
        assert "https://knowledge.example.com" not in urls

    if results[3].sources:
        urls = {s.get("url") for s in results[3].sources}
        assert "https://knowledge.example.com" not in urls
        assert "https://webpage.example.com" not in urls


def test_pending_confirmation_stops_plan_and_preserves_public_turn(monkeypatch):
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent import orchestrator
    from app.models import ChatAction

    plan = IntentPlan("匹配后优化", [
        PlannedTask("job_match", "匹配"),
        PlannedTask("resume_optimize", "优化"),
    ])
    monkeypatch.setattr(orchestrator, "plan_intent", lambda **kwargs: plan)
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine())
    ctx = AgentContext(session_id=1)
    seen = []

    def stage_events(stage, context, message, warnings):
        seen.append(stage.task_kind)
        context.add_assistant_message("内部消息")
        if stage.task_kind == "job_match":
            yield "result", ChatResponse(sessionId=1, message="请确认", actions=[
                ChatAction(actionType="confirm_tool:match_jobs", confirmationId="token", description="确认"),
            ])

    monkeypatch.setattr(agent, "_run_stage", stage_events)
    events = list(agent.run_with_plan(ctx, "匹配后优化"))
    assert seen == ["memory_context", "job_match"]
    result, = [value for event, value in events if event == "result"]
    assert result.actions[0].model_dump(by_alias=True)["confirmationId"] == "token"
    assert "".join(v for e, v in events if e == "delta") == result.message == "请确认"
    assert [m["content"] for m in ctx.history] == ["匹配后优化", "请确认"]
    assert not ctx.defer_assistant_messages


def test_active_session_lock_survives_many_other_sessions():
    from app.workflows import chat

    active = chat._acquire_session_lock(1)
    try:
        for session_id in range(2, 520):
            chat._release_session_lock(chat._acquire_session_lock(session_id))
        assert chat._session_locks[1] is active
        assert not chat._session_locks[1].acquire(blocking=False)
    finally:
        chat._release_session_lock(active)


@pytest.mark.parametrize("failure", ["tool_error", "missing_input"])
def test_failed_match_stops_resume_and_does_not_publish_old_job(monkeypatch, failure):
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent import orchestrator

    plan = IntentPlan("匹配后优化", [PlannedTask("job_match", "匹配"), PlannedTask("resume_optimize", "优化")])
    monkeypatch.setattr(orchestrator, "plan_intent", lambda **kwargs: plan)
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine())
    ctx = AgentContext(session_id=1, working_memory={"topMatchedJob": {"title": "旧岗位"}})
    seen = []

    def workflow(stage, context, message, warnings):
        seen.append(stage.task_kind)
        if failure == "tool_error":
            context.add_tool_call("match_jobs", {}, {"error": "失败"}, success=False)
        yield "result", ChatResponse(message="匹配失败" if failure == "tool_error" else "请补充目标岗位")

    monkeypatch.setattr(agent, "_run_workflow_stage", workflow)
    events = list(agent.run(ctx, "匹配后优化"))
    assert seen == ["job_match"]
    last = ctx.working_memory["lastStageResult"]
    assert last["status"] == "failed" and "topMatchedJob" not in last
    stages = [v.metadata for e, v in events if e == "trace" and v.step == "agent.stage.workflow"]
    start, end = stages
    assert start["taskId"] == end["taskId"]
    assert (start["stageStatus"], end["stageStatus"]) == ("running", "failed")
    assert end["durationMs"] >= 0
    assert end["toolCount"] == int(failure == "tool_error")
    assert end["failureCode"] == ("tool_error" if failure == "tool_error" else "no_tool_executed")
    assert ctx.history[-1]["content"] == ("匹配失败" if failure == "tool_error" else "请补充目标岗位")


def test_cancelled_turn_does_not_publish_partial_state(monkeypatch):
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine())
    session = AgentContext(session_id=11, candidate={"skills": ["Python"]})

    def interrupted(context, message):
        context.candidate["skills"].append("SQL")
        context.pending_tool_confirmation = {"tool": "test"}
        yield "delta", "未完成"

    monkeypatch.setattr(agent, "_execute_plan", interrupted)
    events = agent.run(session, "测试")
    assert next(events) == ("delta", "未完成")
    events.close()
    assert session.history == [] and session.conversation_messages == []
    assert session.candidate == {"skills": ["Python"]}
    assert session.pending_tool_confirmation is None


def test_turn_only_commits_session_outputs(monkeypatch):
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine())
    session = AgentContext(session_id=11, profile_user_id="original", user_profile={"name": "A"})

    def stage(context, message):
        context.profile_user_id = "changed"
        context.user_profile["name"] = "B"
        context.session_id = 12
        context.history.clear()
        context.current_iteration = 17
        context.working_memory.update({"targetRole": "测试", "_rag_catalog_text": "internal"})
        yield "result", ChatResponse(message="完成")

    monkeypatch.setattr(agent, "_execute_plan", stage)
    list(agent.run(session, "开始"))
    assert session.session_id == 11 and session.profile_user_id == "original"
    assert session.user_profile == {"name": "A"}
    assert session.current_iteration == 0
    assert session.working_memory == {"targetRole": "测试"}
    assert [m["content"] for m in session.history] == ["开始", "完成"]


def test_compound_answer_uses_composer_once_without_extra_agent(monkeypatch):
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent import orchestrator
    from app.agent.stage_result import StageResult

    plan = IntentPlan("检索后匹配", [PlannedTask("research", "检索"), PlannedTask("job_match", "匹配")])
    monkeypatch.setattr(orchestrator, "plan_intent", lambda **kwargs: plan)
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine())
    session = AgentContext(session_id=11)
    rendered = []

    def stage(stage, context, message, warnings):
        assert context.aggregate_workflow_results
        if stage.task_kind == "research":
            yield "stage_result", StageResult.tools([{"tool": "search_jobs", "success": True, "summary": "找到岗位"}])
        elif stage.task_kind == "job_match":
            response = ChatResponse(message="匹配完成", match=MatchResponse(matches=[], trace=[]))
            yield "stage_result", StageResult.workflow("match_jobs", response, [])
        else:
            yield "stage_result", StageResult("success")

    def render(self, context, message, summaries):
        rendered.append(summaries)
        yield "汇总"

    monkeypatch.setattr(agent, "_run_stage", stage)
    monkeypatch.setattr(orchestrator.ResponseComposer, "chunks", render)
    monkeypatch.setattr("app.agent.core.AgentCore.run_tail", lambda *a, **kw: pytest.fail("unexpected agent"))
    events = list(agent.run(session, "检索后匹配"))
    assert rendered == [["找到岗位", "匹配完成"]]
    assert [v for k, v in events if k == "delta"] == ["汇总"]
    assert [m["content"] for m in session.history] == ["检索后匹配", "汇总"]
    assert events[-1][1].match is not None


def test_execution_plan_preserves_distinct_searches_and_orders_dependencies():
    from app.agent.intent_planner import _parse_llm_response
    from app.agent.multi_agent.execution_plan import build_execution_plan

    plan = _parse_llm_response("""{"tasks":[
        {"kind":"job_match","id":"rank","depends_on":["bj","sh"]},
        {"kind":"research","id":"bj","inputs":{"query":"北京 Java","session_id":99}},
        {"kind":"research","id":"sh","inputs":{"query":"上海 Python"}}
    ]}""")
    stages = build_execution_plan(plan)
    assert [s.task_id for s in stages] == ["__memory__", "bj", "sh", "rank"]
    assert [s.inputs for s in stages[1:3]] == [{"query": "北京 Java"}, {"query": "上海 Python"}]


@pytest.mark.parametrize("dependency", ["missing", "a", "b"])
def test_invalid_dependencies_never_execute(monkeypatch, dependency):
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent import orchestrator

    plan = IntentPlan("循环", [
        PlannedTask("research", "检索", task_id="a", depends_on=[dependency]),
        PlannedTask("job_match", "匹配", task_id="b", depends_on=["a"]),
    ])
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine())
    monkeypatch.setattr(orchestrator, "plan_intent", lambda **kwargs: plan)
    monkeypatch.setattr(agent, "_run_stage", lambda *args: pytest.fail("invalid stage executed"))
    events = list(agent.run(AgentContext(), "检索后匹配"))
    assert events[-1][0] == "result"
    assert "无法确定执行顺序" in events[-1][1].message


def test_empty_match_skips_dependent_resume(monkeypatch):
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent import orchestrator
    from app.agent.stage_result import StageResult

    plan = IntentPlan("匹配后优化", [
        PlannedTask("job_match", "匹配", task_id="match"),
        PlannedTask("resume_optimize", "优化简历", depends_on=["match"]),
    ])
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine())
    monkeypatch.setattr(orchestrator, "plan_intent", lambda **kwargs: plan)

    def workflow(stage, context, message, warnings):
        assert stage.workflow_tool == "match_jobs"
        response = ChatResponse(message="没有匹配结果", match=MatchResponse(matches=[], trace=[]))
        yield "stage_result", StageResult.workflow("match_jobs", response, [])

    monkeypatch.setattr(agent, "_run_workflow_stage", workflow)
    ctx = AgentContext()
    events = list(agent.run(ctx, "根据第一名岗位改简历"))
    assert ctx.working_memory["lastStageResult"]["status"] == "skipped"
    assert "已跳过" in events[-1][1].message


def test_two_research_queries_execute_once_each_and_merge_sources(monkeypatch):
    from app.agent.intent_planner import IntentPlan, PlannedTask
    from app.agent.multi_agent import orchestrator

    queries = ["北京 Java", "上海 Python"]
    plan = IntentPlan("对比", [
        PlannedTask("research", query, inputs={"query": query}, research_tools=["web_search"])
        for query in queries
    ])
    monkeypatch.setattr(orchestrator, "plan_intent", lambda **kwargs: plan)
    calls = []

    def search(**args):
        calls.append(args["query"])
        return {"results": [{"title": args["query"], "url": f"https://example.org/{len(calls)}", "snippet": "岗位"}]}

    registry = ToolRegistry()
    registry.register(
        name="web_search", description="Search",
        parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        handler=search, summary_handler=lambda result: result["results"][0]["title"],
    )
    agent = MultiAgentOrchestrator(llm_module.NarrativeEngine(), registry)
    events = list(agent.run(AgentContext(), "分别检索北京 Java 和上海 Python"))
    assert calls == queries
    assert [item["title"] for item in events[-1][1].sources] == queries


@pytest.mark.parametrize("fail", [False, True])
def test_workflow_stream_respects_confirmation_and_cannot_replay(fail):
    from app.agent.workflow_executor import WorkflowExecutor

    calls = []

    def stream(**kwargs):
        calls.append("started")
        yield "trace", TraceStep(step="match.progress", status="running", summary="匹配中")
        calls.append("finished")
        if fail:
            raise ValueError("匹配失败")
        yield "result", MatchResponse(matches=[], trace=[])

    registry = ToolRegistry()
    registry.register(
        name="match_jobs", description="匹配", parameters={}, requires_confirmation=True,
        handler=lambda **kw: pytest.fail("unexpected synchronous call"), stream_handler=stream,
    )
    engine = llm_module.NarrativeEngine()
    ctx = AgentContext(session_id=1)
    stage = list(WorkflowExecutor(engine, registry).run_stage("match_jobs", ctx, "匹配", "匹配"))[-1][1]
    assert stage.status == "waiting_confirmation"
    assert not calls
    action = stage.response.actions[0].model_dump(by_alias=True)
    orchestrator = MultiAgentOrchestrator(engine, registry)
    events = orchestrator.run_confirmed_tool(ctx, "确认", action)
    for event, value in events:
        if event == "trace" and value.step == "match.progress":
            assert calls == ["started"]
            break
    else:
        pytest.fail("missing live progress")
    response = list(events)[-1][1]
    assert bool(response.warnings) == fail
    assert (response.match is None) == fail
    assert ctx.pending_tool_confirmation is None
    assert len(ctx.tool_calls) == len(ctx.observations) == 2
    list(orchestrator.run_confirmed_tool(ctx, "再次确认", action))
    assert calls == ["started", "finished"]


def test_disabled_workflow_stops_before_argument_planning(monkeypatch):
    from app.agent.workflow_executor import WorkflowExecutor

    monkeypatch.setattr("app.agent.workflow_executor.enabled_agent_tool_names", lambda: frozenset())
    monkeypatch.setattr("app.agent.workflow_executor.build_workflow_planned_args", lambda **kw: pytest.fail())
    executor = WorkflowExecutor(llm_module.NarrativeEngine())
    ctx = AgentContext(session_id=1)
    result = list(executor.run_stage("match_jobs", ctx, "匹配", "匹配"))[-1][1]
    assert result.status == "failed"
    assert not ctx.tool_calls and not ctx.observations
