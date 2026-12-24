from app.workflows.interview import execution_plan as execution_plan_mod
from app.workflows.interview.execution_plan import (
    InterviewExecutionPlan,
    InterviewPlanStep,
    advance_plan_step,
    append_question_to_current_step,
    apply_answer_to_plan,
    build_execution_plan,
    build_execution_plan_with_llm_fallback,
    current_plan_step,
    maybe_replan_after_answer,
    plan_completed,
    sync_competency_states_from_plan,
    validate_execution_plan_steps,
)
from app.workflows.interview.interview_plan import (
    InterviewCompetencyState,
    build_default_plan_spec,
)
from app.workflows.interview.state import InterviewSessionState
from app.workflows.interview.types import InterviewAnswerEvaluation


def test_build_execution_plan_simple_type():
    spec = build_default_plan_spec("simple", "Backend", 5)
    plan = build_execution_plan(spec)
    assert plan.interview_type == "simple"
    assert plan.target_rounds == 5
    assert len(plan.steps) == 5
    assert plan.steps[0].status == "active"
    assert all(s.status == "pending" for s in plan.steps[1:])


def test_build_execution_plan_round_robin_competencies():
    spec = build_default_plan_spec("simple", "Backend", 5)
    plan = build_execution_plan(spec)
    comp_ids = [s.competency_id for s in plan.steps]
    # simple has 2 competencies, round-robin: 0,1,0,1,0
    assert comp_ids[0] != comp_ids[1]
    assert comp_ids[0] == comp_ids[2]
    assert comp_ids[1] == comp_ids[3]
    assert comp_ids[0] == comp_ids[4]


def test_build_execution_plan_depths():
    spec = build_default_plan_spec("simple", "Backend", 5)
    plan = build_execution_plan(spec)
    cid = plan.steps[0].competency_id
    depths = [s.depth for s in plan.steps if s.competency_id == cid]
    assert depths == [1, 2, 3]


def test_apply_answer_respects_min_attempts_before_advancing():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=2,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A", status="active", min_attempts=2),
            InterviewPlanStep(index=1, competency_id="b", objective="B", status="pending"),
        ],
        current_step_index=0,
    )
    state = InterviewSessionState(
        phase="scoring",
        plan_spec=build_default_plan_spec("simple", "Backend", 2),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        latest_answer="good evidence",
        current_competency_id="a",
    )

    apply_answer_to_plan(state, InterviewAnswerEvaluation(score=85, feedback="good", warnings=[]))

    assert plan.current_step_index == 0
    assert plan.steps[0].status == "active"
    assert plan.steps[0].attempts == 1


def test_apply_answer_uses_structured_missing_points_for_retry():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=2,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A", status="active", min_attempts=1),
            InterviewPlanStep(index=1, competency_id="b", objective="B", status="pending"),
        ],
        current_step_index=0,
    )
    state = InterviewSessionState(
        phase="scoring",
        plan_spec=build_default_plan_spec("simple", "Backend", 2),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        latest_answer="partial",
        current_competency_id="a",
    )

    apply_answer_to_plan(
        state,
        InterviewAnswerEvaluation(
            score=76,
            feedback="partial",
            warnings=[],
            covered=False,
            missing_points=["缺少量化指标"],
            evidence_summary="说明了方案",
            next_probe="追问量化指标",
        ),
    )

    assert plan.current_step_index == 0
    assert plan.steps[0].status == "retrying"
    assert plan.steps[0].missing_points == ["缺少量化指标"]
    assert plan.steps[0].next_probe == "追问量化指标"


def test_missing_points_retry_within_same_direction_without_inserting_step():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=2,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A", status="active", attempts=1, min_attempts=1, max_attempts=3),
            InterviewPlanStep(index=1, competency_id="b", objective="B", status="pending"),
        ],
        current_step_index=0,
    )
    state = InterviewSessionState(
        phase="scoring",
        plan_spec=build_default_plan_spec("simple", "Backend", 2),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        latest_answer="still partial",
        current_competency_id="a",
    )

    apply_answer_to_plan(
        state,
        InterviewAnswerEvaluation(
            score=72,
            feedback="partial",
            warnings=[],
            covered=False,
            missing_points=["缺少指标验证"],
            next_probe="追问指标验证",
        ),
    )

    assert plan.current_step_index == 0
    assert len(plan.steps) == 2
    assert plan.steps[0].status == "retrying"
    assert plan.steps[1].status == "pending"


