"""Shared execution and tracing for chat tools, without a planning loop."""

from __future__ import annotations

import re
from collections.abc import Callable, Generator, Iterable
from time import perf_counter
from typing import Any

from ..tool_execution import ToolExecutor
from ..llm import NarrativeEngine
from ..models import TraceStep
from .chat_execution import elapsed_ms
from .context import AgentContext
from .context_adapter import ChatContextAdapter
from .intent_gate import extract_first_url, intent_text, is_chat_only_intent
from .registry import ToolRegistry
from .runtime import BaseAgentRuntime


_SEARCH_TRACE_TOOLS = frozenset({"web_search", "search_jobs", "search_external_jobs", "search_interview_experiences", "search_interview_questions"})

_TOOL_RUNNING_SUMMARIES = {
    "match_jobs": "正在根据你的档案匹配岗位...",
    "generate_resume": "正在生成简历优化建议...",
    "start_interview": "正在准备模拟面试...",
    "search_jobs": "正在检索本地岗位...",
    "search_external_jobs": "正在检索外部岗位...",
    "get_job_detail": "正在读取岗位详情...",
    "fetch_job_jd": "正在读取岗位 JD...",
    "apply_zizai_job": "正在提交岗位投递...",
    "search_interview_experiences": "正在检索面经...",
    "search_interview_questions": "正在检索面试题...",
    "read_portrait": "正在读取求职档案...",
    "read_user_profile": "正在读取长期档案...",
    "propose_profile_update": "正在自动更新长期档案...",
    "commit_profile_update": "正在保存档案更新...",
    "update_portrait": "正在更新求职档案...",
    "list_artifacts": "正在查看上下文文件...",
    "read_artifact": "正在读取上下文文件...",
    "web_search": "正在联网搜索相关信息...",
    "fetch_webpage": "正在抓取网页内容...",
    "get_current_date": "正在获取当前日期...",
}


