from __future__ import annotations

import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


DEFAULT_USER_ID = "default-user"


class ProfileConflict(RuntimeError):
    pass


class ConversationConflict(RuntimeError):
    def __init__(self):
        super().__init__("会话已变更或被删除，请刷新后重试。")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()
