from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import AgentContext
from app.agent.research_models import ResearchEvidence, ResearchResult
from app.agent.research_agent import (
    RESEARCH_TOOLS,
    apply_research_to_context,
    extract_research_result_from_context,
)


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
        agent_react_on_empty_plan=True,
        agent_max_plan_steps=6,
        agent_max_iterations=8,
        agent_max_repair_attempts=2,
        agent_jobs_list_min_limit=5,
    )
    monkeypatch.setattr(llm_module, "get_settings", lambda: unconfigured)


def make_context(**kwargs) -> AgentContext:
    ctx = AgentContext()
    for key, value in kwargs.items():
        setattr(ctx, key, value)
    return ctx


def test_tool_set_is_correct():
    assert "search_external_jobs" in RESEARCH_TOOLS
    assert "search_knowledge" in RESEARCH_TOOLS
    assert "search_interview_questions" in RESEARCH_TOOLS
    assert "search_interview_experiences" in RESEARCH_TOOLS
    assert "web_search" in RESEARCH_TOOLS
    assert "fetch_webpage" in RESEARCH_TOOLS
    assert "fetch_job_jd" in RESEARCH_TOOLS
    assert "get_job_detail" in RESEARCH_TOOLS
    assert "search_jobs" in RESEARCH_TOOLS
    assert "search_interview_knowledge" in RESEARCH_TOOLS
    assert len(RESEARCH_TOOLS) == 10


def test_research_evidence_defaults():
    ev = ResearchEvidence(kind="job", title="Test Job", summary="A job listing")
    assert ev.kind == "job"
    assert ev.title == "Test Job"
    assert ev.summary == "A job listing"
    assert ev.source is None
    assert ev.payload == {}


def test_research_result_defaults():
    result = ResearchResult(goal="Find backend jobs")
    assert result.goal == "Find backend jobs"
    assert result.summary == ""
    assert result.evidence == []
    assert result.selected_job is None
    assert result.selected_jd is None
    assert result.sources == []


def test_apply_research_to_context_with_job():
    ctx = make_context()
    result = ResearchResult(
        goal="Find jobs",
        summary="Found 5 jobs",
        selected_job={"id": "123", "title": "Backend Developer"},
        evidence=[
            ResearchEvidence(kind="job", title="Backend Developer", summary="Java/Spring"),
        ],
    )
    apply_research_to_context(ctx, result)
    wm = ctx.working_memory
    assert wm["activeJobRef"] == {"id": "123", "title": "Backend Developer"}
    assert len(wm["researchEvidence"]) == 1
    assert wm["researchEvidence"][0]["kind"] == "job"


def test_apply_research_to_context_with_jd():
    ctx = make_context()
    result = ResearchResult(
        goal="Fetch JD",
        selected_jd={"title": "JD for Backend", "content": "Requirements..."},
    )
    apply_research_to_context(ctx, result)
    assert ctx.working_memory["activeJobJD"] == {"title": "JD for Backend", "content": "Requirements..."}


def test_apply_research_to_context_with_sources():
    ctx = make_context()
    result = ResearchResult(
        goal="Web search",
        sources=[{"title": "Result 1", "url": "https://example.com"}],
    )
    apply_research_to_context(ctx, result)
    assert ctx.working_memory["researchSources"] == [{"title": "Result 1", "url": "https://example.com"}]


def test_extract_from_empty_context():
    ctx = make_context()
    result = extract_research_result_from_context(ctx)
    assert result is None


def test_extract_from_tool_results_external_jobs():
    ctx = make_context()
    ctx.tool_results["search_external_jobs"] = {
        "results": [{"title": "Backend Dev", "jobName": "Backend", "summary": "Java dev", "description": "Build APIs"}],
    }
    result = extract_research_result_from_context(ctx)
    assert result is not None
    assert result.selected_job is not None
    assert result.selected_job["title"] == "Backend Dev"
    assert any(e.kind == "job" for e in result.evidence)


def test_extract_from_tool_results_knowledge():
    ctx = make_context()
    ctx.tool_results["search_knowledge"] = {
        "documents": [{"title": "Spring Boot Guide", "content": "How to configure..."}],
    }
    result = extract_research_result_from_context(ctx)
    assert result is not None
    assert len(result.evidence) >= 1
    assert result.evidence[0].kind == "knowledge"


