from typing import Any

from fastapi import Body, HTTPException

from ..backend_store import get_backend_store


def runtime_status() -> dict[str, bool | str]:
    from ..config import get_settings

    settings = get_settings()
    zizai_jobs_enabled = bool(getattr(settings, "zizai_jobs_enabled", True))
    zizai_configured = bool(getattr(settings, "zizai_configured", False))
    zizai_missing = bool(getattr(settings, "zizai_missing", zizai_jobs_enabled and not zizai_configured))
    return {
        "llmConfigured": settings.llm_configured,
        "llmModel": settings.llm_model or "",
        "zizaiJobsEnabled": zizai_jobs_enabled,
        "zizaiConfigured": zizai_configured,
        "zizaiMissing": zizai_missing,
        "zizaiProvider": getattr(settings, "zizai_provider_slug", "zizaiwork") or "zizaiwork",
        "zizaiApiBaseUrl": getattr(settings, "zizai_api_base_url", "") or "",
    }


def list_agent_tools() -> dict[str, Any]:
    from ..agent.tool_management import list_managed_agent_tools

    return {"tools": list_managed_agent_tools()}


def update_agent_tool(tool_name: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from ..agent.tool_management import set_agent_tool_enabled

    if "enabled" not in payload:
        raise HTTPException(status_code=400, detail="enabled is required")
    try:
        tool = set_agent_tool_enabled(tool_name, bool(payload["enabled"]))
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown agent tool: {tool_name}") from None
    return {"tool": tool}


def get_memory_config() -> dict[str, Any]:
    store = get_backend_store()
    config = store.get_memory_config()
    return {
        "config": {
            "shared_memory": config.get("shared_memory", True),
            "profile_write": config.get("profile_write", True),
        }
    }


def update_memory_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    allowed_keys = {"shared_memory", "profile_write"}
    if not any(key in payload for key in allowed_keys):
        raise HTTPException(status_code=400, detail="shared_memory or profile_write is required")
    store = get_backend_store()
    current = store.get_memory_config()
    next_config = {
        "shared_memory": current.get("shared_memory", True),
        "profile_write": current.get("profile_write", True),
    }
    for key in allowed_keys:
        if key in payload:
            next_config[key] = bool(payload[key])
            store.set_memory_config_enabled(config_key=key, enabled=next_config[key])
    return {"config": next_config}
