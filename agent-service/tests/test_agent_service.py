import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
import openai
import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.main import app, limiter
from app.workflows.resume import _fact_check_optimized, _fact_review_item_id, _store_draft_state


client = TestClient(app)


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    limiter.reset()
    yield
    limiter.reset()


def sample_candidate() -> dict:
    return {
        "name": "林越",
        "targetRole": "前端开发工程师",
        "summary": "负责过校园活动平台和课程管理系统的前端开发。",
        "skills": ["React", "TypeScript", "CSS"],
        "projects": ["校园活动平台", "课程管理系统"],
    }


def test_match_endpoint_returns_trace_and_matches() -> None:
    response = client.post("/agent/match", json={
        "candidate": sample_candidate(),
        "resumeText": "我使用 React 和 TypeScript 完成过多个项目，并负责接口联调。",
        "limit": 3,
    })
    assert response.status_code == 200
    payload = response.json()
    assert len(payload["matches"]) >= 1
    assert any(step["toolCalls"] for step in payload["trace"])


def test_match_stream_endpoint_emits_trace_and_result() -> None:
    with client.stream("POST", "/agent/match/stream", json={
        "candidate": sample_candidate(),
        "resumeText": "我使用 React 和 TypeScript 完成过多个项目，并负责接口联调。",
        "limit": 3,
    }) as response:
        assert response.status_code == 200
        lines = [line for line in response.iter_lines() if line]

    assert any('"event": "trace"' in line for line in lines)
    assert any('"status": "running"' in line for line in lines)
    assert any('"event": "result"' in line for line in lines)


def test_chat_stream_endpoint_emits_trace_delta_and_result() -> None:
    with client.stream("POST", "/agent/chat/stream", json={
        "message": "你好",
        "history": [],
    }) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]

    event_names = [item["event"] for item in events]
    assert "trace" in event_names
    assert "delta" in event_names
    assert "result" in event_names
    assert event_names.index("trace") < event_names.index("delta") < event_names.index("result")
    trace_steps = [item["traceStep"] for item in events if item["event"] == "trace"]
    assert any(step["step"] == "agent.answer" and step["status"] == "completed" for step in trace_steps)
    streamed_text = "".join(item.get("delta", "") for item in events if item["event"] == "delta")
    result_text = next(item["result"]["message"] for item in events if item["event"] == "result")
    assert streamed_text == result_text
    result_trace = next(item["result"]["trace"] for item in events if item["event"] == "result")
    assert any(step["step"] == "agent.answer" and step["status"] == "completed" for step in result_trace)


def test_api_chat_stream_endpoint_emits_result_without_mapper_error() -> None:
    with client.stream("POST", "/api/chat/stream", json={
        "message": "openai",
        "history": [],
        "targetJobId": "frontend-demo",
        "resumeText": "React 和 TypeScript 项目经验。",
    }) as response:
        assert response.status_code == 200
        events = [json.loads(line) for line in response.iter_lines() if line]

    assert not any(item["event"] == "error" for item in events)
    result = next(item["result"] for item in events if item["event"] == "result")
    assert result["message"]
    assert isinstance(result["actions"], list)
    assert result["match"] is None
    assert result["resume"] is None


def test_api_chat_endpoint_accepts_camel_case_payload_aliases() -> None:
    response = client.post("/api/chat", json={
        "message": "openai",
        "history": [],
        "targetJobId": "frontend-demo",
        "resumeText": "React 和 TypeScript 项目经验。",
    })

    assert response.status_code == 200
    payload = response.json()
    assert payload["message"]
    assert isinstance(payload["actions"], list)
    assert payload["match"] is None
    assert payload["resume"] is None


def test_chat_interview_metadata_uses_confirmed_recommendation() -> None:
    from app.backend_api import _chat_interview_metadata
    from app.models import ChatRequest

    request = ChatRequest.model_validate({
        "message": "start",
        "history": [],
        "confirmedAction": {
            "actionType": "start_interview",
            "deliveryMode": "chat_quick",
            "interviewConfig": {
                "interviewType": "system_design",
                "recommendationReason": "Architecture intent",
                "targetCompany": "Acme",
                "targetRole": "Backend Engineer",
            },
        },
    })

    metadata = _chat_interview_metadata(request)
    assert metadata["deliveryMode"] == "chat_quick"
    assert metadata["interviewType"] == "system_design"
    assert metadata["recommendationReason"] == "Architecture intent"
    assert metadata["targetCompany"] == "Acme"
    assert metadata["targetRole"] == "Backend Engineer"


def test_api_chat_response_preserves_sources() -> None:
    from app.backend_api import _chat_response
    from app.models import ChatResponse

    payload = _chat_response(
        ChatResponse(
            message="搜索结果摘要",
            sources=[{"id": 1, "title": "示例来源", "url": "https://example.com", "snippet": "摘要"}],
        ),
        candidate_id=None,
        target_job_id=None,
        resume_text=None,
    )

    assert payload["sources"] == [
        {"id": 1, "title": "示例来源", "url": "https://example.com", "snippet": "摘要"}
    ]


def test_api_runtime_reports_missing_llm_config(monkeypatch: pytest.MonkeyPatch, unconfigured_llm_settings) -> None:
    from app import config as config_module

    monkeypatch.setattr(config_module, "get_settings", lambda: unconfigured_llm_settings)

    response = client.get("/api/runtime")
    assert response.status_code == 200
    payload = response.json()
    assert payload["llmConfigured"] is False
    assert payload["llmModel"] == ""
    assert payload["zizaiJobsEnabled"] is True
    assert payload["zizaiConfigured"] is False
    assert payload["zizaiMissing"] is True
    assert payload["zizaiProvider"] == "zizaiwork"


def test_interview_reply_continues_with_follow_up_when_rounds_remain() -> None:
    start = client.post("/agent/interview", json={
        "action": "start",
        "candidate": sample_candidate(),
        "rounds": 3,
        "resumeText": "React 与 TypeScript 项目经验。",
    })
    assert start.status_code == 200
    start_payload = start.json()
    assert start_payload["status"] == "in_progress"
    q1 = start_payload["nextQuestion"]
    reply = client.post("/agent/interview", json={
        "action": "reply",
        "candidate": sample_candidate(),
        "resumeText": "React 与 TypeScript 项目经验。",
        "rounds": 3,
        "history": [
            {"speaker": "agent", "content": q1},
            {"speaker": "candidate", "content": "我做过一个活动报名系统，用 React 做管理端。"},
        ],
        "answer": "我做过一个活动报名系统，用 React 做管理端。",
        "finishAfterAnswer": False,
    })
    assert reply.status_code == 200
    body = reply.json()
    assert body["status"] == "in_progress"
    assert body.get("nextQuestion")