def test_extract_from_tool_results_web_search():
    ctx = make_context()
    ctx.tool_results["web_search"] = {
        "results": [{"title": "Job market 2025", "snippet": "Trends...", "url": "https://example.com"}],
    }
    result = extract_research_result_from_context(ctx)
    assert result is not None
    assert len(result.sources) >= 1
    assert result.sources[0]["url"] == "https://example.com"


def test_extract_from_interview_question_items_creates_sources():
    ctx = make_context()
    ctx.tool_results["search_interview_questions"] = {
        "items": [
            {
                "company": "MockCo",
                "role": "Backend",
                "topic": "Database",
                "question": "How do indexes work?",
                "summary": "Covers B-tree indexes and query plans.",
                "source": "mock-interview-bank",
            }
        ],
        "count": 1,
    }

    result = extract_research_result_from_context(ctx, tool_names={"search_interview_questions"})

    assert result is not None
    assert result.sources
    source = result.sources[0]
    assert source["kind"] == "interview_question"
    assert source["collection"] == "mock-interview-bank"
    assert "How do indexes work?" in source["title"]
    assert "B-tree" in source["snippet"]


def test_extract_from_tool_results_combined():
    ctx = make_context()
    ctx.tool_results["search_external_jobs"] = {
        "results": [{"title": "Backend", "summary": "Backend job"}],
    }
    ctx.tool_results["fetch_job_jd"] = {
        "title": "JD", "content": "Requirements..."
    }
    ctx.tool_results["web_search"] = {
        "results": [{"title": "Result", "snippet": "Info", "url": "https://example.com"}],
    }
    result = extract_research_result_from_context(ctx)
    assert result is not None
    assert result.selected_job is not None
    assert result.selected_jd is not None
    assert len(result.sources) >= 1
    total_evidence = len(result.evidence)
    assert total_evidence >= 2


# ���� Source structure tests ��������������������������������������������������������������������������������������


def test_extract_knowledge_source_has_collection_and_ids():
    ctx = make_context()
    ctx.tool_results["search_knowledge"] = {
        "documents": [{
            "title": "malloc documentation",
            "collection": "c-reference",
            "section": "memory allocation",
            "snippet": "malloc allocates uninitialized memory",
            "documentId": "doc-1",
            "chunkId": "chunk-abc",
        }],
    }
    result = extract_research_result_from_context(ctx)
    assert result is not None
    sources = result.sources
    assert len(sources) >= 1
    s = sources[0]
    assert s["kind"] == "knowledge"
    assert s["title"] == "malloc documentation"
    assert s["collection"] == "c-reference"
    assert s["section"] == "memory allocation"
    assert s["snippet"] == "malloc allocates uninitialized memory"
    assert s["documentId"] == "doc-1"
    assert s["chunkId"] == "chunk-abc"


def test_extract_research_result_limits_to_current_tools():
    ctx = make_context()
    ctx.tool_results["search_knowledge"] = {
        "documents": [{
            "title": "old knowledge",
            "collection": "old",
            "snippet": "old snippet",
            "chunkId": "old-chunk",
        }],
    }
    ctx.tool_results["web_search"] = {
        "results": [{
            "title": "Current Web",
            "url": "https://current.example.com",
            "snippet": "current snippet",
        }],
    }

    result = extract_research_result_from_context(ctx, tool_names={"web_search"})

    assert result is not None
    assert result.sources
    assert {s.get("kind") for s in result.sources} == {"web"}
    assert result.sources[0]["url"] == "https://current.example.com"
    assert all(s.get("collection") != "old" for s in result.sources)


def test_extract_web_source_has_url():
    ctx = make_context()
    ctx.tool_results["web_search"] = {
        "results": [{"title": "OpenAI Pricing", "url": "https://openai.com/pricing", "snippet": "Latest prices"}],
    }
    result = extract_research_result_from_context(ctx)
    assert result is not None
    sources = result.sources
    assert len(sources) >= 1
    s = sources[0]
    assert s["kind"] == "web"
    assert s["url"] == "https://openai.com/pricing"
    assert s["title"] == "OpenAI Pricing"


def test_extract_fetch_webpage_has_source():
    ctx = make_context()
    ctx.tool_results["fetch_webpage"] = {
        "title": "Example Page",
        "url": "https://example.com",
        "content": "Hello world content",
    }
    result = extract_research_result_from_context(ctx)
    assert result is not None
    sources = result.sources
    assert len(sources) >= 1
    s = sources[0]
    assert s["kind"] == "webpage"
    assert s["url"] == "https://example.com"
    assert s["title"] == "Example Page"


