"""追问生成：模型若返回与历史题高度相似的句子，应替换为非重复 fallback。"""

from __future__ import annotations

import pytest

from app.llm import LlmRenderResult
from app.models import CandidateProfile, InterviewRequest, InterviewTurn
from app.workflows import interview as interview_mod
from app.workflows.interview import agent as interview_agent_mod


@pytest.fixture
def stub_narrative_engine(monkeypatch: pytest.MonkeyPatch):
    """打分正常返回；追问阶段始终重复历史里已有的一题，触发去重分支。"""

    class StubEngine:
        mode = "stub"

        def __init__(self, *args, **kwargs) -> None:
            pass

        def render(self, system_message: str, human_message: str, fallback):
            if "请生成下一个追问" in human_message:
                return duplicate_question
            return "82\n你结合场景讲得很清楚；若再补一句监控指标会更稳。"

        def warnings(self):
            return []

    duplicate_question = "你如何保证 Redis 与数据库的缓存一致性？请结合你的项目说明。"
    monkeypatch.setattr(interview_agent_mod, "NarrativeEngine", StubEngine)
    return duplicate_question


def test_reply_replaces_duplicate_follow_up_question(stub_narrative_engine: str) -> None:
    dup_q = stub_narrative_engine
    history = [
        InterviewTurn(speaker="agent", content=dup_q, score=None, feedback=None),
        InterviewTurn(speaker="candidate", content="我在项目里用了旁路缓存和过期淘汰。", score=None, feedback=None),
        InterviewTurn(speaker="agent", content="整体思路清晰。", score=82, feedback=None),
    ]
    req = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="测", targetRole="前端工程师", skills=["Redis"]),
        targetJobId=None,
        resumeText="某厂实习，做过缓存与订单接口。",
        rounds=7,
        basePlanSummary="共 7 轮",
        history=history,
        answer="降级时我会走 DB，并用滑动窗口限流保护热点 key。",
        finish_after_answer=False,
        conversation_session_id=None,
    )

    results: list = []
    for event, payload in interview_mod.iter_interview_reply_events(req):
        if event == "result":
            results.append(payload)

    assert results
    resp = results[-1]
    assert resp.status == "in_progress"
    assert resp.next_question
    assert not interview_mod._opening_similar_to_any(resp.next_question, interview_mod._collect_prior_interview_questions(history))
