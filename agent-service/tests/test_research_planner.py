from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.agent.research_planner import (
    ResearchToolPlan,
    _build_llm_plan_prompt,
    _message_requests_explicit_knowledge_source,
    _parse_llm_plan,
    _plan_by_rules,
    plan_research_arguments,
    plan_research_tools,
)
from app.agent.tool_scopes import RESEARCH_TOOL_NAMES


def test_research_prompt_distinguishes_external_search_from_match_jobs():
    prompt = _build_llm_plan_prompt(
        "搜索上海后端岗位",
        "profile: backend engineer",
        None,
    )

    assert "Condition-based real job retrieval" in prompt
    assert "explicit role/company/city" in prompt
    assert "profile/resume-based matching" in prompt
    assert "match_jobs is a workflow tool" in prompt


class TestResearchToolPlan:
    def test_defaults(self):
        plan = ResearchToolPlan(tools=[], reason="test", source="rules")
        assert plan.tools == []
        assert plan.reason == "test"
        assert plan.source == "rules"
        assert plan.confidence == 0.0

    def test_with_tools(self):
        plan = ResearchToolPlan(tools=["web_search"], reason="user asked", source="rules", confidence=1.0)
        assert plan.tools == ["web_search"]
        assert plan.confidence == 1.0


class TestPlanByRules:
    def test_web_fetch_from_url(self):
        result = _plan_by_rules("https://example.com/page", None)
        assert result.tools == ["fetch_webpage"]
        assert result.source == "rules"
        assert result.confidence == 1.0

    def test_explicit_knowledge_source_chinese(self):
        result = _plan_by_rules("\u7528\u77e5\u8bc6\u5e93\u67e5\u4e00\u4e0b malloc", None)
        assert result.tools == ["search_knowledge"]
        assert result.source == "rules"

    def test_explicit_knowledge_source_english(self):
        result = _plan_by_rules("search the knowledge base for malloc", None)
        assert result.tools == ["search_knowledge"]
        assert result.source == "rules"

    def test_explicit_web_search(self):
        result = _plan_by_rules("\u641c\u7d22\u6700\u65b0 AI \u65b0\u95fb", None)
        assert result.tools == ["web_search"]
        assert result.source == "rules"
        assert result.confidence == 1.0

    def test_web_search_explicit_request_found(self):
        result = _plan_by_rules("\u641c\u4e00\u4e0b\u6700\u65b0\u7684\u5927\u8bed\u8a00\u6a21\u578b", None)
        assert result.tools == ["web_search"]
        assert result.source == "rules"

    def test_general_knowledge_search_with_catalog(self):
        rag = "user imported: C standard library reference"
        result = _plan_by_rules("malloc \u548c calloc \u7684\u533a\u522b", rag)
        assert result.tools == ["search_knowledge"]
        assert result.source == "rules"
        assert result.confidence == 0.92

    def test_interview_knowledge_base(self):
        result = _plan_by_rules("\u9762\u8bd5\u77e5\u8bc6\u5e93\u91cc\u6709 PHP \u7684\u5417", None)
        assert result.tools == ["search_interview_knowledge"]
        assert result.source == "rules"

    def test_interview_questions_bank(self):
        result = _plan_by_rules("\u9762\u8bd5\u9898\u5e93 Java \u5e38\u89c1\u95ee\u9898", None)
        assert result.tools == ["search_interview_questions"]
        assert result.source == "rules"

    def test_interview_experiences(self):
        result = _plan_by_rules("\u817e\u8baf\u7684\u9762\u7ecf", None)
        assert result.tools == ["search_interview_experiences"]
        assert result.source == "rules"

    def test_interview_experiences_bare_phrase(self):
        result = _plan_by_rules("\u5206\u4eab\u4e00\u4e0b\u817e\u8baf\u9762\u7ecf", None)
        assert result.tools == ["search_interview_experiences"]
        assert result.source == "rules"

    def test_interview_experiences_full_phrase(self):
        result = _plan_by_rules("\u8c37\u6b4c\u9762\u8bd5\u7ecf\u9a8c", None)
        assert result.tools == ["search_interview_experiences"]
        assert result.source == "rules"

    def test_no_rules_match_returns_empty(self):
        result = _plan_by_rules("hello", None)
        assert result.tools == []
        assert result.source == "rules"
        assert result.reason == "no rules matched"

    def test_rule_order_web_fetch_before_explicit_knowledge(self):
        result = _plan_by_rules("check https://example.com using knowledge base", None)
        assert result.tools == ["fetch_webpage"]

    def test_rule_order_explicit_kb_before_web_search(self):
        result = _plan_by_rules("search knowledge base for latest news", None)
        assert result.tools == ["search_knowledge"]

    def test_interview_questions_trumps_experiences(self):
        result = _plan_by_rules("\u9762\u8bd5\u9898\u5e93 \u548c \u9762\u7ecf \u5206\u4eab", None)
        assert result.tools == ["search_interview_questions"]


