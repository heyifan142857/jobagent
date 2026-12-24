from app.agent.control import parse_agent_decision_json, parse_control_json, parse_json_object
from app.agent.intent_gate import classify_intent_by_rules, user_message_requests_knowledge_search


def test_parse_json_object_extracts_object_from_llm_text():
    raw = 'Sure:\n```json\n{"action":"reply","content":"ok"}\n```'

    assert parse_json_object(raw) == {"action": "reply", "content": "ok"}


def test_parse_json_object_rejects_non_object_json():
    assert parse_json_object('["action", "reply"]') is None


def test_parse_control_json_requires_key():
    raw = '{"decision":"continue","reason":"enough budget"}'

    assert parse_control_json(raw, required_key="decision") == {
        "decision": "continue",
        "reason": "enough budget",
    }
    assert parse_control_json(raw, required_key="action") is None


def test_parse_agent_decision_json_requires_action():
    assert parse_agent_decision_json('{"action":"skip","reasoning":"done"}') == {
        "action": "skip",
        "reasoning": "done",
    }
    assert parse_agent_decision_json('{"decision":"skip"}') is None


def test_knowledge_search_intent_matches_enabled_catalog_topics():
    catalog = "当前启用知识库目录：\n- python_docs：Python 官方文档；主题：decorator、asyncio、typing"

    assert user_message_requests_knowledge_search("Python decorator 怎么用？", rag_catalog_text=catalog) is True
    result = classify_intent_by_rules("Python decorator 怎么用？", rag_catalog_text=catalog)

    assert result.intent == "knowledge_search"
    assert result.plan == ["search_knowledge"]


def test_knowledge_search_intent_keeps_c_reference_fallback():
    assert user_message_requests_knowledge_search("malloc 和 calloc 的区别是什么？") is True
