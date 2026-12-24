from __future__ import annotations

from app.workflows.interview.interview_plan import (
    INTERVIEW_TYPE_STRATEGIES,
    TypeStrategy,
    build_custom_plan_spec,
    build_default_plan_spec,
    get_strategy,
)
from app.workflows.interview.execution_plan import (
    InterviewExecutionPlan,
    InterviewPlanStep,
    _build_step_metadata,
    _step_objective,
    _type_phase_label,
    build_execution_plan,
)


def _dummy_competency(name="test_comp"):
    from app.workflows.interview.interview_plan import InterviewCompetencySpec

    return InterviewCompetencySpec(
        id=f"test.{name}",
        name=name,
        category="technical",
        rubric=[],
        probe_hints=[],
    )


# ── Stage 1: strategy table completeness ────────────────────────────────────


def test_all_six_types_have_strategies() -> None:
    expected = {"simple", "project_deep_dive", "technical_basic", "behavioral", "system_design", "custom"}
    assert set(INTERVIEW_TYPE_STRATEGIES.keys()) == expected
    for t in expected:
        s = get_strategy(t)
        assert isinstance(s, TypeStrategy)
        assert s.label
        assert isinstance(s.step_flow, list)
        assert isinstance(s.question_constraints, list)
        assert isinstance(s.scoring_focus, list)
        assert isinstance(s.forbidden, list)
        assert isinstance(s.covered_criteria, str) and s.covered_criteria


# ── Stage 2: plan objectives vary by type ───────────────────────────────────


def test_technical_basic_objectives() -> None:
    comp = _dummy_competency()
    obj1 = _step_objective(comp, 1, 5, "technical_basic")
    obj4 = _step_objective(comp, 4, 5, "technical_basic")
    assert "概念" in obj1 or "原理" in obj1
    assert "边界" in obj4 or "异常" in obj4 or "实践" in obj4


def test_project_deep_dive_objectives() -> None:
    comp = _dummy_competency()
    obj1 = _step_objective(comp, 1, 5, "project_deep_dive")
    obj5 = _step_objective(comp, 5, 5, "project_deep_dive")
    assert "项目" in obj1 or "个人职责" in obj1
    assert "量化" in obj5 or "复盘" in obj5 or "结果" in obj5


def test_system_design_objectives() -> None:
    comp = _dummy_competency()
    obj1 = _step_objective(comp, 1, 5, "system_design")
    obj3 = _step_objective(comp, 3, 5, "system_design")
    assert "需求" in obj1 or "约束" in obj1 or "假设" in obj1
    assert "数据" in obj3 or "存储" in obj3 or "一致性" in obj3


def test_behavioral_objectives() -> None:
    comp = _dummy_competency()
    obj1 = _step_objective(comp, 1, 5, "behavioral")
    obj5 = _step_objective(comp, 5, 5, "behavioral")
    assert "STAR" in obj1 or "情境" in obj1 or "任务" in obj1
    assert "复盘" in obj5 or "行为" in obj5 or "学习" in obj5


# ── Stage 2: plan step metadata ────────────────────────────────────────────


def test_step_metadata_contains_type_info() -> None:
    plan_spec = build_default_plan_spec("technical_basic", "Java", 5)
    plan = build_execution_plan(plan_spec)
    first = plan.steps[0]
    md = first.metadata
    assert md["interviewType"] == "technical_basic"
    assert md["typePhase"]
    assert isinstance(md["questionConstraints"], list)
    assert isinstance(md["scoringFocus"], list)
    assert isinstance(md["forbidden"], list)
    assert md["coveredCriteria"]


def test_type_phase_label_maps_depth() -> None:
    assert _type_phase_label("technical_basic", 1) == "概念准确"
    assert _type_phase_label("technical_basic", 3) == "边界条件"
    assert _type_phase_label("technical_basic", 6) == "方向 6"
    assert _type_phase_label("behavioral", 2) == "个人行动与推动"


def test_all_types_generate_metadata() -> None:
    for itype in ["simple", "project_deep_dive", "technical_basic", "behavioral", "system_design", "custom"]:
        plan_spec = build_default_plan_spec(itype, "Java", 5)
        plan = build_execution_plan(plan_spec)
        for s in plan.steps:
            assert "interviewType" in s.metadata
            assert s.metadata["interviewType"] == itype


# ── Stage 3: custom type does NOT downgrade to simple ──────────────────────


def test_custom_type_not_downgraded() -> None:
    plan_spec = build_custom_plan_spec("Java", 5, [{"name": "自定义能力", "category": "custom"}])
    assert plan_spec.interview_type == "custom"
    assert plan_spec.prompt_profile is not None
    assert plan_spec.prompt_profile.id == "pp_custom"
    plan = build_execution_plan(plan_spec)
    assert plan.interview_type == "custom"
    for s in plan.steps:
        assert s.metadata["interviewType"] == "custom"


