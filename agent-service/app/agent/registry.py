from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .tool_spec import ToolSpec

ToolSummaryHandler = Callable[[Any], str]
ToolResponseHandler = Callable[[Any, str], str]
ToolPlanAdjustmentHandler = Callable[[Any, Any], dict | None]


@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: dict
    handler: Callable[..., Any]
    category: str = "workflow"
    display_name: str | None = None
    summary_handler: ToolSummaryHandler | None = None
    response_handler: ToolResponseHandler | None = None
    plan_adjustment_handler: ToolPlanAdjustmentHandler | None = None
    risk: str = "low"
    tags: tuple[str, ...] = ()
    llm_exposed: bool = True
    requires_confirmation: bool = False
    metadata: dict[str, Any] | None = None
    stream_handler: Callable[..., Any] | None = None

    def openai_schema(self) -> dict:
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

    def summarize_result(self, result: Any) -> str:
        if isinstance(result, dict) and "error" in result:
            return f"执行出错：{result['error']}"
        if self.summary_handler:
            return self.summary_handler(result)
        return "已完成"

    def render_response(self, result: Any) -> str:
        if self.response_handler:
            return self.response_handler(result, self.label())
        return f"{self.label()}已执行完毕。若还需要别的帮助，直接说你想做的事即可。"

    def suggest_plan_adjustment(self, context: Any, result: Any) -> dict | None:
        if self.plan_adjustment_handler:
            return self.plan_adjustment_handler(context, result)
        return None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(
        self,
        name: str,
        description: str,
        parameters: dict,
        handler: Callable[..., Any],
        category: str = "workflow",
        display_name: str | None = None,
        summary_handler: ToolSummaryHandler | None = None,
        response_handler: ToolResponseHandler | None = None,
        plan_adjustment_handler: ToolPlanAdjustmentHandler | None = None,
        risk: str = "low",
        tags: tuple[str, ...] = (),
        llm_exposed: bool = True,
        requires_confirmation: bool = False,
        metadata: dict[str, Any] | None = None,
        stream_handler: Callable[..., Any] | None = None,
    ) -> None:
        self._tools[name] = ToolDefinition(
            name=name,
            description=description,
            parameters=parameters,
            handler=handler,
            category=category,
            display_name=display_name,
            summary_handler=summary_handler,
            response_handler=response_handler,
            plan_adjustment_handler=plan_adjustment_handler,
            risk=risk,
            tags=tags,
            llm_exposed=llm_exposed,
            requires_confirmation=requires_confirmation,
            metadata=metadata or {},
            stream_handler=stream_handler,
        )

    def register_spec(self, spec: ToolSpec) -> None:
        self.register(
            spec.name,
            spec.description,
            spec.parameters,
            spec.handler,
            category=spec.category,
            display_name=spec.display_name,
            summary_handler=spec.summary_handler,
            response_handler=spec.response_handler,
            plan_adjustment_handler=spec.plan_adjustment_handler,
            risk=spec.risk,
            tags=spec.tags,
            llm_exposed=spec.llm_exposed,
            requires_confirmation=spec.requires_confirmation,
            metadata=spec.metadata,
            stream_handler=spec.stream_handler,
        )

    def get(self, name: str) -> ToolDefinition:
        if name not in self._tools:
            raise ValueError(f"Tool '{name}' is not registered")
        return self._tools[name]

    def execute(self, name: str, arguments: dict) -> Any:
        tool = self.get(name)
        return tool.handler(**arguments)

    def has(self, name: str) -> bool:
        return name in self._tools

    def all_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def tool_schemas(self) -> list[dict]:
        return [tool.openai_schema() for tool in self._tools.values() if tool.llm_exposed]

    def tool_descriptions_text(self) -> str:
        return "\n".join(f"- {tool.brief()}" for tool in self._tools.values() if tool.llm_exposed)

    def categories(self) -> set[str]:
        return {tool.category for tool in self._tools.values()}

    def tools_by_category(self, category: str) -> list[ToolDefinition]:
        return [t for t in self._tools.values() if t.category == category]

    def subset(self, names: set[str] | list[str] | tuple[str, ...]) -> "ToolRegistry":
        allowed = set(names)
        scoped = ToolRegistry()
        scoped._tools = {name: tool for name, tool in self._tools.items() if name in allowed}
        return scoped


_global_registry: ToolRegistry | None = None


def get_global_registry() -> ToolRegistry:
    global _global_registry
    if _global_registry is None:
        from .tools import register_all

        _global_registry = ToolRegistry()
        register_all(_global_registry)
    return _global_registry
