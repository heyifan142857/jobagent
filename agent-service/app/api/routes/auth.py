from __future__ import annotations

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response, status

from ...auth.deps import get_current_user
from ...auth.security import (
    CurrentUser,
    InvalidCredentials,
    UserAlreadyExists,
    authenticate_user,
    bump_token_version,
    create_access_token,
    create_user,
    update_user_password,
    verify_user_password,
)
from ...config import get_settings

router = APIRouter()


def _set_auth_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        max_age=settings.auth_access_token_ttl_minutes * 60,
        httponly=True,
        secure=settings.auth_cookie_secure,
        samesite="lax",
        path="/",
    )


def _clear_auth_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(key=settings.auth_cookie_name, path="/", samesite="lax", httponly=True)


def _payload(body: dict) -> tuple[str, str, str | None]:
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    display_name = body.get("displayName") or body.get("display_name")
    return username, password, str(display_name).strip() if display_name else None


@router.post("/auth/register", status_code=status.HTTP_201_CREATED)
def register(request: Request, response: Response, body: dict = Body(...)) -> dict:
    username, password, display_name = _payload(body)
    try:
        user = create_user(username, password, display_name)
    except UserAlreadyExists as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    _set_auth_cookie(response, create_access_token(user))
    return {"user": user.to_dict()}


@router.post("/auth/login")
def login(request: Request, response: Response, body: dict = Body(...)) -> dict:
    username, password, _ = _payload(body)
    try:
        user = authenticate_user(username, password)
    except InvalidCredentials as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from None
    _set_auth_cookie(response, create_access_token(user))
    return {"user": user.to_dict()}


@router.post("/auth/logout")
def logout(response: Response) -> dict:
    _clear_auth_cookie(response)
    return {"ok": True}


@router.post("/auth/logout-all")
def logout_all(response: Response, user: CurrentUser = Depends(get_current_user)) -> dict:
    bump_token_version(user.id)
    _clear_auth_cookie(response)
    return {"ok": True}


@router.get("/auth/me")
def me(user: CurrentUser = Depends(get_current_user)) -> dict:
    return {"user": user.to_dict()}


@router.post("/auth/password")
def change_password(
    response: Response,
    body: dict = Body(...),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    old_password = str(body.get("oldPassword") or body.get("old_password") or "")
    new_password = str(body.get("newPassword") or body.get("new_password") or "")
    if not verify_user_password(user.id, old_password):
        raise HTTPException(status_code=400, detail="原密码不正确")
    try:
        update_user_password(user.id, new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    refreshed = type(user)(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        token_version=user.token_version + 1,
        daily_llm_call_quota=user.daily_llm_call_quota,
        daily_token_quota=user.daily_token_quota,
    )
    _set_auth_cookie(response, create_access_token(refreshed))
    return {"user": refreshed.to_dict()}
