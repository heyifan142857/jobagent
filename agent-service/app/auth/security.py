from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..db import get_engine

_USERNAME_RE = re.compile(r"^[a-z0-9_.\-]{3,32}$")


class AuthError(Exception):
    pass


class UserAlreadyExists(AuthError):
    pass


class InvalidCredentials(AuthError):
    pass


@dataclass(frozen=True)
class CurrentUser:
    id: str
    username: str
    display_name: str
    role: str
    token_version: int
    daily_llm_call_quota: int | None = None
    daily_token_quota: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "username": self.username,
            "displayName": self.display_name,
            "role": self.role,
        }


def hash_password(password: str) -> str:
    raw = password.encode("utf-8")
    if len(password) < 8:
        raise ValueError("密码至少需要 8 个字符")
    if len(raw) > 72:
        raise ValueError("密码过长（UTF-8 编码不能超过 72 字节）")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=12)).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def normalize_username(username: str) -> str:
    normalized = (username or "").strip().lower()
    if not _USERNAME_RE.match(normalized):
        raise ValueError("用户名需为 3~32 位字母、数字、下划线、点或短横线")
    return normalized


def _row_to_user(row) -> CurrentUser:
    return CurrentUser(
        id=str(row["id"]),
        username=str(row["username"]),
        display_name=row["display_name"] or str(row["username"]),
        role=str(row["role"]),
        token_version=int(row["token_version"]),
        daily_llm_call_quota=row["daily_llm_call_quota"],
        daily_token_quota=row["daily_token_quota"],
    )


def create_user(username: str, password: str, display_name: str | None = None, role: str = "user") -> CurrentUser:
    normalized = normalize_username(username)
    if role not in {"user", "admin"}:
        raise ValueError("非法角色")
    pwd_hash = hash_password(password)
    engine = get_engine()
    try:
        with engine.begin() as conn:
            row = conn.execute(
                text(
                    "insert into users(username, password_hash, display_name, role) "
                    "values (:u, :p, :d, :r) "
                    "returning id, username, display_name, role, token_version, daily_llm_call_quota, daily_token_quota"
                ),
                {"u": normalized, "p": pwd_hash, "d": (display_name or "").strip() or normalized, "r": role},
            ).fetchone()
    except IntegrityError as exc:
        raise UserAlreadyExists("该用户名已被注册") from exc
    return _row_to_user(row._mapping)


def authenticate_user(username: str, password: str) -> CurrentUser:
    normalized = (username or "").strip().lower()
    with get_engine().connect() as conn:
        row = conn.execute(
            text(
                "select id, username, password_hash, display_name, role, is_active, token_version, "
                "daily_llm_call_quota, daily_token_quota from users where lower(username) = :u"
            ),
            {"u": normalized},
        ).fetchone()
    if row is None:
        verify_password(password, "$2b$12$invalidinvalidinvalidinvalidinvalidinvalidinvalidinvalid12")
        raise InvalidCredentials("用户名或密码错误")
    mapping = row._mapping
    if not mapping["is_active"] or not verify_password(password, mapping["password_hash"]):
        raise InvalidCredentials("用户名或密码错误")
    return _row_to_user(mapping)


def get_user_by_id(user_id: str) -> CurrentUser | None:
    with get_engine().connect() as conn:
        row = conn.execute(
            text(
                "select id, username, display_name, role, token_version, daily_llm_call_quota, daily_token_quota "
                "from users where id = cast(:uid as uuid) and is_active = true"
            ),
            {"uid": user_id},
        ).fetchone()
    return _row_to_user(row._mapping) if row is not None else None


def verify_user_password(user_id: str, password: str) -> bool:
    with get_engine().connect() as conn:
        row = conn.execute(
            text("select password_hash from users where id = cast(:uid as uuid)"),
            {"uid": user_id},
        ).fetchone()
    return bool(row and verify_password(password, row._mapping["password_hash"]))


def update_user_password(user_id: str, new_password: str) -> None:
    pwd_hash = hash_password(new_password)
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "update users set password_hash = :p, token_version = token_version + 1, updated_at = now() "
                "where id = cast(:uid as uuid)"
            ),
            {"p": pwd_hash, "uid": user_id},
        )


def bump_token_version(user_id: str) -> None:
    with get_engine().begin() as conn:
        conn.execute(
            text("update users set token_version = token_version + 1, updated_at = now() where id = cast(:uid as uuid)"),
            {"uid": user_id},
        )


def create_access_token(user: CurrentUser) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.id,
        "tv": user.token_version,
        "iat": now,
        "exp": now + timedelta(minutes=settings.auth_access_token_ttl_minutes),
    }
    return jwt.encode(payload, settings.auth_jwt_secret, algorithm=settings.auth_jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    payload = jwt.decode(token, settings.auth_jwt_secret, algorithms=[settings.auth_jwt_algorithm])
    if not payload.get("sub"):
        raise jwt.PyJWTError("missing subject")
    return payload
