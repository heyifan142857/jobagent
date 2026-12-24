import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.domain_tools.job import _query_match_tokens, job_search_score
from app.models import JobPosting


def test_query_tokens_extracts_frontend_marker():
    tokens = _query_match_tokens("前端工程师")
    assert "前端" in tokens
    assert "前端工程师" in tokens


def test_frontend_title_scores_without_full_query_substring():
    job = JobPosting.model_validate(
        {
            "id": "j1",
            "title": "高级前端开发工程师",
            "company": "Acme",
            "city": "上海",
            "jobType": "社招",
            "skills": ["React"],
            "educationRequirement": "本科",
            "description": "前端开发",
            "tags": [],
        }
    )
    score = job_search_score(job, "前端工程师", set(), candidate_role="前端工程师")
    assert score >= 20


def test_live_external_rank_min_score_zero_includes_weak_title_match():
    from app.domain_tools.job import _rank_raw_job_rows
    from app.job_identity import job_ref_from_external_row

    raw = {
        "id": "ext-1",
        "title": "Web 开发",
        "company": "Co",
        "city": "上海",
        "jobType": "社招",
        "skills": ["HTML"],
        "educationRequirement": "本科",
        "description": "desc",
        "tags": [],
        "provider": "zizaiwork",
    }
    ranked = _rank_raw_job_rows(
        [raw],
        query="前端工程师",
        preferred_skills=["React"],
        limit=15,
        preferred_city=None,
        candidate_role="前端工程师",
        min_score=0,
        job_ref_builder=job_ref_from_external_row,
    )
    assert len(ranked) == 1
