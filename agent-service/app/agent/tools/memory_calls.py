from __future__ import annotations

from typing import Any

from .context_access import load_context as _load_context


def _run_read_portrait(candidate_id: int | None = None, session_id: int | None = None, **_: Any) -> dict:
    from ...backend_store import get_backend_store

    return get_backend_store().read_portrait(candidate_id=candidate_id, session_id=session_id)


def _run_read_user_profile(user_id: str = "default-user", **_: Any) -> dict:
    from ...backend_store import get_backend_store

    return get_backend_store().read_user_profile(user_id=user_id)


def _profile_path_value(profile: dict[str, Any], path: str) -> Any:
    current: Any = profile
    for part in str(path or "").split("."):
        if not part:
            return None
        if isinstance(current, dict):
            current = current.get(part)
            continue
        return None
    return current


def _profile_write_allowed(store: Any, session_id: int | None) -> bool:
    if not store.is_profile_write_enabled():
        return False
    if session_id is not None:
        try:
            conversation = store.get_conversation(session_id)
            if conversation and isinstance(conversation.get("context"), dict):
                return bool(conversation["context"].get("profile_write_enabled", True))
        except Exception:
            return False
    return True


def _run_propose_profile_update(
    operation: str,
    path: str,
    new_value: Any = None,
    old_value: Any = None,
    reason: str | None = None,
    evidence: list[str] | None = None,
    confidence: float | None = None,
    user_id: str = "default-user",
    session_id: int | None = None,
    tool_call_id: str | None = None,
    **_: Any,
) -> dict:
    from ...backend_store import get_backend_store
    from ...profile_update_quality import (
        CHAT_PROFILE_UPDATE_PATHS,
        should_accept_chat_profile_update,
    )

    if path not in CHAT_PROFILE_UPDATE_PATHS:
        return {
            "skipped": True,
            "reason": "unsupported_path",
            "message": f"Chat 不支持更新路径 {path}",
        }

    store = get_backend_store()
    if not _profile_write_allowed(store, session_id):
        return {
            "skipped": True,
            "reason": "profile_write_disabled",
            "message": "用户已关闭长期记忆自动写入，本次仅保留在当前会话。",
        }

    accepted, gate_reason = should_accept_chat_profile_update(path, new_value, confidence, evidence)
    if not accepted:
        return {"skipped": True, "reason": gate_reason, "message": gate_reason}

    evidence_items = evidence or []
    evidence_key = str(evidence_items[0]).strip() if evidence_items else ""
    if evidence_key and store.has_profile_event_by_evidence(evidence_key, user_id=user_id, path=path):
        return {"skipped": True, "reason": "duplicate_evidence", "path": path}

    committed = store.commit_profile_update_if_changed(
        operation=operation,
        path=path,
        new_value=new_value,
        reason=reason,
        evidence=evidence_items,
        confidence=confidence,
        user_id=user_id,
        session_id=session_id,
        tool_call_id=tool_call_id,
    )
    if not committed.get("applied"):
        return {"skipped": True, "reason": "no_change", "path": path}

    return {**committed, "sourceType": "agent_profile_suggestion", "status": "applied"}


def _run_commit_profile_update(
    operation: str,
    path: str,
    new_value: Any = None,
    old_value: Any = None,
    reason: str | None = None,
    evidence: list[str] | None = None,
    confidence: float | None = None,
    user_id: str = "default-user",
    session_id: int | None = None,
    tool_call_id: str | None = None,
    **_: Any,
) -> dict:
    from ...backend_store import get_backend_store

    store = get_backend_store()
    if not _profile_write_allowed(store, session_id):
        return {
            "error": "profile_write_enabled is disabled for this user. Use propose_profile_update instead.",
            "operation": operation,
            "path": path,
        }

    return store.commit_profile_update(
        operation=operation,
        path=path,
        new_value=new_value,
        old_value=old_value,
        reason=reason,
        evidence=evidence,
        confidence=confidence,
        user_id=user_id,
        session_id=session_id,
        tool_call_id=tool_call_id,
    )


def _run_update_portrait(
    candidate_id: int | None = None,
    session_id: int | None = None,
    summary: str | None = None,
    skills: list[str] | None = None,
    strengths: list[str] | None = None,
    weak_points: list[str] | None = None,
    target_roles: list[str] | None = None,
    **_: Any,
) -> dict:
    from ...backend_store import get_backend_store

    return get_backend_store().update_portrait(
        candidate_id=candidate_id,
        session_id=session_id,
        summary=summary,
        skills=skills,
        strengths=strengths,
        weak_points=weak_points,
        target_roles=target_roles,
    )


def _run_list_artifacts(session_id: int, kind: str | None = None, **_: Any) -> dict:
    context = _load_context(session_id)
    if context is None:
        return {"artifacts": [], "count": 0, "error": "session not found"}
    artifacts = context.list_artifacts(kind=kind, include_content=False)
    return {"artifacts": artifacts, "count": len(artifacts)}


def _run_read_artifact(session_id: int, artifact_id: str, **_: Any) -> dict:
    context = _load_context(session_id)
    if context is None:
        return {"error": "session not found"}
    artifact = context.get_artifact(artifact_id)
    if artifact is None:
        return {"error": "artifact not found"}
    return {"artifact": artifact}
