from __future__ import annotations

import logging

from sqlalchemy import text

from .config import get_settings
from .db import get_engine, session_scope

logger = logging.getLogger(__name__)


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


def check_llm_quota() -> tuple[str | None, int | None, int | None]:
    """Pre-flight check for the current context user.

    Returns (user_id_to_meter, call_limit, token_limit). User row must exist in users.
    """
    from .db import request_user_id_var

    uid = request_user_id_var.get()
    if not uid or uid == "default-user":
        return None, None, None
    try:
        import uuid

        uuid.UUID(str(uid))
    except ValueError:
        return None, None, None

    config = _user_quota_config(str(uid))
    if config is None:
        return None, None, None
    call_limit, token_limit, is_admin = config

    with session_scope(str(uid)) as conn:
        row = conn.execute(
            text(
                "select llm_calls, prompt_tokens, completion_tokens from user_llm_usage "
                "where user_id = :uid and usage_date = current_date"
            ),
            {"uid": str(uid)},
        ).fetchone()

    calls = int(row[0]) if row else 0
    tokens = (int(row[1]) + int(row[2])) if row else 0
    if not is_admin:
        if call_limit is not None and call_limit >= 0 and calls >= call_limit:
            raise LlmQuotaExceeded(f"今日模型调用次数已达上限（{call_limit} 次），请明天再试")
        if token_limit is not None and token_limit >= 0 and tokens >= token_limit:
            raise LlmQuotaExceeded("今日模型 Token 额度已用完，请明天再试")
    return str(uid), call_limit, token_limit


def record_llm_usage(uid: str | None, prompt_tokens: int, completion_tokens: int) -> None:
    if not uid or prompt_tokens < 0 or completion_tokens < 0:
        return
    try:
        with session_scope(str(uid)) as conn:
            conn.execute(
                text(
                    "insert into user_llm_usage(user_id, usage_date, llm_calls, prompt_tokens, completion_tokens) "
                    "values (:uid, current_date, 1, :pt, :ct) "
                    "on conflict(user_id, usage_date) do update set "
                    "llm_calls = user_llm_usage.llm_calls + 1, "
                    "prompt_tokens = user_llm_usage.prompt_tokens + excluded.prompt_tokens, "
                    "completion_tokens = user_llm_usage.completion_tokens + excluded.completion_tokens"
                ),
                {"uid": str(uid), "pt": int(prompt_tokens), "ct": int(completion_tokens)},
            )
    except Exception:
        logger.warning("llm.quota.record_failed user=%s", uid, exc_info=True)