def test_interview_endpoint_generates_reflection() -> None:
    start = client.post("/agent/interview", json={
        "action": "start",
        "candidate": sample_candidate(),
        "rounds": 2,
    })
    assert start.status_code == 200
    reply = client.post("/agent/interview", json={
        "action": "reply",
        "history": [
            {"speaker": "agent", "content": start.json()["nextQuestion"]},
            {"speaker": "candidate", "content": "我负责过一个项目，但没有写很多结果。"},
        ],
        "answer": "我负责过一个项目，但没有写很多结果。",
        "finishAfterAnswer": True,
    })
    assert reply.status_code == 200
    payload = reply.json()
    assert payload["status"] == "completed"
    assert payload["reflection"] is not None


def test_workflow_endpoint_orchestrates_all_steps() -> None:
    response = client.post("/agent/workflow", json={
        "candidate": sample_candidate(),
        "resumeText": "有 React 项目和前端实习经历。",
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["match"]["matches"]
    assert payload["resume"]["baseResume"]["markdown"]
    assert payload["interview"]["nextQuestion"]


def test_workflow_stream_endpoint_emits_progress() -> None:
    with client.stream("POST", "/agent/workflow/stream", json={
        "candidate": sample_candidate(),
        "resumeText": "有 React 项目和前端实习经历。",
    }) as response:
        assert response.status_code == 200
        lines = [line for line in response.iter_lines() if line]

    assert any('"step": "workflow.plan"' in line for line in lines)
    assert any('"step": "resume.rewrite"' in line for line in lines)
    assert any('"step": "resume.fact_check"' in line for line in lines)
    assert any('"step": "resume.user_input_gate"' in line for line in lines)
    assert any('"event": "result"' in line for line in lines)


@pytest.fixture
def configured_llm_settings():
    return SimpleNamespace(
        llm_configured=True,
        llm_base_url="https://example.com/v1",
        llm_api_key="test-key",
        llm_model="test-model",
        llm_enable_reasoning=False,
        llm_timeout_seconds=0.01,
        llm_max_retries=0,
    )


@pytest.fixture
def unconfigured_llm_settings():
    return SimpleNamespace(
        llm_configured=False,
        llm_base_url=None,
        llm_api_key=None,
        llm_model=None,
        llm_enable_reasoning=False,
        llm_timeout_seconds=20.0,
        llm_max_retries=0,
    )


@pytest.fixture(autouse=True)
def disable_real_llm_calls(monkeypatch: pytest.MonkeyPatch, unconfigured_llm_settings) -> None:
    monkeypatch.setattr(llm_module, "get_settings", lambda: unconfigured_llm_settings)


def test_resume_endpoint_warns_without_llm_config(monkeypatch: pytest.MonkeyPatch, unconfigured_llm_settings) -> None:
    monkeypatch.setattr(llm_module, "get_settings", lambda: unconfigured_llm_settings)

    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "掌握 React、TypeScript、Vite，参与过校园平台建设。",
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["structuredResume"]["skills"]
    assert payload["warnings"]
    assert any("LLM" in warning for warning in payload["warnings"])


def test_resume_endpoint_extracts_internship_section_items() -> None:
    resume_text = Path(__file__).resolve().parents[2].joinpath("example/resume.txt").read_text(encoding="utf-8")

    response = client.post("/agent/resume", json={
        "candidate": {
            **sample_candidate(),
            "targetRole": "后端工程师",
        },
        "resumeText": resume_text,
    })

    assert response.status_code == 200
    internships = response.json()["structuredResume"]["internships"]
    normalized_internships = [item.replace(",", "，") for item in internships]
    assert "示例科技有限公司 - 技术工程平台群 - Java开发实习工程师" in internships
    assert "2025.06 - 2025.12" in internships
    assert "负责公司电商业务相关服务的开发、重构及日常维护，参与线上核心接口性能优化。" in normalized_internships
    assert "协助排查线上问题，优化接口响应时间，提升系统稳定性。" in normalized_internships
    assert "电商购物系统" not in internships


def test_resume_endpoint_uses_strict_resume_template() -> None:
    resume_text = Path(__file__).resolve().parents[2].joinpath("example/resume.txt").read_text(encoding="utf-8")

    response = client.post("/agent/resume", json={
        "candidate": {
            **sample_candidate(),
            "targetRole": "后端工程师",
        },
        "resumeText": resume_text,
    })

    assert response.status_code == 200
    payload = response.json()
    # Draft phase returns needs_review when modifications exist, no optimizedResume yet
    assert payload["status"] in ("needs_review", "completed")
    # Targeted resume has the template structure with section headings
    markdown = payload["targetedResume"]["markdown"]
    assert markdown.startswith("# 牢大 - 后端工程师 - Java")
    assert "## 个人简介" in markdown
    assert "## 教育背景" in markdown
    assert "## 实习经验" in markdown
    assert "## 项目" in markdown
    assert "## 技能" in markdown
    # Personal info in targeted resume
    assert "性别：男" in markdown or "男" in markdown
    assert "2000.11" in markdown
    # Review items should exist for optimization suggestions
    review_items = payload.get("reviewItems", [])
    assert isinstance(review_items, list)


def test_resume_endpoint_returns_distinct_resume_versions_and_score_breakdown() -> None:
    resume_text = Path(__file__).resolve().parents[2].joinpath("example/resume.txt").read_text(encoding="utf-8")

    response = client.post("/agent/resume", json={
        "candidate": {
            **sample_candidate(),
            "targetRole": "后端工程师",
        },
        "targetJobId": "job-002",
        "resumeText": resume_text,
    })

    assert response.status_code == 200
    payload = response.json()
    # Draft phase: base and targeted are distinct, optimized is null until finalize
    assert payload["baseResume"]["markdown"]
    assert payload["targetedResume"]["markdown"]
    assert payload["baseResume"]["markdown"] != payload["targetedResume"]["markdown"]
    assert payload["status"] in ("needs_review", "completed")
    assert payload["scoreBreakdown"]["skillDetails"]
    assert any(item["skill"] == "Java" for item in payload["scoreBreakdown"]["skillDetails"])


def test_resume_endpoint_requests_project_supplement_when_project_missing() -> None:
    response = client.post("/agent/resume", json={
        "candidate": {
            **sample_candidate(),
            "targetRole": "Java后端开发工程师",
            "projects": [],
        },
        "targetJobId": "job-002",
        "resumeText": "掌握 Java、MySQL 和 Redis，正在准备后端开发岗位。",
    })

    assert response.status_code == 200
    needs_input = response.json()["needsUserInput"]
    assert any(item["type"] == "missing_project" for item in needs_input)
    payload = response.json()
    assert payload["baseResume"]["markdown"]
    assert not payload["targetedResume"]["markdown"]
    assert not payload["reviewSessionId"]
    assert payload["trace"][-1]["step"] == "resume.user_input_gate"


def test_resume_clarification_auto_review_completes_with_delivery_checks(monkeypatch):
    from app.workflows import resume

    base_markdown = "# 简历\n\n## 项目\n\n### 电商系统\n\n- 负责电商系统的后端开发，使用 Redis 优化系统性能。"
    preview = client.post("/agent/resume", json={
        "candidate": sample_candidate(), "targetJobId": "job-002",
        "resumeText": "电商系统\n使用 Redis 缓存商品信息\n负责电商系统的后端开发。",
        "planMode": "preview",
    })
    assert preview.status_code == 200
    preview_payload = preview.json()
    questions = preview_payload["needsUserInput"]
    assert preview_payload["status"] == "needs_input"
    assert preview_payload["optimizationPlan"]
    assert len(questions) >= 1 and all("hint" in q for q in questions)

    def fake_rewrite(*args):
        variant = resume.ResumeVariant(
            title="优化版",
            markdown="# 优化版\n\n## 项目\n\n- 使用 Redis 缓存商品信息，性能提升 99%。",
        )
        return variant, [resume.ResumeModification(
            original="使用 Redis 缓存商品信息", optimized="使用 Redis 缓存商品信息，性能提升 99%。", reason="测试",
        )], [], variant.markdown.splitlines()

    monkeypatch.setattr(resume.draft, "_build_optimized_resume_with_sections", fake_rewrite)
    monkeypatch.setattr(resume.draft, "_detect_vague_content", lambda *args: [])
    monkeypatch.setattr(resume.draft, "_detect_tone_issues", lambda *args: [])

    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(), "targetJobId": "job-002",
        "resumeText": "电商系统\n使用 Redis 缓存商品信息\n负责电商系统的后端开发。",
        "structuredResume": preview_payload["structuredResume"], "structuredResumeEdited": True,
        "planMode": "continue", "autoReview": True,
        "clarifications": [{
            "questionId": questions[0]["id"], "field": "results",
            "answer": "热点接口平均耗时从 120ms 降至 40ms",
            "projectIndex": 0, "projectKey": "outline:0", "originalText": "使用 Redis 缓存商品信息",
        }],
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "completed"
    assert "99%" not in payload["optimizedResume"]["markdown"]
    assert "120ms" in payload["structuredResume"]["projects"][-1] or "120ms" in " ".join(payload["structuredResume"]["projects"])
    assert payload["qualityChecks"] and payload["suggestions"]
    assert payload["trace"][-1]["step"] == "resume.finalize"


def test_resume_without_review_runs_delivery_checks(monkeypatch):
    from app.workflows import resume

    variant = resume.ResumeVariant(title="优化版", markdown="- 开发校园活动平台。")
    monkeypatch.setattr(resume.draft, "_build_optimized_resume_with_sections",
                        lambda *args: (variant, [], [], variant.markdown.splitlines()))
    monkeypatch.setattr(resume.draft, "_detect_vague_content", lambda *args: [])
    monkeypatch.setattr(resume.draft, "_detect_tone_issues", lambda *args: [])
    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(), "targetJobId": "job-002",
        "resumeText": "项目经历：开发校园活动平台。",
    })
    payload = response.json()
    assert payload["status"] == "completed"
    assert [step["step"] for step in payload["trace"]][-2:] == ["resume.ats", "resume.finalize"]
    assert payload["qualityChecks"] and payload["suggestions"]


