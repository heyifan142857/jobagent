from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from langchain_core.tools import StructuredTool

from ..llm import NarrativeEngine
from ..tool_execution import ToolExecutionConfig, ToolExecutor
from .registry import ToolRegistry

WORKFLOW_AUDIT_USER_ID = "workflow"


class BaseAgentRuntime:
    """Shared runtime capabilities for LLM-driven agents.

    This class owns tool scoping, tool execution, confirmation handling, and
    generic result presentation. Domain-specific planning and response logic
    stays in concrete agents such as AgentCore or InterviewAgent.
    """

    def __init__(
        self,
        engine: NarrativeEngine,
        registry: ToolRegistry,
        allowed_tools: Iterable[str] | None = None,
        *,
        tool_running_summaries: dict[str, str] | None = None,
        user_id: str = "default-user",
    ) -> None:
        self.engine = engine
        self.registry = registry.subset(set(allowed_tools)) if allowed_tools is not None else registry
        self.tool_running_summaries = tool_running_summaries or {}
        self.user_id = user_id

    @staticmethod
    def sanitize_tool_result(value: Any, max_str_len: int = 100_000) -> Any:
        return ToolExecutor.sanitize_result(value, max_str_len)

    def execute_tool(self, name: str, arguments: dict, context: Any | None = None, *, confirmed: bool = False) -> Any:
        return ToolExecutor().execute_registry_tool(
            self.registry, self._execution_config(name, arguments, context, confirmed),
        )

    def _execution_config(self, name: str, arguments: dict, context: Any, confirmed: bool) -> ToolExecutionConfig:
        return ToolExecutionConfig(
            tool_name=name,
            arguments=arguments,
            session_id=getattr(context, "session_id", None),
            user_id=self.user_id,
            sanitize_result=True,
            sanitize_error=True,
            enforce_confirmation=True,
            confirmed=confirmed,
            failure_mode="return_error",
        )

    def execute_workflow_tool(
        self,
        tool: StructuredTool,
        arguments: dict[str, Any],
        *,
        source: str,
        session_id: int | None = None,
        user_id: str | None = None,
    ) -> Any:
        """Execute a workflow StructuredTool through the shared audit path."""
        return ToolExecutor().execute_structured_tool(
            tool,
            ToolExecutionConfig(
                tool_name=tool.name,
                audit_name=f"{source}:{tool.name}",
                arguments=arguments,
                session_id=session_id,
                user_id=user_id or WORKFLOW_AUDIT_USER_ID,
                failure_mode="raise",
            ),
        )

    def tool_result_success(self, result: Any) -> bool:
        return not (
            isinstance(result, dict)
            and (
                "error" in result
                or result.get("requiresConfirmation") is True
            )
        )

    def tool_requires_confirmation(self, result: Any) -> bool:
        return isinstance(result, dict) and result.get("requiresConfirmation") is True

    def confirmation_required_reply(self, tool_name: str, arguments: dict, result: dict) -> str:
        label = self.workflow_label(tool_name)
        risk = str(result.get("risk") or "medium")
        return (
            f"{label}需要你确认后才能执行。\n\n"
            f"- 风险级别：{risk}\n"
            f"- 工具：`{tool_name}`\n\n"
            "确认后我再继续执行该操作。"
        )

    def summarize_tool_result(self, tool_name: str, result: Any) -> str:
        if self.tool_requires_confirmation(result):
            return f"{self.workflow_label(tool_name)}需要用户确认后才能执行。"
        if self.registry.has(tool_name):
            return self.registry.get(tool_name).summarize_result(result)
        if isinstance(result, dict) and "error" in result:
            return f"执行出错：{result['error']}"
        return "已完成"

    def workflow_label(self, tool_name: str) -> str:
        if self.registry.has(tool_name):
            return self.registry.get(tool_name).label()
        return tool_name

    def tool_sequence_label(self, tool_names: list[str]) -> str:
        labels = [self.workflow_label(name) for name in tool_names if name]
        return " -> ".join(labels) if labels else "无需额外处理"

    def tool_running_summary(self, tool_name: str) -> str:
        return self.tool_running_summaries.get(tool_name, f"正在处理{self.workflow_label(tool_name)}...")