def test_add_source_dedups_duplicate_url():
    from app.agent.research_models import ResearchResult
    from app.agent.research_agent import _add_source

    result = ResearchResult(goal="Test")
    _add_source(result, kind="web", title="Site A", url="https://a.com")
    _add_source(result, kind="web", title="Site A", url="https://a.com")
    _add_source(result, kind="web", title="Site B", url="https://b.com")
    assert len(result.sources) == 2
    assert result.sources[0]["id"] == 1
    assert result.sources[1]["id"] == 2


# ���� ResearchResult normalizer tests ��������������������������������������������������������������������


def test_normalize_knowledge_documents_key():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"documents": [{"title": "malloc doc", "content": "malloc allocates memory", "collection": "c-ref"}]}
    ev, sources = normalize_research_tool_result("search_knowledge", raw)
    assert len(sources) == 1
    assert sources[0]["kind"] == "knowledge"
    assert sources[0]["title"] == "malloc doc"
    assert sources[0]["collection"] == "c-ref"


def test_normalize_knowledge_results_key():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"results": [{"title": "calloc doc", "content": "calloc allocates and zeroes"}]}
    ev, sources = normalize_research_tool_result("search_knowledge", raw)
    assert len(sources) == 1
    assert sources[0]["kind"] == "knowledge"
    assert sources[0]["title"] == "calloc doc"


def test_normalize_interview_questions_items():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"items": [{"company": "ACME", "role": "Backend", "topic": "Java", "question": "What is JVM?", "source": "bank"}]}
    ev, sources = normalize_research_tool_result("search_interview_questions", raw)
    assert len(sources) == 1
    assert sources[0]["kind"] == "interview_question"
    assert sources[0]["collection"] == "bank"
    assert sources[0]["chunkId"] is not None


def test_normalize_interview_experiences():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"items": [{"company": "ACME", "title": "ACME backend interview", "summary": "Had 3 rounds"}]}
    ev, sources = normalize_research_tool_result("search_interview_experiences", raw)
    assert len(sources) == 1
    assert sources[0]["kind"] == "interview_experience"
    assert sources[0]["title"] == "ACME backend interview"


def test_normalize_web_search():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"results": [{"title": "AI Trends", "url": "https://example.com/ai", "content": "Latest AI trends 2025"}]}
    ev, sources = normalize_research_tool_result("web_search", raw)
    assert len(sources) == 1
    assert sources[0]["kind"] == "web"
    assert sources[0]["url"] == "https://example.com/ai"


def test_normalize_fetch_webpage():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"title": "Test Page", "url": "https://example.com/page", "text": "Page content here"}
    ev, sources = normalize_research_tool_result("fetch_webpage", raw)
    assert len(sources) == 1
    assert sources[0]["kind"] == "webpage"
    assert sources[0]["url"] == "https://example.com/page"


def test_normalize_no_url_allowed_for_knowledge():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"documents": [{"title": "Local Doc", "content": "No URL here"}]}
    ev, sources = normalize_research_tool_result("search_knowledge", raw)
    assert len(sources) == 1
    assert "url" not in sources[0] or not sources[0].get("url")


def test_normalize_unknown_tool_returns_empty():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    ev, sources = normalize_research_tool_result("unknown_tool", {})
    assert ev == []
    assert sources == []


def test_normalize_non_dict_result():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    ev, sources = normalize_research_tool_result("web_search", "not a dict")
    assert ev == []
    assert sources == []


def test_normalize_external_jobs():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"results": [{"title": "Backend Dev", "jobName": "Backend", "summary": "Java dev"}]}
    ev, sources = normalize_research_tool_result("search_external_jobs", raw)
    assert len(ev) == 1
    assert ev[0].kind == "job"
    assert sources == []


def test_normalize_fetch_job_jd():
    from app.agent.research_result_normalizer import normalize_research_tool_result

    raw = {"title": "JD for Backend", "content": "Requirements..."}
    ev, sources = normalize_research_tool_result("fetch_job_jd", raw)
    assert len(ev) == 1
    assert ev[0].kind == "job_jd"
    assert sources == []
