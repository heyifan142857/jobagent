from app.models import CandidateProfile, InterviewRequest, InterviewTurn
from app.workflows.interview.context import InterviewContextBuilder


def test_interview_context_builder_uses_candidate_role_and_bounds_rounds():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="resume",
        rounds=99,
        avoidFirstQuestions=["Q1", "Q1"],
    )

    context = InterviewContextBuilder(default_rounds=7).build(request)

    assert context.target_role == "Backend"
    assert context.company_name is None
    assert context.resume_text == "resume"
    assert context.plan_rounds == 20
    assert context.avoid_openings == ["Q1"]


def test_interview_context_builder_carries_custom_competencies():
    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        interviewType="custom",
        competencies=[{"id": "cust.1", "name": "系统设计能力", "required": True}],
    )

    context = InterviewContextBuilder(default_rounds=7).build(request)

    assert context.interview_type == "custom"
    assert context.competencies == [{"id": "cust.1", "name": "系统设计能力", "required": True}]


def test_interview_context_builder_derives_answer_and_current_question():
    request = InterviewRequest(
        action="reply",
        history=[
            InterviewTurn(speaker="agent", content="Question?"),
            InterviewTurn(speaker="candidate", content="Answer"),
        ],
        rounds=3,
    )

    context = InterviewContextBuilder(default_rounds=7).build(request)

    assert context.answer == "Answer"
    assert context.current_question == "Question?"
    assert context.answered_rounds == 1


def test_interview_context_builder_explicit_answer_wins():
    request = InterviewRequest(
        action="reply",
        answer="Explicit",
        history=[InterviewTurn(speaker="candidate", content="History")],
    )

    context = InterviewContextBuilder(default_rounds=7).build(request)

    assert context.answer == "Explicit"
    assert context.answered_rounds == 1
