from __future__ import annotations

from typing import Any

from .adjustments import (
    _adjust_after_generate_resume,
    _adjust_after_match_jobs,
    _adjust_after_start_interview,
)
from .memory_calls import (
    _profile_path_value,
    _profile_write_allowed,
    _run_commit_profile_update,
    _run_list_artifacts,
    _run_propose_profile_update,
    _run_read_artifact,
    _run_read_portrait,
    _run_read_user_profile,
    _run_update_portrait,
)
from .responses import (
    _final_card_bullets,
    _response_generate_resume,
    _response_match_jobs,
    _response_start_interview,
    _verified_modification_pairs,
)
from .search_calls import (
    _infer_job_query,
    _run_fetch_job_jd,
    _run_get_job_detail,
    _run_search_external_jobs,
    _run_search_interview_experiences,
    _run_search_interview_knowledge,
    _run_search_interview_questions,
    _run_search_jobs,
    _run_search_knowledge,
)
from .summaries import (
    _response_fetch_webpage,
    _response_get_current_date,
    _response_search_knowledge,
    _response_web_search,
    _run_apply_zizai_job,
    _run_fetch_webpage,
    _run_get_current_date,
    _run_web_search,
    _summary_apply_zizai_job,
    _summary_commit_profile_update,
    _summary_fetch_job_jd,
    _summary_fetch_webpage,
    _summary_generate_resume,
    _summary_get_current_date,
    _summary_get_job_detail,
    _summary_list_artifacts,
    _summary_match_jobs,
    _summary_propose_profile_update,
    _summary_read_artifact,
    _summary_read_portrait,
    _summary_read_user_profile,
    _summary_search_external_jobs,
    _summary_search_interview_experiences,
    _summary_search_interview_knowledge,
    _summary_search_interview_questions,
    _summary_search_jobs,
    _summary_search_knowledge,
    _summary_start_interview,
    _summary_update_portrait,
    _summary_web_search,
)
from .workflow_calls import (
    _build_resume_request,
    _run_generate_resume,
    _run_match_jobs,
    _run_start_interview,
)


def _agent_tool_enabled(tool_name: str) -> bool:
    try:
        from ..tool_management import enabled_agent_tool_names

        return tool_name in enabled_agent_tool_names()
    except Exception:
        return True


def register_all(registry: Any) -> None:
    from ..registry import ToolRegistry

    assert isinstance(registry, ToolRegistry)
    from .catalog import list_agent_tool_specs

    for spec in list_agent_tool_specs():
        registry.register_spec(spec)


from .schemas import (
    COMMIT_PROFILE_UPDATE_SCHEMA,
    FETCH_JOB_JD_SCHEMA,
    GET_CURRENT_DATE_SCHEMA,
    GET_JOB_DETAIL_SCHEMA,
    INTERVIEW_TOOL_SCHEMA,
    LIST_ARTIFACTS_SCHEMA,
    MATCH_TOOL_SCHEMA,
    PROPOSE_PROFILE_UPDATE_SCHEMA,
    READ_ARTIFACT_SCHEMA,
    READ_PORTRAIT_SCHEMA,
    READ_USER_PROFILE_SCHEMA,
    RESUME_TOOL_SCHEMA,
    SEARCH_EXTERNAL_JOBS_SCHEMA,
    SEARCH_INTERVIEW_EXPERIENCES_SCHEMA,
    SEARCH_INTERVIEW_KNOWLEDGE_SCHEMA,
    SEARCH_INTERVIEW_QUESTIONS_SCHEMA,
    SEARCH_KNOWLEDGE_SCHEMA,
    SEARCH_TOOL_SCHEMA,
    UPDATE_PORTRAIT_SCHEMA,
    WEB_FETCH_SCHEMA,
    WEB_SEARCH_SCHEMA,
    ZIZAI_APPLY_SCHEMA,
)
