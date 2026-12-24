from app.agent.context import AgentContext
from app.agent.context_adapter import ChatContextAdapter
from app.agent.working_memory import set_session_target_role


def test_candidate_prefers_session_target_over_profile():
    ctx = AgentContext(
        session_id=1,
        user_profile={"careerGoals": {"targetRoles": ["前端工程师"]}, "skills": ["React"]},
        candidate={"name": "同学", "targetRole": "前端工程师", "skills": ["React"]},
    )
    set_session_target_role(ctx, "后端工程师")
    adapter = ChatContextAdapter()
    resolved = adapter.candidate(ctx)
    assert resolved is not None
    assert resolved["targetRole"] == "后端工程师"
