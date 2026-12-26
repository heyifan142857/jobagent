from __future__ import annotations

import contextvars
import logging
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor as _BaseThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from .config import get_settings

logger = logging.getLogger(__name__)

DEFAULT_LOCAL_USER_ID = "default-user"


class ContextThreadPoolExecutor(_BaseThreadPoolExecutor):
    """ThreadPoolExecutor that propagates contextvars (e.g. current account id) to workers."""

    def submit(self, fn, /, *args, **kwargs):
        ctx = contextvars.copy_context()
        return super().submit(ctx.run, fn, *args, **kwargs)

    def map(self, fn, *iterables, timeout=None, chunksize=1):
        futures = [self.submit(fn, *args) for args in zip(*iterables)]
        for future in futures:
            yield future.result(timeout=timeout)

# Identity of the authenticated account on the current request/task context.
# Used for quota accounting and audit metadata; database authorization always
# passes user_id explicitly through session_scope as well.
request_user_id_var: ContextVar[str | None] = ContextVar("request_user_id_var", default=None)


_OPEN_ENGINES: set[Engine] = set()


@lru_cache(maxsize=8)
def get_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().database_url
    engine = create_engine(
        url,
        pool_size=10,
        max_overflow=20,
        pool_timeout=30,
        pool_pre_ping=True,
        future=True,
    )
    _OPEN_ENGINES.add(engine)
    return engine


@lru_cache(maxsize=4)
def get_admin_engine(database_url: str | None = None) -> Engine:
    url = database_url or get_settings().database_admin_url
    engine = create_engine(url, pool_pre_ping=True, future=True)
    _OPEN_ENGINES.add(engine)
    return engine


@contextmanager
def session_scope(
    user_id: str | None = None,
    *,
    engine: Engine | None = None,
    admin: bool = False,
) -> Iterator[Any]:
    """Open a short transaction bound to one user for RLS (`SET LOCAL app.user_id`)."""
    if admin:
        if request_user_id_var.get() is not None or engine is not None or user_id is not None:
            raise PermissionError("Maintenance requires a separate admin connection")
    else:
        require_owner(user_id)
    eng = engine or (get_admin_engine() if admin else get_engine())
    with eng.begin() as conn:
        conn.execute(
            text("select set_config('app.user_id', :uid, true)"),
            {"uid": str(user_id or "")},
        )
        yield conn


def require_owner(user_id: str | None) -> None:
    current = request_user_id_var.get()
    if not user_id or not str(user_id).strip():
        raise PermissionError("Missing transaction owner")
    if current and current != DEFAULT_LOCAL_USER_ID and str(user_id) != current:
        raise PermissionError("Transaction owner differs from authenticated user")


def close_engines() -> None:
    for engine in list(_OPEN_ENGINES):
        try:
            engine.dispose()
        except SQLAlchemyError:
            logger.debug("engine dispose failed", exc_info=True)
    _OPEN_ENGINES.clear()
    get_engine.cache_clear()
    get_admin_engine.cache_clear()
