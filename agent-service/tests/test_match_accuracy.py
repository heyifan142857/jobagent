import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.domain_tools.job import job_search_score, search_jobs
from app.job_query_infer import infer_match_search_query
from app.models import JobPosting
from app.role_family import (
    detect_role_families,
    is_job_role_compatible,
    is_search_hard_excluded,
    role_alignment_bonus,
)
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


def _base_parsed(**overrides):
    data = {
        "headline": "",
        "summary": "",
        "skills": [],
        "education": [],
        "projects": [],
        "experience": [],
        "internships": [],
    }
    data.update(overrides)
    return data


def test_vue_only_candidate_does_not_score_high_on_react_job():
    job = {
        "id": "r1",
        "title": "React前端工程师",
        "jobType": "研发",
        "city": "上海",
        "skills": ["React", "TypeScript", "CSS"],
        "educationRequirement": "本科",
        "description": "",
        "tags": ["前端"],
        "url": "",
    }
    cand = {
        "name": "A",
        "targetRole": "前端开发工程师",
        "skills": ["Vue"],
        "education": "本科",
        "preferredCity": "上海",
    }
    scores = compute_match_scores(cand, _base_parsed(), [job])
    assert len(scores) == 1
    item = scores[0]
    assert item["score"] < 60
    gap_text = " ".join(item["gapAnalysis"])
    for skill in ("react", "typescript", "css"):
        assert skill in gap_text
    assert not any("已覆盖技能" in s for s in item["strengths"])


def test_zero_required_skill_overlap_stays_below_sixty_with_title_city_edu():
    job = {
        "id": "f1",
        "title": "前端开发工程师",
        "jobType": "前端",
        "city": "上海",
        "skills": ["React", "TypeScript", "Webpack"],
        "educationRequirement": "本科",
        "description": "",
        "tags": ["前端"],
        "url": "",
    }
    cand = {
        "name": "A",
        "targetRole": "前端开发工程师",
        "skills": ["Photoshop"],
        "education": "本科",
        "preferredCity": "上海",
    }
    item = compute_match_scores(cand, _base_parsed(), [job])[0]
    assert item["score"] < 60
    assert "保底参考" in item["summary"]


def test_score_strengths_gaps_share_hard_skill_scope():
    job = {
        "id": "soft",
        "title": "前端工程师",
        "jobType": "前端",
        "city": "北京",
        "skills": ["React", "良好的团队沟通与协作能力"],
        "educationRequirement": "本科",
        "description": "负责 React 开发\n具备良好团队沟通",
        "tags": [],
        "url": "",
    }
    cand = {"name": "A", "targetRole": "前端工程师", "skills": ["React"]}
    item = compute_match_scores(cand, _base_parsed(skills=["React"]), [job])[0]
    assert any("react" in s for s in item["strengths"])
    assert all("沟通" not in g and "协作" not in g for g in item["gapAnalysis"])


def test_rule_jd_split_separates_bonus_skills_from_required_gaps():
    from app.scoring.compute import _extract_jobs_context

    job = {
        "id": "jd-split",
        "title": "前端开发工程师",
        "jobType": "前端",
        "city": "杭州",
        "skills": ["React", "TypeScript", "CSS", "Vite", "Docker"],
        "educationRequirement": "本科",
        "description": "岗位职责：熟练使用 React 和 TypeScript。\n任职要求：熟悉 CSS。\n有 Vite 或 Docker 经验者优先。",
        "tags": [],
        "url": "",
    }
    jctx = _extract_jobs_context([job], None)["jd-split"]
    assert "vite" in jctx["bonus_skills"]
    assert "docker" in jctx["bonus_skills"]
    assert {"react", "typescript", "css"} <= jctx["required_skills"]

    cand = {"name": "A", "targetRole": "前端开发工程师", "skills": ["React", "TypeScript", "CSS"]}
    item = compute_match_scores(cand, _base_parsed(), [job])[0]
    gap_text = " ".join(item["gapAnalysis"])
    assert "vite" not in gap_text and "docker" not in gap_text


def test_candidate_skills_from_experience_are_vocabulary_clean():
    from app.scoring.compute import _extract_candidate_context

    cand = {"name": "A", "targetRole": "后端开发", "skills": []}
    parsed = _base_parsed(
        projects=["校园活动平台 — 负责订单模块设计并使用 Spring Boot、MySQL 完成接口开发"],
        experience=["在北京某公司实习期间使用 Java 优化查询"],
    )
    from app.models import CandidateProfile, StructuredResume

    ctx = _extract_candidate_context(
        CandidateProfile.model_validate(cand),
        StructuredResume.model_validate(parsed),
        None,
    )
    skills = ctx["canonical_skills"]
    assert {"spring boot", "mysql", "java"} <= skills
    assert all("负责" not in s and "期间" not in s and len(s) < 30 for s in skills)
    assert ctx["city"] is None  # internship city must not become preferred city


