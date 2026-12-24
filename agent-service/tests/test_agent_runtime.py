from types import SimpleNamespace

from langchain_core.tools import StructuredTool

from app.agent.registry import ToolRegistry
from app.agent.runtime import BaseAgentRuntime
from app.llm import NarrativeEngine


class FakeToolStore:
    def __init__(self) -> None:
        self.calls = []

    def append_tool_call(self, **kwargs) -> None:
        self.calls.append(kwargs)


def test_base_agent_runtime_scopes_registry():
    registry = ToolRegistry()
    registry.register("allowed", "Allowed.", {"type": "object", "properties": {}}, lambda: "ok")
    registry.register("blocked", "Blocked.", {"type": "object", "properties": {}}, lambda: "bad")

    runtime = BaseAgentRuntime(NarrativeEngine(), registry, allowed_tools={"allowed"})

    assert runtime.registry.has("allowed")
    assert not runtime.registry.has("blocked")


def test_base_agent_runtime_executes_and_sanitizes(monkeypatch):
    store = FakeToolStore()
    monkeypatch.setattr("app.tool_execution.get_backend_store", lambda: store)
    registry = ToolRegistry()
    registry.register("html", "HTML.", {"type": "object", "properties": {}}, lambda: {"text": "<b>ok</b>"})
    runtime = BaseAgentRuntime(NarrativeEngine(), registry)

    result = runtime.execute_tool("html", {}, SimpleNamespace(session_id=42))

    assert result == {"text": "&lt;b&gt;ok&lt;/b&gt;"}
    assert runtime.tool_result_success(result) is True
    assert store.calls[0]["session_id"] == 42
    assert store.calls[0]["tool_name"] == "html"


def test_base_agent_runtime_blocks_confirmation_required_tool(monkeypatch):
    store = FakeToolStore()
    monkeypatch.setattr("app.tool_execution.get_backend_store", lambda: store)
    called = {"value": False}
    registry = ToolRegistry()

    def dangerous() -> dict:
        called["value"] = True
        return {"ok": True}

    registry.register(
        "dangerous",
        "Dangerous.",
        {"type": "object", "properties": {}},
        dangerous,
        risk="high",
        requires_confirmation=True,
    )
    runtime = BaseAgentRuntime(NarrativeEngine(), registry)

    result = runtime.execute_tool("dangerous", {}, SimpleNamespace(session_id=7))

    assert called["value"] is False
    assert runtime.tool_requires_confirmation(result) is True
    assert result["tool"] == "dangerous"
    assert result["risk"] == "high"
    assert store.calls[0]["error"] == "confirmation_required"


def test_base_agent_runtime_executes_workflow_structured_tool(monkeypatch):
    store = FakeToolStore()
    monkeypatch.setattr("app.tool_execution.get_backend_store", lambda: store)

    def greet(name: str) -> dict:
        return {"message": f"hello {name}"}

    tool = StructuredTool.from_function(
        greet,
        name="greet",
        description="Greet a user.",
    )
    runtime = BaseAgentRuntime(NarrativeEngine(), ToolRegistry())

    result = runtime.execute_workflow_tool(
        tool,
        {"name": "Ada"},
        source="interview",
        session_id=42,
    )

    assert result == {"message": "hello Ada"}
    assert store.calls[0]["session_id"] == 42
    assert store.calls[0]["user_id"] == "workflow"
    assert store.calls[0]["tool_name"] == "interview:greet"
