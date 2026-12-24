from app.models import CandidateProfile, InterviewRequest, InterviewTurn
from app.workflows import interview as interview_mod
from app.workflows.interview.interview_plan import InterviewCompetencyState, build_custom_plan_spec, build_default_plan_spec
from app.workflows.interview.interview_store import serialize_interview_state
from app.workflows.interview.state import InterviewSessionState

import json


def _default_plan():
    return build_default_plan_spec("simple", "Backend", 7)


def test_build_state_from_agent():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=5,
    )
    context = agent.build_context(request)

    state = agent.build_state(context)

    assert state.phase == "opening"
    assert state.answered_rounds == 0
    assert state.target_rounds == 5
    assert state.plan_spec.target_role == "Backend"
    assert state.latest_answer == ""
    assert state.asked_questions == []
    assert state.avoid_openings == []


def test_state_from_context_start_phase():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=5,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert state.phase == "opening"
    assert state.answered_rounds == 0
    assert state.target_rounds == 5
    assert state.plan_spec.target_role == "Backend"
    assert state.asked_questions == []
    assert state.latest_answer == ""
    assert state.avoid_openings == []


def test_state_from_context_follow_up_phase():
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="I built a distributed cache with Redis.",
        history=[
            InterviewTurn(speaker="agent", content="请介绍你参与过的一个后端项目，用到了哪些技术框架？"),
            InterviewTurn(speaker="candidate", content="I built a distributed cache with Redis."),
        ],
        rounds=3,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert state.phase in ("probing", "scoring")
    assert state.answered_rounds == 1
    assert state.target_rounds == 3
    assert state.plan_spec.target_role == "Backend"
    assert len(state.asked_questions) == 1
    assert state.asked_questions[0] == "请介绍你参与过的一个后端项目，用到了哪些技术框架？"
    assert state.latest_answer == "I built a distributed cache with Redis."


def test_state_from_context_finish_phase():
    request = InterviewRequest(
        action="reply",
        answer="Final answer.",
        history=[
            InterviewTurn(speaker="agent", content="请介绍你参与过的一个后端项目。"),
            InterviewTurn(speaker="candidate", content="I built a distributed cache."),
            InterviewTurn(speaker="agent", content="项目里遇到过什么难点？"),
            InterviewTurn(speaker="candidate", content="Final answer."),
        ],
        rounds=2,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert state.phase == "scoring"
    assert state.answered_rounds == 2
    assert state.target_rounds == 2
    assert len(state.asked_questions) == 2


def test_state_avoid_openings():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        avoidFirstQuestions=["请做一下自我介绍", "讲讲你的项目经验"],
        resumeText="resume",
        rounds=3,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert len(state.avoid_openings) == 2
    assert "自我介绍" in state.avoid_openings[0]
    assert "项目经验" in state.avoid_openings[1]


def test_state_has_plan_spec():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=5,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert state.plan_spec.interview_type == "simple"
    assert state.plan_spec.target_rounds == 5
    assert state.plan_spec.target_role == "Backend"
    assert len(state.competency_states) == 2


def test_state_restores_persisted_custom_plan_spec():
    original_spec = build_custom_plan_spec(
        "Backend",
        4,
        [
            {
                "id": "cust.design",
                "name": "系统设计能力",
                "category": "custom",
                "questionStyle": "custom",
                "rubric": ["需求澄清", "架构权衡"],
                "probeHints": ["请说明容量假设"],
            }
        ],
    )
    original_state = InterviewSessionState(
        phase="probing",
        plan_spec=original_spec,
        competency_states=[InterviewCompetencyState(spec_id="cust.design")],
        current_competency_id="cust.design",
        target_rounds=4,
    )
    persisted = serialize_interview_state(original_state)
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="answer",
        history=[
            InterviewTurn(speaker="agent", content="question?"),
            InterviewTurn(speaker="candidate", content="answer"),
        ],
    )
    context = interview_mod.InterviewAgent().build_context(request)

    restored = InterviewSessionState.from_context(context, persisted_state=persisted)

    assert restored.plan_spec.interview_type == "custom"
    assert restored.plan_spec.prompt_profile is not None
    assert restored.plan_spec.prompt_profile.question_style == "custom"
    assert restored.plan_spec.competencies[0].id == "cust.design"
    assert restored.plan_spec.competencies[0].rubric == ["需求澄清", "架构权衡"]


