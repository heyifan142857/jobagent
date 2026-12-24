from app.agent.context import AgentContext
from app.agent.working_memory import (
    apply_active_job_from_match,
    refresh_working_memory,
    set_session_target_role,
    working_memory_summary,
)


def test_refresh_working_memory_from_resume_and_interview():
    ctx = AgentContext(
        active_resume_asset_id=12,
        active_interview_session_id=15,
        target_job_id="job-001",
        candidate={"targetRole": "Java 后端工程师", "preferredCity": "上海"},
    )
    ctx.add_artifact(
        kind="resume",
        file_name="resume.txt",
        content="resume body",
        metadata={"resumeAssetId": 12},
        artifact_id="resume_12",
        active=True,
    )

    wm = refresh_working_memory(ctx)

    assert wm["activeResumeAssetId"] == 12
    assert wm["activeResumeFileName"] == "resume.txt"
    assert wm["activeInterviewSessionId"] == 15
    assert wm["activeJobRef"]["jobId"] == "job-001"
    assert wm["targetRole"] == "Java 后端工程师"
    assert wm["currentTask"] == "interview_practice"
    assert wm["constraints"]["city"] == "上海"


def test_apply_active_job_from_match():
    ctx = AgentContext()
    apply_active_job_from_match(
        ctx,
        {
            "jobId": "job_a",
            "score": 88,
            "summary": "Java 后端开发工程师 — 示例公司",
            "jobRef": {"canonicalJobId": "sha256:aaa", "title": "Java 后端开发工程师"},
            "jobSnapshot": {"title": "Java 后端开发工程师", "company": "示例公司"},
        },
    )

    assert ctx.target_job_id == "job_a"
    ref = ctx.working_memory["activeJobRef"]
    assert ref["jobId"] == "job_a"
    assert ref["canonicalJobId"] == "sha256:aaa"
    assert ref["title"] == "Java 后端开发工程师"
    assert ref["company"] == "示例公司"


def test_set_session_target_role_does_not_touch_user_profile():
    ctx = AgentContext(
        user_profile={"careerGoals": {"targetRoles": ["Java 后端工程师"]}},
        candidate={"targetRole": "Java 后端工程师"},
    )

    set_session_target_role(ctx, "前端工程师")

    assert ctx.working_memory["targetRole"] == "前端工程师"
    assert ctx.candidate["targetRole"] == "前端工程师"
    assert ctx.user_profile["careerGoals"]["targetRoles"] == ["Java 后端工程师"]


def test_working_memory_persisted_in_context_dict():
    ctx = AgentContext(active_resume_asset_id=7, target_job_id="j1")
    ctx.refresh_working_memory()
    restored = AgentContext.from_dict(ctx.to_dict())

    assert restored.working_memory.get("activeResumeAssetId") == 7
    assert restored.working_memory.get("activeJobRef", {}).get("jobId") == "j1"


def test_working_memory_summary_format():
    ctx = AgentContext(
        active_resume_asset_id=12,
        target_job_id="job_a",
        working_memory={
            "targetRole": "Java 后端",
            "activeJobRef": {"jobId": "job_a", "title": "后端开发", "company": "示例公司"},
            "activeResumeFileName": "resume.txt",
        },
    )

    summary = working_memory_summary(ctx)

    assert "targetRole=Java 后端" in summary
    assert "activeResume=resume#12" in summary
    assert "activeJob=后端开发 @ 示例公司" in summary


def test_context_summary_includes_working_memory():
    ctx = AgentContext(active_resume_asset_id=5)
    ctx.refresh_working_memory()

    summary = ctx.context_summary()

    assert "Working memory:" in summary
    assert "activeResume=resume#5" in summary


def test_context_composer_includes_working_memory_block():
    from app.agent.context_composer import ContextComposer

    ctx = AgentContext(
        candidate={"targetRole": "Backend"},
        active_resume_asset_id=3,
    )
    ctx.refresh_working_memory()

    text = ContextComposer().compose_for_plan(ctx, "hello")

    assert "Working memory (current task state):" in text
    assert "targetRole=Backend" in text
