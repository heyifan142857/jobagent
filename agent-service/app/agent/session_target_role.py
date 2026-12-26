"""Extract session-scoped target roles from user messages (temporary role switches)."""

from __future__ import annotations

import re

from ..resume_profile_infer import infer_target_role_from_resume_text
from ..target_role_normalize import REJECT_MARKERS, normalize_target_role
from .context import AgentContext
from .working_memory import set_session_target_role

_ROLE_HINT_MARKERS: tuple[str, ...] = (
    "前端",
    "后端",
    "全栈",
    "Java",
    "Python",
    "Go",
    "Golang",
    "测试",
    "运维",
    "算法",
    "数据",
    "Android",
    "iOS",
    "工程师",
    "开发",
    "客户端",
    "嵌入式",
    "AI",
    "产品",
    "机器学习",
    "深度学习",
    "安全",
    "游戏",
    "大数据",
    "云计算",
    "设计",
    "UI",
    "运营",
    "硬件",
    "网络",
    "量化",
    "NLP",
    "芯片",
    "大模型",
)
_JUNK_ROLE_EXACT: frozenset[str] = frozenset(
    {
        "做",
        "我",
        "帮我",
        "帮我做",
        "帮我准备",
        "准备",
        "匹配",
        "岗位",
        "一下",
        "看看",
        "搜",
        "搜索",
        "推荐",
        "找",
        "找找",
        "检索",
        "岗位匹配",
        "职位",
        "工作",
        "方向",
        "相关职位",
        "相关岗位",
        "第一个",
    }
)
_JUNK_ROLE_PREFIXES: tuple[str, ...] = (
    "帮我准备",
    "帮我做",
    "帮我",
    "请帮",
    "帮忙",
    "给我",
    "准备",
)

_NON_ROLE_FRAGMENT_MARKERS: tuple[str, ...] = (
    "到的",
    "刚才",
    "刚刚",
    "上次",
    "之前找",
    "这个",
    "那个",
    "哪个",
    "怎么样",
    "如何",
    "为什么",
    "一份",
    "适合我的",
)
_ORDINAL_FRAGMENT_RE = re.compile(r"第\s*[0-9一二三四五六七八九十]+")

_ROLE_SUFFIX = r"(?:开发工程师|工程师|岗位|职位|开发|工作|岗|方向)"
_ROLE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:今天|这次|现在)?想?临时(?:看看|查看|看|搜|搜索|找|了解)(.+?)岗位",
        re.IGNORECASE,
    ),
    re.compile(r"临时目标(?:查看|看|搜|搜索|找|了解)(.+?)岗位", re.IGNORECASE),
    re.compile(r"想关注(?:一下|下)?(.+?)岗位", re.IGNORECASE),
    re.compile(rf"想(?:关注)(?:一下|下)?(.+?){_ROLE_SUFFIX}", re.IGNORECASE),
    re.compile(r"(?:换|改|切|转)(?:成|到|向|为)(.+?)方向", re.IGNORECASE),
    re.compile(
        r"(?:帮我|给我)?(?:匹配|推荐|搜索|搜|找找|找|看看|看下|看|检索|了解)(?:一下|下)?[「『\"']?(.+?)(?:岗位|职位|工作|岗)",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:临时|今天|这次|现在|先|顺便)?(?:看看|看下|看|搜|搜索|检索|找|找找|匹配|推荐|了解)(?:一下|下)?[「『\"']?(.+?){_ROLE_SUFFIX}",
        re.IGNORECASE,
    ),
    re.compile(
        rf"(?:帮我|给我)(?:匹配|找|搜|搜索|推荐)(?:一下|下)?[「『\"']?(.+?)(?:{_ROLE_SUFFIX})?",
        re.IGNORECASE,
    ),
    re.compile(rf"想(?:做|当|找|看)(?:一下|下)?(.+?){_ROLE_SUFFIX}", re.IGNORECASE),
    re.compile(rf"(?:换|改|切)(?:成|到|为)?(.+?){_ROLE_SUFFIX}", re.IGNORECASE),
)

_STRIP_PREFIXES = (
    "一份",
    "一个",
    "一些",
    "一下",
    "下",
    "个",
    "些",
    "的",
    "相关",
    "有关",
    "关于",
    "看看",
    "看下",
)


def is_plausible_target_role(role: str | None) -> bool:
    """Reject imperative fragments or anaphoric phrases mistaken for a job title."""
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
    if any(marker in s for marker in _NON_ROLE_FRAGMENT_MARKERS):
        return False
    if _ORDINAL_FRAGMENT_RE.search(s):
        return False
    if any(ch in s for ch in ("？", "?", "！", "!")):
        return False
    if any(s.startswith(prefix) for prefix in _JUNK_ROLE_PREFIXES):
        return False
    if s.startswith("做") and not any(m in s for m in _ROLE_HINT_MARKERS):
        return False
    return True


def clean_target_role_text(raw: str | None) -> str:
    """Strip request quantifiers, intent prefixes and generic suffix noise from a role."""
    s = (raw or "").strip()
    s = re.sub(r"^(?:求职意向|意向岗位|目标岗位|期望岗位|求职目标)\s*[:：]?\s*", "", s)
    s = re.sub(r"^(?:一份|一个|一些|适合我的)\s*", "", s)
    s = re.sub(r"(?:方向)?相关(?:职位|岗位)$", "", s)
    if len(s) > 2:
        s = re.sub(r"(?:岗位|职位)$", "", s)
    if s.endswith("方向") and len(s) > 3:
        s = s[:-2]
    if s.endswith("相关的"):
        s = s[:-3].strip()
    if s.endswith("的") and len(s) > 2:
        s = s[:-1].strip()
    s = s.strip(" ：:，,。.!！?？、")
    return re.sub(r"\bJava\s+(?=开发|工程师)", "Java", s)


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
        candidates.append(
            str(candidate.get("targetRole") or candidate.get("target_role") or "")
        )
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
            s = s[len(prefix) :].strip()
    s = re.sub(r"^[，,。.!！?？、\s]+|[，,。.!！?？、\s]+$", "", s)
    s = clean_target_role_text(s)
    if not s or len(s) > 36:
        return ""
    for marker in REJECT_MARKERS:
        if marker in s:
            return ""
    if any(ch in s for ch in ("？", "?", "！", "!")):
        return ""
    if not is_plausible_target_role(s):
        return ""
    return s


def extract_target_role_from_message(message: str) -> str | None:
    text = (message or "").strip()
    if not text:
        return None
    explicit_goal = re.search(
        r"(?:目标岗位|目标职位|目标|求职方向)\s*(?:是|定为|设为|[:：])\s*([^，,。；;\n]{2,24})",
        text,
    )
    if explicit_goal:
        role = _clean_role_candidate(explicit_goal.group(1))
        if role:
            return role
    if any(
        marker in text
        for marker in ("面试", "模拟面试", "准备", "简历", "JD", "职位描述")
    ):
        return None
    if re.search(
        r"(?:刚才|刚刚|之前|上次).*(?:第\s*[0-9一二三四五六七八九十]+\s*[个名条]?|找到)|(?:第一个|第一个岗位)(?:怎么|如何)",
        text,
    ):
        return None
    for pattern in _ROLE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        role = _clean_role_candidate(match.group(1))
        if role:
            return role
    return None


def maybe_apply_session_target_from_message(
    context: AgentContext, message: str
) -> str | None:
    """Apply a session-only target role when the user explicitly mentions a new direction."""
    role = extract_target_role_from_message(message)
    if not role:
        return None
    set_session_target_role(context, role)
    return role
