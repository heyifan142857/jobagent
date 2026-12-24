from app.agent.registry import ToolRegistry
from app.agent.tool_spec import ToolSpec


def test_registry_registers_tool_spec_and_preserves_metadata():
    def handler(value: str) -> dict:
        return {"value": value}

    registry = ToolRegistry()
    registry.register_spec(
        ToolSpec(
            name="echo",
            description="Echo a value.",
            parameters={
                "type": "object",
                "properties": {"value": {"type": "string"}},
                "required": ["value"],
            },
            handler=handler,
            category="utility",
            risk="medium",
            tags=("test",),
            requires_confirmation=True,
        )
    )

    tool = registry.get("echo")

    assert registry.execute("echo", {"value": "ok"}) == {"value": "ok"}
    assert tool.risk == "medium"
    assert tool.tags == ("test",)
    assert tool.requires_confirmation is True
    assert registry.tool_schemas()[0]["function"]["name"] == "echo"


def test_registry_filters_non_llm_exposed_tools_from_prompt_surfaces():
    registry = ToolRegistry()
    registry.register_spec(
        ToolSpec(
            name="internal_only",
            description="Internal helper.",
            parameters={"type": "object", "properties": {}},
            handler=lambda: None,
            llm_exposed=False,
        )
    )

    assert registry.has("internal_only")
    assert registry.tool_schemas() == []
    assert registry.tool_descriptions_text() == ""


def test_registry_subset_keeps_only_allowed_tools():
    registry = ToolRegistry()
    registry.register("a", "A", {"type": "object", "properties": {}}, lambda: "a")
    registry.register("b", "B", {"type": "object", "properties": {}}, lambda: "b")

    scoped = registry.subset({"b"})

    assert not scoped.has("a")
    assert scoped.has("b")
    assert scoped.execute("b", {}) == "b"
