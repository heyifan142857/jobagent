"""Profile summary helpers — single source for composer/API display."""

from __future__ import annotations

from ...resume_profile_infer import clean_summary_text


def build_profile_summary(profile: dict | None, *, fallback: str = "") -> str:
    if not profile:
        return fallback
    parts: list[str] = []
    basic_info = profile.get("basicInfo") or {}
    career_goals = profile.get("careerGoals") or {}
    if basic_info.get("name"):
        parts.append(f"name={basic_info['name']}")
    if career_goals.get("targetRoles"):
        parts.append("target roles: " + ", ".join(map(str, career_goals.get("targetRoles", [])[:5])))
    if profile.get("skills"):
        parts.append("skills: " + ", ".join(map(str, profile.get("skills", [])[:10])))
    if profile.get("memorySummary"):
        parts.append(str(profile.get("memorySummary"))[:240])
    return " | ".join(parts) if parts else fallback


def build_resume_memory_summary(structured: dict, extracted_text: str) -> str:
    parts: list[str] = []
    headline = clean_summary_text(structured.get("headline") or "")
    if headline:
        parts.append(headline)
    skills = [str(item).strip() for item in structured.get("skills") or [] if str(item).strip()][:5]
    if skills:
        parts.append(f"技能：{'、'.join(skills)}")
    projects = [str(item).strip() for item in structured.get("projects") or [] if str(item).strip()][:2]
    if projects:
        parts.append(f"项目：{'；'.join(projects)}")
    if not parts:
        fallback = clean_summary_text(extracted_text[:240])
        if fallback:
            parts.append(fallback)
    return " | ".join(parts)[:180]