def test_decide_step_opening_phase():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="Spring project",
        rounds=3,
    )
    context = agent.build_context(request)

    decision = agent.decide_step(context)

    assert decision.phase == "pending"
    assert decision.next_action == "pending"
    assert decision.tool_decisions == []
    assert decision.step_decision is None
    assert decision.state.phase == "opening"


def test_decide_step_follow_up_continues():
    class FakeEngine:
        mode = "heuristic"

    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="I used Spring transaction management.",
        history=[
            InterviewTurn(speaker="agent", content="请介绍一个后端项目。"),
            InterviewTurn(speaker="candidate", content="I used Spring transaction management."),
        ],
        rounds=3,
    )
    context = agent.build_context(request)

    decision = agent.decide_step(context)

    assert decision.phase in ("probing", "scoring")
    assert decision.next_action == "follow_up"
    assert decision.step_decision.action == "follow_up"


def test_decide_step_follow_up_finishes_when_round_budget_reached():
    class FakeEngine:
        mode = "heuristic"

    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    request = InterviewRequest(
        action="reply",
        answer="Last answer.",
        history=[
            InterviewTurn(speaker="agent", content="Q1"),
            InterviewTurn(speaker="candidate", content="A1"),
            InterviewTurn(speaker="agent", content="Q2"),
            InterviewTurn(speaker="candidate", content="Last answer."),
        ],
        rounds=2,
    )
    context = agent.build_context(request)

    decision = agent.decide_step(context)

    assert decision.phase == "completed"
    assert decision.next_action == "finish"
    assert decision.step_decision.action == "finish"
    assert decision.tool_decisions == []


def test_decide_step_auto_builds_state():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="My answer",
        history=[
            InterviewTurn(speaker="agent", content="介绍一下你的项目经验。"),
            InterviewTurn(speaker="candidate", content="My answer"),
        ],
        rounds=3,
    )
    context = agent.build_context(request)

    decision = agent.decide_step(context)

    assert decision.state.phase in ("probing", "scoring")
    assert decision.state.plan_spec.target_role == "Backend"
    assert decision.state.answered_rounds == 1
    assert decision.state.target_rounds == 3


def test_generate_next_question_uses_state():
    class FakeEngine:
        mode = "heuristic"

        def __init__(self):
            self.human_message = ""

        def render(self, system_message, human_message, fallback):
            self.human_message = human_message
            return "请说明你如何定位 Spring 事务失效的根因？"

        def warnings(self):
            return []

    class FakeToolbox:
        def execute(self, decision, session_id):
            if decision.name == interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name:
                return {
                    "items": [
                        {
                            "question": "事务为什么会失效？",
                            "followUps": ["如何验证代理是否生效？"],
                        }
                    ]
                }
            if decision.name == "search_interview_knowledge":
                return {"results": [], "digest": "- Spring 事务失效：关注代理、自调用和传播行为", "count": 1}
            raise AssertionError(decision.name)

    engine = FakeEngine()
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="Spring transaction failed",
        history=[
            InterviewTurn(speaker="agent", content="讲一个后端项目。"),
            InterviewTurn(speaker="candidate", content="Spring transaction failed"),
        ],
        conversationSessionId=123,
    )
    agent = interview_mod.InterviewAgent(toolbox=FakeToolbox(), engine=engine)
    context = agent.build_context(request)

    generated = agent.generate_next_question(
        context,
        engine=engine,
        questions=["默认问题？"],
        total_rounds=1,
    )

    assert generated.question == "请说明你如何定位 Spring 事务失效的根因？"
    assert generated.warnings == []


def test_generate_next_question_with_explicit_state():
    class FakeEngine:
        mode = "heuristic"

        def __init__(self):
            self.human_message = ""

        def render(self, system_message, human_message, fallback):
            self.human_message = human_message
            return "请进一步说明你如何在实践中应用这些技术？"

        def warnings(self):
            return []

    class FakeToolbox:
        def execute(self, decision, session_id):
            return {"items": []}

    engine = FakeEngine()
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="original answer from request",
        history=[
            InterviewTurn(speaker="agent", content="讲一个后端项目。"),
            InterviewTurn(speaker="candidate", content="original answer from request"),
        ],
    )
    agent = interview_mod.InterviewAgent(toolbox=FakeToolbox(), engine=engine)
    context = agent.build_context(request)
    explicit_state = InterviewSessionState(
        phase="probing",
        plan_spec=_default_plan(),
        latest_answer="overridden by state",
        asked_questions=["讲一个后端项目。"],
        answered_rounds=1,
        target_rounds=3,
    )

    generated = agent.generate_next_question(
        context,
        engine=engine,
        questions=["默认问题？"],
        total_rounds=1,
        state=explicit_state,
    )

    assert generated.question == "请进一步说明你如何在实践中应用这些技术？"
    assert "overridden by state" in engine.human_message


