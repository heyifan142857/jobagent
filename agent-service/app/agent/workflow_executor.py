"""Workflow Executor — deterministic workflow tool invocation.

WorkflowExecutor receives an explicit tool_name and builds arguments
from the context's working memory (populated by Memory/Research agents).

This ensures workflow tools (match_jobs, generate_resume, start_interview)
are never skipped by LLM indecision.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

from ..llm import NarrativeEngine
from ..models import ChatAction, ChatResponse, TraceStep
from ..logging_config import request_id_var
from ..config import get_settings
from .context import AgentContext
from .stage_result import StageResult
from .chat_tool_runtime import ChatToolRuntime
from .interview_choice import _interview_config_from_args, _recommended_interview_config_from_message
from .tool_reply import ToolReplyComposer
from .workflow_results import WorkflowResults
from .execution_logger import AgentExecutionLogger
from .registry import ToolRegistry, get_global_registry
from .tool_scopes import specialist_id_for_tool
from .tool_management import enabled_agent_tool_names
from .tracing import completed_step
from .tool_argument_planner import plan_tool_arguments

WORKFLOW_TOOL_NAMES: frozenset[str] = frozenset({
    "match_jobs",
    "generate_resume",
    "start_interview",
})


class WorkflowExecutor:
    def __init__(
        self,
        engine: NarrativeEngine,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.engine = engine
        self.registry = registry or get_global_registry()
        self._enabled = enabled_agent_tool_names()

    def run_stage(self, tool_name: str, context: AgentContext, message: str, goal: str):
        """Expose progress and a typed outcome, never an intermediate public answer."""
        start = len(context.tool_calls)
        response = None
        for event, value in self.run(tool_name, context, message, goal):
            if event == "trace":
                yield event, value
            elif event == "result":
                response = value
        yield "stage_result", StageResult.workflow(tool_name, response, context.tool_calls[start:])

    def run(
        self,
        tool_name: str,
        context: AgentContext,
        message: str = "",
        goal: str = "",
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        if tool_name not in WORKFLOW_TOOL_NAMES:
            yield "result", ChatResponse(
                sessionId=context.session_id,
                message=f"Unknown workflow tool: {tool_name}",
            )
            return

        sid = specialist_id_for_tool(tool_name)

        if tool_name not in self._enabled or not self.registry.has(tool_name):
            warning = f"工作流不可用：{tool_name}"
            yield "result", ChatResponse(sessionId=context.session_id, message=warning, warnings=[warning])
            return
        specialist = ChatToolRuntime(self.engine, self.registry, {tool_name})

        planned_args, argument_source = build_workflow_planned_args(
            tool_name=tool_name,
            context=context,
            message=message,
            engine=self.engine,
            registry=specialist.registry,
        )
        args = build_workflow_args(tool_name, context)
        if planned_args:
            args.update(planned_args)
            argument_source = "llm"
        if args.get("target_role"):
            context.working_memory["targetRole"] = args["target_role"]
            if context.candidate is None:
                context.candidate = {}
            if isinstance(context.candidate, dict):
                context.candidate["targetRole"] = args["target_role"]
        if args.get("target_company"):
            context.working_memory["targetCompany"] = args["target_company"]
        if args.get("preferred_city"):
            constraints = context.working_memory.get("constraints")
            if not isinstance(constraints, dict):
                constraints = {}
                context.working_memory["constraints"] = constraints
            constraints["city"] = args["preferred_city"]
            if context.candidate is None:
                context.candidate = {}
            if isinstance(context.candidate, dict):
                context.candidate["preferredCity"] = args["preferred_city"]
        if args.get("target_job_id"):
            context.target_job_id = args["target_job_id"]
        if args.get("job_snapshot"):
            context.working_memory["jobSnapshot"] = args["job_snapshot"]
        if args.get("resume_asset_id"):
            context.active_resume_asset_id = args["resume_asset_id"]
        if args.get("candidate_name"):
            context.working_memory["candidateName"] = args["candidate_name"]
        if tool_name == "start_interview":
            interview_config = context.working_memory.get("interviewConfig")
            if not isinstance(interview_config, dict):
                interview_config = {}
                context.working_memory["interviewConfig"] = interview_config
            for source_key, target_key in (
                ("interviewType", "interviewType"),
                ("rounds", "rounds"),
                ("focusInstructions", "focusInstructions"),
                ("customInstructions", "customInstructions"),
                ("useInterviewMemory", "useInterviewMemory"),
                ("recommendationReason", "recommendationReason"),
                ("target_company", "targetCompany"),
                ("target_role", "targetRole"),
            ):
                if source_key in args:
                    interview_config[target_key] = args[source_key]

        workflow_step = TraceStep(
            step=f"agent.workflow.{tool_name}",
            status="completed",
            summary=goal or f"Execute {tool_name}",
            metadata={
                "argumentSource": argument_source,
                "plannedArguments": planned_args,
                "workflowArgs": {k: v for k, v in args.items() if k not in {"candidate", "resume_text"}},
            },
        )

        if context.logger is None:
            settings = get_settings()
            context.logger = AgentExecutionLogger(
                task_id=request_id_var.get(),
                log_dir=settings.log_dir if settings.agent_execution_log_enabled else None,
                enabled=settings.agent_execution_log_enabled,
            )

        yield "trace", workflow_step
        if tool_name == "start_interview":
            config = (
                _interview_config_from_args(args, context, source=argument_source)
                if planned_args else _recommended_interview_config_from_message(message, context)
            )
            from ..workflows.interview.interview_plan import INTERVIEW_TYPE_STRATEGIES

            label = INTERVIEW_TYPE_STRATEGIES[config["interviewType"]].label
            config["interviewTypeLabel"] = label
            yield "trace", completed_step(
                "agent.interview_choice", f"已推荐{label}，等待用户选择练习方式。",
                metadata={"requiresConfirmation": True, "interviewConfig": config},
            )
            yield "result", ChatResponse(
                sessionId=context.session_id,
                message=f"建议选择{label}。{config.get('recommendationReason', '')}请先选择练习方式。",
                actions=[ChatAction(actionType="start_interview", description=f"开始{label}", interviewConfig=config)],
                activeSpecialist=sid,
            )
            return

        defaults = specialist._default_arguments(tool_name, context, message)
        resolved = specialist._resolve_arguments(tool_name, {**defaults, **args}, context)
        if tool_name == "generate_resume":
            # A new conversation may have no persisted turn yet.
            if context.aggregate_workflow_results or any(
                word in message for word in ("跳过", "直接生成", "不要追问", "无需补充")
            ):
                resolved["skip_clarification"] = True
            if not resolved.get("modification_request") and any(
                word in message for word in ("精简", "删掉", "排版", "润色", "突出", "量化", "调整", "改成", "改为")
            ):
                resolved["modification_request"] = message
        result = yield from specialist.run_tool(tool_name, resolved, context, metadata={"specialist": sid})
        if specialist.tool_requires_confirmation(result):
            token = uuid4().hex
            context.pending_tool_confirmation = {
                "confirmationId": token, "tool": tool_name, "arguments": resolved, "risk": result.get("risk"),
            }
            yield "result", ChatResponse(
                sessionId=context.session_id,
                message=specialist.confirmation_required_reply(tool_name, resolved, result),
                actions=[ChatAction(actionType=f"confirm_tool:{tool_name}", confirmationId=token,
                                    description=f"确认执行{specialist.workflow_label(tool_name)}")],
                warnings=["该工具需要用户确认后才能执行。"],
            )
            return
        if not specialist.tool_result_success(result):
            error = specialist.summarize_tool_result(tool_name, result)
            yield "result", ChatResponse(sessionId=context.session_id, message=error, warnings=[error])
            return

        from .multi_agent.handoff import suggest_handoff_actions

        artifacts = WorkflowResults()
        artifacts.apply(context, tool_name, result)
        if artifacts.resume and artifacts.resume.status == "needs_input":
            yield "result", ChatResponse(
                sessionId=context.session_id, resume=artifacts.resume, activeSpecialist=sid,
                message=specialist.registry.get(tool_name).render_response(result),
            )
            return
        context.mark_workflow_completed(tool_name)
        if context.aggregate_workflow_results:
            reply = specialist.summarize_tool_result(tool_name, result)
        elif artifacts.match:
            reply = ToolReplyComposer._factual_match_follow_up_reply(artifacts.match, context, message)
        else:
            reply = specialist.registry.get(tool_name).render_response(result)
        yield "result", ChatResponse(
            sessionId=context.session_id, message=reply, match=artifacts.match, resume=artifacts.resume,
            actions=suggest_handoff_actions(sid, match_result=artifacts.match, resume_result=artifacts.resume),
            activeSpecialist=sid, warnings=result.get("warnings", []) if isinstance(result, dict) else [],
        )


def _extract_target_role(context: AgentContext) -> str:
    wm = context.working_memory
    role = str(wm.get("sessionTargetRole") or wm.get("targetRole") or "")
    if role:
        wm["targetRole"] = role
        candidate = getattr(context, "candidate", None)
        if candidate is None:
            candidate = {}
            context.candidate = candidate
        if isinstance(candidate, dict):
            candidate["targetRole"] = role
    return role


def _extract_job_id_from_working_memory(wm: dict[str, Any]) -> str:
    ref = wm.get("activeJobRef")
    if not isinstance(ref, dict):
        return ""
    return str(ref.get("jobId") or ref.get("canonicalJobId") or "")


def _extract_job_snapshot_from_working_memory(wm: dict[str, Any]) -> dict[str, Any] | None:
    jd = wm.get("activeJobJD")
    if not isinstance(jd, dict):
        return None
    title = str(jd.get("title") or "")
    content = str(jd.get("content") or jd.get("requirements") or jd.get("description") or "")
    if not title and not content:
        return None
    snapshot: dict[str, Any] = {"title": title, "content": content}
    for key in ("company", "skills", "location", "source", "url"):
        val = jd.get(key)
        if val is not None:
            snapshot[key] = val
    return snapshot


def _extract_active_job_fields(wm: dict[str, Any]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for key in ("activeJobJD", "jobSnapshot", "activeJobRef"):
        item = wm.get(key)
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("jobTitle") or "").strip()
        company = str(item.get("company") or item.get("companyName") or "").strip()
        if title and not fields.get("target_role"):
            fields["target_role"] = title
        if company and not fields.get("target_company"):
            fields["target_company"] = company
    return fields


def build_workflow_args(
    tool_name: str,
    context: AgentContext,
) -> dict[str, Any]:
    """Build arguments for a workflow tool from context working memory.

    Priority:
    1. Formal fields set by Research Agent (activeJobRef, activeJobJD, etc.)
    2. Compatibility fallback from context.tool_results
    3. Defaults from session/candidate
    """
    wm = context.working_memory
    role = _extract_target_role(context)
    args: dict[str, Any] = {}

    if tool_name == "match_jobs":
        if role:
            args["target_role"] = role
        args["target_job_id"] = _extract_job_id_from_working_memory(wm)

    elif tool_name == "generate_resume":
        if role:
            args["target_role"] = role
        args["target_job_id"] = _extract_job_id_from_working_memory(wm)
        snapshot = _extract_job_snapshot_from_working_memory(wm)
        if snapshot:
            args["job_snapshot"] = snapshot
        args["resume_asset_id"] = (
            wm.get("activeResumeAssetId")
            or getattr(context, "active_resume_asset_id", None)
        )
        prior_resume = context.tool_results.get("generate_resume") or {}
        messages = context.conversation_messages or context.history
        last_user = next(
            (str(item.get("content") or "").strip() for item in reversed(messages) if item.get("role") == "user"),
            "",
        )
        if prior_resume.get("optimizedResume") and last_user and len(last_user) < 600:
            args["modification_request"] = last_user

    elif tool_name == "start_interview":
        if role:
            args["target_role"] = role
        active_job = _extract_active_job_fields(wm)
        args.update({k: v for k, v in active_job.items() if v and not args.get(k)})
        args["target_job_id"] = _extract_job_id_from_working_memory(wm)

        candidate = getattr(context, "candidate", None) or {}
        portrait = getattr(context, "portrait", None) or {}
        args["candidate_name"] = (
            str(candidate.get("name") or "")
            or str(portrait.get("name") or "")
        )

    return {k: v for k, v in args.items() if v}


def build_workflow_planned_args(
    *,
    tool_name: str,
    context: AgentContext,
    message: str,
    engine: NarrativeEngine,
    registry: ToolRegistry,
) -> tuple[dict[str, Any], str]:
    if tool_name not in {"match_jobs", "start_interview"}:
        return {}, "deterministic"
    context_block = _match_argument_context(context) if tool_name == "match_jobs" else _interview_argument_context(context)
    calls = plan_tool_arguments(
        engine=engine,
        registry=registry,
        tools=[tool_name],
        message=message,
        context_block=context_block,
        system_hint=_workflow_argument_hint(tool_name),
    )
    for call in calls:
        if call.tool != tool_name:
            continue
        args = _normalize_match_args(call.arguments) if tool_name == "match_jobs" else _normalize_interview_args(call.arguments)
        if args:
            return args, "llm"
    return {}, "deterministic"


def _workflow_argument_hint(tool_name: str) -> str:
    if tool_name == "start_interview":
        return (
            "\nFor start_interview, fill arguments for launching a mock interview from the user's request and context. "
            "Choose interviewType semantically: technical_basic for fundamentals, project_deep_dive for project details, "
            "behavioral for behavioral questions, system_design for architecture/design, simple for general practice, "
            "custom only when the user gives explicit custom interview rules. "
            "Fill targetRole/targetCompany when the user names them or when context has an active job/match. "
            "Use focusInstructions for specific topics or weak points, and customInstructions for interviewer style or special constraints. "
            "Do not invent a company, role, or custom rules; leave uncertain fields empty."
        )
    return (
        "\nFor match_jobs, fill only arguments needed for personal fit matching/ranking. "
        "If the request is open-ended or says to match based on the user's profile/resume, leave target_role empty unless a stable target already exists in context. "
        "If the user asks to match for a specific role/direction/city, fill target_role/preferred_city as narrow matching constraints. "
        "If the user is only asking to find/list/search jobs for explicit company/city/role conditions, match_jobs should not have been selected; do not copy the full request into target_role. "
        "Do not mutate long-term profile; these are session/workflow arguments only."
    )


def _normalize_match_args(raw_args: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw_args, dict):
        return {}
    args: dict[str, Any] = {}
    target_role = str(
        raw_args.get("target_role")
        or raw_args.get("targetRole")
        or ""
    ).strip()
    if target_role and _is_plausible_match_text(target_role):
        args["target_role"] = target_role[:80]

    preferred_city = str(
        raw_args.get("preferred_city")
        or raw_args.get("preferredCity")
        or ""
    ).strip()
    if preferred_city and _is_plausible_match_text(preferred_city):
        args["preferred_city"] = preferred_city[:40]

    if "use_external_jobs" in raw_args:
        args["use_external_jobs"] = bool(raw_args.get("use_external_jobs"))
    elif "useExternalJobs" in raw_args:
        args["use_external_jobs"] = bool(raw_args.get("useExternalJobs"))

    try:
        limit = int(raw_args.get("limit")) if raw_args.get("limit") is not None else 0
    except (TypeError, ValueError):
        limit = 0
    if limit:
        args["limit"] = max(1, min(limit, 50))
    return args


def _normalize_interview_args(raw_args: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw_args, dict):
        return {}
    args: dict[str, Any] = {}
    interview_type = str(raw_args.get("interviewType") or raw_args.get("interview_type") or "").strip()
    if interview_type in {"simple", "project_deep_dive", "technical_basic", "behavioral", "system_design", "custom"}:
        args["interviewType"] = interview_type

    target_role = str(raw_args.get("targetRole") or raw_args.get("target_role") or "").strip()
    if target_role and _is_plausible_match_text(target_role):
        args["target_role"] = target_role[:80]

    target_company = str(raw_args.get("targetCompany") or raw_args.get("target_company") or "").strip()
    if target_company and _is_plausible_short_text(target_company):
        args["target_company"] = target_company[:80]

    focus = raw_args.get("focusInstructions") or raw_args.get("focus_instructions") or []
    if isinstance(focus, str):
        focus_items = [line.strip() for line in focus.splitlines() if line.strip()]
    elif isinstance(focus, list):
        focus_items = [str(item).strip() for item in focus if str(item).strip()]
    else:
        focus_items = []
    if focus_items:
        args["focusInstructions"] = focus_items[:8]

    custom = str(raw_args.get("customInstructions") or raw_args.get("custom_instructions") or "").strip()
    if custom and len(custom) <= 1200:
        args["customInstructions"] = custom

    reason = str(raw_args.get("recommendationReason") or raw_args.get("recommendation_reason") or "").strip()
    if reason and len(reason) <= 240:
        args["recommendationReason"] = reason

    if "useInterviewMemory" in raw_args:
        args["useInterviewMemory"] = bool(raw_args.get("useInterviewMemory"))
    elif "use_interview_memory" in raw_args:
        args["useInterviewMemory"] = bool(raw_args.get("use_interview_memory"))

    try:
        rounds = int(raw_args.get("rounds")) if raw_args.get("rounds") is not None else 0
    except (TypeError, ValueError):
        rounds = 0
    if rounds:
        args["rounds"] = max(3, min(rounds, 20))
    return args


def _is_plausible_short_text(value: str) -> bool:
    text = str(value or "").strip()
    if not text or len(text) > 100:
        return False
    return not any(marker in text for marker in ("\n", "，然后", "然后", "再把", "帮我", "请你"))


def _is_plausible_match_text(value: str) -> bool:
    text = str(value or "").strip()
    if not text or len(text) > 100:
        return False
    bad_markers = ("帮我", "匹配", "岗位", "画像", "简历", "然后", "再把", "检索", "搜索")
    if text in {"岗位", "工作", "职位", "画像", "根据我的画像"}:
        return False
    return not any(marker in text for marker in bad_markers if marker not in {"岗位"})


def _match_argument_context(context: AgentContext) -> str:
    profile = context.user_profile or {}
    wm = context.working_memory or {}
    payload = {
        "workingMemory": {
            key: value
            for key, value in wm.items()
            if key in {"targetRole", "sessionTargetRole", "constraints", "activeJobRef", "lastStageResult"}
        },
        "candidate": context.candidate or {},
        "profile": {
            "careerGoals": profile.get("careerGoals") if isinstance(profile, dict) else {},
            "skills": profile.get("skills") if isinstance(profile, dict) else [],
            "strengths": profile.get("strengths") if isinstance(profile, dict) else [],
            "memorySummary": profile.get("memorySummary") if isinstance(profile, dict) else "",
        },
        "hasResume": bool(context.active_resume_text()),
        "recentMessages": context.to_messages(limit=6),
    }
    import json

    try:
        return json.dumps(payload, ensure_ascii=False, default=str)[:5000]
    except (TypeError, ValueError):
        return str(payload)[:5000]


def _interview_argument_context(context: AgentContext) -> str:
    profile = context.user_profile or {}
    wm = context.working_memory or {}
    payload = {
        "workingMemory": {
            key: value
            for key, value in wm.items()
            if key in {
                "targetRole",
                "targetCompany",
                "sessionTargetRole",
                "activeJobRef",
                "activeJobJD",
                "jobSnapshot",
                "lastStageResult",
                "interviewConfig",
            }
        },
        "candidate": context.candidate or {},
        "profile": {
            "careerGoals": profile.get("careerGoals") if isinstance(profile, dict) else {},
            "skills": profile.get("skills") if isinstance(profile, dict) else [],
            "interviewWeakPointItems": profile.get("interviewWeakPointItems") if isinstance(profile, dict) else [],
            "interviewWeakPoints": profile.get("interviewWeakPoints") if isinstance(profile, dict) else [],
            "memorySummary": profile.get("memorySummary") if isinstance(profile, dict) else "",
        },
        "hasResume": bool(context.active_resume_text()),
        "recentMessages": context.to_messages(limit=8),
        "activeInterviewSessionId": context.active_interview_session_id,
    }
    import json

    try:
        return json.dumps(payload, ensure_ascii=False, default=str)[:6000]
    except (TypeError, ValueError):
        return str(payload)[:6000]
