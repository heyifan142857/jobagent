from app.agent.context import AgentContext
from app.agent.intent_gate import classify_intent_by_rules, user_message_requests_match_workflow
from app.agent.match_recall import (
    format_match_recall_reply,
    has_stored_match_report,
    set_last_match_report,
    user_message_requests_match_recall,
)


def test_match_recall_not_treated_as_new_match():
    assert user_message_requests_match_recall("之前匹配的岗位有哪些")
    assert not user_message_requests_match_workflow("之前匹配的岗位有哪些")


def test_rematch_still_triggers_workflow():
    assert user_message_requests_match_workflow("帮我重新匹配岗位")
    assert not user_message_requests_match_recall("帮我重新匹配岗位")


def test_intent_gate_match_recall():
    gate = classify_intent_by_rules("刚才匹配结果怎么样")
    assert gate.intent == "match_recall"
    assert gate.should_call_tool is False


def test_expand_all_phrase_triggers_recall():
    assert user_message_requests_match_recall("展开全部匹配结果")
    assert user_message_requests_match_recall("匹配了几个岗位")


def test_plain_match_count_request_starts_new_match():
    assert not user_message_requests_match_recall("匹配几个岗位")
    gate = classify_intent_by_rules("匹配几个岗位")
    assert gate.intent == "job_match"
    assert gate.should_call_tool is True
    assert gate.plan == ["match_jobs"]


def test_recall_count_requires_recall_context():
    assert user_message_requests_match_recall("之前匹配了几个岗位")
    gate = classify_intent_by_rules("之前匹配了几个岗位")
    assert gate.intent == "match_recall"
    assert gate.should_call_tool is False


def test_format_recall_from_stored_report():
    ctx = AgentContext(session_id=1)
    set_last_match_report(
        ctx,
        {
            "matches": [
                {
                    "jobId": "j1",
                    "score": 82,
                    "summary": "Java后端开发工程师 与你的目标方向较为契合，技能匹配度约为 82% 。",
                    "jobSnapshot": {"title": "Java后端开发工程师", "company": "示例科技", "city": "上海"},
                }
            ]
        },
    )
    assert has_stored_match_report(ctx)
    reply = format_match_recall_reply(ctx, "之前匹配的岗位")
    assert "Java后端" in reply
    assert "82" in reply
    assert "未重新检索" in reply