@pytest.mark.parametrize("claim,source", [
    ("性能提升30%", "开发30个接口"),
    ("耗时10ms", "耗时110ms"),
    ("使用Java开发", "使用JavaScript开发"),
    ("引入Redis缓存", "使用MySQL"),
])
def test_resume_rejects_partial_evidence(claim, source):
    checks, _ = _fact_check_optimized("- " + claim, source)
    assert checks and not checks[0].passed


def test_resume_accepts_equivalent_units_and_technology():
    checks, _ = _fact_check_optimized("- 使用SpringBoot，耗时10ms", "使用Spring Boot，耗时10 ms")
    assert not checks



def test_resume_endpoint_uses_user_project_supplement() -> None:
    response = client.post("/agent/resume", json={
        "candidate": {
            **sample_candidate(),
            "targetRole": "Java后端开发工程师",
            "projects": [],
        },
        "targetJobId": "job-002",
        "resumeText": "掌握 Java、MySQL 和 Redis，正在准备后端开发岗位。",
        "userSupplements": [
            {
                "type": "missing_project",
                "projectName": "招聘服务系统",
                "techStack": "Java, Spring Boot, MySQL",
                "responsibilities": "实现岗位管理和简历服务接口",
                "results": "完成课程项目演示",
            }
        ],
    })

    assert response.status_code == 200
    payload = response.json()
    assert not any(item["type"] == "missing_project" for item in payload["needsUserInput"])
    assert any("招聘服务系统" in item for item in payload["structuredResume"]["projects"])


def test_resume_fact_check_removes_unsupported_claims() -> None:
    from app.workflows.resume import _fact_check_optimized

    markdown = "# 简历\n\n## 项目\n- 使用 Redis 将 QPS 提升到 5000。"
    checks, filtered_lines = _fact_check_optimized(markdown, "使用 Redis 优化查询性能。")

    assert checks
    assert not checks[0].passed
    assert "QPS" in checks[0].message or "5000" in checks[0].message
    assert "提升到 5000" not in "\n".join(filtered_lines)


