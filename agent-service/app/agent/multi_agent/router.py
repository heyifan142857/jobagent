"""Route classified intents to specialist agents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..intent_gate import IntentGateResult

SpecialistId = Literal["match", "resume", "chat", "orchestrator"]

SPECIALIST_LABELS: dict[SpecialistId, str] = {
    "match": "岗位匹配专员",
    "resume": "简历优化专员",
    "chat": "对话助理",
    "orchestrator": "全流程编排专员",
}

INTENT_TO_SPECIALIST: dict[str, SpecialistId] = {
    "job_match": "match",
    "job_search": "match",
    "career_planning": "match",
    "resume_optimize": "resume",
    "full_workflow": "orchestrator",
    "interview_start": "chat",
    "web_search": "chat",
    "web_fetch": "chat",
    "current_date": "chat",
    "chat": "chat",
    "resume_status_query": "chat",
    "ambiguous": "chat",
}


@dataclass(frozen=True)
class RouteDecision:
    specialist_id: SpecialistId
    label: str
    reasoning: str
    forced_plan: list[str] | None = None


def route_intent(gate: IntentGateResult) -> RouteDecision:
    specialist_id = INTENT_TO_SPECIALIST.get(gate.intent, "chat")
    label = SPECIALIST_LABELS[specialist_id]

    if gate.intent == "full_workflow":
        reasoning = "用户请求完整求职流程，交由编排专员串行调度多个工作流。"
        forced_plan = list(gate.plan)
    elif specialist_id == "match":
        reasoning = f"意图为「{gate.intent}」，交由岗位匹配专员处理检索与打分。"
        forced_plan = [name for name in gate.plan if name in {
            "match_jobs", "search_jobs", "search_external_jobs", "get_job_detail", "fetch_job_jd",
        }] or ["match_jobs"]
    elif specialist_id == "resume":
        reasoning = "用户请求简历优化/诊断，交由简历专员处理。"
        forced_plan = ["generate_resume"]
    else:
        reasoning = "普通对话或辅助查询，交由对话助理直接回复或调用轻量工具。"
        forced_plan = list(gate.plan) if gate.should_call_tool else []

    return RouteDecision(
        specialist_id=specialist_id,
        label=label,
        reasoning=reasoning,
        forced_plan=forced_plan or None,
    )
