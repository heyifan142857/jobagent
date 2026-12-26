from __future__ import annotations

from datetime import date
from threading import Lock

from sqlalchemy import text

from .config import get_settings
from .db import get_engine, session_scope


class LlmQuotaExceeded(RuntimeError):
    pass


def _user_quota_config(uid: str) -> tuple[int | None, int | None, bool] | None:
    """Return (call_limit, token_limit, role_is_admin) if uid belongs to a real account."""
    with get_engine().connect() as conn:
        row = conn.execute(
            text(
                "select role, daily_llm_call_quota, daily_token_quota from users "
                "where id = cast(:uid as uuid) and is_active = true"
            ),
            {"uid": uid},
        ).fetchone()
    if row is None:
        return None
    role, call_q, token_q = row
    settings = get_settings()
    call_limit = call_q if call_q is not None else settings.llm_daily_call_quota
    token_limit = token_q if token_q is not None else settings.llm_daily_token_quota
    return call_limit, token_limit, role == "admin"


class CallReservation:
    """One invocation, charged on its start date even across midnight."""

    def __init__(self, uid: str, day: date):
        self.uid = uid
        self.day = day
        self._lock = Lock()
        self._settled = False

    def finish(self, usage: tuple[int, int] | None = None) -> None:
        """Release on pre-response failure, otherwise retain the call and add usage."""
        with self._lock:
            if self._settled:
                return
            pt, ct = usage or (0, 0)
            with session_scope(self.uid) as conn:
                result = conn.execute(text("""
                    UPDATE user_llm_usage
                    SET llm_calls = llm_calls - :refund,
                        prompt_tokens = prompt_tokens + :pt,
                        completion_tokens = completion_tokens + :ct
                    WHERE user_id = :uid AND usage_date = :day
                """), dict(uid=self.uid, day=self.day, refund=int(usage is None),
                           pt=max(0, pt), ct=max(0, ct)))
                if result.rowcount != 1:
                    raise RuntimeError("Missing quota reservation")
            self._settled = True


def reserve_llm_call() -> CallReservation | None:
    from .db import request_user_id_var

    uid = request_user_id_var.get()
    if not uid or uid == "default-user":
        return None  # standalone local tools without an account
    config = _user_quota_config(uid)
    if config is None:
        if get_engine().url.database == "jobagent_eval":
            return None  # synthetic evaluation identities
        raise LlmQuotaExceeded("账号不可用")
    call_limit, token_limit, is_admin = config
    with session_scope(uid) as conn:
        # PostgreSQL serializes competing upserts on (user_id, usage_date).
        # Raising here rolls back the increment before any provider call.
        day, calls, tokens = conn.execute(text("""
            INSERT INTO user_llm_usage (user_id, usage_date, llm_calls)
            VALUES (:uid, current_date, 1)
            ON CONFLICT (user_id, usage_date) DO UPDATE
            SET llm_calls = user_llm_usage.llm_calls + 1
            RETURNING usage_date, llm_calls, prompt_tokens + completion_tokens
        """), {"uid": uid}).one()
        if not is_admin:
            if call_limit is not None and 0 <= call_limit < calls:
                raise LlmQuotaExceeded(f"今日模型调用次数已达上限（{call_limit} 次），请明天再试")
            if token_limit is not None and 0 <= token_limit <= tokens:
                raise LlmQuotaExceeded("今日模型 Token 额度已用完，请明天再试")
    return CallReservation(uid, day)
