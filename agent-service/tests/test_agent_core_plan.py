import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import AgentCore, AgentContext
from app.agent.core import _user_message_requests_match_workflow, _user_message_requests_resume_workflow
from app.agent.intent_gate import IntentGateResult
from app.agent.registry import ToolRegistry
from app.agent.tools import _summary_read_artifact, _summary_web_search
from app.models import TraceStep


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


def sample_candidate() -> dict:
    return {
        "name": "林越",
        "targetRole": "前端开发工程师",
        "summary": "负责过校园活动平台和课程管理系统的前端开发。",
        "skills": ["React", "TypeScript", "CSS"],
        "projects": ["校园活动平台", "课程管理系统"],
    }


def make_core_with_mock_tools() -> AgentCore:
    registry = ToolRegistry()

    def mock_match_jobs(candidate=None, **kwargs):
        return {
            "matches": [{"jobId": "job-001", "score": 78, "summary": "测试岗位", "strengths": [], "gapAnalysis": []}],
            "trace": [
                {"step": "react.parse_resume", "status": "completed", "summary": "解析完成", "toolCalls": [], "warnings": []},
                {"step": "react.search_jobs", "status": "completed", "summary": "搜索完成", "toolCalls": [], "warnings": []},
            ],
            "warnings": [],
        }

    def mock_generate_resume(candidate=None, **kwargs):
        return {
            "structuredResume": {"headline": "", "summary": "", "skills": [], "education": [], "projects": [], "experience": [], "internships": []},
            "baseResume": {"title": "基础版", "markdown": "# 简历"},
            "targetedResume": {"title": "定制版", "markdown": "# 简历"},
            "optimizedResume": {"title": "优化版", "markdown": "# 简历"},
            "jobDescription": {"requiredSkills": [], "bonusSkills": [], "keywords": [], "responsibilities": []},
            "gapAnalysis": {"matched": [], "missing": [], "weakExpressions": [], "score": 65},
            "modifications": [],
            "atsKeywords": [],
            "qualityChecks": [],
            "suggestions": ["建议1"],
            "trace": [
                {"step": "resume.parse", "status": "completed", "summary": "解析完成", "toolCalls": [], "warnings": []},
            ],
            "warnings": [],
        }

    def adjust_after_empty_match(context, result):
        if result.get("matches"):
            return None
        remaining = context.get_remaining_plan_names()
        return {
            "reason": "岗位匹配没有结果，建议改用岗位搜索获取候选岗位",
            "new_plan": ["search_external_jobs"] + [step for step in remaining if step != "search_external_jobs"],
        }

    registry.register(
        name="match_jobs",
        description="岗位匹配",
        parameters={"type": "object", "properties": {"candidate": {"type": "object"}}, "required": []},
        handler=mock_match_jobs,
        display_name="岗位匹配",
        plan_adjustment_handler=adjust_after_empty_match,
    )
    def mock_start_interview(candidate=None, **kwargs):
        return {
            "status": "in_progress",
            "planSummary": "面试计划",
            "nextQuestion": "请自我介绍",
            "overallScore": 0,
            "turns": [{"speaker": "agent", "content": "请自我介绍"}],
            "reflection": None,
            "trace": [{"step": "interview.plan", "status": "completed", "summary": "生成问题", "toolCalls": [], "warnings": []}],
            "warnings": [],
        }

    registry.register(
        name="generate_resume",
        description="简历生成",
        parameters={"type": "object", "properties": {"candidate": {"type": "object"}}, "required": []},
        handler=mock_generate_resume,
    )
    registry.register(
        name="start_interview",
        description="模拟面试",
        parameters={"type": "object", "properties": {"candidate": {"type": "object"}}, "required": []},
        handler=mock_start_interview,
    )

    def mock_read_portrait(candidate_id=None, session_id=None, **kwargs):
        return {"summary": "mock-portrait", "skills": [], "weakPoints": []}

    registry.register(
        name="read_portrait",
        description="用户画像",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=mock_read_portrait,
    )

    def mock_web_search(query=None, **kwargs):
        return {
            "query": query,
            "count": 1,
            "results": [{"title": "搜索结果", "url": "https://example.com", "content": str(query)}],
            "answer": "",
        }

    registry.register(
        name="web_search",
        description="联网搜索",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=mock_web_search,
        category="query",
        display_name="联网搜索",
        summary_handler=lambda result: f"联网搜索「{result.get('query')}」返回 {result.get('count')} 条结果",
    )

    def mock_get_current_date(**kwargs):
        return {
            "iso": "2026-06-05",
            "readable": "2026年6月5日 星期五",
            "timestamp": 1780598400,
            "year": 2026,
            "month": 6,
            "day": 5,
            "weekday": "星期五",
            "timezone": "Asia/Shanghai",
            "utcOffset": "+08:00",
            "note": "默认按北京时间（UTC+8）返回。",
        }

    registry.register(
        name="get_current_date",
        description="获取当前日期",
        parameters={"type": "object", "properties": {}, "required": []},
        handler=mock_get_current_date,
        category="utility",
        display_name="获取当前日期",
        summary_handler=lambda result: f"当前日期：{result.get('readable')}（北京时间）",
        response_handler=lambda result, label: f"当前日期是 {result.get('readable')}（北京时间）。",
    )

    def mock_fetch_webpage(url=None, **kwargs):
        text = "腾讯校园招聘页面，包含岗位详情、招聘流程、工作地点和 FAQ。"
        return {
            "url": url,
            "title": "腾讯校园招聘",
            "text": text,
            "status_code": 200,
            "content_length": len(text),
        }

    registry.register(
        name="fetch_webpage",
        description="网页抓取",
        parameters={
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
        handler=mock_fetch_webpage,
        category="query",
        display_name="网页抓取",
        summary_handler=lambda result: f"已抓取网页「{result.get('title')}」({result.get('content_length')} 字符) {result.get('url')}",
        response_handler=lambda result, label: result.get("text", ""),
    )

    from app.llm import NarrativeEngine
    return AgentCore(engine=NarrativeEngine(), registry=registry)


def test_read_artifact_summary_uses_file_name() -> None:
    assert _summary_read_artifact({"artifact": {"id": "resume_1", "fileName": "resume.pdf"}}) == "已读取文件：resume.pdf"


def test_fetch_webpage_zero_content_trace_is_warning() -> None:
    core = make_core_with_mock_tools()
    result = {
        "url": "https://join.qq.com/post.html?query=p_2,p_1",
        "title": "岗位投递 | 腾讯校招",
        "text": "",
        "status_code": 200,
        "content_length": 0,
        "render_method": "static",
        "js_render_skipped": "静态抓取未提取到正文，且 JavaScript 渲染未启用。",
    }

    assert core._tool_trace_status("fetch_webpage", result, success=True) == "warning"
    assert core._tool_trace_warnings("fetch_webpage", result, success=True) == [
        "静态抓取未提取到正文，且 JavaScript 渲染未启用。"
    ]
    metadata = core._tool_trace_metadata("fetch_webpage", {"url": result["url"]}, result)
    assert metadata["url"] == result["url"]
    assert metadata["contentLength"] == 0
    assert metadata["jsRenderSkipped"] == "静态抓取未提取到正文，且 JavaScript 渲染未启用。"


class FakeIntentEngine:
    mode = "llm"

    def warnings(self) -> list[str]:
        return []

    def render(self, system_message: str, human_message: str, fallback):
        if "意图门禁" in system_message:
            return (
                '{"intent":"resume_optimize","confidence":0.86,'
                '"should_call_tool":true,"plan":["generate_resume"],'
                '"reasoning":"用户想让材料更贴近后端岗位。","reply_hint":""}'
            )
        return fallback()


class FakeResumeIncompletePlanEngine:
    """模拟 LLM 意图门禁：intent=resume_optimize 但 plan 缺少 generate_resume。
    后端应自动补入 generate_resume，仅靠 rules 兜底不足以覆盖此场景。"""

    mode = "llm"

    def warnings(self) -> list[str]:
        return []

    def render(self, system_message: str, human_message: str, fallback):
        if "意图门禁" in system_message:
            return (
                '{"intent":"resume_optimize","confidence":0.92,'
                '"should_call_tool":true,'
                '"plan":["read_artifact","search_external_jobs"],'
                '"reasoning":"用户要做简历优化，先读简历再找外部岗位。","reply_hint":""}'
            )
        return fallback()


class FakeChatIntentEngine:
    mode = "llm"

    def warnings(self) -> list[str]:
        return []

    def render(self, system_message: str, human_message: str, fallback):
        if "意图门禁" in system_message:
            return (
                '{"intent":"chat","confidence":0.98,'
                '"should_call_tool":false,"plan":[],'
                '"reasoning":"bad llm says direct reply","reply_hint":"direct_reply"}'
            )
        return fallback()


class FakeFreshnessIntentEngine:
    mode = "llm"

    def __init__(self) -> None:
        self.intent_gate_calls = 0

    def warnings(self) -> list[str]:
        return []

    def render(self, system_message: str, human_message: str, fallback):
        if "意图门禁" in system_message:
            self.intent_gate_calls += 1
            return (
                '{"intent":"chat","confidence":0.9,'
                '"should_call_tool":false,"plan":[],'
                '"reasoning":"语义上是在问外部可变价格信息。","reply_hint":"direct_reply",'
                '"requires_freshness":true,"freshness_reason":"external_volatile_fact",'
                '"freshness_category":"pricing"}'
            )
        return fallback()


class TestAgentCorePlanAndExecute:
    def test_plan_heuristic_match_and_resume(self):
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "帮我匹配岗位然后优化简历"))

        trace_steps = [p for e, p in events if e == "trace"]
        result = [p for e, p in events if e == "result"][0]

        # 验证计划生成
        assert any(t.step == "agent.plan" for t in trace_steps)

        # 验证多步执行
        assert any(t.step == "agent.tool.match_jobs" and t.status == "completed" for t in trace_steps)
        assert any(t.step == "agent.tool.generate_resume" and t.status == "completed" for t in trace_steps)

        # 验证 workflow 内部 trace 被透传
        assert any(t.step == "react.parse_resume" for t in trace_steps)
        assert any(t.step == "resume.parse" for t in trace_steps)

        # 验证观察步骤
        assert any(t.step == "agent.observe" for t in trace_steps)

        # 验证业务结果
        assert result.match is not None
        assert result.resume is not None

    def test_plan_heuristic_single_intent(self):
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "帮我匹配岗位"))

        trace_steps = [p for e, p in events if e == "trace"]
        result = [p for e, p in events if e == "result"][0]

        assert any(t.step == "agent.tool.match_jobs" for t in trace_steps)
        assert not any(t.step == "agent.tool.generate_resume" for t in trace_steps)
        assert result.match is not None

    def test_tool_trace_summary_is_user_facing(self, monkeypatch: pytest.MonkeyPatch):
        registry = ToolRegistry()

        def mock_get_job_detail(**_kwargs):
            return {"title": "Go 后端工程师", "company": "示例星云科技"}

        registry.register(
            name="get_job_detail",
            description="Read one job posting by local job_id, canonical_job_id, or provider+provider_job_id.",
            parameters={
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                    "provider": {"type": "string"},
                    "provider_job_id": {"type": "string"},
                    "canonical_job_id": {"type": "string"},
                },
                "required": [],
            },
            handler=mock_get_job_detail,
            display_name="岗位详情",
            summary_handler=lambda result: f"已读取岗位详情：{result['company']} - {result['title']}",
        )

        from app.llm import NarrativeEngine

        core = AgentCore(engine=NarrativeEngine(), registry=registry)
        monkeypatch.setattr(
            core, "_classify_intent",
            lambda *_: IntentGateResult("job_match", 1.0, True, ["get_job_detail"]),
        )
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "查看岗位详情"))
        trace_steps = [p for e, p in events if e == "trace"]
        summaries = "\n".join(t.summary for t in trace_steps)

        assert "正在读取岗位详情" in summaries
        assert "已读取岗位详情：示例星云科技 - Go 后端工程师" in summaries
        assert "Read one job posting" not in summaries
        assert "岗位详情(job_id" not in summaries

    def test_agent_core_allowed_tools_scope_filters_registry(self):
        registry = ToolRegistry()
        registry.register("allowed", "Allowed.", {"type": "object", "properties": {}}, lambda: "ok")
        registry.register("blocked", "Blocked.", {"type": "object", "properties": {}}, lambda: "bad")

        from app.llm import NarrativeEngine

        core = AgentCore(engine=NarrativeEngine(), registry=registry, allowed_tools={"allowed"})

        assert core.registry.has("allowed")
        assert not core.registry.has("blocked")

    def test_agent_core_pauses_confirmation_required_tool(self, monkeypatch: pytest.MonkeyPatch):
        registry = ToolRegistry()
        called = {"value": False}

        def submit_application(work_pin=None, **kwargs):
            called["value"] = True
            return {"submitted": True, "workPin": work_pin}

        registry.register(
            name="apply_zizai_job",
            description="Submit application.",
            parameters={
                "type": "object",
                "properties": {"work_pin": {"type": "string"}},
                "required": ["work_pin"],
            },
            handler=submit_application,
            display_name="自在招聘投递",
            risk="high",
            requires_confirmation=True,
        )

        from app.llm import NarrativeEngine

        core = AgentCore(engine=NarrativeEngine(), registry=registry)
        monkeypatch.setattr(
            core, "_classify_intent",
            lambda *_: IntentGateResult("job_match", 1.0, True, ["apply_zizai_job"]),
        )
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "帮我投递这个岗位"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]

        assert called["value"] is False
        assert result.actions[0].action_type == "confirm_tool:apply_zizai_job"
        assert "确认" in result.message
        assert any(t.metadata.get("requiresConfirmation") is True for t in trace_steps)
        assert ctx.tool_calls[-1]["result"]["requiresConfirmation"] is True
        assert ctx.pending_tool_confirmation["tool"] == "apply_zizai_job"

        token = result.actions[0].confirmation_id
        assert token and token == ctx.pending_tool_confirmation["confirmationId"]
        for invalid in (None, "stale"):
            list(core.run_confirmed_tool(ctx, "确认", {
                "actionType": "confirm_tool:apply_zizai_job", "confirmationId": invalid,
            }))
            assert not called["value"]
            assert ctx.pending_tool_confirmation["confirmationId"] == token

        confirmed_events = list(core.run_confirmed_tool(
            ctx,
            "确认执行自在招聘投递",
            {"actionType": "confirm_tool:apply_zizai_job", "confirmationId": token},
        ))
        confirmed_result = [p for e, p in confirmed_events if e == "result"][0]

        assert called["value"] is True
        assert ctx.pending_tool_confirmation is None
        assert ctx.tool_calls[-1]["success"] is True
        assert confirmed_result.warnings == []

    def test_plan_adjustment_when_match_empty(self, monkeypatch):
        core = make_core_with_mock_tools()

        def empty_matches(**_args):
            yield "result", {"matches": [], "trace": [], "warnings": []}

        monkeypatch.setattr(core.registry.get("match_jobs"), "stream_handler", empty_matches)
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "帮我匹配岗位然后优化简历"))
        assert ctx.get_tool_result("match_jobs")["matches"] == []
        assert any(p.step == "agent.plan_adjust" for e, p in events if e == "trace")

    def test_chat_heuristic_fallback(self):
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "你好"))

        result = [p for e, p in events if e == "result"][0]
        assert "你好" in result.message or "求职助手" in result.message

    def test_react_bootstrap_when_plan_empty(self, monkeypatch: pytest.MonkeyPatch) -> None:
        core = make_core_with_mock_tools()
        monkeypatch.setattr(core, "_plan", lambda _ctx, _msg: [])
        ctx = AgentContext(candidate=sample_candidate(), session_id=99)
        events = list(core.run(ctx, "校招有哪些需要提前准备"))

        trace_steps = [p for e, p in events if e == "trace"]
        assert any(t.step == "agent.react.bootstrap" for t in trace_steps)
        assert any(t.step == "agent.tool.read_portrait" for t in trace_steps)

    def test_trace_not_lost_between_iterations(self):
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "一键开始"))

        trace_steps = [p for e, p in events if e == "trace"]
        # 至少包含 plan, think, tool.match_jobs, think, tool.generate_resume
        step_names = [t.step for t in trace_steps]
        assert step_names.count("agent.think") >= 2, "每个计划步骤前都应有 think"

    def test_execution_logger_buffer(self):
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        list(core.run(ctx, "帮我匹配岗位"))

        assert ctx.logger is not None
        buffer = ctx.logger.get_buffer()
        stages = [entry.stage for entry in buffer]
        assert "task_start" in stages
        assert "plan" in stages
        assert "think" in stages
        assert "tool_call" in stages
        assert "tool_result" in stages
        assert "observation" in stages
        assert "task_end" in stages

    def test_llm_style_reply_overridden_when_interview_plan_pending(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """决策误返回 reply 时，面试计划应返回入口选择动作，不直接创建面试。"""
        core = make_core_with_mock_tools()
        monkeypatch.setattr(
            core,
            "_decide",
            lambda ctx, msg, current_step=None: {
                "action": "reply",
                "content": "在模拟面试中，您提到了 Vue。建议补充 RAG。您准备好回答下一个问题了吗？",
                "reasoning": "simulated bad llm",
            },
        )
        monkeypatch.setattr(core, "_plan", lambda ctx, msg: ["start_interview"])
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "开始模拟面试"))
        result = [p for e, p in events if e == "result"][0]
        assert "Vue" not in result.message
        assert "RAG" not in result.message
        assert "准备好了吗" not in result.message
        assert "选择练习方式" in result.message
        assert result.actions
        assert result.actions[0].action_type == "start_interview"
        assert result.interview is None
        trace_steps = [p for e, p in events if e == "trace"]
        assert any(t.step == "agent.interview_choice" and t.status == "completed" for t in trace_steps)
        assert not any(t.step == "agent.tool.start_interview" for t in trace_steps)

    def test_llm_reply_overridden_for_short_start_interview_phrase(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """「开始面试」与「开始模拟面试」同属开场意图，应先交给前端选择入口。"""
        core = make_core_with_mock_tools()
        monkeypatch.setattr(
            core,
            "_decide",
            lambda ctx, msg, current_step=None: {
                "action": "reply",
                "content": "好的，我们现在开始模拟面试。请准备好回答以下问题。",
                "reasoning": "simulated bad llm",
            },
        )
        monkeypatch.setattr(core, "_plan", lambda ctx, msg: ["start_interview"])
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "开始面试"))
        result = [p for e, p in events if e == "result"][0]
        assert "请准备好回答以下问题" not in result.message
        assert "选择练习方式" in result.message
        assert result.actions
        assert result.actions[0].action_type == "start_interview"
        assert result.interview is None
        trace_steps = [p for e, p in events if e == "trace"]
        assert any(t.step == "agent.interview_choice" and t.status == "completed" for t in trace_steps)
        assert not any(t.step == "agent.tool.start_interview" for t in trace_steps)

    def test_interview_start_intent_tolerates_spaces(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "我想面 试"))

        result = [p for e, p in events if e == "result"][0]
        assert "选择练习方式" in result.message
        assert result.actions
        assert result.actions[0].action_type == "start_interview"
        trace_steps = [p for e, p in events if e == "trace"]
        assert any(t.step == "agent.interview_choice" and t.status == "completed" for t in trace_steps)
        assert not any(t.step == "agent.tool.start_interview" for t in trace_steps)

    def test_interview_start_action_includes_recommended_config(self, monkeypatch: pytest.MonkeyPatch) -> None:
        core = make_core_with_mock_tools()
        monkeypatch.setattr(core, "_plan", lambda ctx, msg: ["start_interview"])
        monkeypatch.setattr(
            "app.agent.workflow_executor.build_workflow_planned_args",
            lambda **kwargs: ({
                "interviewType": "system_design",
                "rounds": 8,
                "focusInstructions": ["high concurrency", "cache"],
            }, "llm"),
        )
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "I want a system design interview for high concurrency"))

        result = [p for e, p in events if e == "result"][0]
        action = result.actions[0]
        assert action.action_type == "start_interview"
        assert action.interview_config
        assert action.interview_config["interviewType"] == "system_design"
        assert action.interview_config["rounds"] == 8
        assert action.interview_config["focusInstructions"] == ["high concurrency", "cache"]
        assert action.interview_config["recommendationReason"]

    def test_interview_preparation_question_does_not_start_interview(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "面试需要准备什么"))

        result = [p for e, p in events if e == "result"][0]
        assert "选择练习方式" not in result.message
        assert result.interview is None
        trace_steps = [p for e, p in events if e == "trace"]
        assert not any(t.step == "agent.interview_choice" for t in trace_steps)
        assert not any(t.step == "agent.tool.start_interview" for t in trace_steps)

    def test_llm_style_reply_overridden_when_match_jobs_plan_pending(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """决策误返回 reply 时，若用户明确要岗位匹配且计划第一步仍是 match_jobs，必须执行工具（含外部检索链）。"""
        core = make_core_with_mock_tools()
        monkeypatch.setattr(
            core,
            "_decide",
            lambda ctx, msg, current_step=None: {
                "action": "reply",
                "content": "已经为您推荐了 2 个后端岗位，您想先优化简历还是面试？",
                "reasoning": "simulated bad llm",
            },
        )
        monkeypatch.setattr(core, "_plan", lambda ctx, msg: ["match_jobs"])
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "帮我岗位匹配"))
        result = [p for e, p in events if e == "result"][0]
        assert "已经为您推荐了" not in result.message
        trace_steps = [p for e, p in events if e == "trace"]
        assert any(t.step == "agent.tool.match_jobs" and t.status == "completed" for t in trace_steps)
        assert result.match is not None

    def test_resume_visibility_question_does_not_generate_resume(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        ctx.add_artifact(
            kind="resume",
            file_name="resume.pdf",
            content="姓名：林越\n技能：React、TypeScript",
        )

        events = list(core.run(ctx, "你看的到我的简历吗"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]

        assert "看到了" in result.message
        assert "要不要" in result.message
        assert result.resume is None
        assert not any(t.step == "agent.tool.generate_resume" for t in trace_steps)

    def test_resume_visibility_question_overrides_bad_resume_plan(self, monkeypatch: pytest.MonkeyPatch) -> None:
        core = make_core_with_mock_tools()
        monkeypatch.setattr(core, "_plan", lambda _ctx, _msg: ["generate_resume"])
        ctx = AgentContext(candidate=sample_candidate())
        ctx.add_artifact(
            kind="resume",
            file_name="resume.pdf",
            content="姓名：林越\n技能：React、TypeScript",
        )

        events = list(core.run(ctx, "你能看到我的简历吗"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]

        assert "看到了" in result.message
        assert result.resume is None
        assert not any(t.step == "agent.tool.generate_resume" for t in trace_steps)

    def test_llm_intent_gate_can_route_semantic_resume_request(self) -> None:
        base_core = make_core_with_mock_tools()
        core = AgentCore(engine=FakeIntentEngine(), registry=base_core.registry)
        ctx = AgentContext(candidate=sample_candidate())
        ctx.add_artifact(
            kind="resume",
            file_name="resume.pdf",
            content="姓名：林越\n技能：React、TypeScript",
        )

        events = list(core.run(ctx, "这份材料能不能更贴近后端岗位一点"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.intent_gate" and "模型判断" in t.summary for t in trace_steps)
        assert any(t.step == "agent.tool.generate_resume" and t.status == "completed" for t in trace_steps)
        assert result.resume is not None

    def test_llm_plan_missing_core_tool_auto_injected(self) -> None:
        """LLM 返回 intent=resume_optimize 但 plan 遗漏 generate_resume 时，后端应自动补入。"""
        base_core = make_core_with_mock_tools()
        core = AgentCore(engine=FakeResumeIncompletePlanEngine(), registry=base_core.registry)
        ctx = AgentContext(candidate=sample_candidate())
        ctx.add_artifact(
            kind="resume",
            file_name="resume.pdf",
            content="姓名：林越\n技能：React、TypeScript",
        )

        events = list(core.run(ctx, "帮我做简历优化"))
        trace_steps = [p for e, p in events if e == "trace"]
        result = [p for e, p in events if e == "result"][0]

        # LLM plan 是 ["read_artifact","search_external_jobs"]，未包含 generate_resume。
        # INTENT_REQUIRED_TOOLS 应自动补入，确保简历优化工作流完整执行。
        assert any(t.step == "agent.tool.generate_resume" and t.status == "completed" for t in trace_steps), (
            "INTENT_REQUIRED_TOOLS 应自动补入 generate_resume"
        )
        assert result.resume is not None
        # intent_gate.tool_calls 应包含 generate_resume（已由后端补入）
        intent_gates = [t for t in trace_steps if t.step == "agent.intent_gate"]
        assert intent_gates and any("generate_resume" in tg.tool_calls for tg in intent_gates), (
            "intent_gate 的 toolCalls 应已补入 generate_resume"
        )

    def test_llm_reply_overridden_skips_search_external_jobs_to_match(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """LLM 把计划排成 search_external_jobs 优先时，用户明确要匹配仍应跳过 search_external_jobs 并执行 match_jobs。"""
        core = make_core_with_mock_tools()

        def mock_search_external_jobs(**kwargs):
            return {"jobs": [], "query": "x", "count": 0}

        core.registry.register(
            name="search_external_jobs",
            description="外部岗位检索",
            parameters={"type": "object", "properties": {}, "required": []},
            handler=mock_search_external_jobs,
        )
        monkeypatch.setattr(
            core,
            "_decide",
            lambda ctx, msg, current_step=None: {
                "action": "reply",
                "content": "已经为您推荐了岗位。",
                "reasoning": "simulated bad llm",
            },
        )
        monkeypatch.setattr(
            core, "_classify_intent",
            lambda *_: IntentGateResult("job_match", 1.0, True, ["search_external_jobs", "match_jobs"]),
        )
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "帮我做岗位匹配"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]
        assert any(t.step == "agent.skip.search_external_jobs" for t in trace_steps)
        assert not any(t.step == "agent.tool.search_external_jobs" for t in trace_steps)
        assert any(t.step == "agent.tool.match_jobs" and t.status == "completed" for t in trace_steps)
        assert result.match is not None

    def test_short_web_search_follow_up_uses_previous_user_question(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        ctx.add_user_message("今年上半年四六级什么时候考")
        ctx.add_assistant_message("具体日期每年由教育部考试中心公布。")

        events = list(core.run(ctx, "帮我搜索一下"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.tool.web_search" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("web_search")["query"] == "今年上半年四六级什么时候考"

    def test_explicit_web_search_query_is_not_replaced_by_candidate_role(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "搜索 AI 工程师趋势"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.tool.web_search" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("web_search")["query"] == "AI 工程师趋势"

    def test_latest_model_price_routes_to_web_search_without_explicit_search(self) -> None:
        base_core = make_core_with_mock_tools()
        core = AgentCore(engine=FakeChatIntentEngine(), registry=base_core.registry)
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "opnai最新旗舰模型token的价格"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.intent_gate" and "联网搜索" in t.summary for t in trace_steps)
        assert any(t.step == "agent.tool.web_search" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("web_search")["query"] == "opnai最新旗舰模型token的价格"

    def test_web_search_plan_overrides_bad_direct_reply(self, monkeypatch: pytest.MonkeyPatch) -> None:
        core = make_core_with_mock_tools()
        monkeypatch.setattr(core, "_plan", lambda ctx, msg: ["web_search"])
        monkeypatch.setattr(
            core,
            "_decide",
            lambda ctx, msg, current_step=None: {
                "action": "reply",
                "content": "凭记忆回答：GPT-4o 输入 5 美元，输出 15 美元。",
                "reasoning": "simulated stale direct answer",
            },
        )
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "OpenAI API token 价格是多少"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.tool.web_search" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("web_search")["query"] == "OpenAI API token 价格是多少"

    def test_llm_freshness_field_routes_semantic_lookup_to_web_search(self) -> None:
        base_core = make_core_with_mock_tools()
        engine = FakeFreshnessIntentEngine()
        core = AgentCore(engine=engine, registry=base_core.registry)
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "它现在怎么收钱"))
        trace_steps = [p for e, p in events if e == "trace"]
        intent_step = next(t for t in trace_steps if t.step == "agent.intent_gate")

        assert engine.intent_gate_calls == 1
        assert intent_step.metadata["requiresFreshness"] is True
        assert intent_step.metadata["freshnessCategory"] == "pricing"
        assert any(t.step == "agent.tool.web_search" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("web_search")["query"] == "它现在怎么收钱"

    def test_greeting_rule_does_not_ask_llm_freshness_gate(self) -> None:
        base_core = make_core_with_mock_tools()
        engine = FakeFreshnessIntentEngine()
        core = AgentCore(engine=engine, registry=base_core.registry)
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "你好"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert engine.intent_gate_calls == 0
        assert any(t.step == "agent.intent_gate" and "普通对话" in t.summary for t in trace_steps)
        assert not any(t.step == "agent.tool.web_search" for t in trace_steps)

    def test_current_date_question_uses_local_date_tool(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "今天是几号"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.intent_gate" and "日期查询" in t.summary for t in trace_steps)
        assert any(t.step == "agent.tool.get_current_date" and t.status == "completed" for t in trace_steps)
        assert not any(t.step == "agent.tool.web_search" for t in trace_steps)
        assert result.message == "当前日期是 2026年6月5日 星期五（北京时间）。"

    def test_web_search_trace_metadata_includes_query_and_titles(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "搜索 AI 工程师趋势"))
        completed = [
            p for e, p in events
            if e == "trace" and p.step == "agent.tool.web_search" and p.status == "completed"
        ][0]

        assert completed.metadata["query"] == "AI 工程师趋势"
        assert completed.metadata["resultCount"] == 1
        assert completed.metadata["results"] == [{"title": "搜索结果", "url": "https://example.com"}]

    def test_empty_web_search_trace_is_warning(self) -> None:
        core = make_core_with_mock_tools()
        result = {"query": "不存在的主题", "count": 0, "results": []}

        assert core._tool_trace_status("web_search", result, True) == "warning"
        assert core._tool_trace_warnings("web_search", result, True) == ["暂时没有找到有效结果。"]
        assert core._tool_trace_metadata("web_search", {"query": "不存在的主题"}, result)["resultCount"] == 0

    def test_web_search_response_includes_clickable_sources(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "搜索 AI 工程师趋势"))
        result = [p for e, p in events if e == "result"][0]

        assert result.sources == [
            {
                "id": 1,
                "kind": "web",
                "title": "搜索结果",
                "url": "https://example.com",
                "snippet": "AI 工程师趋势",
            }
        ]
        assert "[搜索结果]" not in result.message  # The UI renders result.sources once.

    def test_terminal_rag_search_skips_llm_continue_before_answer_loading(self, monkeypatch: pytest.MonkeyPatch) -> None:
        core = make_core_with_mock_tools()

        def mock_search_knowledge(query=None, **kwargs):
            return {
                "query": query,
                "collection": "creference",
                "count": 1,
                "results": [
                    {
                        "title": "malloc",
                        "section": "Return value",
                        "url": "https://en.cppreference.com/w/c/memory/malloc",
                        "snippet": "On success, returns a pointer to the allocated memory.",
                        "collection": "creference",
                    }
                ],
            }

        core.registry.register(
            name="search_knowledge",
            description="检索知识库",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            handler=mock_search_knowledge,
            category="query",
            display_name="知识库检索",
            summary_handler=lambda result: f"知识库检索返回 {result.get('count')} 条结果",
        )
        monkeypatch.setattr(core.engine, "mode", "llm")
        monkeypatch.setattr(
            core,
            "_should_continue_with_llm",
            lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("terminal plans should not call LLM continuation")),
        )
        monkeypatch.setattr(core, "_plan", lambda ctx, msg: ["search_knowledge"])
        monkeypatch.setattr(
            core,
            "_decide",
            lambda ctx, msg, current_step=None: {
                "action": "tool_call",
                "tool": "search_knowledge",
                "arguments": {"query": msg},
                "reasoning": "use rag",
            },
        )

        events = list(core.run(AgentContext(candidate=sample_candidate()), "malloc 成功时返回什么"))
        trace_steps = [p for e, p in events if e == "trace"]
        sequence = [(step.step, step.status) for step in trace_steps]

        observe_index = sequence.index(("agent.observe", "completed"))
        continue_index = sequence.index(("agent.continue", "completed"))
        answer_running_index = sequence.index(("agent.answer", "running"))

        assert observe_index < continue_index < answer_running_index

    def test_search_knowledge_default_query_uses_user_message_not_profile(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        ctx.candidate["targetRole"] = "后端工程师"

        args = core._default_arguments("search_knowledge", ctx, "请用知识库检索 malloc 和 calloc 的区别")

        assert "malloc" in args["query"]
        assert "calloc" in args["query"]
        assert args["query"] != "后端工程师"

    def test_web_search_summary_marks_provider_answer_non_authoritative(self) -> None:
        summary = _summary_web_search({
            "query": "OpenAI最新旗舰模型token价格",
            "count": 1,
            "answer": "The latest flagship model is GPT-5.4.",
            "results": [{"title": "API Pricing | OpenAI", "url": "https://openai.com/api/pricing/"}],
        })

        assert "搜索服务摘要（需与结果核对）" in summary
        assert "AI 摘要" not in summary

    def test_web_search_response_prompt_prioritizes_authoritative_sources(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        ctx.add_tool_result(
            "web_search",
            {
                "query": "OpenAI最新旗舰模型token价格",
                "count": 1,
                "answer": "The latest flagship model is GPT-5.4.",
                "results": [
                    {
                        "title": "API Pricing | OpenAI",
                        "url": "https://openai.com/api/pricing/",
                        "content": "GPT-5.5 Input $5.00 Cached input $0.50 Output $30.00",
                    }
                ],
            },
        )
        prompt = core._build_tool_response_prompt(
            ctx,
            "帮我查一下opnai最新旗舰模型token的价格",
            {"reasoning": "test"},
            ["联网搜索「OpenAI最新旗舰模型token价格」返回 1 条结果"],
            core._extract_web_sources(ctx),
        )

        assert "搜索服务摘要只作为线索" in prompt
        assert "优先采用权威来源" in prompt
        assert "input、cached input、output 不能互相替代" in prompt

    def test_url_message_fetches_webpage_with_full_query(self) -> None:
        core = make_core_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        url = "https://join.qq.com/post.html?query=p_2,p_1"

        events = list(core.run(ctx, f"帮我总结这个页面：{url}"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.tool.fetch_webpage" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("fetch_webpage")["url"] == url
        completed = [
            t for t in trace_steps
            if t.step == "agent.tool.fetch_webpage" and t.status == "completed"
        ][0]
        assert completed.metadata["url"] == url
        assert completed.metadata["title"] == "腾讯校园招聘"
        assert result.sources == [
            {
                "id": 1,
                "kind": "web",
                "title": "腾讯校园招聘",
                "url": url,
                "snippet": "腾讯校园招聘页面，包含岗位详情、招聘流程、工作地点和 FAQ。",
            }
        ]

    def test_url_hard_rule_overrides_bad_llm_chat_intent(self) -> None:
        base_core = make_core_with_mock_tools()
        core = AgentCore(engine=FakeChatIntentEngine(), registry=base_core.registry)
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "帮我总结这个页面：https://join.qq.com/post.html?query=p_2,p_1"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.intent_gate" and "网页抓取" in t.summary for t in trace_steps)
        assert any(t.step == "agent.tool.fetch_webpage" and t.status == "completed" for t in trace_steps)

    def test_inline_citations_are_clickable_and_replace_partial_model_source_links(self) -> None:
        core = make_core_with_mock_tools()
        sources = [
            {"id": 1, "title": "来源一", "url": "https://example.com/1", "snippet": ""},
            {"id": 2, "title": "来源二", "url": "https://example.com/2", "snippet": ""},
            {"id": 3, "title": "来源三", "url": "https://example.com/3", "snippet": ""},
            {"id": 4, "title": "来源四", "url": "https://example.com/4", "snippet": ""},
        ]
        text = "\n".join([
            "根据搜索结果，岗位招聘总量下降 8% [^1]，相关岗位下降 33% [^4]。",
            "",
            "你可以直接点击以下标题详细阅读原文：",
            "",
            "1. [来源一](https://example.com/1) [^1]",
            "2. [来源二](https://example.com/2) [^2]",
            "3. [来源三](https://example.com/3) [^3]",
            "",
            "## 结合你的情况",
            "你的后端经验可以迁移到 AI 工程化方向。",
        ])

        output = core._ensure_source_links(text, sources)

        assert "你可以直接点击以下标题详细阅读原文" not in output
        assert "[来源一](https://example.com/1) [^1]" not in output
        assert "[[^1]](<https://example.com/1>)" in output
        assert "[[^2]](<https://example.com/4>)" not in output
        assert "[[^4]](<https://example.com/4>)" in output
        assert "**参考来源**" not in output
        assert "4. [来源四](<https://example.com/4>)" not in output
        assert "## 结合你的情况" in output

    def test_direct_reply_strips_stale_non_numeric_citation_marker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        core = make_core_with_mock_tools()
        monkeypatch.setattr(core, "_plan", lambda ctx, msg: [])
        monkeypatch.setattr(
            core,
            "_generate_direct_reply",
            lambda ctx, msg: "根据之前搜索到的信息，初级AI工程师在美国的年薪大约为10万到14万美元 [^from previous search]。",
        )

        events = list(core.run(AgentContext(), "请复述一下初级AI工程师美国年薪"))
        result = [p for e, p in events if e == "result"][0]

        assert "[^from previous search]" not in result.message
        assert result.message == "根据之前搜索到的信息，初级AI工程师在美国的年薪大约为10万到14万美元。"


class TestMatchWorkflowIntent:
    def test_requests_match_phrases(self) -> None:
        assert _user_message_requests_match_workflow("帮我岗位匹配")
        assert _user_message_requests_match_workflow("帮我做岗位匹配")
        assert _user_message_requests_match_workflow("帮我匹配岗位")
        assert _user_message_requests_match_workflow("找工作")
        assert not _user_message_requests_match_workflow("你好")
        assert not _user_message_requests_match_workflow("不要匹配")


class TestResumeWorkflowIntent:
    def test_resume_visibility_is_not_resume_workflow(self) -> None:
        assert not _user_message_requests_resume_workflow("你看的到我的简历吗")
        assert not _user_message_requests_resume_workflow("收到我的简历了吗")
        assert _user_message_requests_resume_workflow("帮我优化简历")
        assert _user_message_requests_resume_workflow("帮我看看简历哪里有问题")
