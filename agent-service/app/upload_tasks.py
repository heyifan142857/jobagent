"""Track background resume upload persistence tasks."""

from __future__ import annotations

import threading
import time
from typing import Any

_lock = threading.Lock()
_tasks: dict[str, dict[str, Any]] = {}
_owners: dict[str, str | None] = {}


def register_upload_task(task_id: str, *, session_id: int | None, status: str = "processing", owner_id: str | None = None) -> None:
    from .db import request_user_id_var

    with _lock:
        _owners[task_id] = str(owner_id) if owner_id is not None else request_user_id_var.get()
        _tasks[task_id] = {
            "taskId": task_id,
            "status": status,
            "sessionId": session_id,
            "assetId": None,
            "error": None,
            "updatedAt": time.time(),
        }


def complete_upload_task(
    task_id: str,
    *,
    status: str,
    asset_id: int | None = None,
    error: str | None = None,
) -> None:
    with _lock:
        row = _tasks.get(task_id) or {"taskId": task_id}
        row.update(
            {
                "status": status,
                "assetId": asset_id,
                "error": error,
                "updatedAt": time.time(),
            }
        )
        _tasks[task_id] = row


def get_upload_task(task_id: str, *, user_id: str | None = None) -> dict[str, Any] | None:
    with _lock:
        if task_id in _owners:
            owner = _owners[task_id]
            if owner is not None and user_id is not None and owner != str(user_id):
                return None
            if time.time() - float((_tasks.get(task_id) or {}).get("updatedAt") or 0) > 7200:
                _tasks.pop(task_id, None)
                _owners.pop(task_id, None)
                return None
        row = _tasks.get(task_id)
        return dict(row) if row else None
