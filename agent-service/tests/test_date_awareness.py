"""Tests for date awareness: prompt injection, tool, and time-sensitive detection."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent.prompts import (
    DECISION_PROMPT,
    PLAN_PROMPT,
    RESPONSE_PROMPT,
    SYSTEM_PROMPT,
    get_current_date_string,
)
from app.agent.intent_gate import (
    ALLOWED_PLAN_TOOLS,
    classify_intent_by_rules,
    detect_freshness_requirement,
    extract_first_url,
    user_message_requests_current_date,
    user_message_requests_web_fetch,
    user_message_requests_web_search,
)
from app.agent.tools import (
    GET_CURRENT_DATE_SCHEMA,
    _run_get_current_date,
    _summary_get_current_date,
    _response_get_current_date,
)
from app.agent.registry import ToolRegistry


@pytest.fixture(autouse=True)
def disable_real_llm_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    unconfigured = SimpleNamespace(
        llm_configured=False,
        llm_base_url=None,
        llm_api_key=None,
        llm_model=None,
        llm_enable_reasoning=False,
        llm_timeout_seconds=20.0,
        llm_max_retries=0,
        data_dir="../data",
        log_dir=str(Path(__file__).resolve().parents[1] / "logs"),
        log_level="DEBUG",
        log_backup_count=14,
        agent_execution_log_enabled=False,
    )
    monkeypatch.setattr(llm_module, "get_settings", lambda: unconfigured)


# ---------------------------------------------------------------------------
# get_current_date_string()
# ---------------------------------------------------------------------------

class TestGetCurrentDateString:
    def test_returns_string(self):
        result = get_current_date_string()
        assert isinstance(result, str)
        assert len(result) > 0

    def test_contains_year(self):
        result = get_current_date_string()
        assert "202" in result  # should contain the year

    def test_contains_chinese_format(self):
        result = get_current_date_string()
        assert "年" in result
        assert "月" in result
        assert "日" in result

    def test_contains_weekday(self):
        result = get_current_date_string()
        weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
        assert any(w in result for w in weekdays)


# ---------------------------------------------------------------------------
# Prompt template {current_date} injection
# ---------------------------------------------------------------------------

SAMPLE_DATE = "2026年6月5日（星期五，北京时间）"


class TestPromptDateInjection:
    def test_system_prompt_accepts_current_date(self):
        rendered = SYSTEM_PROMPT.format(
            tool_descriptions="test tools",
            context_summary="test context",
            current_date=SAMPLE_DATE,
        )
        assert SAMPLE_DATE in rendered

    def test_plan_prompt_accepts_current_date(self):
        rendered = PLAN_PROMPT.format(
            history="test history",
            message="test message",
            context_summary="test context",
            tool_descriptions="test tools",
            current_date=SAMPLE_DATE,
        )
        assert SAMPLE_DATE in rendered

    def test_decision_prompt_accepts_current_date(self):
        rendered = DECISION_PROMPT.format(
            history="test history",
            message="test message",
            context_summary="test context",
            current_plan="test_plan",
            current_step="test_step",
            tool_descriptions="test tools",
            current_date=SAMPLE_DATE,
        )
        assert SAMPLE_DATE in rendered

    def test_response_prompt_accepts_current_date(self):
        rendered = RESPONSE_PROMPT.format(
            history="test history",
            reasoning="test reasoning",
            tool_result_summary="test summary",
            tools_executed="test tools",
            context_summary="test context",
            current_date=SAMPLE_DATE,
        )
        assert SAMPLE_DATE in rendered

    def test_system_prompt_has_temporal_instructions(self):
        rendered = SYSTEM_PROMPT.format(
            tool_descriptions="test tools",
            context_summary="test context",
            current_date=SAMPLE_DATE,
        )
        assert "训练数据截止" in rendered
        assert "当前日期" in rendered

    def test_system_prompt_mentions_web_search_for_time_sensitive(self):
        rendered = SYSTEM_PROMPT.format(
            tool_descriptions="test tools",
            context_summary="test context",
            current_date=SAMPLE_DATE,
        )
        assert "web_search" in rendered

    def test_plan_prompt_lists_get_current_date_tool(self):
        rendered = PLAN_PROMPT.format(
            history="test history",
            message="test message",
            context_summary="test context",
            tool_descriptions="test tools",
            current_date=SAMPLE_DATE,
        )
        assert "get_current_date" in rendered
        assert "fetch_webpage" in rendered


# ---------------------------------------------------------------------------
# get_current_date tool
# ---------------------------------------------------------------------------

class TestGetCurrentDateTool:
    def test_schema_has_format_field(self):
        assert "properties" in GET_CURRENT_DATE_SCHEMA
        assert "format" in GET_CURRENT_DATE_SCHEMA["properties"]
        assert GET_CURRENT_DATE_SCHEMA["properties"]["format"]["enum"] == [
            "iso", "readable", "timestamp"
        ]

    def test_schema_has_no_required_fields(self):
        assert "required" not in GET_CURRENT_DATE_SCHEMA

    def test_run_readable_default(self):
        result = _run_get_current_date()
        assert isinstance(result, dict)
        assert "readable" in result
        assert "年" in result["readable"]
        assert "月" in result["readable"]
        assert "日" in result["readable"]

    def test_run_iso_format(self):
        result = _run_get_current_date(format="iso")
        assert isinstance(result, dict)
        assert "iso" in result
        # Should match YYYY-MM-DD
        parts = result["iso"].split("-")
        assert len(parts) == 3
        assert len(parts[0]) == 4
        assert 2020 <= int(parts[0]) <= 2030

    def test_run_timestamp_format(self):
        result = _run_get_current_date(format="timestamp")
        assert isinstance(result, dict)
        assert "timestamp" in result
        assert isinstance(result["timestamp"], int)
        assert result["timestamp"] > 0

    def test_run_returns_year_month_day(self):
        result = _run_get_current_date()
        assert isinstance(result["year"], int)
        assert isinstance(result["month"], int)
        assert isinstance(result["day"], int)
        assert 1 <= result["month"] <= 12
        assert 1 <= result["day"] <= 31

    def test_run_returns_weekday(self):
        result = _run_get_current_date()
        weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
        assert result["weekday"] in weekdays

    def test_run_returns_timezone_info(self):
        result = _run_get_current_date()
        assert result["timezone"] == "Asia/Shanghai"
        assert result["utcOffset"] == "+08:00"
        assert "北京时间" in result["note"]

    def test_run_current_year(self):
        result = _run_get_current_date()
        from datetime import datetime
        current_year = datetime.now().year
        assert result["year"] == current_year

    def test_summary_returns_string(self):
        result = _run_get_current_date()
        summary = _summary_get_current_date(result)
        assert isinstance(summary, str)
        assert "当前日期" in summary

    def test_summary_handles_non_dict(self):
        summary = _summary_get_current_date("not a dict")
        assert isinstance(summary, str)

    def test_response_returns_string(self):
        result = _run_get_current_date()
        response = _response_get_current_date(result, "获取当前日期")
        assert isinstance(response, str)
        assert "当前日期是" in response

    def test_response_handles_non_dict(self):
        response = _response_get_current_date("not a dict", "获取当前日期")
        assert isinstance(response, str)


# ---------------------------------------------------------------------------
# Tool registration
# ---------------------------------------------------------------------------

class TestGetCurrentDateRegistration:
    def test_registered_in_tool_registry(self):
        registry = ToolRegistry()
        from app.agent.tools import register_all
        register_all(registry)
        tool = registry.get("get_current_date")
        assert tool is not None
        assert tool.display_name == "获取当前日期"
        assert tool.category == "utility"

    def test_registered_tool_is_executable(self):
        registry = ToolRegistry()
        from app.agent.tools import register_all
        register_all(registry)
        tool = registry.get("get_current_date")
        result = tool.handler()
        assert isinstance(result, dict)
        assert "year" in result


# ---------------------------------------------------------------------------
# Time-sensitive detection rules
# ---------------------------------------------------------------------------

class TestTimeSensitiveDetection:
    """Tests for current-date and web-search routing in intent_gate."""

    # Path 1: Direct search requests (existing)
    def test_direct_search_phrase(self):
        assert user_message_requests_web_search("帮我搜索一下AI岗位") is True
        assert user_message_requests_web_search("联网搜一下最新招聘") is True
        assert user_message_requests_web_search("查一下Python就业") is True

    # Path 2: Time marker + domain word (existing, broadened)
    def test_time_marker_with_domain(self):
        assert user_message_requests_web_search("最近AI就业趋势怎么样") is True
        assert user_message_requests_web_search("今年前端招聘行情") is True
        assert user_message_requests_web_search("opnai最新旗舰模型token的价格") is True

    def test_time_marker_without_domain(self):
        # Time marker alone should NOT trigger without domain word
        assert user_message_requests_web_search("最近怎么样") is False

    def test_domain_without_time_marker(self):
        # Domain word alone should NOT trigger
        assert user_message_requests_web_search("AI就业怎么样") is False

    # Path 3: Explicit local clock questions use get_current_date, not web_search.
    def test_explicit_year_question(self):
        assert user_message_requests_current_date("现在是哪一年？") is True
        assert user_message_requests_web_search("现在是哪一年？") is False

    def test_explicit_current_year_question(self):
        assert user_message_requests_current_date("今年是哪一年") is True
        assert user_message_requests_web_search("今年是哪一年") is False

    def test_explicit_date_question(self):
        assert user_message_requests_current_date("当前日期是什么") is True
        assert user_message_requests_web_search("当前日期是什么") is False

    def test_explicit_today_question(self):
        assert user_message_requests_current_date("今天是几号") is True
        assert user_message_requests_web_search("今天是几号") is False
        assert user_message_requests_current_date("帮我查一下今天是几号") is True
        assert user_message_requests_web_search("帮我查一下今天是几号") is False

    def test_current_date_routes_to_get_current_date(self):
        result = classify_intent_by_rules("今天是几号")
        assert result.intent == "current_date"
        assert result.should_call_tool is True
        assert result.plan == ["get_current_date"]

    # Path 4 (NEW): Year pattern mentions
    def test_year_pattern_2025(self):
        assert user_message_requests_web_search("2025年校招什么时候开始？") is True

    def test_year_pattern_2026(self):
        assert user_message_requests_web_search("2026届毕业生就业") is True

    def test_year_pattern_not_matching(self):
        # "202" alone shouldn't match (needs 20\d{2})
        assert user_message_requests_web_search("门牌号202") is False

    # Path 5 (NEW): Strong time + employment combos
    def test_strong_time_employment(self):
        assert user_message_requests_web_search("今年就业形势怎么样") is True
        assert user_message_requests_web_search("当前就业市场好吗") is True

    # Path 6: Volatile external facts do not need an explicit "latest" marker.
    def test_external_price_fact_routes_to_search(self):
        assert user_message_requests_web_search("OpenAI API token 价格是多少") is True
        freshness = detect_freshness_requirement("OpenAI API token 价格是多少")
        assert freshness.requires_freshness is True
        assert freshness.reason == "external_volatile_fact"
        assert freshness.category == "pricing"
        result = classify_intent_by_rules("OpenAI API token 价格是多少")
        assert result.intent == "web_search"
        assert result.should_call_tool is True
        assert result.plan == ["web_search"]
        assert result.requires_freshness is True
        assert result.freshness_category == "pricing"

    def test_external_leadership_fact_routes_to_search(self):
        assert user_message_requests_web_search("OpenAI CEO是谁") is True
        assert detect_freshness_requirement("OpenAI CEO是谁").category == "leadership"
        result = classify_intent_by_rules("OpenAI CEO是谁")
        assert result.intent == "web_search"
        assert result.plan == ["web_search"]

    def test_external_product_version_routes_to_search(self):
        assert user_message_requests_web_search("Claude 现在最新版本是什么") is True
        assert detect_freshness_requirement("Claude 现在最新版本是什么").category == "product_version"
        result = classify_intent_by_rules("Claude 现在最新版本是什么")
        assert result.intent == "web_search"
        assert result.plan == ["web_search"]

    def test_external_regulation_fact_routes_to_search(self):
        freshness = detect_freshness_requirement("美国 AI 监管政策是什么")
        assert freshness.requires_freshness is True
        assert freshness.category == "regulation"
        assert user_message_requests_web_search("美国 AI 监管政策是什么") is True

    def test_external_schedule_fact_routes_to_search(self):
        freshness = detect_freshness_requirement("NBA 赛程安排")
        assert freshness.requires_freshness is True
        assert freshness.category == "schedule"
        assert user_message_requests_web_search("NBA 赛程安排") is True

    def test_external_finance_fact_routes_to_search(self):
        freshness = detect_freshness_requirement("苹果股价是多少")
        assert freshness.requires_freshness is True
        assert freshness.category == "finance_market"
        assert user_message_requests_web_search("苹果股价是多少") is True

    def test_external_ranking_fact_routes_to_search(self):
        freshness = detect_freshness_requirement("中国大学排名")
        assert freshness.requires_freshness is True
        assert freshness.category == "ranking"
        assert user_message_requests_web_search("中国大学排名") is True

    def test_employment_market_requires_time_marker(self):
        assert detect_freshness_requirement("AI就业怎么样").requires_freshness is False
        freshness = detect_freshness_requirement("今年前端招聘行情")
        assert freshness.requires_freshness is True
        assert freshness.category == "employment_market"

    def test_resume_task_beats_generic_lookup_phrase(self):
        result = classify_intent_by_rules("帮我查一下我的简历有什么问题")
        assert result.intent == "resume_optimize"
        assert result.plan == ["search_external_jobs", "generate_resume"]

    # Negative tests
    def test_greeting_not_time_sensitive(self):
        assert user_message_requests_web_search("你好") is False

    def test_job_match_not_time_sensitive(self):
        assert user_message_requests_web_search("帮我匹配岗位") is False

    def test_resume_not_time_sensitive(self):
        assert user_message_requests_web_search("帮我优化简历") is False

    def test_empty_message(self):
        assert user_message_requests_web_search("") is False

    def test_stable_concept_question_does_not_search(self):
        assert user_message_requests_web_search("token 是什么") is False
        assert user_message_requests_web_search("什么是模型参数") is False


# ---------------------------------------------------------------------------
# URL / web page fetch detection
# ---------------------------------------------------------------------------

class TestWebFetchDetection:
    def test_extracts_url_with_query(self):
        message = "帮我总结这个页面：https://join.qq.com/post.html?query=p_2,p_1"
        assert extract_first_url(message) == "https://join.qq.com/post.html?query=p_2,p_1"

    def test_url_routes_to_fetch_webpage(self):
        result = classify_intent_by_rules("帮我总结这个页面：https://join.qq.com/post.html?query=p_2,p_1")
        assert result.intent == "web_fetch"
        assert result.should_call_tool is True
        assert result.plan == ["fetch_webpage"]

    def test_declined_url_does_not_fetch(self):
        message = "不要打开这个链接 https://example.com，只告诉我这是什么格式"
        assert extract_first_url(message) == "https://example.com"
        assert user_message_requests_web_fetch(message) is False
        result = classify_intent_by_rules(message)
        assert result.intent != "web_fetch"
        assert "fetch_webpage" not in result.plan


# ---------------------------------------------------------------------------
# ALLOWED_PLAN_TOOLS
# ---------------------------------------------------------------------------

class TestAllowedPlanTools:
    def test_get_current_date_in_allowed_tools(self):
        assert "get_current_date" in ALLOWED_PLAN_TOOLS

    def test_fetch_webpage_in_allowed_tools(self):
        assert "fetch_webpage" in ALLOWED_PLAN_TOOLS

    def test_web_search_in_allowed_tools(self):
        assert "web_search" in ALLOWED_PLAN_TOOLS
