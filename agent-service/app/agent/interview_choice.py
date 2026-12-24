"""Prepare an interview recommendation without starting an interview."""

from __future__ import annotations

import logging
from typing import Any

from ..llm import NarrativeEngine
from .context import AgentContext

logger = logging.getLogger(__name__)


def _recommended_interview_config_from_message(
    message: str,
    context: AgentContext,
    *,
    engine: NarrativeEngine | None = None,
    registry: Any | None = None,
) -> dict[str, Any]:
    if engine is not None and registry is not None:
        try:
            from .workflow_executor import build_workflow_args, build_workflow_planned_args

            defaults = build_workflow_args("start_interview", context)
            planned, source = build_workflow_planned_args(
                tool_name="start_interview",
                context=context,
                message=message,
                engine=engine,
                registry=registry,
            )
            merged = {**defaults, **planned}
            if merged:
                return _interview_config_from_args(merged, context, source=source)
        except Exception:
            logger.exception("agent.interview_config_planner_failed")

    text = (message or "").lower()
    interview_type = "simple"
    reason = "根据当前对话准备通用模拟面试。"
    focus: list[str] = []
    if any(key in text for key in ("系统设计", "架构", "高并发", "分布式")):
        interview_type = "system_design"
        reason = "用户提到了系统设计或架构相关练习，推荐系统设计面试。"
        focus = ["架构拆解", "容量与扩展性", "一致性与故障处理"]
    elif any(key in text for key in ("项目", "深挖", "经历", "实习")):
        interview_type = "project_deep_dive"
        reason = "用户更关注项目经历表达，推荐项目深挖面试。"
        focus = ["项目背景", "个人贡献", "难点复盘"]
    elif any(key in text for key in ("八股", "基础", "技术基础", "知识点")):
        interview_type = "technical_basic"
        reason = "用户更关注技术基础查漏补缺，推荐技术基础面试。"
        focus = ["核心概念", "原理理解", "边界场景"]
    elif any(key in text for key in ("行为", "hr", "软技能", "冲突", "沟通")):
        interview_type = "behavioral"
        reason = "用户更关注行为与沟通类问题，推荐行为面试。"
        focus = ["STAR 表达", "协作沟通", "复盘成长"]
    target_role = ""
    if context.candidate:
        target_role = str(context.candidate.get("targetRole") or context.candidate.get("target_role") or "").strip()
    return {
        "interviewType": interview_type,
        "rounds": 7,
        "focusInstructions": focus,
        "recommendationReason": reason,
        "targetRole": target_role or None,
        "useInterviewMemory": True,
    }


def _interview_config_from_args(args: dict[str, Any], context: AgentContext, *, source: str = "deterministic") -> dict[str, Any]:
    interview_type = str(args.get("interviewType") or "simple").strip() or "simple"
    if interview_type not in {"simple", "project_deep_dive", "technical_basic", "behavioral", "system_design", "custom"}:
        interview_type = "simple"
    try:
        rounds = int(args.get("rounds") or 7)
    except (TypeError, ValueError):
        rounds = 7
    rounds = max(3, min(20, rounds))

    focus_raw = args.get("focusInstructions") or []
    if isinstance(focus_raw, str):
        focus = [line.strip() for line in focus_raw.splitlines() if line.strip()]
    elif isinstance(focus_raw, list):
        focus = [str(item).strip() for item in focus_raw if str(item).strip()]
    else:
        focus = []

    target_company = str(args.get("target_company") or args.get("targetCompany") or "").strip()
    if target_company:
        company_focus = f"目标公司：{target_company}"
        if company_focus not in focus:
            focus.append(company_focus)

    target_role = str(args.get("target_role") or args.get("targetRole") or "").strip()
    if not target_role and context.candidate:
        target_role = str(context.candidate.get("targetRole") or context.candidate.get("target_role") or "").strip()

    reason = str(args.get("recommendationReason") or "").strip()
    if not reason:
        reason = "根据当前对话和上下文自动推荐。"

    config: dict[str, Any] = {
        "interviewType": interview_type,
        "rounds": rounds,
        "focusInstructions": focus[:8],
        "recommendationReason": reason,
        "targetRole": target_role or None,
        "useInterviewMemory": bool(args.get("useInterviewMemory", True)),
        "argumentSource": source,
    }
    custom = str(args.get("customInstructions") or "").strip()
    if custom:
        config["customInstructions"] = custom
    if target_company:
        config["targetCompany"] = target_company
    return config