def test_build_execution_plan_with_llm_fallback_uses_llm_plan(monkeypatch):
    spec = build_default_plan_spec("system_design", "Backend", 2)
    expected = InterviewExecutionPlan(
        interview_type="system_design",
        target_rounds=2,
        steps=[
            InterviewPlanStep(index=0, competency_id=spec.competencies[0].id, objective="需求澄清与容量假设", status="active"),
            InterviewPlanStep(index=1, competency_id=spec.competencies[1].id, objective="扩展性瓶颈与权衡"),
        ],
    )

    monkeypatch.setattr(execution_plan_mod, "generate_execution_plan_with_llm", lambda plan_spec, state=None: expected)

    plan = build_execution_plan_with_llm_fallback(spec)

    assert plan is expected


def test_build_execution_plan_project_deep_dive():
    spec = build_default_plan_spec("project_deep_dive", "Backend", 7)
    plan = build_execution_plan(spec)
    assert plan.interview_type == "project_deep_dive"
    assert len(plan.steps) == 7


def test_execution_plan_to_dict_from_dict_roundtrip():
    spec = build_default_plan_spec("simple", "Backend", 3)
    plan = build_execution_plan(spec)
    plan.steps[0].questions.append({"kind": "main", "question": "Q1?", "status": "asked"})
    d = plan.to_dict()
    restored = InterviewExecutionPlan.from_dict(d)
    assert restored.interview_type == plan.interview_type
    assert restored.target_rounds == plan.target_rounds
    assert len(restored.steps) == len(plan.steps)
    for i, step in enumerate(plan.steps):
        rs = restored.steps[i]
        assert rs.index == step.index
        assert rs.competency_id == step.competency_id
        assert rs.objective == step.objective
        assert rs.depth == step.depth
        assert rs.min_attempts == step.min_attempts
        assert rs.max_attempts == step.max_attempts
    assert restored.steps[0].questions == [{"kind": "main", "question": "Q1?", "status": "asked"}]


def test_append_question_to_current_step_records_nested_question():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=1,
        steps=[InterviewPlanStep(index=0, competency_id="a", objective="A", status="active")],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 1),
        execution_plan=plan,
    )

    append_question_to_current_step(state, "请讲一个项目？", kind="follow_up", source="reply")

    assert plan.steps[0].questions == [{
        "kind": "follow_up",
        "question": "请讲一个项目？",
        "source": "reply",
        "status": "asked",
    }]


def test_execution_plan_from_dict_handles_missing_fields():
    plan = InterviewExecutionPlan.from_dict({})
    assert plan.interview_type == "simple"
    assert plan.target_rounds == 7
    assert plan.steps == []


def test_interview_plan_step_from_dict_handles_defaults():
    step = InterviewPlanStep.from_dict({})
    assert step.index == 0
    assert step.competency_id == ""
    assert step.objective == ""
    assert step.status == "pending"


def test_plan_completed_empty_plan():
    plan = InterviewExecutionPlan(interview_type="simple", target_rounds=3, steps=[])
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
    )
    assert plan_completed(state)


def test_plan_completed_all_steps_done():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="completed"),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="completed"),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="completed"),
        ],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
    )
    assert plan_completed(state)


def test_plan_completed_not_done():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="active"),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="pending"),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="pending"),
        ],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        current_competency_id="a",
    )
    assert not plan_completed(state)


def test_apply_answer_to_plan_good_answer_advances():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="active"),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="pending"),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="pending"),
        ],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        answered_rounds=1,
        target_rounds=3,
        latest_answer="good answer",
        current_competency_id="a",
    )
    evaluation = InterviewAnswerEvaluation(score=82, feedback="good", warnings=[])
    apply_answer_to_plan(state, evaluation)

    assert plan.steps[0].status == "completed"
    assert plan.steps[0].attempts == 1
    assert plan.steps[0].last_score == 82
    assert plan.current_step_index == 1
    assert plan.steps[1].status == "active"
    assert state.current_competency_id == "b"