def test_city_score_normalizes_suffix_multi_city_and_remote():
    from app.scoring.compute import _city_score

    assert _city_score("上海市", "上海") == 7
    assert _city_score("上海", "北京/上海") == 7
    assert _city_score("北京", "远程") == 6
    assert _city_score("深圳", "上海") == 0


def test_role_family_ascii_boundaries_and_symmetric_exclusion():
    js_families = detect_role_families("JavaScript开发工程师")
    assert "frontend" in js_families and "backend" not in js_families
    assert "backend" in detect_role_families("Python开发工程师")
    assert detect_role_families("UI设计师") == {"design"}
    assert not is_job_role_compatible("前端工程师", "UI设计师", "设计")
    assert not is_job_role_compatible("销售经理", "Java后端工程师", "研发")
    assert not is_job_role_compatible("销售经理", "财务专员", "财务")
    assert is_job_role_compatible("产品经理", "AI产品经理", "产品")


def test_infer_match_search_query_prioritizes_explicit_role_over_skills_and_resume():
    q1 = infer_match_search_query(
        target_role="Java后端开发",
        resume_text="熟悉 Java Spring，了解 TypeScript",
        skills=["Java", "TypeScript"],
    )
    assert "后端" in q1 and "前端" not in q1

    q2 = infer_match_search_query(
        target_role="测试开发工程师",
        resume_text="熟悉 Python 和 Java",
        skills=["Python", "Java"],
    )
    assert "测试" in q2 and "后端" not in q2

    q3 = infer_match_search_query(
        target_role="后端开发",
        resume_text="求职意向：前端开发工程师\n技能：React",
        skills=["React"],
    )
    assert q3 == "后端开发"


def test_resume_intent_prefix_is_stripped_from_target_role():
    from app.resume_profile_infer import infer_target_role_from_resume_text

    role = infer_target_role_from_resume_text("求职意向：前端开发工程师\n技能：React、TypeScript")
    assert "求职意向" not in role
    assert "技能" not in role
    assert "React" not in role


def test_build_match_request_explicit_args_override_profile(monkeypatch):
    from app.agent.tool_management import enabled_agent_tool_names as real_enabled
    from app.agent.tools.match_events import _build_match_request

    monkeypatch.setattr(
        "app.agent.tool_management.enabled_agent_tool_names",
        lambda: {*real_enabled(), "search_external_jobs"},
    )
    req = _build_match_request({
        "candidate": {
            "name": "A",
            "targetRole": "前端工程师",
            "skills": ["React"],
            "preferredCity": "上海",
        },
        "target_role": "Java后端开发",
        "preferred_city": "杭州",
        "use_external_jobs": False,
        "limit": 12,
        "session_id": None,
    })
    assert "后端" in req.candidate.target_role
    assert "前端" not in req.candidate.target_role
    assert req.candidate.preferred_city == "杭州"
    assert req.use_external_jobs is False

    req_external = _build_match_request({
        "candidate": {"name": "A", "targetRole": "前端工程师", "skills": ["React"]},
        "use_external_jobs": True,
        "session_id": None,
    })
    assert req_external.use_external_jobs is True


def test_merge_unique_jobs_dedups_cross_provider_by_title_and_company():
    from app.workflows.matching import _merge_unique_jobs

    primary = [{"id": "ext-1", "title": "前端开发工程师", "company": "示例科技", "jobRef": {"canonicalJobId": "c1"}}]
    extra = [
        {"id": "job-001", "title": " 前端开发工程师 ", "company": "示例科技", "jobRef": {"canonicalJobId": "c2"}},
        {"id": "job-002", "title": "前端开发工程师", "company": "另一家公司", "jobRef": {"canonicalJobId": "c3"}},
    ]
    merged = _merge_unique_jobs(primary, extra)
    assert len(merged) == 2
    assert {j["id"] for j in merged} == {"ext-1", "job-002"}


def test_profile_hints_only_from_qualified_matches():
    from app.workflows.matching import _profile_hints_from_gap

    assert _profile_hints_from_gap(["待补强：react"], {"canonicalJobId": "c1"}, score=45) == []
    hints = _profile_hints_from_gap(["待补强：react"], {"canonicalJobId": "c1"}, score=75)
    assert len(hints) == 1 and hints[0]["value"] == "react"
