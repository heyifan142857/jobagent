import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import AgentContext, MultiAgentOrchestrator
from app.agent.registry import ToolRegistry
from app.models import TraceStep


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


def test_match_jobs_streams_sub_traces_before_completion(monkeypatch: pytest.MonkeyPatch):
    from app.models import MatchItem, MatchResponse

    def fake_iter_match_tool_events(resolved_args):
        yield "trace", TraceStep(
            step="react.parse_resume",
            status="running",
            summary="正在解析简历与项目经历。",
            toolCalls=["parse_resume"],
            warnings=[],
        )
        yield "trace", TraceStep(
            step="react.search_external_jobs",
            status="running",
            summary="正在外部岗位库中检索…",
            toolCalls=["search_external_jobs"],
            warnings=[],
        )
        yield "result", MatchResponse(
            matches=[
                MatchItem(
                    jobId="job-1",
                    score=80,
                    summary="测试",
                    strengths=[],
                    gapAnalysis=[],
                )
            ],
            trace=[],
            warnings=[],
        )

    monkeypatch.setattr(
        "app.agent.tools.match_events.iter_match_tool_events",
        fake_iter_match_tool_events,
    )
    registry = ToolRegistry()
    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=lambda **_: {},
        stream_handler=lambda **args: fake_iter_match_tool_events(args),
    )
    core = MultiAgentOrchestrator(engine=llm_module.NarrativeEngine(), registry=registry)
    ctx = AgentContext(session_id=1, candidate={"targetRole": "前端开发", "skills": ["React"]})

    streamed_substeps: list[str] = []
    completion_index = None
    for event, payload in core.run(ctx, "帮我匹配岗位"):
        if event == "trace" and isinstance(payload, TraceStep):
            streamed_substeps.append(payload.step)
            if payload.step == "agent.tool.match_jobs" and payload.status == "completed":
                completion_index = len(streamed_substeps) - 1
        if event == "result":
            break

    assert completion_index is not None
    parse_index = streamed_substeps.index("react.parse_resume")
    search_index = streamed_substeps.index("react.search_external_jobs")
    assert parse_index < search_index < completion_index
