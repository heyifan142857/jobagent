"""Resume upload profile inference — target role and related helpers."""

from __future__ import annotations

import re
from typing import Any

from .target_role_normalize import REJECT_MARKERS, normalize_role_terms


def clean_summary_text(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    for marker in ("性别:", "出生年月", "教育背景", "项目", "实习", "工作经历", "个人主⻚", "个人主页"):
        value = value.replace(marker, "")
    value = " ".join(value.split())
    return value[:180].strip()


def _short_role_label(text: str, fe_in_text: bool, be_in_text: bool) -> str:
    """Return a concise role label; avoid using entire resume lines as search keywords."""
    part = clean_summary_text(text)
    if not part:
        return ""
    if len(part) <= 32 and not any(marker in part for marker in REJECT_MARKERS):
        return part
    if fe_in_text and not be_in_text:
        return "前端开发工程师"
    if be_in_text and not fe_in_text:
        return "后端开发工程师"
    if "全栈" in part:
        return "全栈工程师"
    return part[:32].strip()


def normalize_target_role(value: Any, *, fallback: str = "") -> str:
    text = normalize_role_terms(clean_summary_text(value))
    text = re.sub(r"^(?:求职意向|意向岗位|目标岗位|期望岗位|求职目标)\s*[:：]?\s*", "", text)
    text = re.split(r"\s+技能\s*[:：]", text, maxsplit=1)[0].strip(" ：:")
    if not text:
        return fallback
    if len(text) > 80:
        return fallback
    if any(marker in text for marker in REJECT_MARKERS):
        return fallback
    if re.search(r"\d{4}\.\d{2}", text):
        return fallback

    normalized = re.sub(r"\s*[|｜/\\>]+\s*", " - ", text)
    parts = [part.strip() for part in re.split(r"\s*[-—–·]\s*", normalized) if part.strip()]
    role_keywords = ("后端工程师", "后端开发", "后端", "前端", "全栈", "测试", "运维", "算法", "产品", "研发", "工程师", "开发")
    tech_keywords = ("java", "go", "python", "c++", "c#", "node", "android", "ios", "flutter", "php", "rust", "kotlin", "scala")

    text_lower = text.lower()
    frontend_markers = ("前端", "frontend", "react", "vue", "angular", "web前端")
    backend_markers = ("后端", "backend", "服务端")
    fe_in_text = any(m in text or m in text_lower for m in frontend_markers)
    be_in_text = any(m in text or m in text_lower for m in backend_markers)

    for part in parts[::-1]:
        lowered = part.lower()
        if any(keyword in part for keyword in role_keywords):
            return _short_role_label(part, fe_in_text, be_in_text)
        if any(keyword in lowered for keyword in tech_keywords):
            if fe_in_text and not be_in_text:
                return "前端开发工程师"
            if be_in_text and not fe_in_text:
                return "后端开发工程师"
            return _short_role_label(part, fe_in_text, be_in_text)

    if any(keyword in text for keyword in role_keywords):
        if fe_in_text and not be_in_text:
            return _short_role_label(text, True, False) if "前端" in text else "前端开发工程师"
        if be_in_text and not fe_in_text:
            return _short_role_label(text, False, True) if "后端" in text else "后端开发工程师"
        return _short_role_label(text, fe_in_text, be_in_text)
    if any(keyword in text_lower for keyword in tech_keywords):
        if fe_in_text and not be_in_text:
            return "前端开发工程师"
        if be_in_text and not fe_in_text:
            return "后端开发工程师"
        return _short_role_label(text, fe_in_text, be_in_text)
    return fallback


def filter_target_roles(values: list[Any] | None) -> list[str]:
    roles: list[str] = []
    for item in values or []:
        role = normalize_target_role(item, fallback="")
        if role and role not in roles:
            roles.append(role)
    return roles[:5]


def infer_target_role_from_resume_text(extracted_text: str, structured: dict[str, Any] | None = None) -> str:
    structured = structured or {}
    headline = str(structured.get("headline") or "").strip()
    for candidate in (headline, extracted_text[:1200]):
        role = normalize_target_role(candidate, fallback="")
        if role:
            return role

    combined = f"{headline}\n{extracted_text[:3000]}".lower()
    frontend_markers = (
        "前端开发", "前端工程师", "web前端", "frontend", "react", "vue", "angular",
        "typescript", "javascript", "html", "css", "next.js", "vite",
    )
    backend_markers = (
        "后端开发", "后端工程师", "服务端", "backend", "java", "spring", "go语言",
        "golang", "微服务", "分布式",
    )
    fe_hits = sum(1 for m in frontend_markers if m in combined)
    be_hits = sum(1 for m in backend_markers if m in combined)
    if fe_hits > be_hits and fe_hits > 0:
        return "前端开发工程师"
    if be_hits > fe_hits and be_hits > 0:
        return "后端开发工程师"
    if fe_hits > 0:
        return "前端开发工程师"
    if be_hits > 0:
        return "后端开发工程师"
    return ""


def infer_upload_target_role(
    extracted_text: str,
    structured: dict[str, Any],
    target_role_form: str | None,
    context_candidate: dict[str, Any] | None,
) -> str:
    if target_role_form and str(target_role_form).strip():
        return normalize_target_role(target_role_form, fallback="")
    from_resume = infer_target_role_from_resume_text(extracted_text, structured)
    if from_resume:
        return from_resume
    stale = normalize_target_role((context_candidate or {}).get("targetRole"), fallback="")
    if stale:
        return stale
    return normalize_target_role(structured.get("headline", ""), fallback="")
