from typing import Any

from fastapi import APIRouter, Body, HTTPException

router = APIRouter()


@router.get("/runtime")
def runtime_status() -> dict[str, bool | str]:
    from ...config import get_settings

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


@router.get("/tools/agent")
def list_agent_tools() -> dict[str, Any]:
    from ...agent.tool_management import list_managed_agent_tools

    return {"tools": list_managed_agent_tools()}


@router.patch("/tools/agent/{tool_name}")
def update_agent_tool(tool_name: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from ...agent.tool_management import set_agent_tool_enabled

    if "enabled" not in payload:
        raise HTTPException(status_code=400, detail="enabled is required")
    try:
        tool = set_agent_tool_enabled(tool_name, bool(payload["enabled"]))
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown agent tool: {tool_name}") from None
    return {"tool": tool}
