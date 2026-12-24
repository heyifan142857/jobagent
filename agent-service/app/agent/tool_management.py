from __future__ import annotations

from typing import Any

from ..backend_store import get_backend_store
from .tools.catalog import list_agent_tool_specs


DEFAULT_USER_ID = "default-user"


def list_managed_agent_tools(user_id: str = DEFAULT_USER_ID) -> list[dict[str, Any]]:
    config = get_backend_store().get_agent_tool_config(user_id=user_id)
    tools = []
    for spec in list_agent_tool_specs():
        tools.append(
            {
                "name": spec.name,
                "displayName": spec.display_name or spec.name,
                "description": spec.description,
                "category": spec.category,
                "risk": spec.risk,
                "tags": list(spec.tags),
                "llmExposed": spec.llm_exposed,
                "requiresConfirmation": spec.requires_confirmation,
                "enabled": config.get(spec.name, True),
            }
        )
    return tools


def enabled_agent_tool_names(user_id: str = DEFAULT_USER_ID) -> set[str]:
    return {
        tool["name"]
        for tool in list_managed_agent_tools(user_id)
        if tool["enabled"] and tool["llmExposed"]
    }


def set_agent_tool_enabled(tool_name: str, enabled: bool, user_id: str = DEFAULT_USER_ID) -> dict[str, Any]:
    known = {spec.name for spec in list_agent_tool_specs()}
    if tool_name not in known:
        raise KeyError(tool_name)
    get_backend_store().set_agent_tool_enabled(
        user_id=user_id,
        tool_name=tool_name,
        enabled=enabled,
    )
    return next(tool for tool in list_managed_agent_tools(user_id) if tool["name"] == tool_name)