def test_apply_answer_to_plan_weak_answer_retrying():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="active", min_attempts=2),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="pending"),
        ],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        answered_rounds=1,
        target_rounds=3,
        latest_answer="weak answer",
        current_competency_id="a",
    )
    evaluation = InterviewAnswerEvaluation(score=45, feedback="needs detail", warnings=[])
    apply_answer_to_plan(state, evaluation)

    new_plan = state.execution_plan
    assert new_plan is not None
    assert new_plan.steps[0].status == "retrying"
    assert new_plan.current_step_index == 0
    assert len(new_plan.steps) == 2
    assert new_plan.steps[1].status == "pending"


def test_apply_answer_to_plan_weak_exhausted_advances():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="retrying", min_attempts=1, max_attempts=2, attempts=1),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="pending"),
        ],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        answered_rounds=2,
        target_rounds=3,
        latest_answer="still vague",
        current_competency_id="a",
    )
    evaluation = InterviewAnswerEvaluation(score=40, feedback="not enough", warnings=[])
    apply_answer_to_plan(state, evaluation)

    assert plan.steps[0].status == "completed"
    assert plan.steps[0].attempts == 2
    assert plan.current_step_index == 1


def test_sync_competency_states_from_plan():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="completed", last_score=85),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="completed", last_score=72),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="completed", last_score=80),
        ],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a", status="uncovered"),
            InterviewCompetencyState(spec_id="b", status="uncovered"),
        ],
    )
    sync_competency_states_from_plan(state)

    assert state.competency_states[0].status == "covered"
    assert state.competency_states[1].status == "covered"


def test_sync_competency_states_partial_coverage():
    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="completed", last_score=82),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="pending"),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="pending"),
        ],
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a", status="uncovered"),
            InterviewCompetencyState(spec_id="b", status="uncovered"),
        ],
    )
    sync_competency_states_from_plan(state)

    assert state.competency_states[0].status == "probing"
    assert state.competency_states[1].status == "uncovered"


# ── LLM plan validation tests ────────────────────────────────────────────────


def test_validate_valid_plan_steps():
    plan_spec = build_default_plan_spec("simple", "Backend", 3)
    comps = [c.id for c in plan_spec.competencies]
    steps = [
        {"index": 0, "competency_id": comps[0], "objective": "技术基础", "depth": 1},
        {"index": 1, "competency_id": comps[1], "objective": "项目经验", "depth": 1},
        {"index": 2, "competency_id": comps[0], "objective": "核心技术", "depth": 2},
    ]
    errors = validate_execution_plan_steps(steps, plan_spec)
    assert errors == []


def test_validate_rejects_wrong_count():
    plan_spec = build_default_plan_spec("simple", "Backend", 5)
    comps = [c.id for c in plan_spec.competencies]
    steps = [
        {"index": 0, "competency_id": comps[0], "objective": "a"},
        {"index": 1, "competency_id": comps[1], "objective": "b"},
    ]
    errors = validate_execution_plan_steps(steps, plan_spec)
    assert any("step count" in e for e in errors)


def test_validate_rejects_unknown_competency():
    plan_spec = build_default_plan_spec("simple", "Backend", 2)
    comps = [c.id for c in plan_spec.competencies]
    steps = [
        {"index": 0, "competency_id": "nonexistent", "objective": "test"},
        {"index": 1, "competency_id": comps[0], "objective": "test"},
    ]
    errors = validate_execution_plan_steps(steps, plan_spec)
    assert any("not in plan" in e for e in errors)


def test_validate_rejects_empty_objective():
    plan_spec = build_default_plan_spec("simple", "Backend", 2)
    comps = [c.id for c in plan_spec.competencies]
    steps = [
        {"index": 0, "competency_id": comps[0], "objective": ""},
        {"index": 1, "competency_id": comps[1], "objective": "ok"},
    ]
    errors = validate_execution_plan_steps(steps, plan_spec)
    assert any("empty" in e for e in errors)


