"""web_search adapter unit tests (no real network calls)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.web_search import (
    _enrich_openai_authoritative_results,
    _normalize_common_query_typos,
    _normalize_tavily_results,
)


def make_settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_normalize_common_query_typos_fixes_openai() -> None:
    assert _normalize_common_query_typos("opnai最新旗舰模型token价格") == "OpenAI最新旗舰模型token价格"


def test_openai_official_sources_are_promoted() -> None:
    raw = {
        "answer": "The latest flagship model from Open Assistant, GPT-5.4...",
        "results": [
            {
                "title": "费用标准及模型列表 - ChatAnywhere API 帮助文档",
                "url": "https://chatanywhere.apifox.cn/doc-2694962",
                "content": "gpt-5.4 pricing mirror",
                "score": 0.95,
            },
            {
                "title": "API Pricing | OpenAI",
                "url": "https://openai.com/api/pricing/",
                "content": "GPT-5.5 Input $5.00 Cached input $0.50 Output $30.00",
                "score": 0.70,
            },
            {
                "title": "Models | OpenAI API",
                "url": "https://developers.openai.com/api/docs/models",
                "content": "Use gpt-5.5, our flagship model for complex reasoning and coding.",
                "score": 0.69,
            },
        ],
    }

    result = _normalize_tavily_results(raw, "OpenAI最新旗舰模型token价格", original_query="opnai最新旗舰模型token价格")

    assert result["original_query"] == "opnai最新旗舰模型token价格"
    assert [item["url"] for item in result["results"]] == [
        "https://openai.com/api/pricing/",
        "https://developers.openai.com/api/docs/models",
        "https://chatanywhere.apifox.cn/doc-2694962",
    ]


def test_openai_authoritative_enrichment_prepends_live_official_pages() -> None:
    normalized = {
        "query": "OpenAI最新旗舰模型token价格",
        "count": 1,
        "answer": "The latest flagship model from OpenAI, GPT-5.4, costs $2.50...",
        "results": [
            {
                "title": "API 定价",
                "url": "https://openai.com/zh-Hans-CN/api/pricing",
                "content": "## GPT-5.4 US$2.50 / 1M 令牌 US$0.25 / 1M 令牌 US$15.00 / 1M 令牌",
                "score": 0.9,
            }
        ],
    }

    def fake_fetcher(url: str, **_: object) -> dict:
        if "api/pricing" in url:
            return {
                "text": "\n".join([
                    "API Pricing",
                    "Flagship models",
                    "GPT-5.5",
                    "Input:",
                    "$5.00 / 1M tokens",
                    "Cached input:",
                    "$0.50 / 1M tokens",
                    "Output:",
                    "$30.00 / 1M tokens",
                    "GPT-5.4",
                    "Input:",
                    "$2.50 / 1M tokens",
                ])
            }
        return {
            "text": "\n".join([
                "Models",
                "If you're not sure where to start, use gpt-5.5, our flagship model for complex reasoning and coding.",
                "Model ID gpt-5.5",
                "Input price",
                "$5 / Input MTok",
                "Output price",
                "$30 / Output MTok",
            ])
        }

    enriched = _enrich_openai_authoritative_results(normalized, make_settings(), fetcher=fake_fetcher)

    assert enriched["authoritative_enrichment"] == "openai_official_pages"
    assert enriched["answer"] == ""
    assert "GPT-5.4" in enriched["provider_answer"]
    assert [item["url"] for item in enriched["results"][:2]] == [
        "https://openai.com/api/pricing/",
        "https://developers.openai.com/api/docs/models",
    ]
    assert enriched["results"][0]["source_type"] == "official_openai_live"
    assert "GPT-5.5" in enriched["results"][0]["content"]
    assert "$30.00 / 1M tokens" in enriched["results"][0]["content"]


def test_openai_authoritative_enrichment_falls_back_to_precise_official_search() -> None:
    normalized = {
        "query": "OpenAI最新旗舰模型token价格",
        "count": 1,
        "answer": "The latest flagship model from OpenAI, GPT-5.4, costs $2.50...",
        "results": [
            {
                "title": "API 定价",
                "url": "https://openai.com/zh-Hans-CN/api/pricing",
                "content": "## GPT-5.4 US$2.50 / 1M 令牌 US$0.25 / 1M 令牌 US$15.00 / 1M 令牌",
                "score": 0.9,
            }
        ],
    }

    def failing_fetcher(url: str, **_: object) -> dict:
        raise RuntimeError(f"blocked: {url}")

    def fake_tavily_fetcher(*_: object, **__: object) -> dict:
        return {
            "results": [
                {
                    "title": "GPT-5.5 Model | OpenAI API",
                    "url": "https://developers.openai.com/api/docs/models/gpt-5.5",
                    "content": "Input $5.00 Cached input $0.50 Output $30.00 GPT-5.5",
                    "score": 0.8,
                },
                {
                    "title": "Third party",
                    "url": "https://example.com/gpt-5-5",
                    "content": "GPT-5.5 $5",
                    "score": 0.9,
                },
            ]
        }

    enriched = _enrich_openai_authoritative_results(
        normalized,
        make_settings(),
        fetcher=failing_fetcher,
        tavily_fetcher=fake_tavily_fetcher,
    )

    assert enriched["authoritative_enrichment"] == "openai_official_pages"
    assert enriched["answer"] == ""
    assert enriched["results"][0]["url"] == "https://developers.openai.com/api/docs/models/gpt-5.5"
    assert enriched["results"][0]["source_type"] == "official_openai_search"
    assert "Output $30.00" in enriched["results"][0]["content"]
    assert all(item["url"] != "https://example.com/gpt-5-5" for item in enriched["results"])


def test_openai_authoritative_enrichment_adds_model_detail_when_cached_price_missing() -> None:
    normalized = {
        "query": "OpenAI最新旗舰模型token价格",
        "count": 0,
        "answer": "stale",
        "results": [],
    }

    def partial_fetcher(url: str, **_: object) -> dict:
        if "pricing" in url:
            raise RuntimeError("pricing blocked")
        return {
            "text": "\n".join([
                "Models",
                "If you're not sure where to start, use gpt-5.5, our flagship model for complex reasoning and coding.",
                "Input price",
                "$5 / Input MTok",
                "Output price",
                "$30 / Output MTok",
            ])
        }

    def fake_tavily_fetcher(*_: object, **__: object) -> dict:
        return {
            "results": [
                {
                    "title": "GPT-5.5 Model | OpenAI API",
                    "url": "https://developers.openai.com/api/docs/models/gpt-5.5",
                    "content": "GPT-5.5 Input $5.00 Cached input $0.50 Output $30.00",
                    "score": 0.8,
                }
            ]
        }

    enriched = _enrich_openai_authoritative_results(
        normalized,
        make_settings(),
        fetcher=partial_fetcher,
        tavily_fetcher=fake_tavily_fetcher,
    )

    assert [item["url"] for item in enriched["results"][:2]] == [
        "https://developers.openai.com/api/docs/models",
        "https://developers.openai.com/api/docs/models/gpt-5.5",
    ]
    assert "flagship model" in enriched["results"][0]["content"]
    assert "Cached input $0.50" in enriched["results"][1]["content"]
