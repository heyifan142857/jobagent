from __future__ import annotations

import jwt
from fastapi import Depends, HTTPException, Request, status

from ..config import get_settings
from ..db import request_user_id_var
from .security import CurrentUser, decode_access_token, get_user_by_id

_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _extract_token(request: Request) -> tuple[str | None, bool]:
    auth_header = request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token, False
    settings = get_settings()
    cookie_token = request.cookies.get(settings.auth_cookie_name)
    return (cookie_token, True) if cookie_token else (None, False)


async def get_current_user(request: Request) -> CurrentUser:
    cached = getattr(request.state, "current_user", None)
    if cached is not None:
        return cached
    token, from_cookie = _extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="请先登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = decode_access_token(token)
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录状态已失效，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    user = get_user_by_id(str(payload["sub"]))
    if user is None or int(payload.get("tv", -1)) != user.token_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录状态已失效，请重新登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if from_cookie and request.method in _UNSAFE_METHODS:
        origin = request.headers.get("Origin")
        if origin:
            settings = get_settings()
            host = request.headers.get("Host") or ""
            allowed = origin.endswith(f"//{host}") or any(
                origin.startswith(prefix) for prefix in ("http://localhost:", "http://127.0.0.1:")
            ) or origin in {"http://localhost", "http://127.0.0.1"}
            if not allowed and settings.auth_cookie_secure:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="非法请求来源")
    request.state.current_user = user
    request_user_id_var.set(user.id)
    return user


async def get_optional_user(request: Request) -> CurrentUser | None:
    try:
        return await get_current_user(request)
    except HTTPException:
        return None


def make_current_user_override(user: CurrentUser):
    """Build a FastAPI dependency override that also populates request_user_id_var."""

    async def _override() -> CurrentUser:
        request_user_id_var.set(user.id)
        return user

    return _override


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="需要管理员权限")
    return user