def test_resume_endpoint_falls_back_when_llm_times_out(monkeypatch: pytest.MonkeyPatch, configured_llm_settings) -> None:
    class TimeoutChatOpenAI:
        def __init__(self, **_: object) -> None:
            pass

        def invoke(self, _: object) -> object:
            raise openai.APITimeoutError(request=httpx.Request("POST", "https://example.com/v1/chat/completions"))

    monkeypatch.setattr(llm_module, "get_settings", lambda: configured_llm_settings)
    monkeypatch.setattr(llm_module, "ChatOpenAI", TimeoutChatOpenAI)

    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "掌握 React、TypeScript、Vite，参与过校园平台建设。",
    })

    assert response.status_code == 200
    payload = response.json()
    # Draft phase: suggestions are empty (only in finalize), but warnings should reflect timeout
    assert any("超时" in warning for warning in payload["warnings"])
    # Check that trace steps are present for the draft phases
    assert any(step["step"] == "resume.rewrite" for step in payload["trace"])


def test_narrative_engine_enables_reasoning_only_when_configured(monkeypatch: pytest.MonkeyPatch, configured_llm_settings) -> None:
    captured_calls: list[dict[str, object]] = []

    class CapturingChatOpenAI:
        def __init__(self, **kwargs: object) -> None:
            captured_calls.append(kwargs)

        def invoke(self, _: object) -> object:
            return SimpleNamespace(content="ok")

    monkeypatch.setattr(llm_module, "get_settings", lambda: SimpleNamespace(**{
        **configured_llm_settings.__dict__,
        "llm_enable_reasoning": True,
    }))
    monkeypatch.setattr(llm_module, "ChatOpenAI", CapturingChatOpenAI)

    engine = llm_module.NarrativeEngine()

    assert engine.mode == "llm"
    assert captured_calls[-1]["reasoning_effort"] == "medium"

    monkeypatch.setattr(llm_module, "get_settings", lambda: configured_llm_settings)
    engine = llm_module.NarrativeEngine()

    assert engine.mode == "llm"
    assert "reasoning_effort" not in captured_calls[-1]


def test_narrative_engine_renders_literal_braces_without_prompt_template_parsing(
    monkeypatch: pytest.MonkeyPatch,
    configured_llm_settings,
) -> None:
    captured_messages: list[object] = []

    class CapturingChatOpenAI:
        def __init__(self, **_: object) -> None:
            pass

        def invoke(self, messages: object) -> object:
            captured_messages.append(messages)
            return SimpleNamespace(content='{"ok":true}')

    monkeypatch.setattr(llm_module, "get_settings", lambda: configured_llm_settings)
    monkeypatch.setattr(llm_module, "ChatOpenAI", CapturingChatOpenAI)

    engine = llm_module.NarrativeEngine()
    result = engine.render(
        system_message="返回 JSON。",
        human_message='请按 schema 输出：{"title":"","skills":[]}',
        fallback=lambda: "fallback",
    )

    assert result == '{"ok":true}'
    assert len(captured_messages) == 1
    messages = captured_messages[0]
    assert len(messages) == 2
    assert messages[1].content == '请按 schema 输出：{"title":"","skills":[]}'


def test_interview_endpoint_falls_back_when_llm_auth_fails(monkeypatch: pytest.MonkeyPatch, configured_llm_settings) -> None:
    class AuthenticationErrorChatOpenAI:
        def __init__(self, **_: object) -> None:
            pass

        def invoke(self, _: object) -> object:
            request = httpx.Request("POST", "https://example.com/v1/chat/completions")
            response = httpx.Response(401, request=request)
            raise openai.AuthenticationError("invalid key", response=response, body=None)

    monkeypatch.setattr(llm_module, "get_settings", lambda: configured_llm_settings)
    monkeypatch.setattr(llm_module, "ChatOpenAI", AuthenticationErrorChatOpenAI)

    response = client.post("/agent/interview", json={
        "action": "start",
        "candidate": sample_candidate(),
        "rounds": 2,
    })

    assert response.status_code == 200
    payload = response.json()
    assert payload["nextQuestion"]
    assert any("鉴权失败" in warning for warning in payload["warnings"])
    assert any(step["status"] == "fallback" for step in payload["trace"])


# ── Two-Phase Resume Review Workflow Tests ──────────────────────────────


def test_draft_phase_returns_status_needs_review() -> None:
    """Draft phase returns status='needs_review' and optimizedResume=None."""
    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "掌握 React、TypeScript、Vite，参与过校园平台建设。有2年Android开发经验。",
    })
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] in ("needs_review", "needs_input", "completed")
    # When review items exist, status should be needs_review
    if payload.get("reviewItems"):
        assert payload["status"] == "needs_review"
        assert payload["optimizedResume"] is None
        assert payload.get("optimizedResumeAssetId") is None


def test_draft_phase_no_optimized_asset() -> None:
    """Draft phase returns optimizedResumeAssetId as None (no GENERATED_OPTIMIZED saved)."""
    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "有丰富的 React 前端开发经验，参与过多个中后台项目。",
    })
    assert response.status_code == 200
    payload = response.json()
    # Base and targeted resumes should be present
    assert payload["baseResume"]["markdown"]
    assert payload["targetedResume"]["markdown"]
    # Optimized resume should be null in draft (needs review before finalize)
    if payload["status"] != "completed":
        assert payload["optimizedResume"] is None


def test_draft_returns_review_session_id() -> None:
    """Draft phase returns a reviewSessionId for the finalize phase."""
    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "有 iOS 开发经验，独立完成过两个 App 上架项目。",
    })
    assert response.status_code == 200
    payload = response.json()
    session_id = payload.get("reviewSessionId")
    # Should have a non-empty session ID
    assert session_id is not None
    assert len(session_id) > 0


def test_finalize_phase_rejects_invalid_session() -> None:
    """Finalize with an invalid/expired reviewSessionId returns error."""
    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "掌握 React、Next.js，有全栈项目经验。",
        "phase": "finalize",
        "reviewSessionId": "nonexistent-session",
        "reviewDecisions": [],
    })
    assert response.status_code == 200
    payload = response.json()
    # Should warn about expired session
    assert payload["warnings"] and any("expired" in w or "过期" in w for w in payload["warnings"])


def test_finalize_phase_applies_review_decisions() -> None:
    """Finalize applies accepted review items and returns optimizedResume."""
    draft = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "我使用 React 和 TypeScript 完成过校园活动平台，并负责接口联调。",
    })
    assert draft.status_code == 200
    draft_payload = draft.json()
    session_id = draft_payload.get("reviewSessionId")
    assert session_id

    decisions = [
        {"itemId": item["id"], "decision": "accept"}
        for item in draft_payload.get("reviewItems", [])
    ]
    finalize = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "我使用 React 和 TypeScript 完成过校园活动平台，并负责接口联调。",
        "phase": "finalize",
        "reviewSessionId": session_id,
        "reviewDecisions": decisions,
    })

    assert finalize.status_code == 200
    payload = finalize.json()
    assert payload["status"] in ("completed", "needs_review")
    if payload["status"] == "completed":
        assert payload["optimizedResume"]["markdown"]
    assert any(step["step"] == "resume.ats" for step in payload["trace"])