def test_interview_session_state_importable_from_package():
    from app.workflows.interview import InterviewSessionState as ISS

    assert ISS is InterviewSessionState


def test_state_uses_interview_type_from_context():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=5,
        interviewType="project_deep_dive",
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert state.plan_spec.interview_type == "project_deep_dive"
    assert len(state.competency_states) == 5


def test_state_uses_custom_instructions():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=3,
        focusInstructions=["重点关注分布式系统设计"],
        avoidInstructions=["避免基础八股文"],
        customInstructions="请用更亲切的口吻提问",
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    profile = state.plan_spec.prompt_profile
    assert profile is not None
    assert "分布式" in profile.focus_instructions[0]
    assert "八股文" in profile.avoid_instructions[0]
    assert profile.custom_instructions == "请用更亲切的口吻提问"


def test_update_competency_states_from_answer():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.state import update_competency_states_from_answer
    from app.workflows.interview.types import InterviewAnswerEvaluation

    plan = _default_plan()
    comp_id = plan.competencies[0].id if plan.competencies else "dummy"
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[InterviewCompetencyState(spec_id=comp_id, attempts=1, status="probing")],
        latest_answer="I optimized the query latency by 30%.",
        answered_rounds=1,
        target_rounds=3,
    )

    evaluation = InterviewAnswerEvaluation(score=85, feedback="good", warnings=[])
    update_competency_states_from_answer(state, evaluation)

    assert state.competency_states[0].score == 85
    assert state.competency_states[0].status == "covered"
    assert state.competency_states[0].attempts == 2


def test_compute_coverage_partial():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.state import compute_competency_coverage

    plan = _default_plan()
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id="dummy",
        latest_answer="test",
        answered_rounds=1,
        target_rounds=3,
    )
    state.competency_states = [InterviewCompetencyState(spec_id=c.id) for c in plan.competencies]
    coverage = compute_competency_coverage(state)

    assert 0.0 <= coverage <= 1.0


def test_default_interview_type_is_simple():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=3,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert state.plan_spec.interview_type == "simple"


def test_coverage_summary_separates_probing():
    from app.workflows.interview.agent import _coverage_summary_text
    from app.workflows.interview.interview_plan import InterviewCompetencyState

    plan = _default_plan()
    comp_id = plan.competencies[0].id if plan.competencies else "dummy"
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[InterviewCompetencyState(spec_id=comp_id, status="probing", attempts=1)],
        latest_answer="answer",
        answered_rounds=1,
        target_rounds=3,
    )

    summary = _coverage_summary_text(state)

    assert summary is not None
    assert "考察中" in summary
    assert "已覆盖" not in summary


def test_advance_competency_after_covered(monkeypatch):
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.state import advance_current_competency

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    cs = [InterviewCompetencyState(spec_id=cid) for cid in comp_ids]
    cs[0].status = "covered"
    cs[0].score = 85
    cs[0].attempts = 1

    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_ids[0],
        competency_states=cs,
        latest_answer="answer",
        answered_rounds=2,
        target_rounds=3,
    )

    advance_current_competency(state)

    assert state.current_competency_id is not None
    assert state.current_competency_id != comp_ids[0]
    assert state.current_competency_id in comp_ids


def test_advance_stays_on_weak_first_attempt(monkeypatch):
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.state import advance_current_competency

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    cs = [InterviewCompetencyState(spec_id=cid) for cid in comp_ids]
    cs[0].status = "weak"
    cs[0].score = 55
    cs[0].attempts = 1

    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_ids[0],
        competency_states=cs,
        latest_answer="answer",
        answered_rounds=2,
        target_rounds=3,
    )

    advance_current_competency(state)

    assert state.current_competency_id == comp_ids[0]


