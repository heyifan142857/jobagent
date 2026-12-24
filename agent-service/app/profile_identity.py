"""Resolve per-person user_profile keys from resume identity (name)."""

from __future__ import annotations

import re
from urllib.parse import quote

from .target_role_normalize import REJECT_MARKERS

DEFAULT_PROFILE_USER_ID = "default-user"
GENERIC_PERSON_NAMES: frozenset[str] = frozenset({
    "同学", "用户", "未知", "name", "candidate", "test", "demo",
})

_NAME_LINE_RE = re.compile(
    r"^(?:姓名[:：]\s*)?"
    r"([^\s|｜/\\@，,。.!！?？\d]{2,16})$"
)


def is_distinct_person_name(name: str | None) -> bool:
    text = (name or "").strip()
    if not text or len(text) > 32:
        return False
    if text in GENERIC_PERSON_NAMES:
        return False
    if any(marker in text for marker in REJECT_MARKERS):
        return False
    if re.search(r"\d{7,}", text):
        return False
    if "@" in text or "http" in text.lower():
        return False
    return True


def profile_user_id_for_name(name: str | None) -> str:
    """Map a resume holder name to an isolated user_profile.user_id."""
    if not is_distinct_person_name(name):
        return DEFAULT_PROFILE_USER_ID
    return f"person:{quote((name or '').strip(), safe='')}"


def display_name_from_profile_user_id(user_id: str | None) -> str | None:
    if not user_id or not str(user_id).startswith("person:"):
        return None
    from urllib.parse import unquote

    return unquote(str(user_id)[len("person:"):])


def infer_name_from_resume(
    extracted_text: str | None,
    structured: dict | None = None,
    candidate: dict | None = None,
) -> str:
    """Best-effort name from parsed resume — first header line or candidate field."""
    if candidate:
        name = str(candidate.get("name") or "").strip()
        if is_distinct_person_name(name):
            return name

    headline = str((structured or {}).get("headline") or "").strip()
    if headline:
        head_name = headline.split(" - ")[0].split("|")[0].split("｜")[0].strip()
        if is_distinct_person_name(head_name):
            return head_name

    for raw_line in (extracted_text or "").splitlines()[:6]:
        line = raw_line.strip()
        if not line or len(line) > 32:
            continue
        if any(marker in line for marker in ("手机", "邮箱", "电话", "性别", "求职", "教育", "技能", "项目")):
            continue
        match = _NAME_LINE_RE.match(line)
        if match and is_distinct_person_name(match.group(1)):
            return match.group(1)
        if is_distinct_person_name(line):
            return line
    return "同学"


def _context_has_bound_resume(ctx: dict | None) -> bool:
    if not isinstance(ctx, dict):
        return False
    if ctx.get("resume_text") or ctx.get("active_resume_asset_id"):
        return True
    active = ctx.get("active_artifacts") if isinstance(ctx.get("active_artifacts"), dict) else {}
    if active.get("resume"):
        return True
    return False


def context_profile_user_id(ctx: dict | None) -> str:
    if not isinstance(ctx, dict):
        return DEFAULT_PROFILE_USER_ID
    stored = str(ctx.get("profile_user_id") or ctx.get("profileUserId") or "").strip()
    if stored:
        return stored
    wm = ctx.get("working_memory") if isinstance(ctx.get("working_memory"), dict) else {}
    wm_id = str(wm.get("profileUserId") or "").strip()
    if wm_id:
        return wm_id
    return DEFAULT_PROFILE_USER_ID


def resolve_profile_user_id(
    *,
    explicit_user_id: str | None = None,
    context: dict | None = None,
    candidate: dict | None = None,
    extracted_text: str | None = None,
    structured: dict | None = None,
) -> str:
    """Pick the user_profile row for this session/resume."""
    if explicit_user_id and explicit_user_id != DEFAULT_PROFILE_USER_ID:
        return explicit_user_id

    ctx = context if isinstance(context, dict) else {}
    stored = str(ctx.get("profile_user_id") or ctx.get("profileUserId") or "").strip()
    if stored and stored != DEFAULT_PROFILE_USER_ID:
        return stored

    wm = ctx.get("working_memory") if isinstance(ctx.get("working_memory"), dict) else {}
    wm_id = str(wm.get("profileUserId") or "").strip()
    if wm_id and wm_id != DEFAULT_PROFILE_USER_ID:
        return wm_id

    if isinstance(ctx, dict) and ctx and not _context_has_bound_resume(ctx):
        has_dialogue = bool(ctx.get("conversation_messages") or ctx.get("history"))
        if not has_dialogue and not (stored and stored != DEFAULT_PROFILE_USER_ID):
            return DEFAULT_PROFILE_USER_ID

    name = infer_name_from_resume(extracted_text, structured, candidate)
    return profile_user_id_for_name(name)
