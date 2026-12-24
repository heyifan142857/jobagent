"""Role-family detection for job search filtering and match scoring."""

from __future__ import annotations

TECH_FAMILIES: dict[str, tuple[str, ...]] = {
    "frontend": (
        "前端", "frontend", "web前端", "h5", "小程序", "react", "vue", "angular",
        "typescript", "javascript", "next.js", "vite", "webpack", "tailwind", "css", "html", "ui",
    ),
    "backend": (
        "后端", "backend", "服务端", "server", "java", "spring", "go语言", "golang",
        "python后端", "微服务", "分布式",
    ),
    "fullstack": ("全栈", "全端", "fullstack", "full stack", "full-stack"),
    "data": ("数据", "数据分析", "算法", "机器学习", "ai工程师", "人工智能"),
    "test": ("测试", "qa", "质量保障"),
    "ops": ("运维", "devops", "sre", "基础设施"),
}

NON_TECH_FAMILIES: dict[str, tuple[str, ...]] = {
    "sales": ("销售", "商务拓展", "bd", "客户经理", "销售总监", "销售经理"),
    "product": ("产品经理", "产品专员", "product manager"),
    "hr": ("人力资源", "招聘专员", "hrbp"),
    "finance": ("财务", "会计", "出纳"),
    "admin": ("行政", "助理", "文员"),
}


def _contains_marker(text: str, marker: str) -> bool:
    m = marker.lower()
    return m in text.lower() or marker in text


def detect_role_families(text: str) -> set[str]:
    raw = (text or "").strip()
    if not raw:
        return set()
    found: set[str] = set()
    for family, markers in {**TECH_FAMILIES, **NON_TECH_FAMILIES}.items():
        if any(_contains_marker(raw, marker) for marker in markers):
            found.add(family)
    return found


def is_search_hard_excluded(candidate_role: str, job_title: str, job_type: str = "") -> bool:
    """Search-stage filter: only hard-drop clearly wrong non-tech families (e.g. 销售总监)."""
    candidate_families = detect_role_families(candidate_role)
    job_families = detect_role_families(f"{job_title} {job_type}")
    candidate_tech = candidate_families & TECH_FAMILIES.keys()
    job_non_tech = job_families & NON_TECH_FAMILIES.keys()
    job_tech = job_families & TECH_FAMILIES.keys()
    return bool(candidate_tech and job_non_tech and not job_tech)


_ROLE_CORE_TOKENS: tuple[str, ...] = (
    "前端", "后端", "全栈", "测试", "运维", "算法", "数据", "android", "ios", "客户端",
)


def _role_core_token_in_title(role_lower: str, title_lower: str) -> bool:
    for token in _ROLE_CORE_TOKENS:
        if token in role_lower and token in title_lower:
            return True
    return False


def role_title_aligned(candidate_role: str, job_title: str) -> bool:
    role_lower = (candidate_role or "").lower()
    title_lower = (job_title or "").lower()
    if role_lower and role_lower in title_lower:
        return True
    return _role_core_token_in_title(role_lower, title_lower)


def is_job_role_compatible(candidate_role: str, job_title: str, job_type: str = "") -> bool:
    """Reject clearly wrong families (e.g. 前端简历 → 销售总监)."""
    candidate_families = detect_role_families(candidate_role)
    job_families = detect_role_families(f"{job_title} {job_type}")

    if not candidate_families or not job_families:
        return True

    candidate_tech = candidate_families & TECH_FAMILIES.keys()
    job_tech = job_families & TECH_FAMILIES.keys()
    job_non_tech = job_families & NON_TECH_FAMILIES.keys()

    if candidate_tech and job_non_tech and not job_tech:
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
    """Score adjustment for title/role alignment (-40 .. +18)."""
    candidate_families = detect_role_families(candidate_role)
    job_families = detect_role_families(f"{job_title} {job_type}")
    title_lower = (job_title or "").lower()
    role_lower = (candidate_role or "").lower()

    if role_lower and role_lower in title_lower:
        return 18
    if role_lower and _role_core_token_in_title(role_lower, title_lower):
        return 16

    if not is_job_role_compatible(candidate_role, job_title, job_type):
        return -45

    candidate_tech = candidate_families & TECH_FAMILIES.keys()
    job_tech = job_families & TECH_FAMILIES.keys()

    if "fullstack" in candidate_families and job_tech:
        return 12
    if candidate_tech and job_tech and (candidate_tech & job_tech):
        return 14

    if candidate_tech and job_tech and not (candidate_tech & job_tech):
        return -25

    if any(token in title_lower for token in role_lower.split() if len(token) >= 2):
        return 8

    return 0
