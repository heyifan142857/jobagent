"""Bind a resume asset or library default policy to a conversation session."""

from __future__ import annotations

from typing import Any

from ..agent.context import AgentContext
from ..backend_store import ConversationConflict
from ..domain.resume.binding import (
    RESUME_BINDING_KEY,
    apply_asset_to_context,
    clear_context_resume,
)


def update_session_resume_binding(store: Any, session_id: int, payload: dict[str, Any]) -> None:
    saved = store.get_conversation(session_id)
    if not saved:
        raise KeyError(session_id)

    mode = payload.get("mode")
    if mode is None:
        mode = "manual" if payload.get("assetId") is not None else "auto"
    if mode not in ("auto", "manual", "none"):
        raise ValueError("无效的简历绑定模式")

    context = AgentContext.from_dict(saved["context"])
    if mode == "none":
        clear_context_resume(context)
    elif mode == "manual":
        asset_id = payload.get("assetId")
        if isinstance(asset_id, bool) or not isinstance(asset_id, int) or asset_id <= 0:
            raise ValueError("请提供有效的简历 ID")
        asset = store.get_resume_asset(asset_id)
        if asset is None or asset.get("archivedAt") or asset.get("deletedAt"):
            raise ValueError("所选简历不存在或已归档")
        apply_asset_to_context(context, asset, mode="manual")
    else:
        clear_context_resume(context)
        context.working_memory[RESUME_BINDING_KEY] = "auto"
        default_asset = store.get_default_or_latest_resume_asset(saved.get("candidateId"))
        if default_asset is not None:
            apply_asset_to_context(context, default_asset, mode="auto")

    context.refresh_working_memory()
    context.working_memory[RESUME_BINDING_KEY] = mode

    try:
        with store.chat_transaction(session_id, saved.get("chatRevision", 0)):
            store.update_chat_context(session_id, context.to_dict())
    except ConversationConflict as exc:
        raise RuntimeError("对话正在生成回复，请稍后再切换简历") from exc
