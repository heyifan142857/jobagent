from __future__ import annotations

from ..agent.tool_spec import ToolSpec
from ..domain_tools.job import (
    apply_zizai_job,
    fetch_job_jd,
    get_job_detail,
    score_match,
    search_external_jobs,
    search_jobs,
)
from ..domain_tools.interview_bank import search_interview_experiences, search_interview_questions
from ..domain_tools.resume import parse_resume_text

WORKFLOW_TOOL_SPECS: dict[str, ToolSpec] = {
    "search_jobs": ToolSpec(
        name="search_jobs",
        description="Search local job postings by query, preferred skills, and optional city.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "preferred_skills": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "default": 15},
                "preferred_city": {"type": "string"},
                "candidate_role": {"type": "string"},
            },
            "required": ["query", "preferred_skills"],
        },
        handler=search_jobs,
        category="query",
        tags=("workflow", "job", "retrieval", "local"),
    ),
    "search_external_jobs": ToolSpec(
        name="search_external_jobs",
        description="Search external job postings, preferring configured real APIs and falling back to mock data.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "preferred_skills": {"type": "array", "items": {"type": "string"}},
                "limit": {"type": "integer", "default": 15},
                "preferred_city": {"type": "string"},
                "candidate_role": {"type": "string"},
            },
            "required": ["query", "preferred_skills"],
        },
        handler=search_external_jobs,
        category="query",
        risk="medium",
        tags=("workflow", "job", "retrieval", "external"),
    ),
    "get_job_detail": ToolSpec(
        name="get_job_detail",
        description="Read one job by local id, canonical id, or provider/provider job id.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "provider": {"type": "string"},
                "provider_job_id": {"type": "string"},
                "canonical_job_id": {"type": "string"},
            },
        },
        handler=get_job_detail,
        category="query",
        tags=("workflow", "job", "retrieval"),
    ),
    "fetch_job_jd": ToolSpec(
        name="fetch_job_jd",
        description="Fetch full job posting and normalized JobSnapshot for a job reference.",
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "provider": {"type": "string"},
                "provider_job_id": {"type": "string"},
                "canonical_job_id": {"type": "string"},
            },
        },
        handler=fetch_job_jd,
        category="query",
        tags=("workflow", "job", "retrieval"),
    ),
    "apply_zizai_job": ToolSpec(
        name="apply_zizai_job",
        description="Submit an application on Zizai for a workPin.",
        parameters={
            "type": "object",
            "properties": {"work_pin": {"type": "string"}},
            "required": ["work_pin"],
        },
        handler=apply_zizai_job,
        category="workflow",
        risk="high",
        requires_confirmation=True,
        tags=("workflow", "job", "external", "write"),
    ),
    "search_interview_experiences": ToolSpec(
        name="search_interview_experiences",
        description="Search interview experience posts from the configured interview bank.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "company": {"type": "string"},
                "role": {"type": "string"},
                "limit": {"type": "integer", "default": 8},
            },
            "required": ["query"],
        },
        handler=search_interview_experiences,
        category="query",
        tags=("workflow", "interview", "retrieval"),
    ),
    "search_interview_questions": ToolSpec(
        name="search_interview_questions",
        description="Search interview questions from the configured question bank.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "topic": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["query"],
        },
        handler=search_interview_questions,
        category="query",
        tags=("workflow", "interview", "retrieval"),
    ),
    "parse_resume_text": ToolSpec(
        name="parse_resume_text",
        description="Parse free-form resume text into a structured resume representation.",
        parameters={
            "type": "object",
            "properties": {
                "resume_text": {"type": "string"},
                "candidate": {"type": "object"},
            },
            "required": ["candidate"],
        },
        handler=parse_resume_text,
        category="workflow",
        tags=("workflow", "resume", "parse"),
    ),
    "score_match": ToolSpec(
        name="score_match",
        description="Score the fit between one candidate profile and one job posting.",
        parameters={
            "type": "object",
            "properties": {
                "candidate": {"type": "object"},
                "job": {"type": "object"},
                "resume_text": {"type": "string"},
            },
            "required": ["candidate", "job"],
        },
        handler=score_match,
        category="workflow",
        tags=("workflow", "job", "score"),
    ),
}


def get_workflow_tool_spec(name: str) -> ToolSpec:
    return WORKFLOW_TOOL_SPECS[name]


def list_workflow_tool_specs() -> list[ToolSpec]:
    return list(WORKFLOW_TOOL_SPECS.values())