def test_build_with_llm_fallback_returns_rule_plan_when_no_llm():
    plan_spec = build_default_plan_spec("simple", "Backend", 5)
    plan = build_execution_plan_with_llm_fallback(plan_spec)
    assert plan is not None
    assert len(plan.steps) == 5


# ── replan tests ─────────────────────────────────────────────────────────────


def test_replan_does_not_insert_step_on_consecutive_weak():
    from app.workflows.interview.types import InterviewAnswerEvaluation

    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="completed", attempts=1, last_score=82),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="retrying", attempts=1, last_score=45),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="pending"),
        ],
        current_step_index=1,
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        answered_rounds=2,
        target_rounds=3,
        latest_answer="vague",
        current_competency_id="b",
    )
    evaluation = InterviewAnswerEvaluation(score=40, feedback="weak", warnings=[])

    result = maybe_replan_after_answer(state, evaluation)
    assert result is None
    assert len(plan.steps) == 3
    assert plan.current_step_index == 1
    assert plan.steps[1].status == "retrying"


def test_replan_no_longer_creates_change_angle_step():
    from app.workflows.interview.types import InterviewAnswerEvaluation

    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=2,
        steps=[
            InterviewPlanStep(
                index=0,
                competency_id="a",
                objective="换个角度：换个角度：B1",
                status="retrying",
                attempts=1,
                last_score=45,
                next_probe="换个角度：请补充事务失效的定位路径",
            ),
            InterviewPlanStep(index=1, competency_id="b", objective="B2", status="pending"),
        ],
        current_step_index=0,
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 2),
        execution_plan=plan,
        competency_states=[InterviewCompetencyState(spec_id="a"), InterviewCompetencyState(spec_id="b")],
        current_competency_id="a",
    )
    evaluation = InterviewAnswerEvaluation(score=40, feedback="weak", warnings=[])

    result = maybe_replan_after_answer(state, evaluation)

    assert result is None
    assert len(plan.steps) == 2
    assert plan.steps[0].next_probe


def test_replan_no_insert_when_not_retrying():
    from app.workflows.interview.types import InterviewAnswerEvaluation

    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="completed", attempts=1),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="active", attempts=0),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="pending"),
        ],
        current_step_index=1,
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
    )
    evaluation = InterviewAnswerEvaluation(score=40, feedback="weak", warnings=[])

    result = maybe_replan_after_answer(state, evaluation)
    assert result is None


def test_replan_skips_covered_optional():
    from app.workflows.interview.types import InterviewAnswerEvaluation

    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="completed", last_score=85),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="completed", last_score=80),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="pending", optional=True),
        ],
        current_step_index=2,
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a", status="covered"),
            InterviewCompetencyState(spec_id="b", status="covered"),
        ],
        current_competency_id="a",
    )
    evaluation = InterviewAnswerEvaluation(score=82, feedback="good", warnings=[])

    result = maybe_replan_after_answer(state, evaluation)
    assert result is not None
    assert result.steps[2].status == "skipped"


def test_disabled_replan_preserves_completed_steps():
    from app.workflows.interview.types import InterviewAnswerEvaluation

    plan = InterviewExecutionPlan(
        interview_type="simple",
        target_rounds=3,
        steps=[
            InterviewPlanStep(index=0, competency_id="a", objective="A1", status="completed", attempts=2, last_score=85),
            InterviewPlanStep(index=1, competency_id="b", objective="B1", status="retrying", attempts=1, last_score=45),
            InterviewPlanStep(index=2, competency_id="a", objective="A2", status="pending"),
        ],
        current_step_index=1,
    )
    state = InterviewSessionState(
        phase="probing",
        plan_spec=build_default_plan_spec("simple", "Backend", 3),
        execution_plan=plan,
        competency_states=[
            InterviewCompetencyState(spec_id="a"),
            InterviewCompetencyState(spec_id="b"),
        ],
        answered_rounds=2,
        target_rounds=3,
        latest_answer="vague",
        current_competency_id="b",
    )
    evaluation = InterviewAnswerEvaluation(score=40, feedback="weak", warnings=[])

    result = maybe_replan_after_answer(state, evaluation)
    assert result is None
    assert plan.steps[0].status == "completed"
    assert plan.steps[0].last_score == 85
