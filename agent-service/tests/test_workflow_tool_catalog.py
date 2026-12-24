from app.tools import (
    APPLY_ZIZAI_JOB_TOOL,
    PARSE_RESUME_TOOL,
    SEARCH_EXTERNAL_JOBS_TOOL,
    get_workflow_tool_spec,
    list_workflow_tool_specs,
)


def test_workflow_tools_are_generated_from_tool_specs():
    search_spec = get_workflow_tool_spec("search_external_jobs")
    parse_spec = get_workflow_tool_spec("parse_resume_text")

    assert SEARCH_EXTERNAL_JOBS_TOOL.name == search_spec.name
    assert SEARCH_EXTERNAL_JOBS_TOOL.description == search_spec.description
    assert PARSE_RESUME_TOOL.name == parse_spec.name
    assert PARSE_RESUME_TOOL.description == parse_spec.description


def test_workflow_tool_specs_include_risk_and_confirmation_metadata():
    apply_spec = get_workflow_tool_spec("apply_zizai_job")

    assert APPLY_ZIZAI_JOB_TOOL.name == apply_spec.name
    assert apply_spec.risk == "high"
    assert apply_spec.requires_confirmation is True
    assert "write" in apply_spec.tags


def test_workflow_tool_catalog_lists_unique_specs():
    specs = list_workflow_tool_specs()
    names = [spec.name for spec in specs]

    assert "parse_resume_text" in names
    assert "search_interview_questions" in names
    assert len(names) == len(set(names))