def test_merge_persisted_state_restores_competency():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.state import _merge_persisted_state

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    cs = [InterviewCompetencyState(spec_id=cid) for cid in comp_ids]

    saved = {
        "competency_states": [
            {"spec_id": comp_ids[0], "status": "covered", "score": 82, "attempts": 1},
        ],
        "current_competency_id": comp_ids[1],
    }

    result, current_id = _merge_persisted_state(plan, cs, saved)

    assert result[0].status == "covered"
    assert result[0].score == 82
    assert result[0].attempts == 1
    assert current_id == comp_ids[1]


# ── Stage 11: new tests ──────────────────────────────────────────────────────


def test_interview_request_accepts_interview_session_id():
    request = InterviewRequest(
        action="reply",
        answer="my answer",
        rounds=3,
        interviewSessionId=42,
    )
    assert request.interview_session_id == 42


def test_from_context_with_persisted_state_param():
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="I built a distributed cache with Redis.",
        history=[
            InterviewTurn(speaker="agent", content="请介绍你参与过的一个后端项目，用到了哪些技术框架？"),
            InterviewTurn(speaker="candidate", content="I built a distributed cache with Redis."),
        ],
        rounds=3,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    persisted = {
        "competency_states": [
            {"spec_id": comp_ids[0], "status": "covered", "score": 85, "attempts": 2},
        ],
        "current_competency_id": comp_ids[1],
    }

    state = InterviewSessionState.from_context(context, persisted_state=persisted)

    assert state.phase in ("probing", "scoring")
    found = next((cs for cs in state.competency_states if cs.spec_id == comp_ids[0]), None)
    assert found is not None
    assert found.status == "covered"
    assert found.score == 85
    assert found.attempts == 2
    assert state.current_competency_id == comp_ids[1]


def test_merge_persisted_state_empty_dict_noop():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.state import _merge_persisted_state

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    cs = [InterviewCompetencyState(spec_id=cid) for cid in comp_ids]

    result, current_id = _merge_persisted_state(plan, cs, {})
    assert current_id is None
    assert all(cs.status == "uncovered" for cs in result)


def test_agent_resolve_state_ref_priority():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        answer="test",
        rounds=3,
        conversationSessionId=100,
        interviewSessionId=200,
    )
    context = agent.build_context(request)
    ref = agent.resolve_state_ref(context)
    assert ref is not None
    assert ref.kind == "interview_session"
    assert ref.id == 200


def test_agent_resolve_state_ref_fallback_to_conversation():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        answer="test",
        rounds=3,
        conversationSessionId=300,
    )
    context = agent.build_context(request)
    ref = agent.resolve_state_ref(context)
    assert ref is not None
    assert ref.kind == "conversation"
    assert ref.id == 300


def test_agent_resolve_state_ref_none_when_no_ids():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=3,
    )
    context = agent.build_context(request)
    ref = agent.resolve_state_ref(context)
    assert ref is None


def test_default_interview_state_store_dispatches():
    from app.workflows.interview.interview_store import (
        DefaultInterviewStateStore,
        InterviewStateRef,
    )

    store = DefaultInterviewStateStore()
    ref_conv = InterviewStateRef(kind="conversation", id=99999)
    result = store.load(ref_conv)
    assert result is None


def test_interview_state_ref_dataclass():
    from app.workflows.interview.interview_store import InterviewStateRef

    ref = InterviewStateRef(kind="conversation", id=1)
    assert ref.kind == "conversation"
    assert ref.id == 1


def test_state_from_context_default_persisted_is_empty():
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="answer",
        history=[
            InterviewTurn(speaker="agent", content="问题"),
            InterviewTurn(speaker="candidate", content="answer"),
        ],
        rounds=3,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    state = InterviewSessionState.from_context(context)

    assert state.phase in ("probing", "scoring")
    assert state.current_competency_id is not None


def _create_test_interview_session(store, metadata=None):
    return store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        status="in_progress",
        plan_summary="test plan",
        current_question="test question?",
        overall_score=None,
        resume_text=None,
        candidate={"name": "Tester", "targetRole": "Backend"},
        turns=[],
        metadata=metadata or {},
    )


