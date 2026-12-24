"""Audit logging for tools invoked from LangGraph / workflow code (not AgentCore._execute_tool)."""

from __future__ import annotations

from typing import Any

from langchain_core.tools import StructuredTool

from .agent.runtime import WORKFLOW_AUDIT_USER_ID
from .tool_execution import ToolExecutionConfig, ToolExecutor


def invoke_tool_logged(
    tool: StructuredTool,
    arguments: dict[str, Any],
    *,
    source: str,
    session_id: int | None = None,
    user_id: str | None = None,
) -> Any:
    """Invoke a StructuredTool and append one row to ``tool_call_log`` (same store as Agent path)."""
    tool_label = f"{source}:{tool.name}"
    return ToolExecutor().execute_structured_tool(
        tool,
        ToolExecutionConfig(
            tool_name=tool.name,
            audit_name=tool_label,
            arguments=arguments,
            session_id=session_id,
            user_id=user_id or WORKFLOW_AUDIT_USER_ID,
            failure_mode="raise",
        ),
    )
