from __future__ import annotations

from .domain_tools.interview_bank import (
    pick_interview_questions,
    search_interview_experiences,
    search_interview_questions,
)
from .domain_tools.job import (
    apply_zizai_job,
    fetch_job_jd,
    get_job_detail,
    score_match,
    search_external_jobs,
    search_jobs,
)
from .domain_tools.resume import (
    EducationEntry,
    ProjectEntry,
    ResumeOutline,
    SkillEntry,
    TimelineEntry,
    build_resume_outline,
    outline_to_structured_resume,
    parse_resume_text,
)
from .workflow_tools.catalog import WORKFLOW_TOOL_SPECS, get_workflow_tool_spec, list_workflow_tool_specs


SEARCH_JOBS_TOOL = WORKFLOW_TOOL_SPECS["search_jobs"].to_langchain_tool()
SEARCH_EXTERNAL_JOBS_TOOL = WORKFLOW_TOOL_SPECS["search_external_jobs"].to_langchain_tool()
GET_JOB_DETAIL_TOOL = WORKFLOW_TOOL_SPECS["get_job_detail"].to_langchain_tool()
FETCH_JOB_JD_TOOL = WORKFLOW_TOOL_SPECS["fetch_job_jd"].to_langchain_tool()
APPLY_ZIZAI_JOB_TOOL = WORKFLOW_TOOL_SPECS["apply_zizai_job"].to_langchain_tool()
SEARCH_INTERVIEW_EXPERIENCES_TOOL = WORKFLOW_TOOL_SPECS["search_interview_experiences"].to_langchain_tool()
SEARCH_INTERVIEW_QUESTIONS_TOOL = WORKFLOW_TOOL_SPECS["search_interview_questions"].to_langchain_tool()
PARSE_RESUME_TOOL = WORKFLOW_TOOL_SPECS["parse_resume_text"].to_langchain_tool()
SCORE_MATCH_TOOL = WORKFLOW_TOOL_SPECS["score_match"].to_langchain_tool()
