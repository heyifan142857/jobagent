from __future__ import annotations

from .tools.catalog import list_agent_tool_names


CHAT_AGENT_TOOL_NAMES = frozenset(
    name for name in list_agent_tool_names()
    if name != "commit_profile_update"
)

MATCH_AGENT_TOOL_NAMES = frozenset(
    {
        "match_jobs",
        "search_jobs",
        "search_external_jobs",
        "get_job_detail",
        "fetch_job_jd",
        "read_portrait",
        "read_user_profile",
        "list_artifacts",
        "read_artifact",
        "get_current_date",
    }
)

RESUME_AGENT_TOOL_NAMES = frozenset(
    {
        "generate_resume",
        "fetch_job_jd",
        "get_job_detail",
        "read_portrait",
        "read_user_profile",
        "list_artifacts",
        "read_artifact",
        "get_current_date",
    }
)

CHAT_SPECIALIST_TOOL_NAMES = CHAT_AGENT_TOOL_NAMES - frozenset({"match_jobs", "generate_resume"})

ORCHESTRATOR_TOOL_NAMES = CHAT_AGENT_TOOL_NAMES

INTERVIEW_AGENT_TOOL_NAMES = frozenset(
    {
        "search_interview_questions",
        "search_interview_experiences",
        "search_interview_knowledge",
        "read_portrait",
        "read_user_profile",
        "fetch_job_jd",
    }
)


def specialist_id_for_tool(tool_name: str) -> str:
    """Map a tool name to the specialist that should execute it."""
    if tool_name == "generate_resume":
        return "resume"
    if tool_name in MATCH_AGENT_TOOL_NAMES:
        return "match"
    return "chat"


# ── Stage-based tool scopes (new architecture) ──────────────────────

RESEARCH_TOOL_NAMES = frozenset({
    "search_jobs",
    "search_external_jobs",
    "get_job_detail",
    "fetch_job_jd",
    "search_knowledge",
    "search_interview_knowledge",
    "search_interview_questions",
    "search_interview_experiences",
    "web_search",
    "fetch_webpage",
})

MEMORY_TOOL_NAMES = frozenset({
    "read_portrait",
    "read_user_profile",
    "list_artifacts",
    "read_artifact",
    "propose_profile_update",
})

WORKFLOW_TOOL_NAMES = frozenset({
    "match_jobs",
    "generate_resume",
    "start_interview",
})

ANSWER_TOOL_NAMES = frozenset({
    "get_current_date",
})