def test_interview_session_state_store_save_load_roundtrip():
    from app.backend_store import get_backend_store
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.interview_store import (
        InterviewSessionStateStore,
        InterviewStateRef,
    )

    store = get_backend_store()
    session_id = _create_test_interview_session(store)

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    comp_id = comp_ids[0]
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(
                spec_id=comp_id,
                status="covered",
                score=85,
                attempts=2,
                last_question="请介绍项目经验？",
                evidence=["evidence text"],
            )
        ],
        latest_answer="my answer",
        asked_questions=["请介绍项目经验？"],
        answered_rounds=3,
        target_rounds=5,
    )

    ss_store = InterviewSessionStateStore()
    ref = InterviewStateRef(kind="interview_session", id=session_id)
    ss_store.save(ref, state)

    row = store.get_interview_session(session_id)
    metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    assert "interview_state" in metadata
    is_data = metadata["interview_state"]
    assert is_data["current_competency_id"] == comp_id
    assert is_data["answered_rounds"] == 3
    assert len(is_data["competency_states"]) == 1
    saved_cs = is_data["competency_states"][0]
    assert saved_cs["status"] == "covered"
    assert saved_cs["score"] == 85
    assert saved_cs["attempts"] == 2
    assert saved_cs["last_question"] == "请介绍项目经验？"
    assert "evidence text" in saved_cs["evidence"]

    loaded = ss_store.load(ref)
    assert loaded is not None
    assert loaded["current_competency_id"] == comp_id
    assert loaded["answered_rounds"] == 3
    assert loaded["competency_states"][0]["status"] == "covered"
    assert loaded["competency_states"][0]["score"] == 85
    assert loaded["competency_states"][0]["last_question"] == "请介绍项目经验？"


def test_agent_save_state_uses_interview_session_ref():
    from app.backend_store import get_backend_store
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.interview_store import (
        DefaultInterviewStateStore,
    )

    store = get_backend_store()
    session_id = _create_test_interview_session(store)

    plan = _default_plan()
    comp_id = plan.competencies[0].id
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(
                spec_id=comp_id,
                status="probing",
                score=None,
                attempts=1,
                last_question="independent interview question",
            )
        ],
        latest_answer="answer",
        asked_questions=["independent interview question"],
        answered_rounds=1,
        target_rounds=4,
    )

    agent = interview_mod.InterviewAgent(state_store=DefaultInterviewStateStore())
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="the answer",
        history=[
            InterviewTurn(speaker="agent", content="independent interview question"),
            InterviewTurn(speaker="candidate", content="the answer"),
        ],
        rounds=4,
        interviewSessionId=session_id,
    )
    context = agent.build_context(request)
    agent.save_state(context, state)

    row = store.get_interview_session(session_id)
    metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    assert "interview_state" in metadata
    is_data = metadata["interview_state"]
    assert is_data["current_competency_id"] == comp_id
    assert is_data["answered_rounds"] == 1
    assert is_data["competency_states"][0]["last_question"] == "independent interview question"


def test_last_question_persisted_after_save():
    from app.backend_store import get_backend_store
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.interview_store import (
        DefaultInterviewStateStore,
    )

    store = get_backend_store()
    session_id = _create_test_interview_session(store)

    plan = _default_plan()
    comp_id = plan.competencies[0].id
    next_question = "请详细说明你如何设计和实施该方案？"

    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(
                spec_id=comp_id,
                status="probing",
                score=70,
                attempts=1,
                last_question="initial question",
            )
        ],
        latest_answer="candidate answer",
        asked_questions=["initial question"],
        answered_rounds=1,
        target_rounds=4,
    )

    for cs in state.competency_states:
        if cs.spec_id == state.current_competency_id:
            cs.last_question = next_question
            break

    agent = interview_mod.InterviewAgent(state_store=DefaultInterviewStateStore())
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="candidate answer",
        history=[
            InterviewTurn(speaker="agent", content="initial question"),
            InterviewTurn(speaker="candidate", content="candidate answer"),
        ],
        rounds=4,
        interviewSessionId=session_id,
    )
    context = agent.build_context(request)
    agent.save_state(context, state)

    row = store.get_interview_session(session_id)
    metadata = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    is_data = metadata["interview_state"]
    assert is_data["competency_states"][0]["last_question"] == next_question

    from app.workflows.interview.interview_store import InterviewStateRef

    loaded = DefaultInterviewStateStore().load(
        InterviewStateRef("interview_session", session_id)
    )
    assert loaded is not None
    assert loaded["competency_states"][0]["last_question"] == next_question


# ── Stage 6: workflow-level persistence regression tests ────────────────────


