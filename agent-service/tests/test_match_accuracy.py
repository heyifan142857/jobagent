import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.domain_tools.job import job_search_score, search_jobs
from app.job_query_infer import infer_match_search_query
from app.models import JobPosting
from app.role_family import is_job_role_compatible, is_search_hard_excluded, role_alignment_bonus
from app.scoring.compute import compute_match_scores, select_ranked_matches
from app.scoring.normalize import filter_canonical_skills, normalize_skill


def test_normalize_skill_rejects_bare_18():
    assert normalize_skill("18") == ""
    assert normalize_skill("React 18") == "react"


def test_filter_canonical_skills_drops_noise():
    skills = filter_canonical_skills({"react", "18", "typescript", ""})
    assert "18" not in skills
    assert "react" in skills


def test_frontend_resume_not_compatible_with_sales_director():
    assert not is_job_role_compatible("前端开发工程师", "销售总监", "销售")


def test_fullstack_compatible_with_frontend_and_backend():
    assert is_job_role_compatible("全栈工程师", "前端开发工程师", "研发")
    assert is_job_role_compatible("全栈工程师", "Java后端开发工程师", "研发")


def test_sales_director_filtered_from_frontend_search():
    sales = JobPosting(
        id="sales-1",
        title="销售总监",
        company="示例公司",
        city="上海",
        jobType="销售",
        skills=["客户拓展", "团队管理"],
        educationRequirement="本科",
        description="负责销售团队",
        tags=["销售"],
        url="",
    )
    frontend = JobPosting(
        id="fe-1",
        title="前端开发工程师",
        company="科技公司",
        city="上海",
        jobType="研发",
        skills=["React", "TypeScript"],
        educationRequirement="本科",
        description="前端开发",
        tags=["前端"],
        url="",
    )
    assert job_search_score(sales, "前端开发", {"react", "typescript"}, candidate_role="前端开发工程师") < 0
    assert job_search_score(frontend, "前端开发", {"react", "typescript"}, candidate_role="前端开发工程师") > 20


def test_frontend_scores_higher_than_mismatched_backend():
    candidate = {
        "name": "同学",
        "targetRole": "前端开发工程师",
        "skills": ["React", "TypeScript", "Vue"],
        "projects": [],
        "summary": "前端项目经验",
    }
    parsed = {
        "headline": "前端开发工程师",
        "summary": "React/Vue 项目",
        "skills": ["React", "TypeScript"],
        "education": [],
        "projects": ["活动平台"],
        "experience": [],
        "internships": [],
    }
    jobs = [
        {
            "id": "fe",
            "title": "前端开发工程师",
            "company": "A",
            "city": "上海",
            "jobType": "研发",
            "skills": ["React", "TypeScript", "CSS"],
            "educationRequirement": "本科",
            "description": "",
            "tags": ["前端"],
            "url": "",
        },
        {
            "id": "be",
            "title": "Java后端开发工程师",
            "company": "B",
            "city": "上海",
            "jobType": "研发",
            "skills": ["Java", "Spring", "MySQL"],
            "educationRequirement": "本科",
            "description": "",
            "tags": ["后端"],
            "url": "",
        },
        {
            "id": "sales",
            "title": "销售总监",
            "company": "C",
            "city": "上海",
            "jobType": "销售",
            "skills": ["客户拓展"],
            "educationRequirement": "本科",
            "description": "",
            "tags": ["销售"],
            "url": "",
        },
    ]
    scores = compute_match_scores(candidate, parsed, jobs, llm=None)
    by_id = {item["jobId"]: item["score"] for item in scores}
    assert "sales" not in by_id
    assert "be" not in by_id
    assert by_id["fe"] >= 50


def test_infer_match_search_query_from_frontend_resume():
    resume = "求职意向：前端开发工程师\n技能：React 18、TypeScript"
    q = infer_match_search_query(target_role="", resume_text=resume, skills=["React", "TypeScript"])
    assert "前端" in q


def test_search_hard_exclude_only_non_tech_mismatch():
    assert is_search_hard_excluded("前端开发工程师", "销售总监", "销售")
    assert not is_search_hard_excluded("前端开发工程师", "Java后端开发工程师", "研发")
    assert not is_job_role_compatible("前端开发工程师", "Java后端开发工程师", "研发")