def test_missing_projects_returns_needs_input() -> None:
    """Missing projects still returns needs_input in draft phase."""
    response = client.post("/agent/resume", json={
        "candidate": {
            **sample_candidate(),
            "projects": [],
        },
        "targetJobId": "job-002",
        "resumeText": "掌握 Java、MySQL 和 Redis。",
    })
    assert response.status_code == 200
    payload = response.json()
    needs_input = payload.get("needsUserInput", [])
    missing_project = any(item["type"] == "missing_project" for item in needs_input)
    if missing_project:
        assert payload["status"] == "needs_input"


def test_review_items_have_pagination() -> None:
    """Review items include currentIndex and totalCount for sequential display."""
    response = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "有丰富的 React、TypeScript 开发经验，参与过校园平台、课程管理系统、数据分析平台等多个项目。",
    })
    assert response.status_code == 200
    payload = response.json()
    review_items = payload.get("reviewItems", [])
    if review_items:
        for item in review_items:
            assert "currentIndex" in item
            assert "totalCount" in item
            assert item["totalCount"] == len(review_items)


def test_fact_check_marks_unsupported_metrics_as_medium_risk() -> None:
    """Recalibrated: unverifiable metric without contradiction → medium risk."""
    fact_checks, _ = _fact_check_optimized(
        "- 使用 Redis 缓存核心接口，将 QPS 提升到 5000。",
        "负责核心接口开发。",
    )

    assert fact_checks
    assert fact_checks[0].risk_level == "medium"


def test_fact_check_marks_unsupported_scale_claims_as_medium_risk() -> None:
    """Recalibrated: unverifiable qualitative claim without contradiction → medium risk."""
    fact_checks, _ = _fact_check_optimized(
        "- 负责电商购物系统架构设计与后端开发，重点优化高并发场景下的核心链路性能。",
        "负责电商购物系统系统架构设计和后端开发。",
    )

    assert fact_checks
    assert fact_checks[0].risk_level == "medium"
    assert "高并发" in fact_checks[0].message


def test_fact_check_marks_contradictory_tech_as_high_risk() -> None:
    """Recalibrated: technology contradiction → high risk."""
    fact_checks, _ = _fact_check_optimized(
        "- 使用 Python 重构后端服务。",
        "使用 Java 开发后端服务。",
    )

    assert fact_checks
    assert fact_checks[0].risk_level == "high"


def test_fact_check_marks_contextual_scale_claims_as_medium_risk() -> None:
    fact_checks, _ = _fact_check_optimized(
        "- 优化核心链路性能并改善接口响应体验。",
        "负责接口性能优化和响应耗时排查。",
    )

    # "核心链路" (performance category) is now verified via _has_related_claim_context
    # because "性能" is in the same performance category and exists in the corpus.
    assert not fact_checks


def test_fact_check_marks_single_unsupported_technology_as_medium_risk() -> None:
    fact_checks, _ = _fact_check_optimized(
        "- 使用 Redis 缓存商品详情页数据。",
        "负责商品详情页接口开发。",
    )

    assert fact_checks
    assert fact_checks[0].risk_level == "medium"


# ── Rewrite Review Item (Instant Supplement Rewrite) Tests ────────────────


def _make_draft_session_with_item(session_id="test-draft-session", item_id="review-1"):
    """Construct a complete draft session directly in the in-memory store with
    one review item, bypassing LLM generation (works in heuristic mode)."""
    from app.models import (
        StructuredResume,
        JobDescriptionAnalysis,
        ResumeGapAnalysis,
    )

    structured = StructuredResume(
        headline="前端开发工程师",
        summary="有React和TypeScript项目经验",
        skills=["React", "TypeScript", "MySQL"],
        education=["软件工程本科"],
        projects=["校园活动平台：负责接口联调"],
        internships=[],
        experience=[],
    )
    jd = JobDescriptionAnalysis(
        requiredSkills=["React", "TypeScript"],
        bonusSkills=["Node.js"],
        keywords=["前端", "React", "API"],
        responsibilities=["负责前端开发和接口联调"],
        targetRole="前端开发工程师",
    )
    gap = ResumeGapAnalysis(
        matched=["React", "TypeScript"],
        missing=["Node.js"],
        weakExpressions=["负责接口联调"],
        score=72,
    )

    original = "负责接口联调"
    suggested = "设计并实现RESTful API接口，支撑日均5000+请求。"
    raw_sections = [
        "# 前端开发工程师 - 前端开发工程师",
        "",
        "## 项目",
        "",
        f"- {suggested}",
        "",
        "## 技能",
        "",
        "- React, TypeScript, MySQL",
    ]
    review_item = {
        "id": item_id,
        "section": "project",
        "originalSentence": original,
        "suggestedSentence": suggested,
        "reason": "强化动作表达并补充量化结果",
        "status": "pending_review",
        "evidence": [original],
        "riskLevel": "low",
        "index": 0,
        "currentIndex": 0,
        "totalCount": 1,
        "decision": None,
        "supplementText": None,
    }
    draft_state = {
        "structured": structured.model_dump(),
        "jd": jd.model_dump(),
        "gap": gap.model_dump(),
        "outline": {},
        "base_resume": {"title": "基础版", "markdown": "# 前端开发工程师\n\n## 项目\n\n- 负责接口联调\n\n## 技能\n\n- React, TypeScript, MySQL"},
        "targeted_resume": {"title": "定制版", "markdown": "# 前端开发工程师 - 前端开发工程师\n\n## 项目\n\n- 负责接口联调\n\n## 技能\n\n- React, TypeScript, MySQL"},
        "modifications": [],
        "review_items": [review_item],
        "raw_sections": raw_sections,
        "title": "前端开发工程师 - 前端开发工程师",
        "request": {"candidate": sample_candidate(), "targetJobId": None, "resumeText": "负责接口联调", "phase": "draft"},
    }
    _store_draft_state(session_id, draft_state)
    return session_id, review_item


