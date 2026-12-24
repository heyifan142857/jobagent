import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import llm as llm_module
from app.agent import MultiAgentOrchestrator, AgentContext
from app.agent.intent_gate import user_message_requests_match_workflow, user_message_requests_resume_workflow
from app.agent.chat_tool_runtime import ChatToolRuntime
from app.agent.source_links import ensure_source_links
from app.agent.registry import ToolRegistry
from app.agent.tools import _summary_read_artifact, _summary_web_search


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


def make_orchestrator_with_mock_tools() -> MultiAgentOrchestrator:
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
    return MultiAgentOrchestrator(engine=NarrativeEngine(), registry=registry)


def test_read_artifact_summary_uses_file_name() -> None:
    assert _summary_read_artifact({"artifact": {"id": "resume_1", "fileName": "resume.pdf"}}) == "已读取文件：resume.pdf"


def test_fetch_webpage_zero_content_trace_is_warning() -> None:
    core = ChatToolRuntime(llm_module.NarrativeEngine(), ToolRegistry())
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


class TestMultiAgentOrchestratorPlanAndExecute:
    def test_plan_heuristic_match_and_resume(self):
        core = make_orchestrator_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "帮我匹配岗位然后优化简历"))

        trace_steps = [p for e, p in events if e == "trace"]
        result = [p for e, p in events if e == "result"][0]

        # 验证计划生成
        assert any(t.step == "agent.orchestrator.plan" for t in trace_steps)

        # 验证多步执行
        assert any(t.step == "agent.tool.match_jobs" and t.status == "completed" for t in trace_steps)
        assert any(t.step == "agent.tool.generate_resume" and t.status == "completed" for t in trace_steps)

        # 验证 workflow 内部 trace 被透传
        assert any(t.step == "react.parse_resume" for t in trace_steps)
        assert any(t.step == "resume.parse" for t in trace_steps)

        # 验证工作流阶段
        assert any(t.step == "agent.stage.workflow" for t in trace_steps)

        # 验证业务结果
        assert result.match is not None
        assert result.resume is not None

    def test_plan_heuristic_single_intent(self):
        core = make_orchestrator_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "帮我匹配岗位"))

        trace_steps = [p for e, p in events if e == "trace"]
        result = [p for e, p in events if e == "result"][0]

        assert any(t.step == "agent.tool.match_jobs" for t in trace_steps)
        assert not any(t.step == "agent.tool.generate_resume" for t in trace_steps)
        assert result.match is not None

    def test_runtime_allowed_tools_scope_filters_registry(self):
        registry = ToolRegistry()
        registry.register("allowed", "Allowed.", {"type": "object", "properties": {}}, lambda: "ok")
        registry.register("blocked", "Blocked.", {"type": "object", "properties": {}}, lambda: "bad")

        from app.llm import NarrativeEngine

        core = ChatToolRuntime(engine=NarrativeEngine(), registry=registry, allowed_tools={"allowed"})

        assert core.registry.has("allowed")
        assert not core.registry.has("blocked")

    def test_chat_heuristic_fallback(self):
        core = make_orchestrator_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "你好"))

        result = [p for e, p in events if e == "result"][0]
        assert "你好" in result.message or "求职助手" in result.message

    def test_interview_start_intent_tolerates_spaces(self) -> None:
        core = make_orchestrator_with_mock_tools()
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
        core = make_orchestrator_with_mock_tools()
        monkeypatch.setattr(
            "app.agent.workflow_executor.build_workflow_planned_args",
            lambda **kwargs: ({
                "interviewType": "system_design",
                "rounds": 8,
                "focusInstructions": ["high concurrency", "cache"],
            }, "llm"),
        )
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "开始模拟面试"))

        result = [p for e, p in events if e == "result"][0]
        action = result.actions[0]
        assert action.action_type == "start_interview"
        assert action.interview_config
        assert action.interview_config["interviewType"] == "system_design"
        assert action.interview_config["rounds"] == 8
        assert action.interview_config["focusInstructions"] == ["high concurrency", "cache"]
        assert action.interview_config["recommendationReason"]

    def test_interview_preparation_question_does_not_start_interview(self) -> None:
        core = make_orchestrator_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        events = list(core.run(ctx, "面试需要准备什么"))

        result = [p for e, p in events if e == "result"][0]
        assert "选择练习方式" not in result.message
        assert result.interview is None
        trace_steps = [p for e, p in events if e == "trace"]
        assert not any(t.step == "agent.interview_choice" for t in trace_steps)
        assert not any(t.step == "agent.tool.start_interview" for t in trace_steps)

    def test_resume_visibility_question_does_not_generate_resume(self) -> None:
        core = make_orchestrator_with_mock_tools()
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

    def test_short_web_search_follow_up_uses_previous_user_question(self) -> None:
        core = make_orchestrator_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())
        ctx.add_user_message("今年上半年四六级什么时候考")
        ctx.add_assistant_message("具体日期每年由教育部考试中心公布。")

        events = list(core.run(ctx, "帮我搜索一下"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.tool.web_search" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("web_search")["query"] == "今年上半年四六级什么时候考"

    def test_explicit_web_search_query_is_not_replaced_by_candidate_role(self) -> None:
        core = make_orchestrator_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "搜索 AI 工程师趋势"))
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.tool.web_search" and t.status == "completed" for t in trace_steps)
        assert ctx.get_tool_result("web_search")["query"] == "AI 工程师趋势"

    def test_current_date_question_uses_local_clock(self, monkeypatch) -> None:
        monkeypatch.setattr("app.agent.response_composer.get_current_date_string", lambda: "2026年6月5日")
        core = make_orchestrator_with_mock_tools()
        ctx = AgentContext(candidate=sample_candidate())

        events = list(core.run(ctx, "今天是几号"))
        result = [p for e, p in events if e == "result"][0]
        trace_steps = [p for e, p in events if e == "trace"]

        assert any(t.step == "agent.intent_plan" for t in trace_steps)
        assert not any(t.step == "agent.tool.web_search" for t in trace_steps)
        assert result.message == "2026年6月5日"

    def test_web_search_trace_metadata_includes_query_and_titles(self) -> None:
        core = make_orchestrator_with_mock_tools()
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
        core = ChatToolRuntime(llm_module.NarrativeEngine(), ToolRegistry())
        result = {"query": "不存在的主题", "count": 0, "results": []}

        assert core._tool_trace_status("web_search", result, True) == "warning"
        assert core._tool_trace_warnings("web_search", result, True) == ["暂时没有找到有效结果。"]
        assert core._tool_trace_metadata("web_search", {"query": "不存在的主题"}, result)["resultCount"] == 0

    def test_web_search_response_includes_clickable_sources(self) -> None:
        core = make_orchestrator_with_mock_tools()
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

    def test_web_search_summary_marks_provider_answer_non_authoritative(self) -> None:
        summary = _summary_web_search({
            "query": "OpenAI最新旗舰模型token价格",
            "count": 1,
            "answer": "The latest flagship model is GPT-5.4.",
            "results": [{"title": "API Pricing | OpenAI", "url": "https://openai.com/api/pricing/"}],
        })

        assert "搜索服务摘要（需与结果核对）" in summary
        assert "AI 摘要" not in summary

    def test_url_message_fetches_webpage_with_full_query(self) -> None:
        core = make_orchestrator_with_mock_tools()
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
                "kind": "webpage",
                "title": "腾讯校园招聘",
                "url": url,
                "snippet": "腾讯校园招聘页面，包含岗位详情、招聘流程、工作地点和 FAQ。",
            }
        ]

    def test_inline_citations_are_clickable_and_replace_partial_model_source_links(self) -> None:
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

        output = ensure_source_links(text, sources)

        assert "你可以直接点击以下标题详细阅读原文" not in output
        assert "[来源一](https://example.com/1) [^1]" not in output
        assert "[[^1]](<https://example.com/1>)" in output
        assert "[[^2]](<https://example.com/4>)" not in output
        assert "[[^4]](<https://example.com/4>)" in output
        assert "**参考来源**" not in output
        assert "4. [来源四](<https://example.com/4>)" not in output
        assert "## 结合你的情况" in output


class TestMatchWorkflowIntent:
    def test_requests_match_phrases(self) -> None:
        assert user_message_requests_match_workflow("帮我岗位匹配")
        assert user_message_requests_match_workflow("帮我做岗位匹配")
        assert user_message_requests_match_workflow("帮我匹配岗位")
        assert user_message_requests_match_workflow("找工作")
        assert not user_message_requests_match_workflow("你好")
        assert not user_message_requests_match_workflow("不要匹配")


class TestResumeWorkflowIntent:
    def test_resume_visibility_is_not_resume_workflow(self) -> None:
        assert not user_message_requests_resume_workflow("你看的到我的简历吗")
        assert not user_message_requests_resume_workflow("收到我的简历了吗")
        assert user_message_requests_resume_workflow("帮我优化简历")
        assert user_message_requests_resume_workflow("帮我看看简历哪里有问题")
