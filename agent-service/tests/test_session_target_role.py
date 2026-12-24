"""Tests for session-scoped target role extraction."""

from app.agent.context import AgentContext
from app.agent.session_target_role import (
    extract_target_role_from_message,
    maybe_apply_session_target_from_message,
)


def test_extract_temporary_frontend_role():
    role = extract_target_role_from_message("我今天想临时看看前端岗位")
    assert role == "前端"


def test_extract_temporary_backend_with_view_phrase():
    role = extract_target_role_from_message("临时目标查看后端岗位")
    assert role == "后端"


def test_extract_match_role_phrase():
    role = extract_target_role_from_message("帮我匹配一下 Java 后端工程师岗位")
    assert "Java" in role or "后端" in role


def test_match_workflow_phrase_does_not_extract_junk_role():
    assert extract_target_role_from_message("帮我做岗位匹配") is None
    assert extract_target_role_from_message("帮我匹配岗位") is None


def test_interview_prep_phrase_does_not_extract_session_role():
    message = "帮我准备字节跳动后端工程师面试，重点考项目深度和系统设计，10轮"
    assert extract_target_role_from_message(message) is None


def test_general_interview_role_phrase_does_not_extract_session_role():
    assert extract_target_role_from_message("我想做后端工程师面试") is None


def test_resolve_effective_target_role_skips_junk_session_role():
    from app.agent.session_target_role import resolve_effective_target_role

    role = resolve_effective_target_role(
        {"targetRole": "帮我做"},
        resume_text="求职意向：前端工程师\n技能：React、TypeScript",
        user_profile={"careerGoals": {"targetRoles": ["前端开发工程师"]}},
    )
    assert "前端" in role


def test_maybe_apply_session_target_does_not_touch_profile():
    ctx = AgentContext(
        session_id=1,
        user_profile={"careerGoals": {"targetRoles": ["Java 后端工程师"]}},
        candidate={"name": "同学", "targetRole": "Java 后端工程师", "skills": ["Java"]},
    )
    applied = maybe_apply_session_target_from_message(ctx, "临时看看前端岗位")
    assert applied == "前端"
    assert ctx.candidate.get("targetRole") == "前端"
    assert ctx.working_memory.get("targetRole") == "前端"
    assert ctx.user_profile["careerGoals"]["targetRoles"] == ["Java 后端工程师"]