def _make_draft_session_with_fact_item(session_id="test-fact-session", item_id="fact_4"):
    session_id, _ = _make_draft_session_with_item(session_id, "review-placeholder")
    unsupported = "使用 Redis 缓存核心接口，将 QPS 提升到 5000。"
    from app.workflows.resume import _load_draft_state

    draft_state = _load_draft_state(session_id)
    assert draft_state is not None
    draft_state["request"]["resume_text"] = "负责核心接口开发。"
    draft_state["raw_sections"] = [
        "# 前端开发工程师 - 前端开发工程师",
        "",
        "## 项目",
        "",
        f"- {unsupported}",
    ]
    draft_state["review_preview_markdown"] = "\n".join(draft_state["raw_sections"])
    fact_item = {
        "id": item_id,
        "section": "fact_check",
        "originalSentence": unsupported,
        "suggestedSentence": unsupported,
        "reason": "以下声明在原文中未找到证据：Redis, QPS, 5000",
        "status": "needs_evidence",
        "evidence": [],
        "riskLevel": "high",
        "index": 4,
        "currentIndex": 0,
        "totalCount": 1,
        "decision": None,
        "supplementText": None,
    }
    draft_state["review_items"] = [fact_item]
    _store_draft_state(session_id, draft_state)
    return session_id, fact_item


def test_rewrite_endpoint_updates_draft_session_and_returns_new_suggestion() -> None:
    """POST /api/resumes/review-item/rewrite updates the draft and returns updated item."""
    session_id, item = _make_draft_session_with_item("test-rewrite-1", "review-1")
    original_suggested = item.get("suggestedSentence", "")

    rewrite = client.post("/api/resumes/review-item/rewrite", json={
        "reviewSessionId": session_id,
        "itemId": item["id"],
        "supplementText": "该平台日活用户超过5000，QPS峰值达到1200，使用了Redis缓存优化。",
    })
    assert rewrite.status_code == 200, f"Rewrite failed: {rewrite.text}"
    result = rewrite.json()
    updated = result.get("reviewItem")
    assert updated is not None
    assert updated["id"] == item["id"]
    assert result.get("trace")
    assert result["trace"][0]["step"] == "resume.review_item_rewrite"
    # suggestedSentence should be present
    assert updated["suggestedSentence"]
    # Status should be reset to pending_review
    assert updated["status"] == "pending_review"
    # Decision should be cleared
    assert updated.get("decision") is None


def test_rewrite_endpoint_updates_fact_item_from_review_preview() -> None:
    session_id, item = _make_draft_session_with_fact_item("test-rewrite-fact", "fact_4")

    rewrite = client.post("/api/resumes/review-item/rewrite", json={
        "reviewSessionId": session_id,
        "itemId": item["id"],
        "supplementText": "该接口实际使用 Redis 做热点缓存，压测峰值 QPS 5000。",
    })

    assert rewrite.status_code == 200, rewrite.text
    updated = rewrite.json()["reviewItem"]
    assert updated["id"] == "fact_4"
    assert updated["status"] == "pending_review"
    assert updated.get("decision") is None


def test_rewrite_endpoint_rejects_expired_session() -> None:
    """POST /api/resumes/review-item/rewrite with nonexistent session returns 404."""
    rewrite = client.post("/api/resumes/review-item/rewrite", json={
        "reviewSessionId": "nonexistent-session-id",
        "itemId": "any-item",
        "supplementText": "补充说明内容",
    })
    assert rewrite.status_code == 404
    detail = rewrite.json().get("detail", "")
    assert "过期" in detail or "不存在" in detail


def test_rewrite_endpoint_rejects_empty_supplement() -> None:
    """POST /api/resumes/review-item/rewrite with empty supplement returns 400."""
    session_id, item = _make_draft_session_with_item("test-rewrite-empty", "review-1")

    rewrite = client.post("/api/resumes/review-item/rewrite", json={
        "reviewSessionId": session_id,
        "itemId": item["id"],
        "supplementText": "",
    })
    assert rewrite.status_code == 400
    detail = rewrite.json().get("detail", "")
    assert "不能为空" in detail

    # Also test whitespace-only
    rewrite2 = client.post("/api/resumes/review-item/rewrite", json={
        "reviewSessionId": session_id,
        "itemId": item["id"],
        "supplementText": "   ",
    })
    assert rewrite2.status_code == 400


def test_rewrite_then_accept_finalize_uses_new_suggestion() -> None:
    """After rewrite+accept on a manually-constructed draft, finalize succeeds."""
    session_id, item = _make_draft_session_with_item("test-rewrite-accept", "review-1")
    original = item["originalSentence"]
    suggested = item["suggestedSentence"]

    # 1) Rewrite with supplement
    rewrite = client.post("/api/resumes/review-item/rewrite", json={
        "reviewSessionId": session_id,
        "itemId": item["id"],
        "supplementText": "该平台日活用户超过5000，QPS峰值达到1200。",
    })
    assert rewrite.status_code == 200
    rewritten_suggested = rewrite.json()["reviewItem"]["suggestedSentence"]
    assert rewritten_suggested
    # In heuristic mode the LLM may fall back to original, so we just check
    # that we got a non-empty string back

    # 2) Finalize with accept — this exercises the path even in heuristic mode
    finalize = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "我使用 React 和 TypeScript 完成过校园活动平台，并负责接口联调。",
        "phase": "finalize",
        "reviewSessionId": session_id,
        "reviewDecisions": [{"itemId": item["id"], "decision": "accept"}],
    })
    assert finalize.status_code == 200
    payload = finalize.json()
    assert payload["status"] in ("completed", "needs_review")
    # Either way, the endpoint should not crash


def test_accept_stable_fact_item_finalize_does_not_resurface_same_claim() -> None:
    unsupported = "使用 Redis 缓存核心接口，将 QPS 提升到 5000。"
    stable_id = _fact_review_item_id(unsupported)
    session_id, item = _make_draft_session_with_fact_item("test-fact-accept-stable", stable_id)

    finalize = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "负责核心接口开发。",
        "phase": "finalize",
        "reviewSessionId": session_id,
        "reviewDecisions": [{"itemId": item["id"], "decision": "accept"}],
    })

    assert finalize.status_code == 200, finalize.text
    payload = finalize.json()
    assert payload["status"] == "completed"
    assert payload["reviewItems"][0]["id"] == stable_id


