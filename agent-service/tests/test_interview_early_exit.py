"""提前结束面试：strip/计数与复盘输入链（不调用真实 LLM）。"""

from app.models import InterviewTurn
from app.workflows.interview import (
    _count_substantive_candidate_answers,
    _drop_trailing_agent_question,
    _strip_scored_feedback_agent_rows,
)


def test_count_substantive_candidates():
    rows = [
        {"speaker": "agent", "content": "Q1?", "score": None, "feedback": None},
        {"speaker": "candidate", "content": "  ", "score": None, "feedback": None},
        {"speaker": "candidate", "content": "有内容的回答", "score": None, "feedback": None},
    ]
    assert _count_substantive_candidate_answers(rows) == 1


def test_strip_and_drop_for_reflection_input():
    turns = [
        InterviewTurn(speaker="agent", content="第一题？", score=None, feedback=None),
        InterviewTurn(speaker="candidate", content="答 A1", score=None, feedback=None),
        InterviewTurn(speaker="agent", content="点评", score=80, feedback=None),
        InterviewTurn(speaker="agent", content="第二题？", score=None, feedback=None),
    ]
    s = _strip_scored_feedback_agent_rows(turns)
    assert len(s) == 3
    d = _drop_trailing_agent_question(s)
    assert [t.speaker for t in d] == ["agent", "candidate"]
    assert d[1].content == "答 A1"
