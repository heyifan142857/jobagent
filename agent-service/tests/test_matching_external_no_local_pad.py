import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.models import CandidateProfile, MatchRequest
from app.workflows.matching import run_match


@pytest.fixture
def match_request() -> MatchRequest:
    return MatchRequest(
        candidate=CandidateProfile(
            name="测",
            targetRole="前端工程师",
            skills=["React", "TypeScript"],
            projects=[],
        ),
        resumeText="熟悉 React 与 TypeScript。",
        limit=10,
    )


def test_external_hits_do_not_pad_with_local_jobs(match_request: MatchRequest):
    external_jobs = [
        {"id": f"ext-{i}", "title": f"岗位{i}", "jobRef": {"canonicalJobId": f"c{i}"}}
        for i in range(15)
    ]

    def fake_invoke(tool, args, **kwargs):
        if tool.name == "parse_resume_text":
            return {"skills": ["React"]}
        if tool.name == "search_external_jobs":
            return {"jobs": external_jobs, "warnings": [], "source": "zizai"}
        if tool.name == "search_jobs":
            pytest.fail("search_jobs should not run when external API already returned enough hits")
        if tool.name == "get_job_detail":
            return {"id": args.get("job_id") or "x", "title": "detail", "jobRef": {}}
        raise AssertionError(f"unexpected tool {tool.name}")

    with patch("app.workflows.matching.invoke_tool_logged", side_effect=fake_invoke):
        with patch("app.workflows.matching.compute_match_scores") as mock_score:
            mock_score.return_value = [
                {"jobId": j["id"], "score": 80, "summary": "ok", "strengths": [], "gapAnalysis": []}
                for j in external_jobs
            ]
            resp = run_match(match_request)

    assert len(resp.matches) <= 15
    assert not any("本地岗位库补足" in w for w in resp.warnings)
    assert not any("已从本地岗位库补足" in w for w in resp.warnings)


def test_external_empty_falls_back_to_local(match_request: MatchRequest):
    local_jobs = [{"id": f"local-{i}", "title": f"本地{i}", "jobRef": {"canonicalJobId": f"l{i}"}} for i in range(5)]
    calls: list[str] = []

    def fake_invoke(tool, args, **kwargs):
        calls.append(tool.name)
        if tool.name == "parse_resume_text":
            return {"skills": ["React"]}
        if tool.name == "search_external_jobs":
            return {"jobs": [], "warnings": ["自在招聘 API 无可用结果"]}
        if tool.name == "search_jobs":
            return local_jobs
        if tool.name == "get_job_detail":
            jid = args.get("job_id") or "x"
            return {"id": jid, "title": "detail", "jobRef": {"canonicalJobId": jid}}
        raise AssertionError(f"unexpected tool {tool.name}")

    with patch("app.workflows.matching.invoke_tool_logged", side_effect=fake_invoke):
        with patch("app.workflows.matching.compute_match_scores") as mock_score:
            mock_score.return_value = [
                {"jobId": j["id"], "score": 80, "summary": "ok", "strengths": [], "gapAnalysis": []}
                for j in local_jobs
            ]
            resp = run_match(match_request)

    assert "search_jobs" in calls
    assert any("已降级使用本地 jobs.json" in w for w in resp.warnings)