def test_conversation_state_save_load_roundtrip():
    from app.agent.context import AgentContext
    from app.backend_store import get_backend_store
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.interview_store import (
        ConversationInterviewStateStore,
        InterviewStateRef,
    )

    store = get_backend_store()
    ctx = AgentContext()
    conv_id = store.create_conversation(ctx.to_dict())

    plan = _default_plan()
    comp_id = plan.competencies[0].id
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(
                spec_id=comp_id,
                status="covered",
                score=85,
                attempts=2,
                last_question="请介绍项目经验？",
                evidence=["evidence text"],
            )
        ],
        latest_answer="my answer",
        asked_questions=["请介绍项目经验？"],
        answered_rounds=2,
        target_rounds=5,
    )

    conv_store = ConversationInterviewStateStore()
    ref = InterviewStateRef(kind="conversation", id=conv_id)
    conv_store.save(ref, state)

    saved = store.get_conversation(conv_id)
    context = saved["context"]
    assert "interview_state" in context
    is_data = context["interview_state"]
    assert is_data["current_competency_id"] == comp_id
    assert is_data["answered_rounds"] == 2
    assert is_data["competency_states"][0]["status"] == "covered"
    assert is_data["competency_states"][0]["score"] == 85
    assert is_data["competency_states"][0]["last_question"] == "请介绍项目经验？"
    assert "evidence text" in is_data["competency_states"][0]["evidence"]

    loaded = conv_store.load(ref)
    assert loaded is not None
    assert loaded["current_competency_id"] == comp_id
    assert loaded["competency_states"][0]["last_question"] == "请介绍项目经验？"


def test_weak_answer_keeps_competency_after_conversation_persist():
    from app.agent.context import AgentContext
    from app.backend_store import get_backend_store
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.interview_store import (
        ConversationInterviewStateStore,
        InterviewStateRef,
    )
    from app.workflows.interview.state import update_competency_states_from_answer
    from app.workflows.interview.types import InterviewAnswerEvaluation

    store = get_backend_store()
    ctx = AgentContext()
    conv_id = store.create_conversation(ctx.to_dict())

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    comp_id = comp_ids[0]
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(spec_id=comp_id, attempts=0, status="uncovered"),
        ],
        latest_answer="shallow answer without details",
        asked_questions=["问题？"],
        answered_rounds=1,
        target_rounds=5,
    )

    evaluation = InterviewAnswerEvaluation(score=55, feedback="需要补充技术细节", warnings=[])
    update_competency_states_from_answer(state, evaluation)

    conv_store = ConversationInterviewStateStore()
    ref = InterviewStateRef(kind="conversation", id=conv_id)
    conv_store.save(ref, state)

    loaded = conv_store.load(ref)
    assert loaded is not None
    assert loaded["current_competency_id"] == comp_id

    cs_loaded = next(
        (cs for cs in loaded["competency_states"] if cs["spec_id"] == comp_id), None
    )
    assert cs_loaded is not None
    assert cs_loaded["status"] == "weak"
    assert cs_loaded["attempts"] == 1
    assert cs_loaded["score"] == 55


def test_covered_answer_advances_competency_after_conversation_persist():
    from app.agent.context import AgentContext
    from app.backend_store import get_backend_store
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.interview_store import (
        ConversationInterviewStateStore,
        InterviewStateRef,
    )
    from app.workflows.interview.state import update_competency_states_from_answer
    from app.workflows.interview.types import InterviewAnswerEvaluation

    store = get_backend_store()
    ctx = AgentContext()
    conv_id = store.create_conversation(ctx.to_dict())

    plan = _default_plan()
    comp_ids = [c.id for c in plan.competencies]
    comp_id = comp_ids[0]
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(spec_id=cid) for cid in comp_ids
        ],
        latest_answer="a strong detailed answer",
        asked_questions=["问题？"],
        answered_rounds=1,
        target_rounds=5,
    )

    evaluation = InterviewAnswerEvaluation(score=82, feedback="回答结构清晰", warnings=[])
    update_competency_states_from_answer(state, evaluation)

    assert state.current_competency_id != comp_id

    conv_store = ConversationInterviewStateStore()
    ref = InterviewStateRef(kind="conversation", id=conv_id)
    conv_store.save(ref, state)

    loaded = conv_store.load(ref)
    assert loaded is not None

    first_cs = next(
        (cs for cs in loaded["competency_states"] if cs["spec_id"] == comp_id), None
    )
    assert first_cs is not None
    assert first_cs["status"] == "covered"
    assert first_cs["score"] == 82

    assert loaded["current_competency_id"] != comp_id


