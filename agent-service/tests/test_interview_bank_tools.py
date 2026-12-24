import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

import pytest

from app.data_store import get_data_store
from app.models import CandidateProfile, MatchRequest
from app.tools import pick_interview_questions, search_interview_experiences, search_interview_questions
from app.workflows.interview import interview_target_rounds_from_plan_summary
from app.workflows.matching import run_match


@pytest.fixture(autouse=True)
def _clear_store_cache():
    get_data_store.cache_clear()
    yield
    get_data_store.cache_clear()


def test_search_interview_experiences():
    out = search_interview_experiences(query="Java", company=None, role=None, limit=5)
    assert out["count"] >= 1
    assert out["items"][0].get("source") == "mock-interview-bank"


def test_search_interview_questions():
    out = search_interview_questions(query="Spring", topic=None, limit=5)
    assert out["count"] >= 1
    assert "question" in out["items"][0]


def test_pick_interview_questions_pads_to_requested_count() -> None:
    qs = pick_interview_questions("冷门岗位XYZ不存在于题库", count=12)
    assert len(qs) == 12
    assert all(isinstance(q, str) and q.strip() for q in qs)


def test_interview_target_rounds_from_plan_summary() -> None:
    assert interview_target_rounds_from_plan_summary("某公司 · 前端 · 共 5 轮", default=3) == 5
    assert interview_target_rounds_from_plan_summary(None, default=3) == 3


def test_match_workflow_external_then_hints():
    req = MatchRequest(
        candidate=CandidateProfile(
            name="测",
            targetRole="Go",
            skills=["Go"],
            projects=[],
        ),
        resumeText="熟悉 Go 与微服务。",
        limit=3,
    )
    resp = run_match(req)
    assert resp.matches
    assert resp.profile_update_hints is not None
    # mock external has Go job — should use external, snapshots present
    assert resp.matches[0].job_snapshot is not None
    assert resp.matches[0].job_ref is not None