class TestMessageRequestsExplicitKnowledgeSource:
    @pytest.mark.parametrize("message", [
        "\u7528\u77e5\u8bc6\u5e93\u67e5\u4e00\u4e0b malloc",
        "\u4eceRAG\u91cc\u641c malloc calloc",
        "\u8bf7\u53c2\u8003\u5df2\u5bfc\u5165\u6587\u6863\u68c0\u7d22 malloc",
        "\u77e5\u8bc6\u5e93\u67e5 malloc",
        "\u5411\u91cf\u5e93\u641c\u7d22 \u5982\u4f55 use \u865a\u62df\u5185\u5b58",
        "\u770b\u770b\u672c\u5730\u6587\u6863\u91cc\u9762C++\u7684new\u548cdelete",
        "\u8d44\u6599\u5e93\u67e5\u8be2 Python\u88c5\u9970\u5668",
        "rag \u67e5 malloc calloc",
    ])
    def test_chinese_source_action_markers_match(self, message):
        assert _message_requests_explicit_knowledge_source(message) is True

    @pytest.mark.parametrize("message", [
        "search the knowledge base for memory allocation",
        "lookup malloc in the knowledgebase",
        "query the rag for malloc patterns",
        "find malloc in imported documents",
        "retrieve from local document about calloc",
        "use the vector store to search for patterns",
        "refer to document database for malloc examples",
    ])
    def test_english_source_action_markers_match(self, message):
        assert _message_requests_explicit_knowledge_source(message) is True

    @pytest.mark.parametrize("message", [
        "\u77e5\u8bc6\u5e93\u91cc\u9762\u6709\u4ec0\u4e48",
        "\u67e5\u4e00\u4e0b malloc",
        "hello world",
        "",
    ])
    def test_returns_false_without_both_markers(self, message):
        assert _message_requests_explicit_knowledge_source(message) is False

    def test_english_source_without_action_returns_false(self):
        assert _message_requests_explicit_knowledge_source("tell me about knowledge base") is False

    def test_english_action_without_source_returns_false(self):
        assert _message_requests_explicit_knowledge_source("search for malloc") is False


class TestParseLLMPlan:
    def test_valid_single_tool(self):
        raw = '{"tools": ["web_search"], "reason": "user asked", "confidence": 0.95}'
        result = _parse_llm_plan(raw)
        assert result.tools == ["web_search"]
        assert result.reason == "user asked"
        assert result.confidence == 0.95
        assert result.source == "llm"

    def test_multiple_tools(self):
        raw = '{"tools": ["web_search", "search_knowledge"], "reason": "comprehensive search"}'
        result = _parse_llm_plan(raw)
        assert result.tools == ["web_search", "search_knowledge"]

    def test_caps_at_three_tools(self):
        raw = '{"tools": ["web_search", "search_knowledge", "search_interview_questions", "fetch_webpage"]}'
        result = _parse_llm_plan(raw)
        assert len(result.tools) == 3
        assert "fetch_webpage" not in result.tools

    def test_filters_invalid_tool_names(self):
        raw = '{"tools": ["web_search", "nonexistent_tool", "invalid"], "reason": "test"}'
        result = _parse_llm_plan(raw)
        assert result.tools == ["web_search"]

    def test_filters_workflow_tools(self):
        raw = '{"tools": ["match_jobs", "web_search", "start_interview"]}'
        result = _parse_llm_plan(raw)
        assert "match_jobs" not in result.tools
        assert "start_interview" not in result.tools
        assert result.tools == ["web_search"]

    def test_invalid_json_returns_empty(self):
        result = _parse_llm_plan("not valid json")
        assert result.tools == []
        assert result.source == "llm"
        assert result.reason == "invalid json"

    def test_non_dict_json_returns_empty(self):
        result = _parse_llm_plan('["web_search"]')
        assert result.tools == []
        assert result.source == "llm"
        assert result.reason == "non-dict"

    def test_missing_tools_field(self):
        raw = '{"reason": "nothing needed"}'
        result = _parse_llm_plan(raw)
        assert result.tools == []

    def test_tools_field_null(self):
        raw = '{"tools": null, "reason": "nope"}'
        result = _parse_llm_plan(raw)
        assert result.tools == []

    def test_confidence_clamped_to_zero(self):
        raw = '{"tools": [], "confidence": -0.5}'
        result = _parse_llm_plan(raw)
        assert result.confidence == 0.0

    def test_confidence_clamped_to_one(self):
        raw = '{"tools": [], "confidence": 1.5}'
        result = _parse_llm_plan(raw)
        assert result.confidence == 1.0

    def test_non_numeric_confidence_defaults_to_zero(self):
        raw = '{"tools": [], "confidence": "high"}'
        result = _parse_llm_plan(raw)
        assert result.confidence == 0.0

    def test_json_with_prefix_text(self):
        raw = 'Here is the plan: {"tools": ["web_search"], "reason": "as requested"}'
        result = _parse_llm_plan(raw)
        assert result.tools == ["web_search"]

    def test_json_with_suffix_text(self):
        raw = '{"tools": ["search_knowledge"]} Hope this helps.'
        result = _parse_llm_plan(raw)
        assert result.tools == ["search_knowledge"]

    def test_empty_string(self):
        result = _parse_llm_plan("")
        assert result.tools == []
        assert result.source == "llm"

    def test_whitespace_only(self):
        result = _parse_llm_plan("   ")
        assert result.tools == []

    def test_reason_defaults_when_missing(self):
        raw = '{"tools": ["web_search"]}'
        result = _parse_llm_plan(raw)
        assert result.reason == "llm determined"


