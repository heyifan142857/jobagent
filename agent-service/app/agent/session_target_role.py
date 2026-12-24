"""Extract session-scoped target roles from user messages (temporary role switches)."""

from __future__ import annotations

import re
from typing import Any

from ..resume_profile_infer import infer_target_role_from_resume_text
from ..target_role_normalize import REJECT_MARKERS, normalize_target_role
from .context import AgentContext
from .working_memory import set_session_target_role

_ROLE_HINT_MARKERS: tuple[str, ...] = (
    "前端", "后端", "全栈", "Java", "Python", "Go", "Golang", "测试", "运维", "算法",
    "数据", "Android", "iOS", "工程师", "开发", "客户端", "嵌入式", "AI", "产品",
)
_JUNK_ROLE_EXACT: frozenset[str] = frozenset({
    "做", "我", "帮我", "帮我做", "帮我准备", "准备", "匹配", "岗位", "一下", "看看", "搜", "搜索", "推荐", "找",
    "找找", "检索", "岗位匹配",
})
_JUNK_ROLE_PREFIXES: tuple[str, ...] = ("帮我准备", "帮我做", "帮我", "请帮", "帮忙", "给我", "准备")

_ROLE_SUFFIX = r"(?:工程师|开发工程师|开发|岗位|职位|工作|岗|方向)"
_ROLE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:今天|这次|现在)?想?临时(?:看看|查看|看|搜|搜索|找)(.+?)岗位", re.IGNORECASE),
    re.compile(r"临时目标(?:查看|看|搜|搜索|找)(.+?)岗位", re.IGNORECASE),
    re.compile(r"想关注(?:一下|下)?(.+?)岗位", re.IGNORECASE),
    re.compile(
        rf"想(?:关注)(?:一下|下)?(.+?){_ROLE_SUFFIX}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:临时|今天|这次|现在|先|顺便)?(?:看看|看下|看|搜|搜索|检索|找|找找|匹配|推荐)(?:一下|下)?[「『\"']?(.+?){_ROLE_SUFFIX}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"帮我(?:匹配|找|搜|搜索|推荐)(?:一下|下)?[「『\"']?(.+?)(?:{_ROLE_SUFFIX})?",
        re.IGNORECASE,
    ),
    re.compile(
        rf"想(?:做|当|找|看)(?:一下|下)?(.+?){_ROLE_SUFFIX}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:换|改|切)(?:成|到|为)?(.+?){_ROLE_SUFFIX}",
        re.IGNORECASE,
    ),
)

_STRIP_PREFIXES = ("一下", "下", "个", "些", "的", "相关", "有关", "关于", "看看", "看下")


def is_plausible_target_role(role: str | None) -> bool:
    """Reject imperative fragments like 「帮我做」 mistaken for a job title."""
    s = (role or "").strip()
    if not s or len(s) > 36:
        return False
    if len(s) <= 2 and not any(m in s for m in _ROLE_HINT_MARKERS):
        return False
    if s in _JUNK_ROLE_EXACT:
        return False
    for marker in REJECT_MARKERS:
        if marker in s:
            return False
    if any(ch in s for ch in ("？", "?", "！", "!")):
        return False
    if any(s.startswith(prefix) for prefix in _JUNK_ROLE_PREFIXES):
        return False
    if s.startswith("做") and not any(m in s for m in _ROLE_HINT_MARKERS):
        return False
    return True


def resolve_effective_target_role(
    candidate: dict | None,
    *,
    resume_text: str | None = None,
    user_profile: dict | None = None,
    parsed_resume: dict | None = None,
) -> str:
    """Pick a scoring/search target role, ignoring session command fragments."""
    candidates: list[str] = []
    if candidate:
        candidates.append(str(candidate.get("targetRole") or candidate.get("target_role") or ""))
    if user_profile:
        goals = user_profile.get("careerGoals") or {}
        for role in goals.get("targetRoles") or []:
            candidates.append(str(role))
    for raw in candidates:
        role = normalize_target_role(raw.strip())
        if is_plausible_target_role(role):
            return role
    if resume_text:
        inferred = infer_target_role_from_resume_text(resume_text, parsed_resume or {})
        if is_plausible_target_role(inferred):
            return inferred
    return ""


def _clean_role_candidate(raw: str) -> str:
    s = (raw or "").strip()
    for prefix in _STRIP_PREFIXES:
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
    s = re.sub(r"^[，,。.!！?？、\s]+|[，,。.!！?？、\s]+$", "", s)
    if not s or len(s) > 36:
        return ""
    for marker in REJECT_MARKERS:
        if marker in s:
            return ""
    if any(ch in s for ch in ("？", "?", "！", "!")):
        return ""
    role = normalize_target_role(s)
    if not is_plausible_target_role(role):
        return ""
    return role


def extract_target_role_from_message(message: str) -> str | None:
    text = (message or "").strip()
    if not text:
        return None
    if any(marker in text for marker in ("面试", "模拟面试", "准备", "简历", "JD", "职位描述")):
        return None
    for pattern in _ROLE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        role = _clean_role_candidate(match.group(1))
        if role:
            return role
    return None


def maybe_apply_session_target_from_message(context: AgentContext, message: str) -> str | None:
    """Apply a session-only target role when the user explicitly mentions a new direction."""
    role = extract_target_role_from_message(message)
    if not role:
        return None
    set_session_target_role(context, role)
    return role
