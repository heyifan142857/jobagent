from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal


ToolCategory = Literal["workflow", "query", "memory", "utility"]
ToolRisk = Literal["low", "medium", "high"]
ToolSummaryHandler = Callable[[Any], str]
ToolResponseHandler = Callable[[Any, str], str]
ToolPlanAdjustmentHandler = Callable[[Any, Any], dict | None]


@dataclass(frozen=True)
class ToolSpec:
    """Single source of truth for an LLM-callable tool.

    The same spec can feed the chat tool registry, OpenAI-style function schemas,
    future agent-specific allowlists, and workflow adapters.
    """

    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    category: ToolCategory = "workflow"
    display_name: str | None = None
    summary_handler: ToolSummaryHandler | None = None
    response_handler: ToolResponseHandler | None = None
    plan_adjustment_handler: ToolPlanAdjustmentHandler | None = None
    risk: ToolRisk = "low"
    tags: tuple[str, ...] = ()
    llm_exposed: bool = True
    requires_confirmation: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    stream_handler: Callable[..., Any] | None = None

    def openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def label(self) -> str:
        return self.display_name or self.name

    def brief(self) -> str:
        props = self.parameters.get("properties", {})
        param_hint = ", ".join(props.keys())
        return f"{self.name}({param_hint}) - {self.description}"

    def to_langchain_tool(self) -> Any:
        """Build a LangChain StructuredTool from the same callable metadata."""
        from langchain_core.tools import StructuredTool

        return StructuredTool.from_function(
            func=self.handler,
            name=self.name,
            description=self.description,
        )
