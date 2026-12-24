"""Read session memory and propose updates without profile commit permission."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from ...llm import NarrativeEngine
from ...models import TraceStep
from ..chat_tool_runtime import ChatToolRuntime
from ..context import AgentContext
from ..registry import ToolRegistry
from ..stage_result import StageResult
from ..tracing import completed_step
from .execution_plan import ExecutionStage
from .stage_context import (
    _active_jobs_from_context, _as_plain_data, _is_contextual_research_query,
    _looks_like_compound_request, context_summary,
)
from ..memory_context_agent import apply_memory_context, fetch_memory_context


_PROFILE_LIST_PATHS: frozenset[str] = frozenset({
    "basicInfo.education",
    "careerGoals.targetRoles",
    "careerGoals.targetCompanies",
    "careerGoals.preferredCities",
    "careerGoals.preferredIndustries",
    "skills",
    "strengths",
    "weaknesses",
    "resumeIssues",
})

_PROFILE_SCALAR_PATHS: frozenset[str] = frozenset({
    "basicInfo.name",
    "memorySummary",
})

_PROFILE_SUPPORTED_PATHS: frozenset[str] = _PROFILE_LIST_PATHS | _PROFILE_SCALAR_PATHS


def _normalize_profile_update_args(
    raw_args: dict[str, Any] | None,
    *,
    session_id: int | None,
    message: str,
) -> dict[str, Any] | None:
    if not isinstance(raw_args, dict):
        return None
    args = dict(raw_args)
    if "newValue" in args and "new_value" not in args:
        args["new_value"] = args.pop("newValue")
    if "oldValue" in args and "old_value" not in args:
        args["old_value"] = args.pop("oldValue")
    path = str(args.get("path") or "").strip()
    if path not in _PROFILE_SUPPORTED_PATHS:
        return None
    operation = str(args.get("operation") or "").strip()
    if operation not in {"merge", "update"}:
        operation = "update" if path in _PROFILE_SCALAR_PATHS else "merge"
    value = args.get("new_value")
    if path in _PROFILE_LIST_PATHS:
        if isinstance(value, str):
            value = [value]
        elif isinstance(value, tuple):
            value = list(value)
        elif not isinstance(value, list):
            return None
        cleaned = [str(item).strip() for item in value if str(item or "").strip()]
        args["new_value"] = cleaned[:12]
    else:
        if isinstance(value, list):
            value = "；".join(str(item).strip() for item in value if str(item or "").strip())
        value = str(value or "").strip()
        args["new_value"] = value[:180]
    args["operation"] = operation
    args["path"] = path
    if session_id is not None:
        args["session_id"] = session_id
    evidence = args.get("evidence")
    if isinstance(evidence, str):
        evidence = [evidence]
    elif not isinstance(evidence, list):
        evidence = [message[:240]]
    args["evidence"] = [str(item).strip()[:240] for item in evidence if str(item or "").strip()][:5]
    if not args["evidence"]:
        args["evidence"] = [message[:240]]
    try:
        confidence = float(args.get("confidence", 0.8))
    except (TypeError, ValueError):
        confidence = 0.8
    args["confidence"] = max(0.0, min(1.0, confidence))
    args["reason"] = str(args.get("reason") or "User requested a profile update.").strip()[:180]
    return args


def _valid_profile_update_args(args: dict[str, Any] | None) -> bool:
    if not isinstance(args, dict):
        return False
    path = str(args.get("path") or "").strip()
    if path not in _PROFILE_SUPPORTED_PATHS:
        return False
    if str(args.get("operation") or "").strip() not in {"merge", "update"}:
        return False
    try:
        if float(args.get("confidence", 0.0)) < 0.6:
            return False
    except (TypeError, ValueError):
        return False
    value = args.get("new_value")
    if value in (None, "", []):
        return False
    values = value if isinstance(value, list) else [value]
    bad_values = {
        "画像",
        "用户画像",
        "求职画像",
        "这家公司",
        "该公司",
        "这个公司",
        "排名第一岗位",
        "排名第一岗位的公司",
        "刚才那个",
        "刚才的",
        "相关信息",
    }
    for item in values:
        text = str(item or "").strip()
        if not text or text in bad_values:
            return False
        if _is_contextual_research_query(text):
            return False
        if _looks_like_compound_request(text):
            return False
    return True


def _profile_update_argument_context(context: AgentContext) -> str:
    wm = context.working_memory or {}
    profile = context.user_profile or {}
    payload = {
        "activeJobs": _active_jobs_from_context(context, limit=5),
        "workingMemory": {
            key: value
            for key, value in wm.items()
            if key in {
                "activeCompany",
                "activeJobTitle",
                "activeJobId",
                "topMatchedJob",
                "activeJobRef",
                "lastStageResult",
                "stageResults",
                "targetRole",
                "sessionTargetRole",
                "researchEvidence",
            }
        },
        "currentProfile": {
            "basicInfo": profile.get("basicInfo") if isinstance(profile, dict) else {},
            "careerGoals": profile.get("careerGoals") if isinstance(profile, dict) else {},
            "skills": profile.get("skills") if isinstance(profile, dict) else [],
            "strengths": profile.get("strengths") if isinstance(profile, dict) else [],
            "weaknesses": profile.get("weaknesses") if isinstance(profile, dict) else [],
            "resumeIssues": profile.get("resumeIssues") if isinstance(profile, dict) else [],
            "memorySummary": profile.get("memorySummary") if isinstance(profile, dict) else "",
        },
        "recentObservations": [
            {
                "text": str(item.get("text") or "")[:300],
                "data": _as_plain_data(item.get("data") or {}),
            }
            for item in (context.observations or [])[-5:]
            if isinstance(item, dict)
        ],
        "recentMessages": context.to_messages(limit=8),
    }
    try:
        return json.dumps(payload, ensure_ascii=False, default=str)[:6000]
    except (TypeError, ValueError):
        return str(payload)[:6000]


class MemorySpecialist:
    def __init__(self, engine: NarrativeEngine, registry: ToolRegistry):
        self.engine = engine
        self.tools = ChatToolRuntime(engine, registry, {"propose_profile_update"})

    def run(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
    ) -> Iterator[tuple[str, TraceStep | StageResult | list[dict]]]:
        # Deterministic pre-read: fetch portrait/profile/artifact into packet
        packet = fetch_memory_context(context)
        apply_memory_context(context, packet)
        yield "trace", completed_step(
            "agent.stage.memory.context",
            "Loaded context: candidate=" + (packet.candidate_name or "unknown") + ", role=" + (packet.target_role or "N/A"),
            metadata={
                "candidateName": packet.candidate_name,
                "targetRole": packet.target_role,
                "weakPointCount": len(packet.weak_point_items),
                "skillCount": len(packet.skills),
            },
        )

        # Profile update: only when profile_write is enabled and task is profile_update
        if stage.task_kind == "profile_update":
            start = len(context.tool_calls)
            if packet.profile_write_enabled:
                yield from self.propose_update(context, message)
            yield "stage_result", StageResult.tools(context.tool_calls[start:])
        else:
            yield "stage_result", StageResult("success")

    def propose_update(
        self,
        context: AgentContext,
        message: str,
    ) -> Iterator[tuple[str, TraceStep]]:
        from ..profile_update_planner import infer_profile_update_arguments

        specialist = self.tools
        if not specialist.registry.has("propose_profile_update"):
            yield "trace", TraceStep(
                step="agent.tool.propose_profile_update",
                status="warning",
                summary="Profile update tool is not available.",
                toolCalls=["propose_profile_update"],
                metadata={"reason": "tool_unavailable"},
            )
            return

        args: dict[str, Any] | None = None
        argument_source = "fallback"
        planned_arguments: dict[str, Any] = {}
        if getattr(self.engine, "mode", None) == "llm":
            from ..tool_argument_planner import plan_tool_arguments

            calls = plan_tool_arguments(
                engine=self.engine,
                registry=specialist.registry,
                tools=["propose_profile_update"],
                message=message,
                context_block=(
                    context_summary(context, message)
                    + "\n\nStructured profile update context JSON:\n"
                    + _profile_update_argument_context(context)
                ),
                system_hint=(
                    "\nFor propose_profile_update (which writes immediately when auto-write is enabled), output operation, path, new_value, evidence, confidence, and reason. "
                    "Only pass stable user facts or explicit update requests. "
                    "Do not use placeholders like '画像', '这家公司', '排名第一岗位', or '刚才那个' as new_value. "
                    "If the user only says to use/read their profile, do not propose an update."
                ),
            )
            for call in calls:
                if call.tool == "propose_profile_update":
                    planned_arguments = dict(call.arguments or {})
                    candidate_args = _normalize_profile_update_args(
                        planned_arguments,
                        session_id=context.session_id,
                        message=message,
                    )
                    if _valid_profile_update_args(candidate_args):
                        args = candidate_args
                        argument_source = "llm"
                    break

        if args is None:
            fallback_args = infer_profile_update_arguments(
                message,
                session_id=context.session_id,
                engine=self.engine,
                context_summary=context_summary(context, message),
                recent_messages=context.to_messages(limit=8),
                working_memory=context.working_memory,
            )
            if _valid_profile_update_args(fallback_args):
                args = fallback_args
                argument_source = "fallback"

        if not args:
            yield "trace", TraceStep(
                step="agent.tool.propose_profile_update",
                status="warning",
                summary="Profile update requested, but no supported profile field could be inferred.",
                toolCalls=["propose_profile_update"],
                metadata={
                    "reason": "no_supported_profile_field",
                    "argumentSource": argument_source,
                    "plannedArguments": planned_arguments,
                },
            )
            return

        yield from specialist.run_tool(
            "propose_profile_update", args, context,
            metadata={"argumentSource": argument_source, "plannedArguments": planned_arguments},
        )
