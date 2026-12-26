"""Account-bound, process-local review drafts."""

from copy import deepcopy
from threading import RLock
from time import monotonic

from ...db import DEFAULT_LOCAL_USER_ID, request_user_id_var

_draft_sessions: dict[tuple[str, str], tuple[float, dict]] = {}
_DRAFT_SESSION_TTL_SECONDS = 3600
_lock = RLock()


def _key(session_id):
    return (request_user_id_var.get() or DEFAULT_LOCAL_USER_ID, session_id)


def _store_draft_state(session_id: str, state: dict) -> None:
    with _lock:
        _evict_expired_drafts()
        _draft_sessions[_key(session_id)] = monotonic(), deepcopy(state)


def _load_draft_state(session_id: str) -> dict | None:
    with _lock:
        _evict_expired_drafts()
        entry = _draft_sessions.get(_key(session_id))
        return deepcopy(entry[1]) if entry else None


def _evict_expired_drafts() -> None:
    with _lock:
        cutoff = monotonic() - _DRAFT_SESSION_TTL_SECONDS
        for key in [key for key, (created, _) in _draft_sessions.items() if created < cutoff]:
            del _draft_sessions[key]
