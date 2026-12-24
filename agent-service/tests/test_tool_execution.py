from __future__ import annotations

import pytest
from langchain_core.tools import StructuredTool

from app.agent.registry import ToolRegistry
from app.tool_execution import ToolExecutionConfig, ToolExecutor
from app.workflow_tool_audit import invoke_tool_logged


class FakeToolStore:
    def __init__(self) -> None:
        self.calls = []

    def append_tool_call(self, **kwargs) -> None:
        self.calls.append(kwargs)


def test_tool_executor_success_logs_tool_call():
    store = FakeToolStore()
    registry = ToolRegistry()
    registry.register(
        "echo",
        "Echo a value.",
        {"type": "object", "properties": {"value": {"type": "string"}}},
        lambda value: {"value": value},
    )

    result = ToolExecutor(store).execute_registry_tool(
        registry,
        ToolExecutionConfig(tool_name="echo", arguments={"value": "ok"}, session_id=12),
    )

    assert result == {"value": "ok"}
    assert store.calls[0]["session_id"] == 12
    assert store.calls[0]["tool_name"] == "echo"
    assert store.calls[0]["success"] is True
    assert store.calls[0]["error"] is None


def test_tool_executor_agent_failure_returns_sanitized_error():
    store = FakeToolStore()
    registry = ToolRegistry()
    registry.register("fail", "Fail.", {"type": "object", "properties": {}}, lambda: (_ for _ in ()).throw(ValueError("<bad>")))

    result = ToolExecutor(store).execute_registry_tool(
        registry,
        ToolExecutionConfig(
            tool_name="fail",
            arguments={},
            sanitize_error=True,
            failure_mode="return_error",
        ),
    )

    assert result == {"error": "&lt;bad&gt;"}
    assert store.calls[0]["success"] is False
    assert store.calls[0]["result"] == {"error": "&lt;bad&gt;"}


def test_tool_executor_sanitizes_agent_results():
    store = FakeToolStore()
    registry = ToolRegistry()
    registry.register("html", "HTML.", {"type": "object", "properties": {}}, lambda: {"items": ["<script>"]})

    result = ToolExecutor(store).execute_registry_tool(
        registry,
        ToolExecutionConfig(tool_name="html", arguments={}, sanitize_result=True),
    )

    assert result == {"items": ["&lt;script&gt;"]}
    assert store.calls[0]["result"] == {"items": ["&lt;script&gt;"]}


def test_tool_executor_blocks_confirmation_required_tool_before_handler_runs():
    store = FakeToolStore()
    registry = ToolRegistry()
    called = {"value": False}

    def handler() -> dict:
        called["value"] = True
        return {"ok": True}

    registry.register(
        "danger",
        "Danger.",
        {"type": "object", "properties": {}},
        handler,
        risk="high",
        requires_confirmation=True,
    )

    result = ToolExecutor(store).execute_registry_tool(
        registry,
        ToolExecutionConfig(tool_name="danger", arguments={}, enforce_confirmation=True),
    )

    assert called["value"] is False
    assert result["requiresConfirmation"] is True
    assert result["tool"] == "danger"
    assert result["risk"] == "high"
    assert store.calls[0]["success"] is False
    assert store.calls[0]["error"] == "confirmation_required"


def test_tool_executor_can_return_structured_execution_result():
    store = FakeToolStore()
    registry = ToolRegistry()
    registry.register("echo", "Echo.", {"type": "object", "properties": {}}, lambda: {"ok": True})

    result = ToolExecutor(store).execute_registry_tool(
        registry,
        ToolExecutionConfig(tool_name="echo", arguments={}, return_execution_result=True),
    )

    assert result.ok is True
    assert result.data == {"ok": True}
    assert result.tool_name == "echo"
    assert isinstance(result.duration_ms, int)


def test_workflow_tool_logged_re_raises_and_preserves_audit_name(monkeypatch):
    store = FakeToolStore()

    monkeypatch.setattr("app.tool_execution.get_backend_store", lambda: store)

    def fail() -> None:
        raise RuntimeError("workflow failed")

    tool = StructuredTool.from_function(func=fail, name="explode", description="Explode.")

    with pytest.raises(RuntimeError, match="workflow failed"):
        invoke_tool_logged(tool, {}, source="resume", session_id=7, user_id="u1")

    assert store.calls[0]["session_id"] == 7
    assert store.calls[0]["user_id"] == "u1"
    assert store.calls[0]["tool_name"] == "resume:explode"
    assert store.calls[0]["result"] == {"error": "workflow failed"}
    assert store.calls[0]["success"] is False
