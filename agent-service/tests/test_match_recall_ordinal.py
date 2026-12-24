import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.agent.context import AgentContext
from app.agent.match_recall import (
    maybe_apply_active_job_from_recall,
    resolve_recall_match_index,
    set_last_match_report,
)


def test_resolve_recall_match_index_second_job():
    assert resolve_recall_match_index("第二个岗位更适合我吗") == 1
    assert resolve_recall_match_index("第一个岗位") == 0


def test_maybe_apply_active_job_from_recall_switches_job_ref():
    ctx = AgentContext(session_id=42)
    set_last_match_report(
        ctx,
        {
            "matches": [
                {"jobId": "job_a", "score": 90, "summary": "Java 后端 — A", "jobRef": {"jobId": "job_a", "title": "Java 后端"}},
                {"jobId": "job_b", "score": 85, "summary": "Go 后端 — B", "jobRef": {"jobId": "job_b", "title": "Go 后端"}},
            ]
        },
    )
    idx = maybe_apply_active_job_from_recall(ctx, "我想看第二个岗位")
    assert idx == 1
    assert ctx.working_memory.get("activeJobRef", {}).get("jobId") == "job_b"
    assert ctx.working_memory.get("activeMatchReportId") == "match:42"
