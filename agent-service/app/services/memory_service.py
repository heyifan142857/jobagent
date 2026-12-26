from typing import Any

from fastapi import Body, HTTPException

from ..backend_store import get_backend_store


def _memory_owner(session_id: int | None) -> str:
    if session_id is None:
        from ..db import request_user_id_var

        return request_user_id_var.get() or "default-user"
    snapshot = get_backend_store().load_memory_snapshot(session_id=session_id)
    if not snapshot["conversation"]:
        raise HTTPException(status_code=404, detail="会话不存在")
    return snapshot["userId"]


def list_pending_memory_updates(
    evidence: str | None = None, sourceType: str | None = None, sessionId: int | None = None
) -> dict[str, Any]:
    store = get_backend_store()
    return {
        "items": store.list_pending_profile_updates(
            user_id=_memory_owner(sessionId), evidence=evidence, source_type=sourceType
        )
    }


def accept_pending_memory_update(update_id: int, sessionId: int | None = None) -> dict[str, Any]:
    store = get_backend_store()
    from ..backend_store import ProfileConflict

    try:
        item = store.accept_pending_profile_update(update_id, user_id=_memory_owner(sessionId))
    except ProfileConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if item is None:
        raise HTTPException(status_code=404, detail="Pending memory update not found")
    return {"item": item}


def accept_all_pending_memory_updates(sessionId: int | None = None) -> dict[str, Any]:
    store = get_backend_store()
    return store.accept_all_pending_profile_updates(user_id=_memory_owner(sessionId))


def reject_pending_memory_update(update_id: int, sessionId: int | None = None) -> dict[str, Any]:
    store = get_backend_store()
    item = store.reject_pending_profile_update(update_id, user_id=_memory_owner(sessionId))
    if item is None:
        raise HTTPException(status_code=404, detail="Pending memory update not found")
    return {"item": item}


def get_pending_memory_update(update_id: int, sessionId: int | None = None) -> dict[str, Any]:
    store = get_backend_store()
    item = store.get_pending_profile_update(update_id, user_id=_memory_owner(sessionId))
    if item is None:
        raise HTTPException(status_code=404, detail="Pending memory update not found")
    return {"item": item}


def _checked_memory_owner(session_id: int | None, payload: dict[str, Any]) -> str:
    owner = _memory_owner(session_id)
    if payload.get("expectedUserId") != owner:
        raise HTTPException(status_code=409, detail="画像已切换，请刷新后重试")
    return owner


def clear_memory(payload: dict[str, Any], sessionId: int | None = None) -> dict[str, bool]:
    owner = _checked_memory_owner(sessionId, payload)
    if payload.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="请确认清空当前画像的长期记忆")
    get_backend_store().clear_long_term_memory(owner)
    return {"cleared": True}


def change_memory_note(payload: dict[str, Any], sessionId: int | None = None) -> dict[str, Any]:
    from datetime import datetime, timezone

    from ..backend_store import ProfileConflict

    owner = _checked_memory_owner(sessionId, payload)
    note_id = payload.get("id")
    if note_id is not None and (type(note_id) is not int or not 0 < note_id < 2**63):
        raise HTTPException(status_code=400, detail="无效的记忆编号")
    content = payload.get("content")
    expires = payload.get("expiresAt")
    if payload.get("forget") is True and note_id is not None:
        content, expires = None, None
    else:
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 300:
            raise HTTPException(status_code=400, detail="请输入 1 至 300 个字符")
        content = content.strip()
        if expires is not None and (
            type(expires) is not int or not datetime.now(timezone.utc).timestamp() < expires < 253402300800
        ):
            raise HTTPException(status_code=400, detail="请选择未来的到期时间")
    store = get_backend_store()
    try:
        store.change_memory_note(owner, note_id, content, expires)
    except ProfileConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"notes": store.memory_notes(owner)}


def get_memory_profile(sessionId: int | None = None) -> dict[str, Any]:
    store = get_backend_store()
    config = store.get_memory_config()
    owner = _memory_owner(sessionId)
    return {
        "profile": store.read_user_profile(owner),
        "notes": store.memory_notes(owner),
        "config": {
            "shared_memory": config.get("shared_memory", True),
            "profile_write": config.get("profile_write", True),
        },
    }


def _profile_path_value(profile: dict[str, Any], path: str) -> Any:
    current: Any = profile
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def update_memory_profile(
    payload: dict[str, Any] = Body(...), sessionId: int | None = None
) -> dict[str, Any]:
    if "changes" in payload:
        from ..backend_store import ProfileConflict

        owner = _checked_memory_owner(sessionId, payload)
        if not isinstance(payload["changes"], list):
            raise HTTPException(status_code=400, detail="画像修改需要使用列表")
        try:
            return get_backend_store().edit_profile_fields(owner, payload["changes"], sessionId)
        except ProfileConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    operation = str(payload.get("operation") or "update").strip()
    path = str(payload.get("path") or "").strip()
    if not path:
        raise HTTPException(status_code=400, detail="path is required")
    if operation not in {"add", "update", "remove", "merge"}:
        raise HTTPException(status_code=400, detail="operation must be add, update, remove, or merge")

    store = get_backend_store()
    current = store.read_user_profile(_memory_owner(sessionId))
    if payload.get("expectedUserId", current["userId"]) != current["userId"]:
        raise HTTPException(status_code=409, detail="会话已切换画像，请刷新后再编辑")
    old_value = _profile_path_value(current, path)
    result = store.commit_profile_update(
        user_id=current["userId"],
        operation=operation,
        path=path,
        old_value=old_value,
        new_value=payload.get("value"),
        reason=str(payload.get("reason") or "手动编辑记忆画像"),
        evidence=["memory_management_page"],
        confidence=1.0,
    )
    return result


def list_memory_events(limit: int = 50, sessionId: int | None = None) -> dict[str, Any]:
    return {
        "items": get_backend_store().list_user_profile_events(limit=limit, user_id=_memory_owner(sessionId))
    }
