from __future__ import annotations

from typing import Any


def _adjust_after_match_jobs(context: Any, result: Any) -> dict | None:
    if not isinstance(result, dict):
        return None
    if result.get("matches"):
        return None
    remaining = context.get_remaining_plan_names()
    new_plan = ["search_external_jobs"] + [step for step in remaining if step != "search_external_jobs"]
    return {
        "reason": "岗位匹配没有结果，建议改用岗位搜索获取候选岗位",
        "new_plan": new_plan,
    }


def _adjust_after_generate_resume(context: Any, result: Any) -> dict | None:
    if not isinstance(result, dict):
        return None
    gap = result.get("gapAnalysis", {})
    if not isinstance(gap, dict) or gap.get("score", 100) >= 25:
        return None
    wm_role = str((getattr(context, "working_memory", None) or {}).get("targetRole") or "").strip()
    profile_roles = (getattr(context, "user_profile", None) or {}).get("careerGoals", {}).get(
        "targetRoles"
    ) or []
    if wm_role and profile_roles and wm_role not in profile_roles:
        return None
    remaining = context.get_remaining_plan_names()
    if "match_jobs" not in remaining:
        return None
    new_plan = ["match_jobs"] + [step for step in remaining if step != "match_jobs"]
    return {
        "reason": f"简历与目标岗位匹配度仅 {gap['score']}%，可尝试其他岗位方向",
        "new_plan": new_plan,
    }


def _adjust_after_start_interview(context: Any, result: Any) -> dict | None:
    if context.active_resume_text():
        return None
    remaining = context.get_remaining_plan_names()
    if "generate_resume" in remaining:
        return None
    return {
        "reason": "用户未提供简历，面试缺少针对性，建议先生成简历",
        "new_plan": ["generate_resume"] + remaining,
    }
