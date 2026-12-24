from app.models import InterviewRequest
from app.workflows import interview
from app.workflows.interview import InterviewAgent
from app.workflows.interview.workflow import iter_interview_reply_events_with_agent


def test_interview_package_facade_exports_public_api():
    assert interview.InterviewAgent is InterviewAgent
    assert callable(interview.run_interview)
    assert callable(interview.iter_interview_start_events)
    assert callable(interview.format_interview_for_chat_display)


def test_interview_submodule_imports_remain_available():
    assert callable(iter_interview_reply_events_with_agent)
    assert isinstance(InterviewAgent().build_context(InterviewRequest(action="reply")).target_role, str)