class ChatToolRuntime(BaseAgentRuntime):
    def __init__(self, engine: NarrativeEngine, registry: ToolRegistry, allowed_tools: Iterable[str] | None = None):
        super().__init__(engine, registry, allowed_tools, tool_running_summaries=_TOOL_RUNNING_SUMMARIES)
        self.context_adapter = ChatContextAdapter()

    @staticmethod
    def collect_traces(events, traces: list[TraceStep]):
        """Forward progress while preserving the generator's return value."""
        while True:
            try:
                event, trace = next(events)
            except StopIteration as done:
                return done.value
            traces.append(trace)
            yield event, trace

    @staticmethod
    def _forbidden_result(tool_name: str, context: AgentContext) -> dict[str, Any] | None:
        from .intent_constraints import IntentConstraints, forbidden_tool_names

        raw_constraints = getattr(context, "intent_constraints", None)
        constraints = (
            IntentConstraints.from_dict(raw_constraints)
            if isinstance(raw_constraints, dict)
            else raw_constraints
        )
        blocked = forbidden_tool_names(constraints)
        if tool_name not in blocked and "*" not in blocked:
            return None
        return {
            "status": "blocked",
            "success": False,
            "blockedByUserConstraint": True,
            "message": "用户本轮明确要求不执行该操作，已停止调用。",
            "tool": tool_name,
        }

    @staticmethod
    def _blocked_events(payload: dict[str, Any]):
        if False:
            yield None
        return payload

    def execute_events(self, tool_name: str, arguments: dict, context: AgentContext, *, confirmed=False):
        blocked = self._forbidden_result(tool_name, context)
        if blocked is not None:
            return self._blocked_events(blocked)
        if tool_name in {"propose_profile_update", "commit_profile_update", "read_user_profile"}:
            arguments = {**arguments, "user_id": context.profile_user_id or "default-user", "session_id": context.session_id}
        return ToolExecutor().execute_registry_events(
            self.registry, self._execution_config(tool_name, arguments, context, confirmed),
        )

    def run_tool(
        self, tool_name: str, resolved_args: dict, context: AgentContext, *, metadata: dict[str, Any],
        confirmed: bool = False,
        before_invoke: Callable[[], None] | None = None,
    ) -> Generator[tuple[str, TraceStep], None, Any]:
        """Emit progress and record exactly one tool call and observation."""
        blocked = self._forbidden_result(tool_name, context)
        if blocked is not None:
            return blocked
        yield "trace", TraceStep(
            step=f"agent.tool.{tool_name}", status="running", toolCalls=[tool_name],
            summary=self.tool_running_summary(tool_name),
            metadata={**self._tool_trace_metadata(tool_name, resolved_args, context=context), **metadata},
        )
        streamed = self.registry.get(tool_name).stream_handler is not None
        if before_invoke is not None:
            before_invoke()
        started = perf_counter()
        if context.logger:
            context.logger.log_diagnostic("tool_call", {"tool": tool_name})
        result = yield from self.execute_events(tool_name, resolved_args, context, confirmed=confirmed)
        duration = elapsed_ms(started)
        success = self._tool_result_success(result)
        status = "waiting_confirmation" if self.tool_requires_confirmation(result) else ("success" if success else "failed")
        summary = self._summarize_tool_result(tool_name, result)
        tool_call_id = context.add_tool_call(
            tool_name,
            resolved_args,
            result,
            success=success,
            summary=summary,
        )
        context.add_observation(summary, tool_call_id=tool_call_id, data=result if isinstance(result, dict) else {})
        if context.logger:
            context.logger.log_diagnostic("tool_result", {
                "tool": tool_name, "success": success, "durationMs": duration, "toolStatus": status,
            })

        yield "trace", TraceStep(
            step=f"agent.tool.{tool_name}",
            status=self._tool_trace_status(tool_name, result, success),
            summary=summary,
            toolCalls=[tool_name],
            warnings=self._tool_trace_warnings(tool_name, result, success),
            metadata={**self._tool_trace_metadata(tool_name, resolved_args, result, context),
                      "durationMs": duration, "toolStatus": status},
        )

        if not streamed and isinstance(result, dict) and isinstance(result.get("trace"), list):
            for item in result["trace"]:
                if isinstance(item, dict):
                    yield "trace", TraceStep.model_validate(item)

        return result

    def _tool_trace_metadata(
        self,
        tool_name: str,
        arguments: dict,
        result: Any | None = None,
        context: AgentContext | None = None,
    ) -> dict[str, Any]:
        metadata: dict[str, Any] = {"toolName": tool_name}
        if tool_name == "web_search":
            query = str((result or {}).get("query") if isinstance(result, dict) else arguments.get("query") or "").strip()
            if query:
                metadata["query"] = query
            if isinstance(result, dict):
                count = self._search_result_count(tool_name, result)
                if count is not None:
                    metadata["resultCount"] = count
                results = []
                for item in (result.get("results") or [])[:3]:
                    if not isinstance(item, dict):
                        continue
                    title = str(item.get("title") or "").strip()
                    url = str(item.get("url") or "").strip()
                    if title or url:
                        results.append({"title": title or url, "url": url})
                if results:
                    metadata["results"] = results
        elif tool_name == "fetch_webpage":
            url = str((result or {}).get("url") if isinstance(result, dict) else arguments.get("url") or "").strip()
            if url:
                metadata["url"] = url
            if isinstance(result, dict):
                title = str(result.get("title") or "").strip()
                if title:
                    metadata["title"] = title
                status_code = result.get("status_code")
                if isinstance(status_code, int):
                    metadata["statusCode"] = status_code
                content_length = result.get("content_length")
                if isinstance(content_length, int):
                    metadata["contentLength"] = content_length
                render_method = result.get("render_method")
                if render_method:
                    metadata["renderMethod"] = render_method
                js_render_error = str(result.get("js_render_error") or "").strip()
                if js_render_error:
                    metadata["jsRenderError"] = js_render_error
                js_render_skipped = str(result.get("js_render_skipped") or "").strip()
                if js_render_skipped:
                    metadata["jsRenderSkipped"] = js_render_skipped
        elif tool_name in _SEARCH_TRACE_TOOLS:
            query = str(arguments.get("query") or "").strip()
            if query:
                metadata["query"] = query
            count = self._search_result_count(tool_name, result)
            if count is not None:
                metadata["resultCount"] = count
        elif tool_name == "read_artifact":
            artifact_id = str(arguments.get("artifact_id") or arguments.get("artifactId") or "").strip()
            artifact = None
            if isinstance(result, dict) and isinstance(result.get("artifact"), dict):
                artifact = result["artifact"]
            elif context is not None and artifact_id:
                artifact = context.get_artifact(artifact_id)
            if artifact_id:
                metadata["artifactId"] = artifact_id
            if isinstance(artifact, dict):
                file_name = str(
                    artifact.get("fileName")
                    or artifact.get("filename")
                    or artifact.get("title")
                    or artifact.get("id")
                    or ""
                ).strip()
                if file_name:
                    metadata["fileName"] = file_name
        if self._tool_requires_confirmation(result):
            metadata["requiresConfirmation"] = True
            if isinstance(result, dict):
                metadata["risk"] = result.get("risk")
        return {key: value for key, value in metadata.items() if value not in ("", [], None)}

    def _tool_trace_status(self, tool_name: str, result: Any, success: bool) -> str:
        if self._tool_requires_confirmation(result):
            return "warning"
        if not success:
            return "warning"
        if tool_name == "fetch_webpage" and isinstance(result, dict):
            if (
                result.get("js_render_error")
                or result.get("js_render_skipped")
                or result.get("warning")
                or result.get("content_length") == 0
            ):
                return "warning"
        if tool_name in _SEARCH_TRACE_TOOLS and self._search_result_count(tool_name, result) == 0:
            return "warning"
        return "completed"

    def _tool_trace_warnings(self, tool_name: str, result: Any, success: bool) -> list[str]:
        if self._tool_requires_confirmation(result):
            return ["该工具需要用户确认后才能执行。"]
        if not success and isinstance(result, dict) and result.get("error"):
            return [str(result["error"])]
        if tool_name == "fetch_webpage" and isinstance(result, dict):
            warnings = []
            if result.get("warning"):
                warnings.append(str(result["warning"]))
            if result.get("js_render_error"):
                warnings.append(f"JS 渲染失败：{result['js_render_error']}")
            if result.get("js_render_skipped"):
                warnings.append(str(result["js_render_skipped"]))
            if result.get("content_length") == 0 and not warnings:
                warnings.append("未从网页提取到正文内容。")
            return warnings
        if tool_name in _SEARCH_TRACE_TOOLS and self._search_result_count(tool_name, result) == 0:
            return ["暂时没有找到有效结果。"]
        return []

    def _tool_result_success(self, result: Any) -> bool:
        return self.tool_result_success(result)

    def _tool_requires_confirmation(self, result: Any) -> bool:
        return self.tool_requires_confirmation(result)

    def _confirmation_required_reply(self, tool_name: str, arguments: dict, result: dict) -> str:
        return self.confirmation_required_reply(tool_name, arguments, result)

    def _search_result_count(self, tool_name: str, result: Any | None) -> int | None:
        if tool_name not in _SEARCH_TRACE_TOOLS:
            return None
        if isinstance(result, list):
            return len(result)
        if not isinstance(result, dict):
            return None
        if isinstance(result.get("count"), int):
            return int(result["count"])
        if isinstance(result.get("results"), list):
            return len(result["results"])
        if isinstance(result.get("jobs"), list):
            return len(result["jobs"])
        if isinstance(result.get("items"), list):
            return len(result["items"])
        return None

    def _execute_tool(self, name: str, arguments: dict, context: Any | None = None, *, confirmed: bool = False) -> Any:
        return self.execute_tool(name, arguments, context, confirmed=confirmed)

    def _resolve_arguments(self, tool_name: str, args: dict, context: AgentContext) -> dict:
        return self.context_adapter.resolve_tool_arguments(tool_name, args, context)

    def _default_arguments(self, tool_name: str, context: AgentContext, message: str | None = None) -> dict:
        args = self.context_adapter.default_tool_arguments(
            tool_name,
            context,
            message=message,
            registry=self.registry,
            infer_query=lambda name, ctx, msg: (
                self._infer_web_search_query(ctx, msg)
                if name == "web_search"
                else self._infer_knowledge_search_query(msg)
                if name == "search_knowledge"
                else self.context_adapter.infer_search_query(ctx, message=msg)
            ),
            extract_url=extract_first_url,
        )
        if tool_name == "search_knowledge" and not str(args.get("query") or "").strip():
            query = self._infer_knowledge_search_query(message)
            if query:
                args["query"] = query
        return args

    def _candidate_from_profile(self, context: AgentContext) -> dict | None:
        return self.context_adapter.candidate_from_profile(context)

    def _merge_candidates(self, primary: dict | None, secondary: dict | None) -> dict | None:
        return self.context_adapter.merge_candidates(primary, secondary)

    def _candidate_from_portrait(self, context: AgentContext) -> dict | None:
        return self.context_adapter.candidate_from_portrait(context)

    def _infer_search_query(self, context: AgentContext) -> str:
        return self.context_adapter.infer_search_query(context)

    def _infer_knowledge_search_query(self, message: str | None) -> str:
        raw = (message or "").strip()
        if not raw:
            return ""
        query = re.sub(
            r"^(?:请|麻烦|能不能|可以)?(?:你)?(?:帮我|帮忙)?(?:用|从)?(?:知识库|rag|RAG|导入文档|资料库)?(?:中)?(?:检索|搜索|查找|查询|查|搜)(?:一下|一查|查|搜)?[：:\s]*",
            "",
            raw,
            flags=re.IGNORECASE,
        ).strip()
        return query or raw

    def _normalize_decision_arguments(
        self,
        decision: dict,
        context: AgentContext,
        message: str,
        current_step: str | None,
    ) -> dict | None:
        if decision.get("action") != "tool_call":
            return decision
        tool_name = str(decision.get("tool") or current_step or "")
        if tool_name == "fetch_webpage":
            arguments = dict(decision.get("arguments") or {})
            url = str(arguments.get("url") or "").strip() or extract_first_url(message)
            if not url:
                return {
                    "reasoning": "网页抓取缺少明确 URL。",
                    "action": "reply",
                    "content": "请把要总结或分析的网页链接发给我。",
                }
            arguments["url"] = url
            decision["arguments"] = arguments
            return decision
        if tool_name != "web_search":
            return decision

        arguments = dict(decision.get("arguments") or {})
        query = str(arguments.get("query") or "").strip()
        inferred = self._infer_web_search_query(context, message)
        if (not query or self._is_generic_web_search_query(query)) and inferred:
            arguments["query"] = inferred
        elif not query and not inferred:
            return {
                "reasoning": "联网搜索缺少明确 query，且上下文中没有可继承的搜索主题。",
                "action": "reply",
                "content": "你想让我搜索什么内容？请告诉我关键词或完整问题。",
            }
        decision["arguments"] = arguments
        return decision

    def _infer_web_search_query(self, context: AgentContext, message: str) -> str:
        explicit = self._extract_explicit_web_search_query(message)
        if explicit:
            return explicit
        if self._is_contextual_web_search_request(message):
            return self._previous_substantive_user_message(context, message)
        return (message or "").strip()

    def _extract_explicit_web_search_query(self, message: str) -> str:
        raw = (message or "").strip()
        if not raw:
            return ""
        patterns = (
            r"^(?:请|麻烦|能不能|可以)?(?:你)?(?:帮我|帮忙)?(?:联网|网上|上网)?(?:搜索|搜|查|检索)(?:一下|一查|查|搜)?[：:\s]*(?P<query>.+)$",
            r"^(?:请|麻烦)?(?:查一下|搜一下|搜索一下|查查|搜搜|检索一下)[：:\s]*(?P<query>.+)$",
        )
        for pattern in patterns:
            match = re.match(pattern, raw, flags=re.IGNORECASE)
            if not match:
                continue
            query = re.sub(r"^[，,。.!！?？、\s]+|[，,。.!！?？、\s]+$", "", match.group("query"))
            if query and not self._is_generic_web_search_query(query):
                return query
        return ""

    def _is_contextual_web_search_request(self, message: str) -> bool:
        text = intent_text(message)
        text = re.sub(r"[：:，,。.!！?？、]+$", "", text)
        text = re.sub(r"^(请|麻烦|可以|能不能|你)+", "", text)
        text = text.replace("帮忙", "帮我")
        return text in {
            "搜索",
            "搜索一下",
            "搜",
            "搜一下",
            "帮我搜",
            "帮我搜一下",
            "帮我搜索",
            "帮我搜索一下",
            "查",
            "查一下",
            "帮我查",
            "帮我查一下",
            "检索",
            "检索一下",
            "帮我检索",
            "帮我检索一下",
            "联网搜索",
            "联网查一下",
            "上网查一下",
            "网上搜一下",
        }

    def _is_generic_web_search_query(self, query: str) -> bool:
        text = intent_text(query)
        text = re.sub(r"[：:，,。.!！?？、]+$", "", text)
        return self._is_contextual_web_search_request(query) or text in {"一下", "一查", "查查", "搜搜"}

    def _previous_substantive_user_message(self, context: AgentContext, current_message: str) -> str:
        source = context.conversation_messages or context.history
        skipped_current = False
        for item in reversed(source):
            if item.get("role") != "user":
                continue
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            if not skipped_current and content == (current_message or "").strip():
                skipped_current = True
                continue
            if self._is_contextual_web_search_request(content) or is_chat_only_intent(content):
                continue
            return content
        return ""

    def _summarize_tool_result(self, tool_name: str, result: Any) -> str:
        return self.summarize_tool_result(tool_name, result)

    def _workflow_label(self, tool_name: str) -> str:
        return self.workflow_label(tool_name)

    def _tool_sequence_label(self, tool_names: list[str]) -> str:
        return self.tool_sequence_label(tool_names)

    def _tool_running_summary(self, tool_name: str) -> str:
        return self.tool_running_summary(tool_name)