class TestPlanResearchToolsEntryPoint:
    def test_rules_match_returns_immediately(self):
        result = plan_research_tools(
            message="\u7528\u77e5\u8bc6\u5e93\u67e5 malloc",
            context_summary="",
            rag_catalog_text=None,
            engine=None,
        )
        assert result.tools == ["search_knowledge"]
        assert result.source == "rules"

    def test_no_rules_no_engine_returns_empty_fallback(self):
        result = plan_research_tools(message="hello", context_summary="", rag_catalog_text=None, engine=None)
        assert result.tools == []
        assert result.source == "fallback"
        assert result.reason == "no rules matched"

    def test_no_rules_with_engine_llm_mode_delegates(self):
        engine = SimpleNamespace(
            mode="llm",
            render=lambda **kw: '{"tools": ["web_search"], "reason": "search"}',
        )
        result = plan_research_tools(message="what is latest news", context_summary="", rag_catalog_text=None, engine=engine)
        assert result.tools == ["web_search"]
        assert result.source == "llm"

    def test_no_rules_with_engine_not_llm_mode_returns_fallback(self):
        engine = SimpleNamespace(mode="dummy")
        result = plan_research_tools(message="hello", context_summary="", rag_catalog_text=None, engine=engine)
        assert result.tools == []
        assert result.source == "fallback"

    def test_rules_web_search_detected(self):
        result = plan_research_tools(
            message="\u641c\u7d22\u6700\u65b0 AI \u65b0\u95fb",
            context_summary="",
            rag_catalog_text=None,
            engine=None,
        )
        assert result.tools == ["web_search"]
        assert result.source == "rules"


class TestPlanResearchArguments:
    def test_llm_fills_arguments_for_preselected_tool(self):
        engine = SimpleNamespace(
            mode="llm",
            render=lambda **kw: (
                '{"tool_calls": [{"tool": "web_search", "arguments": {"query": "Acme Backend Engineer company"}, '
                '"reason": "resolved from context", "confidence": 0.93}], "confidence": 0.93}'
            ),
        )

        result = plan_research_arguments(
            message="检索排名第一岗位的公司信息",
            tools=["web_search"],
            context_summary='{"activeJobs": [{"company": "Acme", "title": "Backend Engineer"}]}',
            engine=engine,
        )

        assert result.source == "llm"
        assert result.tool_calls[0].tool == "web_search"
        assert result.tool_calls[0].arguments["query"] == "Acme Backend Engineer company"


class TestToolFiltering:
    def test_all_rule_tools_are_in_research_tool_names(self):
        test_cases = [
            ("https://example.com", ["fetch_webpage"]),
            ("\u7528\u77e5\u8bc6\u5e93\u67e5 malloc", ["search_knowledge"]),
            ("search knowledge base for malloc", ["search_knowledge"]),
            ("\u641c\u7d22\u6700\u65b0 AI", ["web_search"]),
            ("malloc \u548c calloc \u7684\u533a\u522b", ["search_knowledge"]),
            ("\u9762\u8bd5\u77e5\u8bc6\u5e93 PHP", ["search_interview_knowledge"]),
            ("\u9762\u8bd5\u9898\u5e93 Java", ["search_interview_questions"]),
            ("\u817e\u8baf\u9762\u7ecf", ["search_interview_experiences"]),
        ]
        for message, expected in test_cases:
            result = _plan_by_rules(message, rag_catalog_text="test catalog for general search")
            for tool in result.tools:
                assert tool in RESEARCH_TOOL_NAMES, f"{tool} from message {message!r} not in RESEARCH_TOOL_NAMES"

    def test_workflow_tools_never_returned_by_rules(self):
        workflow_tools = ["match_jobs", "generate_resume", "start_interview", "apply_zizai_job"]
        test_messages = [
            "https://example.com",
            "\u7528\u77e5\u8bc6\u5e93\u67e5 malloc",
            "\u641c\u7d22\u6700\u65b0 AI",
            "\u9762\u8bd5\u9898\u5e93 Java",
        ]
        for msg in test_messages:
            result = _plan_by_rules(msg, None)
            for tool in result.tools:
                assert tool not in workflow_tools, f"workflow tool {tool} leaked from rules for {msg!r}"