def test_completed_interview_triggers_finish_action():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        answer="final answer",
        history=[
            InterviewTurn(speaker="agent", content="Q1"),
            InterviewTurn(speaker="candidate", content="A1"),
            InterviewTurn(speaker="agent", content="Q2"),
            InterviewTurn(speaker="candidate", content="final answer"),
        ],
        rounds=2,
    )
    context = agent.build_context(request)
    decision = agent.decide_step(context)

    assert decision.phase == "completed"
    assert decision.next_action == "finish"
    assert decision.step_decision is not None
    assert decision.step_decision.action == "finish"
    assert decision.step_decision.target_rounds == 2
    assert decision.step_decision.answered_rounds == 2
    assert decision.tool_decisions == []


def test_agent_save_state_to_conversation_uses_conversation_ref():
    from app.agent.context import AgentContext
    from app.backend_store import get_backend_store
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.interview_store import DefaultInterviewStateStore

    store = get_backend_store()
    ctx = AgentContext()
    conv_id = store.create_conversation(ctx.to_dict())

    plan = _default_plan()
    comp_id = plan.competencies[0].id
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(
                spec_id=comp_id,
                status="probing",
                score=None,
                attempts=1,
                last_question="chat interview question",
            )
        ],
        latest_answer="chat answer",
        asked_questions=["chat interview question"],
        answered_rounds=1,
        target_rounds=4,
    )

    agent = interview_mod.InterviewAgent(state_store=DefaultInterviewStateStore())
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="chat answer",
        history=[
            InterviewTurn(speaker="agent", content="chat interview question"),
            InterviewTurn(speaker="candidate", content="chat answer"),
        ],
        rounds=4,
        conversationSessionId=conv_id,
    )
    context = agent.build_context(request)
    agent.save_state(context, state)

    saved = store.get_conversation(conv_id)
    assert "interview_state" in saved["context"]
    is_data = saved["context"]["interview_state"]
    assert is_data["current_competency_id"] == comp_id
    assert is_data["answered_rounds"] == 1
    assert is_data["competency_states"][0]["last_question"] == "chat interview question"


def test_trace_metadata_contains_competency_and_coverage():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.state import compute_competency_coverage

    plan = _default_plan()
    comp_id = plan.competencies[0].id
    state = InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(spec_id=c.id) for c in plan.competencies
        ],
        latest_answer="test answer",
        answered_rounds=2,
        target_rounds=5,
    )
    coverage = compute_competency_coverage(state)

    from app.agent.tracing import completed_step

    step = completed_step(
        "interview.next_question",
        "测试追问步骤",
        metadata={
            "currentCompetencyId": state.current_competency_id,
            "coverage": coverage,
        },
    )
    assert step.metadata["currentCompetencyId"] == comp_id
    assert isinstance(step.metadata["coverage"], float)
    assert 0.0 <= step.metadata["coverage"] <= 1.0


def test_evaluate_step_metadata_built_in_reply_flow():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="detailed technical answer about Spring Boot project",
        history=[
            InterviewTurn(speaker="agent", content="请介绍一下你的项目经验。"),
            InterviewTurn(speaker="candidate", content="detailed technical answer about Spring Boot project"),
        ],
        rounds=3,
    )
    context = agent.build_context(request)

    state = agent.build_state(context)

    metadata = {
        "score": 72,
        "currentCompetencyId": state.current_competency_id,
        "answeredRounds": state.answered_rounds,
        "targetRounds": state.target_rounds,
    }
    assert metadata["answeredRounds"] == 1
    assert metadata["targetRounds"] == 3
    assert metadata["currentCompetencyId"] is not None



def test_finish_trace_metadata_contains_reason():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        answer="final answer",
        history=[
            InterviewTurn(speaker="agent", content="Q1"),
            InterviewTurn(speaker="candidate", content="A1"),
            InterviewTurn(speaker="agent", content="Q2"),
            InterviewTurn(speaker="candidate", content="final answer"),
        ],
        rounds=2,
    )
    context = agent.build_context(request)
    decision = agent.decide_step(context)

    assert decision.next_action == "finish"
    assert decision.step_decision is not None
    assert "answered rounds reached" in decision.step_decision.reason.lower() or \
           "budget" in decision.step_decision.reason.lower()
