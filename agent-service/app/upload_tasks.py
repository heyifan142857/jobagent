"""Track background resume upload persistence tasks."""

from __future__ import annotations

import threading
import time
from typing import Any

_lock = threading.Lock()
_tasks: dict[str, dict[str, Any]] = {}


def register_upload_task(task_id: str, *, session_id: int | None, status: str = "processing") -> None:
    with _lock:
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


def get_upload_task(task_id: str) -> dict[str, Any] | None:
    with _lock:
        row = _tasks.get(task_id)
        return dict(row) if row else None