def test_match_pipeline_scores_large_local_pool():
    from app.data_store import get_data_store

    jobs = [j.model_dump(by_alias=True) for j in get_data_store().load_jobs()[:40]]
    candidate = {"name": "同学", "targetRole": "前端开发工程师", "skills": ["React", "TypeScript", "Tailwind CSS"]}
    parsed = {
        "headline": "前端",
        "summary": "",
        "skills": ["React", "TypeScript", "Tailwind CSS"],
        "education": [],
        "projects": [],
        "experience": [],
        "internships": [],
    }
    matches = compute_match_scores(candidate, parsed, jobs, llm=None)
    assert len(matches) >= 10


def test_role_alignment_bonus_penalizes_sales_for_frontend():
    assert role_alignment_bonus("前端开发工程师", "销售总监", "销售") < 0


def test_select_ranked_matches_prefers_sixty_plus_up_to_limit():
    pool = [{"jobId": f"j{i}", "score": 98 - i} for i in range(20)]
    selected = select_ranked_matches(pool, limit=15, min_score=60)
    assert len(selected) == 15
    assert all(item["score"] >= 60 for item in selected)
    assert selected[0]["score"] == 98


def test_select_ranked_matches_fills_to_limit_when_qualified_insufficient():
    pool = [{"jobId": "a", "score": 72}, {"jobId": "b", "score": 65}, {"jobId": "c", "score": 45}]
    selected = select_ranked_matches(pool, limit=15, min_score=60)
    assert len(selected) == 3
    assert selected[0]["jobId"] == "a"
    assert selected[1]["jobId"] == "b"
    assert selected[2]["jobId"] == "c"


def test_frontend_resume_scores_job001_at_least_sixty():
    """Typical frontend resume should not land at ~40 against job-001."""
    from app.data_store import get_data_store

    job = get_data_store().load_jobs()[0].model_dump(by_alias=True)
    assert job["id"] == "job-001"

    candidate = {
        "name": "同学",
        "targetRole": "前端开发工程师",
        "skills": ["React", "TypeScript", "Vue", "Tailwind CSS", "Webpack"],
        "projects": [],
        "summary": "前端项目经验",
    }
    parsed = {
        "headline": "前端开发工程师",
        "summary": "React/Vue 项目",
        "skills": ["React", "TypeScript", "Tailwind CSS"],
        "education": [],
        "projects": ["校园活动平台 — React + TypeScript + Tailwind CSS"],
        "experience": [],
        "internships": [],
    }
    scores = compute_match_scores(candidate, parsed, [job], llm=None)
    assert len(scores) == 1
    assert scores[0]["score"] >= 60


def test_frontend_engineer_role_aligns_with_frontend_dev_title():
    from app.role_family import role_title_aligned

    assert role_title_aligned("前端工程师", "前端开发工程师")
    candidate = {
        "name": "同学",
        "targetRole": "前端工程师",
        "skills": ["React", "TypeScript", "Vue", "Tailwind CSS"],
        "projects": [],
        "summary": "",
    }
    parsed = {
        "headline": "前端工程师",
        "summary": "",
        "skills": ["React", "TypeScript", "Tailwind CSS"],
        "education": [],
        "projects": [],
        "experience": [],
        "internships": [],
    }
    job = {
        "id": "fe",
        "title": "前端开发工程师",
        "company": "A",
        "city": "上海",
        "jobType": "前端",
        "skills": ["React", "TypeScript", "CSS", "Vite"],
        "educationRequirement": "本科",
        "description": "",
        "tags": ["前端"],
        "url": "",
    }
    scores = compute_match_scores(candidate, parsed, [job], llm=None)
    assert scores[0]["score"] >= 60


def test_expand_skills_tailwind_matches_css():
    from app.scoring.normalize import expand_skills_for_overlap

    expanded = expand_skills_for_overlap({"tailwind css"})
    assert "css" in expanded


def test_select_ranked_matches_falls_back_when_none_above_min():
    pool = [{"jobId": "a", "score": 55}, {"jobId": "b", "score": 48}, {"jobId": "c", "score": 40}]
    selected = select_ranked_matches(pool, limit=15, min_score=60)
    assert len(selected) == 3
    assert selected[0]["score"] == 55
    assert all(item["score"] < 60 for item in selected)
