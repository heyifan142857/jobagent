"""Role-family detection for job search filtering and match scoring."""

from __future__ import annotations

import re

TECH_FAMILIES: dict[str, tuple[str, ...]] = {
    "frontend": (
        "前端", "frontend", "web前端", "h5", "小程序", "react", "vue", "angular",
        "typescript", "javascript", "next.js", "vite", "webpack", "tailwind", "css", "html",
    ),
    "backend": (
        "后端", "backend", "服务端", "server", "java", "spring", "go语言", "golang",
        "python开发", "python工程师", "微服务", "分布式",
    ),
    "fullstack": ("全栈", "全端", "fullstack", "full stack", "full-stack"),
    "data": (
        "数据", "算法", "机器学习", "深度学习", "ai工程师", "ai开发", "ai算法",
        "人工智能", "大数据", "nlp", "计算机视觉",
    ),
    "test": ("测试", "qa", "质量保障"),
    "ops": ("运维", "devops", "sre", "基础设施"),
    "mobile": ("移动端", "android", "安卓", "ios", "客户端", "flutter", "react native"),
    "embedded": ("嵌入式", "单片机", "固件", "mcu"),
}

NON_TECH_FAMILIES: dict[str, tuple[str, ...]] = {
    "sales": ("销售", "商务拓展", "bd", "客户经理", "销售总监", "销售经理"),
    "product": ("产品经理", "产品专员", "产品助理", "product manager"),
    "hr": ("人力资源", "招聘专员", "hrbp", "hr"),
    "finance": ("财务", "会计", "出纳"),
    "admin": ("行政", "助理", "文员"),
    "design": ("ui", "ui设计", "交互设计", "视觉设计", "平面设计", "设计师", "ux"),
}

_ALL_MARKERS: dict[str, tuple[str, ...]] = {**TECH_FAMILIES, **NON_TECH_FAMILIES}


def _contains_marker(text: str, marker: str) -> bool:
    if not marker:
        return False
    if marker.isascii():
        pattern = rf"(?<![a-z0-9_]){re.escape(marker.lower())}(?![a-z0-9_])"
        return re.search(pattern, text.lower()) is not None
    return marker.lower() in text.lower()


def detect_role_families(text: str) -> set[str]:
    raw = (text or "").strip()
    if not raw:
        return set()
    found: set[str] = set()
    for family, markers in _ALL_MARKERS.items():
        if any(_contains_marker(raw, marker) for marker in markers):
            found.add(family)
    return found


def _job_families(job_title: str, job_type: str = "") -> set[str]:
    title_families = detect_role_families(job_title)
    if title_families:
        return title_families
    return detect_role_families(job_type)


def is_search_hard_excluded(candidate_role: str, job_title: str, job_type: str = "") -> bool:
    """Search-stage filter: hard-drop tech/non-tech mismatches, keep cross-tech candidates."""
    candidate_families = detect_role_families(candidate_role)
    job_families = _job_families(job_title, job_type)
    candidate_tech = candidate_families & TECH_FAMILIES.keys()
    candidate_non_tech = candidate_families & NON_TECH_FAMILIES.keys()
    job_non_tech = job_families & NON_TECH_FAMILIES.keys()
    job_tech = job_families & TECH_FAMILIES.keys()
    if candidate_tech and job_non_tech and not job_tech:
        return True
    if candidate_non_tech and job_tech and not job_non_tech:
        return True
    return False


_ROLE_CORE_TOKENS: tuple[str, ...] = (
    "数据分析", "数据开发", "大数据", "前端", "后端", "全栈", "测试", "运维",
    "算法", "android", "安卓", "ios", "客户端", "移动端", "嵌入式", "产品经理", "设计",
)


def _role_core_token_in_title(role_lower: str, title_lower: str) -> bool:
    for token in _ROLE_CORE_TOKENS:
        if token in role_lower and token in title_lower:
            return True
    return False


def role_title_aligned(candidate_role: str, job_title: str) -> bool:
    role_lower = (candidate_role or "").strip().lower()
    title_lower = (job_title or "").strip().lower()
    if role_lower and role_lower in title_lower:
        return True
    return _role_core_token_in_title(role_lower, title_lower)


def is_job_role_compatible(candidate_role: str, job_title: str, job_type: str = "") -> bool:
    """Reject clearly wrong role families (tech<->non-tech, disjoint non-tech, disjoint tech)."""
    candidate_families = detect_role_families(candidate_role)
    job_families = _job_families(job_title, job_type)

    if not candidate_families or not job_families:
        return True

    candidate_tech = candidate_families & TECH_FAMILIES.keys()
    candidate_non_tech = candidate_families & NON_TECH_FAMILIES.keys()
    job_tech = job_families & TECH_FAMILIES.keys()
    job_non_tech = job_families & NON_TECH_FAMILIES.keys()

    if candidate_tech and job_non_tech and not job_tech:
        return False
    if candidate_non_tech and job_tech and not job_non_tech:
        return False
    if (
        candidate_non_tech
        and job_non_tech
        and not (candidate_non_tech & job_non_tech)
        and not candidate_tech
        and not job_tech
    ):
        return False

    if "fullstack" in candidate_families and job_tech:
        return True

    if candidate_tech and job_tech:
        if candidate_tech & job_tech:
            return True
        if "fullstack" in candidate_families or "fullstack" in job_families:
            return True
        return False

    return True


def role_alignment_bonus(candidate_role: str, job_title: str, job_type: str = "") -> int:
    """Role alignment points for scoring (-45 .. 25); negative means incompatible/weak."""
    role_lower = (candidate_role or "").strip().lower()
    title_lower = (job_title or "").strip().lower()

    if role_lower and role_lower in title_lower:
        return 25
    if role_lower and _role_core_token_in_title(role_lower, title_lower):
        return 21
    if not is_job_role_compatible(candidate_role, job_title, job_type):
        return -45

    candidate_families = detect_role_families(candidate_role)
    job_families = _job_families(job_title, job_type)
    candidate_tech = candidate_families & TECH_FAMILIES.keys()
    job_tech = job_families & TECH_FAMILIES.keys()
    candidate_non_tech = candidate_families & NON_TECH_FAMILIES.keys()
    job_non_tech = job_families & NON_TECH_FAMILIES.keys()

    if "fullstack" in candidate_families and job_tech:
        return 15
    if candidate_tech and job_tech and (candidate_tech & job_tech):
        return 17
    if candidate_non_tech and job_non_tech and (candidate_non_tech & job_non_tech):
        return 19
    if candidate_tech and job_tech and not (candidate_tech & job_tech):
        return -25

    tokens = [t for t in re.split(r"[\s/·、,，-]+", role_lower) if len(t) >= 2]
    if any(token in title_lower for token in tokens):
        return 10
    return 6