# ── Stage 2: execution plan planSummary for all types ───────────────────────


def test_execution_plan_generates_steps_for_all_types() -> None:
    for itype in ["simple", "project_deep_dive", "technical_basic", "behavioral", "system_design"]:
        plan_spec = build_default_plan_spec(itype, "Java", 5)
        plan = build_execution_plan(plan_spec)
        assert isinstance(plan, InterviewExecutionPlan)
        assert len(plan.steps) == 5
        assert all(isinstance(s, InterviewPlanStep) for s in plan.steps)


# ── Stage 5: type metadata in trace helper ──────────────────────────────────


def test_type_trace_metadata_has_required_keys() -> None:
    from app.workflows.interview.agent import _type_trace_metadata
    from app.workflows.interview.state import InterviewSessionState

    plan_spec = build_default_plan_spec("system_design", "架构师", 5)
    plan = build_execution_plan(plan_spec)
    state = InterviewSessionState(phase="start", plan_spec=plan_spec, execution_plan=plan)

    meta = _type_trace_metadata(state)
    assert meta["interviewType"] == "system_design"
    assert meta["typePhase"]
    assert isinstance(meta["questionConstraints"], list)
    assert isinstance(meta["scoringFocus"], list)


# ── Stage 4: type-aware heuristic scoring ───────────────────────────────────


def _make_scoring_state(interview_type: str) -> "InterviewSessionState":
    from app.workflows.interview.state import InterviewSessionState

    plan_spec = build_default_plan_spec(interview_type, "Java", 5)
    plan = build_execution_plan(plan_spec)
    return InterviewSessionState(phase="reply", plan_spec=plan_spec, execution_plan=plan)


def test_system_design_answer_scores_higher_with_type_keywords() -> None:
    from app.workflows.interview.scoring import score_answer_heuristic

    sd_state = _make_scoring_state("system_design")
    simple_state = _make_scoring_state("simple")

    sd_answer = "我们分析需求后设计了微服务架构，拆分为四个服务，考虑了容量估算和扩展性，还做了缓存兜底和故障隔离。"
    sd_score, _ = score_answer_heuristic(sd_answer, state=sd_state)
    simple_score, _ = score_answer_heuristic(sd_answer, state=simple_state)

    assert sd_score >= simple_score
    assert sd_score >= 65


def test_system_design_missing_feedback_mentions_architecture() -> None:
    from app.workflows.interview.scoring import score_answer_heuristic, _heuristic_missing_points

    state = _make_scoring_state("system_design")
    generic = "我觉得那个项目还不错，用了些常见技术，整体体验挺好。"

    _, feedback = score_answer_heuristic(generic, state=state)
    missing = _heuristic_missing_points(generic, state=state)

    assert any("类型" in m or "设计" in m or "架构" in m for m in missing)
    assert any(token in feedback for token in ["建议", "补充", "相关"])


def test_behavioral_lacking_star_gets_type_feedback() -> None:
    from app.workflows.interview.scoring import score_answer_heuristic, _heuristic_missing_points

    b_state = _make_scoring_state("behavioral")

    star_rich = "我当时是项目组长，负责推动三个团队协作，通过每日站会协调进度，最终按时交付，获得业务方好评。"
    star_poor = "我们用了一些技术方案，代码写得还行。"

    rich_score, rich_feedback = score_answer_heuristic(star_rich, state=b_state)
    poor_score, poor_feedback = score_answer_heuristic(star_poor, state=b_state)

    assert rich_score >= poor_score
    poor_missing = _heuristic_missing_points(star_poor, state=b_state)
    assert any("类型" in m or "行为" in m or "具体" in m for m in poor_missing)


def test_technical_basic_project_only_gets_type_hint() -> None:
    from app.workflows.interview.scoring import score_answer_heuristic, _heuristic_missing_points

    t_state = _make_scoring_state("technical_basic")

    tech_answer = "HashMap 的底层数据结构是数组加链表，当冲突超过阈值后会转为红黑树，时间复杂度从 O(n) 降到 O(log n)。"
    proj_only = "我们项目用 Java 和 Spring 做了一个后台管理系统，功能都实现了。"

    tech_score, _ = score_answer_heuristic(tech_answer, state=t_state)
    proj_score, _ = score_answer_heuristic(proj_only, state=t_state)
    proj_missing = _heuristic_missing_points(proj_only, state=t_state)

    assert tech_score >= proj_score
    assert any("类型" in m or "技术" in m for m in proj_missing)
