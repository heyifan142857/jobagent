from __future__ import annotations

import html as _html
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal, Protocol

from langchain_core.tools import StructuredTool

from .agent.registry import ToolRegistry
from .agent.tool_spec import ToolSpec
from .backend_store import get_backend_store


ToolFailureMode = Literal["return_error", "raise"]


class ToolStore(Protocol):
    def append_tool_call(
        self,
        *,
        session_id: int | None,
        user_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None,
        result: Any,
        success: bool,
        error: str | None,
        duration_ms: int,
    ) -> None:
        ...


@dataclass(frozen=True)
class ToolExecutionConfig:
    tool_name: str
    arguments: dict[str, Any]
    session_id: int | None = None
    user_id: str = "default-user"
    audit_name: str | None = None
    sanitize_result: bool = False
    sanitize_error: bool = False
    failure_mode: ToolFailureMode = "return_error"
    enforce_confirmation: bool = False
    confirmed: bool = False
    return_execution_result: bool = False


@dataclass(frozen=True)
class ToolExecutionResult:
    tool_name: str
    ok: bool
    data: Any = None
    error: str | None = None
    duration_ms: int = 0
    requires_confirmation: bool = False
    risk: str = "low"
    arguments: dict[str, Any] | None = None
    audit_name: str | None = None

    def to_legacy(self) -> Any:
        if self.requires_confirmation:
            return {
                "requiresConfirmation": True,
                "tool": self.tool_name,
                "arguments": self.arguments or {},
                "risk": self.risk,
                "message": "该操作需要用户确认后才能执行。",
            }
        if self.ok:
            return self.data
        return {"error": self.error or "Tool execution failed"}


class ToolExecutor:
    """Shared execution and audit logging for agent and workflow tools."""

    def __init__(self, store: ToolStore | None = None) -> None:
        self._store = store

    @staticmethod
    def sanitize_result(value: Any, max_str_len: int = 100_000) -> Any:
        if isinstance(value, str):
            sanitized = _html.escape(value, quote=False)
            if len(sanitized) > max_str_len:
                sanitized = sanitized[:max_str_len] + (
                    f"\n\n[... truncated at {max_str_len} chars; "
                    "raw result remains stored in AgentContext]"
                )
            return sanitized
        if isinstance(value, dict):
            return {k: ToolExecutor.sanitize_result(v, max_str_len) for k, v in value.items()}
        if isinstance(value, list):
            return [ToolExecutor.sanitize_result(item, max_str_len) for item in value]
        return value

    def execute_registry_tool(
        self,
        registry: ToolRegistry,
        config: ToolExecutionConfig,
    ) -> Any:
        tool = registry.get(config.tool_name)
        return self._execute(
            lambda: tool.handler(**config.arguments),
            config,
            requires_confirmation=tool.requires_confirmation,
            risk=tool.risk,
        )

    def execute_tool_spec(self, spec: ToolSpec, config: ToolExecutionConfig) -> Any:
        return self._execute(
            lambda: spec.handler(**config.arguments),
            config,
            requires_confirmation=spec.requires_confirmation,
            risk=spec.risk,
        )

    def execute_structured_tool(
        self,
        tool: StructuredTool,
        config: ToolExecutionConfig,
    ) -> Any:
        return self._execute(lambda: tool.invoke(config.arguments), config)

    def execute_callable(
        self,
        func: Callable[..., Any],
        config: ToolExecutionConfig,
    ) -> Any:
        return self._execute(lambda: func(**config.arguments), config)

    def execute_registry_events(self, registry: ToolRegistry, config: ToolExecutionConfig):
        """Stream progress under the same confirmation and audit rules as synchronous calls."""
        tool = registry.get(config.tool_name)
        if tool.stream_handler is None:
            return self.execute_registry_tool(registry, config)

        def stream():
            result = None
            for event, payload in tool.stream_handler(**config.arguments):
                if event == "trace":
                    yield event, payload
                elif event == "result":
                    result = payload.model_dump(by_alias=True) if hasattr(payload, "model_dump") else payload
            if result is None:
                raise ValueError("工作流未返回结果")
            return result

        return (yield from self._execute_events(
            stream, config, streaming=True, requires_confirmation=tool.requires_confirmation, risk=tool.risk,
        ))

    def _execute(self, invoke: Callable[[], Any], config: ToolExecutionConfig, **options) -> Any:
        events = self._execute_events(invoke, config, **options)
        try:
            next(events)
        except StopIteration as done:
            return done.value
        raise RuntimeError("Unexpected progress from a synchronous tool")

    def _execute_events(
        self,
        invoke: Callable[[], Any],
        config: ToolExecutionConfig,
        *,
        streaming: bool = False,
        requires_confirmation: bool = False,
        risk: str = "low",
    ) -> Any:
        t0 = time.perf_counter()
        if config.enforce_confirmation and requires_confirmation and not config.confirmed:
            execution_result = ToolExecutionResult(
                tool_name=config.tool_name,
                ok=False,
                duration_ms=0,
                requires_confirmation=True,
                risk=risk,
                arguments=config.arguments,
                audit_name=config.audit_name,
            )
            self._append_log(
                config,
                execution_result.to_legacy(),
                0,
                success=False,
                error="confirmation_required",
            )
            return execution_result if config.return_execution_result else execution_result.to_legacy()

        try:
            result = (yield from invoke()) if streaming else invoke()
            if config.sanitize_result:
                result = self.sanitize_result(result)
            duration_ms = self._duration_ms(t0)
            success = not (isinstance(result, dict) and "error" in result)
            error_text = str(result.get("error", "")) if isinstance(result, dict) and "error" in result else None
            execution_result = ToolExecutionResult(
                tool_name=config.tool_name,
                ok=success,
                data=result if success else None,
                error=error_text,
                duration_ms=duration_ms,
                risk=risk,
                arguments=config.arguments,
                audit_name=config.audit_name,
            )
            self._append_log(config, result, duration_ms, success=success, error=error_text)
            return execution_result if config.return_execution_result else execution_result.to_legacy()
        except Exception as exc:
            duration_ms = self._duration_ms(t0)
            error_text = str(exc)
            if config.sanitize_error:
                error_text = _html.escape(error_text, quote=False)
            execution_result = ToolExecutionResult(
                tool_name=config.tool_name,
                ok=False,
                error=error_text,
                duration_ms=duration_ms,
                risk=risk,
                arguments=config.arguments,
                audit_name=config.audit_name,
            )
            error_result = execution_result.to_legacy()
            self._append_log(config, error_result, duration_ms, success=False, error=error_text)
            if config.failure_mode == "raise":
                raise
            return execution_result if config.return_execution_result else error_result

    def _append_log(
        self,
        config: ToolExecutionConfig,
        result: Any,
        duration_ms: int,
        *,
        success: bool | None = None,
        error: str | None = None,
    ) -> None:
        if success is None:
            success = not (isinstance(result, dict) and "error" in result)
        if error is None and not success and isinstance(result, dict):
            error = str(result.get("error", ""))
        self.store.append_tool_call(
            session_id=config.session_id,
            user_id=config.user_id,
            tool_name=config.audit_name or config.tool_name,
            arguments=config.arguments,
            result=result,
            success=success,
            error=error,
            duration_ms=duration_ms,
        )

    @property
    def store(self) -> ToolStore:
        return self._store or get_backend_store()

    @staticmethod
    def _duration_ms(t0: float) -> int:
        return max(0, int((time.perf_counter() - t0) * 1000))