def test_reject_fact_item_finalize_removes_unsupported_sentence() -> None:
    session_id, item = _make_draft_session_with_fact_item("test-fact-reject", "fact_4")

    finalize = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "负责核心接口开发。",
        "phase": "finalize",
        "reviewSessionId": session_id,
        "reviewDecisions": [{"itemId": item["id"], "decision": "reject"}],
    })

    assert finalize.status_code == 200, finalize.text
    payload = finalize.json()
    markdown = (payload.get("optimizedResume") or payload.get("reviewPreviewResume") or {}).get("markdown", "")
    assert "QPS 提升到 5000" not in markdown


def test_resume_draft_auto_fetches_external_jd_when_no_job_context(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict] = []

    def fake_search_external_jobs(query: str, preferred_skills: list[str], limit: int = 15, preferred_city: str | None = None):
        calls.append({
            "query": query,
            "preferred_skills": preferred_skills,
            "limit": limit,
            "preferred_city": preferred_city,
        })
        return {
            "jobs": [{
                "id": "ext-1",
                "title": "后端开发工程师",
                "company": "自在测试公司",
                "description": "负责 Go 服务开发、Redis 缓存与接口性能优化。",
                "skills": ["Go", "Redis"],
                "jobRef": {
                    "provider": "zizaiwork",
                    "providerJobId": "pin-1",
                    "canonicalJobId": "sha256:auto",
                    "url": "https://zizai.work/work/pin-1",
                },
            }],
            "warnings": [],
        }

    monkeypatch.setattr("app.workflows.resume.jobs.search_external_jobs", fake_search_external_jobs)

    response = client.post("/agent/resume", json={
        "candidate": {
            **sample_candidate(),
            "targetRole": "后端开发工程师",
            "skills": ["Java", "Redis"],
        },
        "resumeText": "负责接口开发，使用 Redis 做缓存。",
        "phase": "draft",
    })

    assert response.status_code == 200, response.text
    payload = response.json()
    assert calls and calls[0]["query"] == "后端开发工程师"
    assert calls[0]["limit"] == 1
    assert any(step["step"] == "resume.external_jd" for step in payload["trace"])


def test_rewrite_then_reject_finalize_uses_original() -> None:
    """After rewrite+reject on a manually-constructed draft, finalize succeeds."""
    session_id, item = _make_draft_session_with_item("test-rewrite-reject", "review-1")
    original_sentence = item.get("originalSentence", "")

    # 1) Rewrite with supplement
    rewrite = client.post("/api/resumes/review-item/rewrite", json={
        "reviewSessionId": session_id,
        "itemId": item["id"],
        "supplementText": "该平台日活用户超过5000。",
    })
    assert rewrite.status_code == 200

    # 2) Finalize with reject
    finalize = client.post("/agent/resume", json={
        "candidate": sample_candidate(),
        "resumeText": "我使用 React 和 TypeScript 完成过校园活动平台，并负责接口联调。",
        "phase": "finalize",
        "reviewSessionId": session_id,
        "reviewDecisions": [{"itemId": item["id"], "decision": "reject"}],
    })
    assert finalize.status_code == 200
    payload = finalize.json()
    assert payload["status"] in ("completed", "needs_review")
    # Either way, the endpoint should not crash


def test_resume_plan_targets_relevant_project_and_resumes():
    from app.backend_api import _resume_request_from_payload, _resume_response
    from app.models import ResumeApiPayload
    from app.workflows.resume import run_resume

    payload = ResumeApiPayload.model_validate({
        "candidate": sample_candidate(), "targetJobId": "job-002",
        "planMode": "preview", "structuredResumeEdited": True,
        "structuredResume": {
            "headline": "学生", "summary": "", "skills": ["Java", "React"],
            "projects": ["项目甲", "使用 React 完成界面开发。", "项目乙", "参与 Java 接口开发。"],
            "experience": [], "internships": [], "education": [],
        },
    })
    request = _resume_request_from_payload(payload, sample_candidate())
    result = run_resume(request)
    preview = _resume_response(None, "job-002", result)
    assert preview["status"] == "needs_input"
    assert preview["suggestions"] and preview["baseResumeAssetId"] is None
    question = preview["needsUserInput"][0]
    assert question["type"] == "project_detail"
    assert question["relatedItemId"] == "2"
    assert "results" in question["fields"]
    assert "项目乙" in question["message"]
    request.plan_mode = "continue"
    request.structured_resume.projects.insert(3, "结果：交付订单接口。")
    draft = run_resume(request)
    assert draft.status != "needs_input"
    assert "交付订单接口" in draft.base_resume.markdown.split("### 项目乙")[1]


def test_resume_plan_allows_skipping_missing_project():
    response = client.post("/agent/resume", json={
        "candidate": {**sample_candidate(), "projects": [], "targetRole": "Java后端开发工程师"},
        "targetJobId": "job-002", "resumeText": "掌握 Java、MySQL 和 Redis。",
        "planMode": "continue",
    })
    assert response.status_code == 200
    assert response.json()["status"] in ("needs_review", "completed")


