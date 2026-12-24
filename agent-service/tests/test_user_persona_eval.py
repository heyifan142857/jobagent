"""三轮用户视角评测：急躁用户 / 新手用户 / 深度用户。

参考多轮对话 Agent 评测方法（场景化路径、重复触发、边界条件、延迟指标）。
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import AgentContext, AgentCore, MultiAgentOrchestrator
from app.agent.match_recall import set_last_match_report
from app.agent.registry import ToolRegistry
from app.domain_tools.job import search_jobs
from app.job_query_infer import infer_match_search_query
from app.models import ChatResponse, TraceStep
from app.scoring.compute import compute_match_scores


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
        agent_context_compress_every_turns=8,
        agent_context_json_compress_threshold=48000,
        agent_context_session_summary_chars=1200,
        agent_context_recent_turns=8,
        agent_context_session_summary_use_llm=True,
    )
    monkeypatch.setattr(llm_module, "get_settings", lambda: unconfigured)


def _make_core() -> AgentCore:
    registry = ToolRegistry()

    mock_match_payload = {
        "matches": [
            {
                "jobId": "job-001",
                "score": 88,
                "summary": "Java后端开发工程师 与你的目标方向较为契合。",
                "strengths": ["Spring"],
                "gapAnalysis": ["缺 Kafka"],
                "jobSnapshot": {"title": "Java后端开发工程师", "company": "示例科技", "city": "上海"},
            },
            {
                "jobId": "job-002",
                "score": 75,
                "summary": "Python后端工程师 技能部分匹配。",
                "strengths": ["Python"],
                "gapAnalysis": ["缺 Go"],
                "jobSnapshot": {"title": "Python后端工程师", "company": "测试公司", "city": "北京"},
            },
        ],
        "trace": [],
        "warnings": [],
    }

    def mock_match_jobs(candidate=None, **kwargs):
        return mock_match_payload

    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {"candidate": {"type": "object"}}, "required": []},
        handler=mock_match_jobs,
        display_name="岗位匹配",
    )
    core = AgentCore(engine=llm_module.NarrativeEngine(), registry=registry)

    def fake_match_events(_resolved_args):
        yield "result", mock_match_payload

    core._iter_match_jobs_events = fake_match_events  # type: ignore[method-assign]
    return core


def _collect_events(core: AgentCore, context: AgentContext, message: str) -> dict:
    started = time.perf_counter()
    traces: list[TraceStep] = []
    deltas: list[str] = []
    result: ChatResponse | None = None
    first_delta_at: float | None = None
    first_trace_at: float | None = None

    for event, payload in core.run(context, message):
        now = time.perf_counter()
        if event == "trace" and isinstance(payload, TraceStep):
            traces.append(payload)
            if first_trace_at is None:
                first_trace_at = now - started
        elif event == "delta":
            deltas.append(str(payload))
            if first_delta_at is None:
                first_delta_at = now - started
        elif event == "result" and isinstance(payload, ChatResponse):
            result = payload

    elapsed = time.perf_counter() - started
    tool_steps = [t.step for t in traces if t.step.startswith("agent.tool")]
    return {
        "traces": traces,
        "trace_summaries": [t.summary for t in traces],
        "deltas": deltas,
        "result": result,
        "elapsed_ms": round(elapsed * 1000, 1),
        "first_trace_ms": round((first_trace_at or 0) * 1000, 1),
        "first_delta_ms": round((first_delta_at or 0) * 1000, 1),
        "tool_steps": tool_steps,
        "message": (result.message if result else ""),
    }


def _seed_match_report(context: AgentContext) -> None:
    set_last_match_report(
        context,
        {
            "matches": [
                {
                    "jobId": "j1",
                    "score": 92,
                    "summary": "Go后端工程师 高度匹配。",
                    "jobSnapshot": {"title": "Go后端工程师", "company": "云原生科技", "city": "深圳"},
                },
                {
                    "jobId": "j2",
                    "score": 81,
                    "summary": "Java后端工程师 较为匹配。",
                    "jobSnapshot": {"title": "Java后端工程师", "company": "示例科技", "city": "上海"},
                },
            ]
        },
    )


# ── 用户 A：急躁型 — 反复触发、连发追问 ─────────────────────────────


def test_persona_a_rapid_recall_no_remach():
    """急躁用户连发 3 次回顾，应走快路径且不执行 match_jobs。"""
    core = _make_core()
    ctx = AgentContext(session_id=101)
    _seed_match_report(ctx)

    latencies: list[float] = []
    for msg in ("之前匹配的岗位有哪些", "刚才匹配结果怎么样", "第一个岗位是什么"):
        out = _collect_events(core, ctx, msg)
        latencies.append(out["elapsed_ms"])
        assert "未重新检索" in out["message"]
        assert "agent.tool.match_jobs" not in out["tool_steps"]
        assert any("回顾已有匹配结果" in s for s in out["trace_summaries"])
        assert "正在制定执行计划" not in " ".join(out["trace_summaries"])

    assert max(latencies) < 500, f"回顾路径过慢: {latencies}ms"


def test_persona_a_recall_without_history_is_instant():
    """无历史时立刻追问，应秒回提示而非空等。"""
    core = _make_core()
    ctx = AgentContext(session_id=102)
    out = _collect_events(core, ctx, "之前匹配了哪些岗位")
    assert "还没有岗位匹配记录" in out["message"]
    assert out["elapsed_ms"] < 300
    assert "agent.tool.match_jobs" not in out["tool_steps"]


# ── 用户 B：新手型 — 误操作、引导路径 ─────────────────────────────


def test_persona_b_new_user_guided_flow():
    """新手先问结果→被引导→匹配→再回顾。"""
    core = _make_core()
    ctx = AgentContext(session_id=201, candidate={"targetRole": "后端开发"})

    step1 = _collect_events(core, ctx, "匹配结果怎么样")
    assert "还没有岗位匹配记录" in step1["message"]
    assert "帮我匹配" in step1["message"]

    step2 = _collect_events(core, ctx, "帮我匹配后端岗位")
    assert step2["result"] is not None
    intent_plans = [
        t.tool_calls for t in step2["traces"] if t.step == "agent.intent_gate"
    ]
    ran_match = "agent.tool.match_jobs" in step2["tool_steps"] or any(
        "match_jobs" in (calls or []) for calls in intent_plans
    )
    assert ran_match

    step3 = _collect_events(core, ctx, "刚才推荐了哪些")
    assert "未重新检索" in step3["message"] or "Go后端" in step3["message"] or "Java后端" in step3["message"]


def test_persona_b_rematch_not_confused_with_recall():
    """新手说「重新匹配」应走工作流而非回顾。"""
    core = _make_core()
    ctx = AgentContext(session_id=202)
    _seed_match_report(ctx)
    out = _collect_events(core, ctx, "帮我重新匹配岗位")
    assert "未重新检索" not in out["message"] or "agent.tool.match_jobs" in out["tool_steps"]


# ── 用户 C：深度用户 — 长对话后回顾、展开全部 ───────────────────────


def test_persona_c_long_session_then_recall():
    """长对话后回顾最高分岗位，摘要应含匹配信息。"""
    core = _make_core()
    ctx = AgentContext(session_id=301, candidate={"targetRole": "后端"})
    _seed_match_report(ctx)

    for i in range(12):
        ctx.add_user_message(f"闲聊问题 {i}")
        ctx.add_assistant_message(f"闲聊回答 {i}")

    ctx.maybe_update_session_summary(use_llm=False)
    assert ctx.session_summary
    assert "最近匹配" in ctx.session_summary or "Go后端" in ctx.session_summary

    out = _collect_events(core, ctx, "分数最高的岗位是哪个")
    assert "92" in out["message"] or "Go后端" in out["message"]
    assert out["elapsed_ms"] < 500


def test_persona_c_expand_all_results():
    """深度用户要求展开全部匹配结果。"""
    core = _make_core()
    ctx = AgentContext(session_id=302)
    matches = [
        {
            "jobId": f"j{i}",
            "score": 90 - i,
            "summary": f"岗位{i} 摘要",
            "jobSnapshot": {"title": f"岗位{i}", "company": f"公司{i}", "city": "上海"},
        }
        for i in range(8)
    ]
    set_last_match_report(ctx, {"matches": matches})
    out = _collect_events(core, ctx, "展开全部匹配结果")
    assert "未重新检索" in out["message"]
    assert "岗位0" in out["message"]


# ── 保存路径：响应后持久化、跳过 LLM 压缩 ───────────────────────────


def test_save_path_skips_llm_compression(monkeypatch: pytest.MonkeyPatch):
    """保存上下文时不应调用 LLM 语义压缩。"""
    from app.workflows import chat as chat_module

    llm_called = {"value": False}

    def _fake_semantic(*args, **kwargs):
        llm_called["value"] = True
        return "should not run on save"

    monkeypatch.setattr(
        "app.agent.session_memory.build_session_summary_semantic",
        _fake_semantic,
    )

    ctx = AgentContext(session_id=401)
    for i in range(10):
        ctx.add_user_message(f"q{i}")
        ctx.add_assistant_message(f"a{i}")

    chat_module._save_context(ctx)
    assert ctx.session_summary
    assert llm_called["value"] is False


def test_session_saved_before_result(monkeypatch: pytest.MonkeyPatch):
    """首次保存可能创建会话 ID，客户端收到结果时必须已有 ID。"""
    from app.workflows import chat as chat_module
    from app.models import ChatRequest

    order: list[str] = []

    def _fake_save(context):
        context.session_id = 501
        order.append("save")

    def _fake_run(self, context, message):
        yield "trace", TraceStep(step="agent.bootstrap", status="running", summary="test")
        yield "result", ChatResponse(sessionId=1, message="ok", actions=[], trace=[])

    monkeypatch.setattr(chat_module, "_save_context", _fake_save)
    monkeypatch.setattr(MultiAgentOrchestrator, "run_with_plan", _fake_run)

    req = ChatRequest(message="你好")
    for event, payload in chat_module.iter_chat_events(req):
        if event == "result":
            assert payload.session_id == 501
            order.append("yield_result")

    assert order == ["save", "yield_result"]


def _make_orchestrator(mock_match_payload: dict | None = None) -> MultiAgentOrchestrator:
    payload = mock_match_payload or {
        "matches": [
            {
                "jobId": f"job-{i}",
                "score": 90 - i,
                "summary": f"Java后端开发工程师 #{i}",
                "strengths": ["Spring"],
                "gapAnalysis": [],
                "jobSnapshot": {"title": "Java后端开发工程师", "company": "示例科技", "city": "上海"},
            }
            for i in range(12)
        ],
        "trace": [],
        "warnings": [],
    }
    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda **_: payload,
        display_name="岗位匹配",
    )
    return MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)


def _patch_match_events(monkeypatch: pytest.MonkeyPatch, payload: dict) -> None:
    def fake_match_events(self, _resolved_args):
        yield "result", payload

    monkeypatch.setattr(AgentCore, "_iter_match_jobs_events", fake_match_events)


def _collect_orchestrator_events(orchestrator: MultiAgentOrchestrator, context: AgentContext, message: str) -> dict:
    started = time.perf_counter()
    traces: list[TraceStep] = []
    result: ChatResponse | None = None
    for event, payload in orchestrator.run(context, message):
        if event == "trace" and isinstance(payload, TraceStep):
            traces.append(payload)
        elif event == "result" and isinstance(payload, ChatResponse):
            result = payload
    return {
        "traces": traces,
        "trace_summaries": [t.summary for t in traces],
        "result": result,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        "tool_steps": [t.step for t in traces if t.step.startswith("agent.tool")],
        "message": result.message if result else "",
        "match_count": len(result.match.matches) if result and result.match else 0,
        "specialist_steps": [t.step for t in traces if t.step.startswith("agent.specialist")],
    }


def test_persona_a_orchestrator_match_returns_many_jobs(monkeypatch: pytest.MonkeyPatch):
    """急躁用户匹配后应看到足够多岗位（Multi-Agent 路径）。"""
    payload = {
        "matches": [
            {
                "jobId": f"job-{i}",
                "score": 90 - i,
                "summary": f"Java后端开发工程师 #{i}",
                "strengths": ["Spring"],
                "gapAnalysis": [],
                "jobSnapshot": {"title": "Java后端开发工程师", "company": "示例科技", "city": "上海"},
            }
            for i in range(12)
        ],
        "trace": [],
        "warnings": [],
    }
    _patch_match_events(monkeypatch, payload)
    orchestrator = _make_orchestrator(payload)
    ctx = AgentContext(session_id=501, candidate={"targetRole": "后端开发", "name": "同学", "skills": ["Java"]})
    out = _collect_orchestrator_events(orchestrator, ctx, "帮我匹配后端岗位")
    assert out["match_count"] >= 10
    assert "agent.router" in [t.step for t in out["traces"]]
    assert "agent.specialist.match" in out["specialist_steps"]


def test_persona_b_orchestrator_handoff_after_match(monkeypatch: pytest.MonkeyPatch):
    """新手匹配后应出现专员接力建议。"""
    payload = {
        "matches": [
            {
                "jobId": "job-1",
                "score": 88,
                "summary": "Java后端开发工程师",
                "strengths": ["Spring"],
                "gapAnalysis": [],
                "jobSnapshot": {"title": "Java后端开发工程师", "company": "示例科技", "city": "上海"},
            }
        ],
        "trace": [],
        "warnings": [],
    }
    _patch_match_events(monkeypatch, payload)
    orchestrator = _make_orchestrator(payload)
    ctx = AgentContext(session_id=502, candidate={"targetRole": "后端开发", "name": "同学", "skills": ["Java"]})
    out = _collect_orchestrator_events(orchestrator, ctx, "帮我匹配后端岗位")
    actions = [a.action_type for a in (out["result"].actions or [])]
    assert "handoff_resume" in actions or "handoff_interview" in actions
    assert out["result"].active_specialist == "match"


def test_persona_c_local_match_search_and_score_volume():
    """深度用户：检索缓冲 + 打分后仍应有足够岗位池。"""
    resume = "前端开发 React Tailwind CSS TypeScript"
    role = "前端开发工程师"
    skills = ["React", "TypeScript", "Tailwind CSS"]
    q = infer_match_search_query(target_role=role, resume_text=resume, skills=skills)
    assert len(q) <= 40
    assert "前端" in q

    pool = search_jobs(q, skills, limit=30, candidate_role=role)
    assert len(pool) >= 15

    from app.data_store import get_data_store

    jobs = pool or [j.model_dump(by_alias=True) for j in get_data_store().load_jobs()[:30]]
    matches = compute_match_scores(
        {"name": "同学", "targetRole": role, "skills": skills},
        {"headline": role, "summary": "", "skills": skills, "education": [], "projects": [], "experience": [], "internships": []},
        jobs,
        llm=None,
    )
    assert len(matches) >= min(10, len(jobs))
