from app.workflows.interview.execution_plan import (
    InterviewPlanStep,
    _normalize_replan_objective,
    _step_objective_replan,
)


def test_normalize_replan_objective_strips_stacked_prefixes():
    raw = "换个角度：换个角度：考察STAR法则下的团队角色与贡献基础概念基础概念"
    assert _normalize_replan_objective(raw) == "考察STAR法则下的团队角色与贡献"


def test_step_objective_replan_does_not_stack_basic_concept():
    step = InterviewPlanStep(
        index=1,
        competency_id="behavioral",
        objective="换个角度：考察STAR法则下的团队角色与贡献基础概念",
        depth=0,
        min_attempts=1,
    )
    assert _step_objective_replan(step) == "考察STAR法则下的团队角色与贡献基础概念"