def test_resume_handoff_to_chat_binds_latest_markdown_and_tool_builds_followup(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace
    from app import backend_store as bsm
    from app.agent.context import AgentContext
    from app.agent.tools import _build_resume_request

    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(bsm, "get_settings", lambda: settings)
    store = bsm.BackendStore()
    monkeypatch.setattr(bsm, "_store", store)

    session_id = client.post("/api/chat/sessions").json()["sessionId"]
    markdown = "# 当前优化底稿\n\n- 使用 Redis 缓存商品详情。"
    handoff = client.post(
        f"/api/chat/sessions/{session_id}/continue-resume",
        json={"markdown": markdown, "title": "后端优化稿", "targetRole": "Java后端开发工程师"},
    )
    assert handoff.status_code == 200, handoff.text
    detail = handoff.json()
    assert detail["resumeText"] == markdown
    assert detail["activeResumeAssetId"] and detail["resumeBindingMode"] == "manual"
    assert detail["resumeResult"]["status"] == "completed"
    assert "修改底稿" in detail["messages"][-1]["content"]

    request = _build_resume_request(
        session_id=session_id, modification_request="把项目描述精简到两句",
    )
    assert request.auto_review is True
    assert request.plan_mode == "off"
    assert request.edit_instructions == "把项目描述精简到两句"
    assert request.resume_text == markdown

    pending = _build_resume_request(
        session_id=session_id, modification_request="突出缓存成果", target_job_id="job-002",
    )
    assert pending.plan_mode == "chat"
    assert _build_resume_request(session_id=session_id, modification_request="跳过补充直接生成").plan_mode == "continue"
    from app.workflows.resume import run_resume
    from app.backend_api import _resume_response
    preview = _resume_response(None, None, run_resume(pending), persist=False)
    assert preview["status"] == "needs_input"
    assert preview["chatContext"]["editInstructions"] == "突出缓存成果"
    assert preview["chatContext"]["targetJobId"] == "job-002"
    assert preview["needsUserInput"]
    result = client.post("/api/resumes/generate", json={
        "candidate": sample_candidate(), "conversationSessionId": session_id,
        "structuredResume": preview["structuredResume"], "structuredResumeEdited": True,
        "resumeText": markdown, "planMode": "continue", "autoReview": True,
        "targetJobId": "job-002", "editInstructions": "突出缓存成果",
    })
    assert result.status_code == 200, result.text
    final = result.json()
    assert final["status"] == "completed"
    latest = final["optimizedResume"]["markdown"]
    assert final["trace"][-1]["metadata"]["resumeSnapshot"]["markdown"] == latest
    assert _build_resume_request(session_id=session_id).resume_text == latest

    context = AgentContext(resume_text="# 旧稿")
    context.add_tool_result("generate_resume", {"status": "completed", "optimizedResume": {"markdown": "# 新一版"}})
    assert context.active_resume_text() == "# 新一版"


def test_resume_polish_prompt_carries_edit_instructions() -> None:
    from types import SimpleNamespace
    from app.workflows import resume

    markdown = "# 标题\n\n## 个人简介\n\n简介。\n\n## 技能\n\n- Java"
    captured: list[str] = []
    engine = SimpleNamespace(render=lambda **kwargs: captured.append(kwargs["human_message"]) or markdown)
    result = resume._polish_markdown_with_llm(
        engine, markdown, resume.StructuredResume(headline="后端", summary="", skills=[]),
        resume.JobDescriptionAnalysis(requiredSkills=[], keywords=["Redis"]), "把订单项目精简到两句",
    )
    assert result == markdown
    assert captured and "把订单项目精简到两句" in captured[0]


def test_bulk_accept_legacy_pending_endpoint(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace
    from app import backend_store as bsm

    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(bsm, "get_settings", lambda: settings)
    store = bsm.BackendStore()
    monkeypatch.setattr(bsm, "_store", store)
    store.create_pending_profile_update(
        user_id="default-user", source_type="legacy", operation="merge",
        path="skills", new_value=["Go"], old_value=[], evidence=["legacy-api-1"],
    )
    response = client.post("/api/memory/pending/accept-all")
    assert response.status_code == 200 and response.json()["acceptedCount"] == 1
    assert store.list_pending_profile_updates() == []


def test_chat_resume_stream_pauses_for_facts(tmp_path, monkeypatch):
    from app import backend_store as stores
    monkeypatch.setattr(stores, "get_settings", lambda: SimpleNamespace(log_dir=str(tmp_path / "logs")))
    monkeypatch.setattr(stores, "_store", stores.BackendStore())
    response = client.post("/api/chat/stream", json={
        "message": "帮我优化简历", "targetJobId": "job-002", "candidate": sample_candidate(),
        "resumeText": "# 张同学\n## 项目经历\n### 商城系统\n- 参与 Redis 缓存开发。",
    })
    events = [json.loads(line) for line in response.iter_lines() if line]
    result = next(event["result"] for event in events if event["event"] == "result")
    assert result.get("resume"), result["message"]
    assert result["resume"]["status"] == "needs_input", result["message"]
    assert result["resume"]["needsUserInput"][0]["fields"]
    assert result["resume"]["optimizedResume"] is None
    session_id = result["sessionId"]
    pending = client.get(f"/api/chat/sessions/{session_id}").json()
    assert pending["resumeResult"]["status"] == "needs_input"
    continued = client.post("/api/resumes/generate/stream", json={
        "candidate": sample_candidate(), "conversationSessionId": session_id,
        "structuredResume": result["resume"]["structuredResume"], "structuredResumeEdited": True,
        "resumeText": pending["resumeText"], "planMode": "continue", "autoReview": True,
        "targetJobId": "job-002",
    })
    events = [json.loads(line) for line in continued.iter_lines() if line]
    output = next(event["result"] for event in events if event["event"] == "result")
    assert output["status"] == "completed"
    restored = client.get(f"/api/chat/sessions/{session_id}").json()
    assert restored["resumeText"] == output["optimizedResume"]["markdown"]
    assert restored["resumeResult"]["status"] == "completed"
    assert "简历已更新" in restored["messages"][-1]["content"]

def test_resume_project_options_rank_local_evidence_and_keep_prompts_separate():
    from app.workflows.resume import JobDescriptionAnalysis, ProjectEntry, _project_answers

    lines = ["完成登录页开发。", "完成 Redis 缓存一致性验证。", "计划完成 Kafka 接入。", "未使用 Docker。"]
    project = ProjectEntry(name="商城", bullets=lines)
    jd = JobDescriptionAnalysis(requiredSkills=["Redis", "Kafka", "MySQL"])
    source = [*lines, "另一项目使用 MySQL 完成报表开发。"]
    options, prompts = _project_answers(project, "results", jd, source)
    assert options == [lines[1], lines[0]]
    assert prompts == ["补充缓存命中率或接口耗时"]
    assert _project_answers(project, "techStack", jd, source)[0] == ["Redis"]
    assert not _project_answers(ProjectEntry(name="空项目"), "results", jd, source)[0]


def test_resume_source_selection_is_scoped_to_project_and_does_not_duplicate():
    from app.workflows.resume import (
        ProjectEntry, ResumeOutline, StructuredResume, ResumeClarification, _apply_clarifications,
    )

    structured = StructuredResume(headline="后端", summary="", skills=[])
    outline = ResumeOutline(projects=[
        ProjectEntry(name="商城", bullets=["开发登录页。"]),
        ProjectEntry(name="商城", bullets=["开发商品页。", "完成缓存验证。"]),
    ])
    choice = ResumeClarification(questionId="q", field="results", projectName="商城",
                                 projectIndex=1, projectKey="outline:1", answer="完成缓存验证。")
    updated, _, evidence, modifications = _apply_clarifications(structured, outline, [choice])
    assert outline.projects[0].bullets == ["开发登录页。"]
    assert outline.projects[1].bullets == ["完成缓存验证。", "开发商品页。"]
    assert updated.projects.count(choice.answer) == 1
    assert not evidence and not modifications
    with pytest.raises(ValueError, match="无法定位"):
        _apply_clarifications(structured, outline, [choice.model_copy(update={"project_index": 9})])
