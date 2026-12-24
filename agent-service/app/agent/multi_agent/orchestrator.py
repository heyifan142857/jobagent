"""Multi-Agent orchestrator: router + specialist AgentCore delegates."""

from __future__ import annotations

import json
import logging
from collections.abc import Generator, Iterator
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from ...config import get_settings
from ...llm import NarrativeEngine
from ...logging_config import request_id_var
from ...models import ChatResponse, MatchResponse, TraceStep
from ..context import AgentContext
from ..core import AgentCore
from ..execution_logger import AgentExecutionLogger
from ..intent_gate import IntentGateResult
from ..intent_planner import IntentPlan, plan_intent
from ..match_recall import (
    format_match_recall_reply,
    has_stored_match_report,
    maybe_apply_active_job_from_recall,
)
from ..registry import ToolRegistry, get_global_registry
from ..session_target_role import extract_target_role_from_message
from ..working_memory import set_session_target_role
from ..tool_management import enabled_agent_tool_names
from ..tool_scopes import (
    CHAT_SPECIALIST_TOOL_NAMES,
    MATCH_AGENT_TOOL_NAMES,
    ORCHESTRATOR_TOOL_NAMES,
    RESUME_AGENT_TOOL_NAMES,
    specialist_id_for_tool,
)
from ..memory_context_agent import apply_memory_context, fetch_memory_context
from ..research_agent import apply_research_to_context, extract_research_result_from_context
from ..source_links import ensure_source_links
from ..tracing import completed_step, running_step
from ..workflow_executor import WorkflowExecutor
from .handoff import record_active_specialist
from .router import SPECIALIST_LABELS, SpecialistId

logger = logging.getLogger(__name__)

StageOwner = Literal["memory", "research", "workflow", "orchestrator", "answer"]


_RESEARCH_INTERNAL_TRACE_STEPS = {
    "agent.plan",
    "agent.think",
    "agent.continue",
    "agent.answer",
}


def _should_expose_research_trace(step: TraceStep) -> bool:
    """Expose retrieval evidence, not the nested agent's reply lifecycle."""
    if step.step in _RESEARCH_INTERNAL_TRACE_STEPS:
        return False
    return True


def _has_tool_result(context: AgentContext, tool_name: str) -> bool:
    tool_results = getattr(context, "tool_results", {}) or {}
    return tool_name in tool_results


def _classify_research_tools(message: str, rag_catalog_text: str | None = None) -> list[str]:
    """Compatibility wrapper — delegates to research_planner."""
    from ..research_planner import plan_research_tools

    plan = plan_research_tools(message=message, rag_catalog_text=rag_catalog_text)
    return plan.tools


@dataclass
class ExecutionStage:
    owner: StageOwner
    goal: str
    task_kind: str
    allowed_tools: list[str] = field(default_factory=list)
    workflow_tool: str | None = None
    requires_confirmation: bool = False
    research_tools: list[str] = field(default_factory=list)
    tool_constraint_source: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)


@dataclass
class StageResult:
    status: Literal["success", "failed", "waiting_confirmation", "skipped"]
    response: ChatResponse | None
    calls: list[dict[str, Any]]
    sources: list[dict] = field(default_factory=list)

    @property
    def stops_plan(self) -> bool:
        return self.status in {"failed", "waiting_confirmation"}


_TASK_TO_STAGE: dict[str, ExecutionStage] = {
    "memory_context": ExecutionStage(
        owner="memory",
        goal="读取上下文和画像信息",
        task_kind="memory_context",
        allowed_tools=["read_portrait", "read_user_profile", "list_artifacts", "read_artifact"],
    ),
    "research": ExecutionStage(
        owner="research",
        goal="检索岗位、JD、知识和面试题",
        task_kind="research",
        allowed_tools=[
            "search_jobs", "search_external_jobs", "get_job_detail", "fetch_job_jd",
            "search_knowledge", "search_interview_knowledge",
            "search_interview_questions", "search_interview_experiences",
            "web_search", "fetch_webpage",
        ],
    ),
    "job_match": ExecutionStage(
        owner="workflow",
        goal="执行岗位匹配",
        task_kind="job_match",
        workflow_tool="match_jobs",
    ),
    "resume_optimize": ExecutionStage(
        owner="workflow",
        goal="优化简历",
        task_kind="resume_optimize",
        workflow_tool="generate_resume",
    ),
    "interview_start": ExecutionStage(
        owner="workflow",
        goal="准备模拟面试配置",
        task_kind="interview_start",
        workflow_tool="start_interview",
        requires_confirmation=True,
    ),
    "profile_update": ExecutionStage(
        owner="memory",
        goal="建议画像更新",
        task_kind="profile_update",
        allowed_tools=["propose_profile_update"],
    ),
    "match_recall": ExecutionStage(
        owner="orchestrator",
        goal="回顾本会话已有匹配结果",
        task_kind="match_recall",
    ),
    "direct_reply": ExecutionStage(
        owner="answer",
        goal="直接回答用户",
        task_kind="direct_reply",
    ),
}

_TASK_KIND_TO_ALLOWED_ACTIONS: dict[str, set[str]] = {
    "job_match": {"match_jobs"},
    "resume_optimize": {"generate_resume"},
    "interview_start": {"start_interview"},
}

_HANDOFF_ACTION_PREFIX = "handoff_"

_ALWAYS_ALLOWED_ACTIONS: frozenset[str] = frozenset()


def _action_type(action: Any) -> str:
    return str(
        getattr(action, "action_type", None)
        or getattr(action, "actionType", None)
        or ""
    )


def _filter_actions_for_plan(actions: list[Any], planned_kinds: set[str]) -> list[Any]:
    allowed: set[str] = set(_ALWAYS_ALLOWED_ACTIONS)
    for kind in planned_kinds:
        allowed.update(_TASK_KIND_TO_ALLOWED_ACTIONS.get(kind, set()))
    return [
        a for a in actions
        if _action_type(a) in allowed
        or _action_type(a).startswith(_HANDOFF_ACTION_PREFIX)
        or (_action_type(a).startswith("confirm_tool:") and getattr(a, "confirmation_id", None))
    ]


def _merge_actions(*action_lists: list[Any] | None) -> list[Any]:
    merged: list[Any] = []
    seen: set[tuple[str, str]] = set()
    for actions in action_lists:
        if not actions:
            continue
        for action in actions:
            action_type = _action_type(action)
            description = str(getattr(action, "description", "") or "")
            key = (action_type, description)
            if key in seen:
                continue
            seen.add(key)
            merged.append(action)
    return merged


def _merge_sources(*source_lists: list[dict] | None) -> list[dict] | None:
    """Merge and deduplicate sources from multiple lists.

    Deduplication rules:
    - URL-based sources are keyed by URL alone (same URL = same source).
    - Knowledge sources are keyed by (kind, collection, documentId, chunkId, title, section).

    Limits:
    - web/webpage sources: max 5
    - knowledge/interview_* sources: max 5
    - total sources: max 8
    """
    candidates: list[dict] = []
    seen: set[tuple] = set()
    for src_list in source_lists:
        if not src_list:
            continue
        for src in src_list:
            if not isinstance(src, dict):
                continue
            kind = str(src.get("kind", "") or "")
            url = str(src.get("url", "") or "")
            if url:
                key = ("url", url)
            else:
                coll = str(src.get("collection", "") or "")
                doc_id = str(src.get("documentId", "") or "")
                chunk = str(src.get("chunkId", "") or "")
                title = str(src.get("title", "") or "")[:80]
                section = str(src.get("section", "") or "")
                key = (kind, coll, doc_id, chunk, title, section)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(dict(src))

    # Apply caps: web/webpage ≤5, knowledge ≤5, total ≤8
    web_count = 0
    knowledge_count = 0
    merged: list[dict] = []
    for src in candidates:
        kind = str(src.get("kind") or "").strip()
        is_web = kind in {"web", "webpage"}
        if is_web and web_count >= 5:
            continue
        if not is_web and knowledge_count >= 5:
            continue
        if len(merged) >= 8:
            break
        if is_web:
            web_count += 1
        else:
            knowledge_count += 1
        src["id"] = len(merged) + 1
        merged.append(src)

    return merged if merged else None


def _as_plain_data(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _as_plain_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_as_plain_data(v) for v in value]
    if hasattr(value, "model_dump"):
        try:
            return _as_plain_data(value.model_dump(by_alias=True))
        except TypeError:
            return _as_plain_data(value.model_dump())
    if hasattr(value, "dict"):
        try:
            return _as_plain_data(value.dict())
        except TypeError:
            return _as_plain_data(value.dict)
    return str(value)


def _first_non_empty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _message_refers_to_prior_result(message: str) -> bool:
    text = str(message or "").lower()
    markers = (
        "top",
        "first",
        "rank",
        "matched",
        "this company",
        "that company",
        "this job",
        "that job",
        "第一",
        "首个",
        "排名",
        "匹配",
        "该公司",
        "这个公司",
        "这家公司",
        "该岗位",
        "这个岗位",
        "上一",
        "刚才",
    )
    return any(marker in text for marker in markers)


def _message_refers_to_multiple_prior_results(message: str) -> bool:
    text = str(message or "").lower()
    markers = (
        "top two",
        "first two",
        "top 2",
        "前两",
        "前二",
        "两个",
        "两名",
        "2个",
        "2 名",
    )
    return any(marker in text for marker in markers)


def _is_contextual_research_query(query: str) -> bool:
    text = str(query or "").lower().strip()
    if not text:
        return False
    markers = (
        "top job",
        "first job",
        "top company",
        "first company",
        "matched company",
        "this company",
        "that company",
        "this job",
        "that job",
        "排名第一",
        "第一名",
        "首个",
        "该公司",
        "这家公司",
        "这个公司",
        "该岗位",
        "这个岗位",
        "匹配岗位",
        "匹配结果",
        "前两",
        "前二",
        "两名",
        "刚才",
        "上一步",
    )
    return any(marker in text for marker in markers)


def _is_bad_default_search_query(query: str, message: str) -> bool:
    q = str(query or "").strip()
    m = str(message or "").strip()
    if not q:
        return False
    if q == m and _looks_like_compound_request(m):
        return True
    return _is_contextual_research_query(q)


def _looks_like_compound_request(message: str) -> bool:
    text = str(message or "").lower()
    separators = ("然后", "再", "并", "同时", "之后", "，", ",", " and ", " then ")
    task_markers = (
        "匹配",
        "检索",
        "搜索",
        "查询",
        "画像",
        "简历",
        "面试",
        "match",
        "search",
        "profile",
        "resume",
        "interview",
    )
    return any(sep in text for sep in separators) and sum(1 for marker in task_markers if marker in text) >= 2


def _tool_requires_query(specialist: AgentCore, tool_name: str) -> bool:
    try:
        spec = specialist.registry.get(tool_name)
    except (KeyError, ValueError):
        return False
    required = spec.parameters.get("required") if isinstance(spec.parameters, dict) else []
    return isinstance(required, list) and "query" in required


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


def _extract_top_match_from_data(data: Any) -> dict[str, Any] | None:
    plain = _as_plain_data(data)
    if not isinstance(plain, dict):
        return None
    matches = plain.get("matches")
    if not isinstance(matches, list) or not matches:
        return None
    first = matches[0]
    if not isinstance(first, dict):
        return None
    top = {
        "jobId": _first_non_empty(first.get("jobId"), first.get("job_id"), first.get("id")),
        "canonicalJobId": _first_non_empty(first.get("canonicalJobId"), first.get("canonical_job_id")),
        "title": _first_non_empty(first.get("title"), first.get("jobTitle"), first.get("job_title")),
        "company": _first_non_empty(first.get("company"), first.get("companyName"), first.get("company_name")),
        "score": first.get("score"),
        "summary": _first_non_empty(first.get("summary"), first.get("reason")),
    }
    for details_key in ("job", "jobSnapshot", "job_snapshot", "jobRef", "job_ref"):
        details = first.get(details_key) if isinstance(first.get(details_key), dict) else {}
        if isinstance(details, dict):
            top["title"] = top["title"] or _first_non_empty(details.get("title"), details.get("jobTitle"))
            top["company"] = top["company"] or _first_non_empty(details.get("company"), details.get("companyName"))
            top["jobId"] = top["jobId"] or _first_non_empty(details.get("jobId"), details.get("id"))
    return {k: v for k, v in top.items() if v not in ("", None, [])}


def _active_jobs_from_context(context: AgentContext, *, limit: int = 3) -> list[dict[str, Any]]:
    wm = context.working_memory or {}
    candidates: list[Any] = [
        wm.get("topMatchedJob"),
        wm.get("activeJobRef"),
        wm.get("lastStageResult"),
    ]
    stage_results = wm.get("stageResults")
    if isinstance(stage_results, list):
        candidates.extend(reversed(stage_results))
    tool_results = getattr(context, "tool_results", {}) or {}
    candidates.append(tool_results.get("match_jobs"))

    jobs: list[dict[str, Any]] = []

    def add_job(job: dict[str, Any]) -> None:
        clean = {k: v for k, v in job.items() if v not in ("", None, [])}
        if not clean:
            return
        key = (
            str(clean.get("jobId") or clean.get("canonicalJobId") or ""),
            str(clean.get("company") or ""),
            str(clean.get("title") or ""),
        )
        existing = {
            (
                str(item.get("jobId") or item.get("canonicalJobId") or ""),
                str(item.get("company") or ""),
                str(item.get("title") or ""),
            )
            for item in jobs
        }
        if key not in existing:
            jobs.append(clean)

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        if candidate.get("topMatchedJob") and isinstance(candidate.get("topMatchedJob"), dict):
            nested = candidate["topMatchedJob"]
            if nested.get("company") or nested.get("title") or nested.get("jobId"):
                add_job(dict(nested))
                continue
        if candidate.get("matches"):
            matches = candidate.get("matches")
            if isinstance(matches, list):
                for match in matches[:limit]:
                    top = _extract_top_match_from_data({"matches": [match]})
                    if top:
                        add_job(top)
                continue
        if candidate.get("company") or candidate.get("title") or candidate.get("jobId"):
            add_job({
                k: v
                for k, v in {
                    "company": candidate.get("company"),
                    "title": candidate.get("title"),
                    "jobId": candidate.get("jobId") or candidate.get("canonicalJobId"),
                    "canonicalJobId": candidate.get("canonicalJobId"),
                }.items()
                if v not in ("", None, [])
            })
    return jobs[:limit]


def _active_job_from_context(context: AgentContext) -> dict[str, Any]:
    jobs = _active_jobs_from_context(context, limit=1)
    return jobs[0] if jobs else {}


def _compact_stage_result(stage: ExecutionStage, outcome: StageResult) -> dict[str, Any]:
    payload = outcome.response
    tools = {c["tool"]: c.get("result") for c in outcome.calls if c.get("success")}
    result: dict[str, Any] = {
        "taskKind": stage.task_kind,
        "owner": stage.owner,
        "goal": stage.goal,
        "status": outcome.status,
    }
    if stage.workflow_tool:
        result["tool"] = stage.workflow_tool
        if outcome.status != "success":
            return result
        top = _extract_top_match_from_data(payload.match if payload and payload.match else tools.get(stage.workflow_tool))
        if top:
            result["topMatchedJob"] = top
            if top.get("company"):
                result["company"] = top["company"]
            if top.get("title"):
                result["title"] = top["title"]
    elif stage.owner == "research":
        result["toolResults"] = _as_plain_data(tools)
        result["sourceCount"] = len(outcome.sources)
    elif stage.task_kind == "profile_update":
        update_result = tools.get("propose_profile_update")
        if update_result:
            result["profileUpdate"] = _as_plain_data(update_result)
    return result


def _research_argument_context(context: AgentContext) -> str:
    wm = context.working_memory or {}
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
            }
        },
        "recentObservations": [
            {
                "text": str(item.get("text") or "")[:300],
                "data": _as_plain_data(item.get("data") or {}),
            }
            for item in (context.observations or [])[-5:]
            if isinstance(item, dict)
        ],
    }
    try:
        return json.dumps(payload, ensure_ascii=False, default=str)[:5000]
    except (TypeError, ValueError):
        return str(payload)[:5000]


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


def _record_stage_result(stage: ExecutionStage, context: AgentContext, outcome: StageResult) -> None:
    result = _compact_stage_result(stage, outcome)
    context.working_memory["lastStageResult"] = result
    stage_results = context.working_memory.setdefault("stageResults", [])
    if isinstance(stage_results, list):
        stage_results.append(result)
        del stage_results[:-8]
    top = result.get("topMatchedJob")
    if isinstance(top, dict):
        context.working_memory["topMatchedJob"] = top
        if top.get("company"):
            context.working_memory["activeCompany"] = top["company"]
        if top.get("title"):
            context.working_memory["activeJobTitle"] = top["title"]
        if top.get("jobId"):
            context.working_memory["activeJobId"] = top["jobId"]


def build_execution_plan(intent_plan: IntentPlan) -> list[ExecutionStage]:
    stages: list[ExecutionStage] = []
    seen_kinds: set[str] = set()

    for task in intent_plan.tasks:
        kind = task.kind
        if kind in seen_kinds:
            continue
        seen_kinds.add(kind)
        base = _TASK_TO_STAGE.get(kind)
        if base is None:
            continue
        stage = replace(base)
        if getattr(task, "requires_confirmation", False):
            stage.requires_confirmation = True
        if kind == "research":
            stage.research_tools = list(getattr(task, "research_tools", []) or [])
            stage.tool_constraint_source = str(getattr(task, "tool_constraint_source", "") or "")
        stage.inputs = dict(getattr(task, "inputs", {}) or {})
        stages.append(stage)

    has_workflow = any(s.owner == "workflow" for s in stages)
    has_research = any(s.owner == "research" for s in stages)
    has_memory_context = any(s.task_kind == "memory_context" for s in stages)
    if (has_workflow or has_research) and not has_memory_context:
        stages.insert(0, replace(_TASK_TO_STAGE["memory_context"]))
    return stages

_SPECIALIST_TOOLS: dict[str, frozenset[str]] = {
    "match": MATCH_AGENT_TOOL_NAMES,
    "resume": RESUME_AGENT_TOOL_NAMES,
    "chat": CHAT_SPECIALIST_TOOL_NAMES,
    "orchestrator": ORCHESTRATOR_TOOL_NAMES,
}


class MultiAgentOrchestrator:
    """Top-level chat orchestrator: classify → route → delegate to specialist cores."""

    def __init__(self, engine: NarrativeEngine, registry: ToolRegistry | None = None) -> None:
        self.engine = engine
        self.registry = registry or get_global_registry()
        self._enabled = enabled_agent_tool_names()

    def _scoped_registry(self, specialist_id: str) -> ToolRegistry:
        allowed = _SPECIALIST_TOOLS[specialist_id].intersection(self._enabled)
        return self.registry.subset(allowed)

    def _scoped_registry_from_names(self, tool_names: frozenset[str]) -> ToolRegistry:
        allowed = tool_names.intersection(self._enabled)
        return self.registry.subset(allowed)

    def _make_specialist(self, specialist_id: str) -> AgentCore:
        return AgentCore(
            engine=self.engine,
            registry=self._scoped_registry(specialist_id),
            allowed_tools=_SPECIALIST_TOOLS[specialist_id].intersection(self._enabled),
        )

    def _make_scoped_specialist(self, tool_names: frozenset[str]) -> AgentCore:
        allowed = tool_names.intersection(self._enabled)
        return AgentCore(
            engine=self.engine,
            registry=self.registry.subset(allowed),
            allowed_tools=allowed,
        )

    def _apply_session_target_from_plan(self, context: AgentContext, message: str, intent_plan: IntentPlan) -> str | None:
        update = getattr(intent_plan, "session_update", {}) or {}
        role = ""
        if isinstance(update, dict) and update.get("shouldSetTargetRole"):
            role = str(update.get("targetRole") or "").strip()
        if not role:
            kinds = {task.kind for task in intent_plan.tasks}
            if kinds.intersection({"interview_start", "resume_optimize", "profile_update"}):
                return None
            role = extract_target_role_from_message(message) or ""
        if not role:
            return None
        set_session_target_role(context, role)
        return role

    def run_with_plan(self, context: AgentContext, message: str):
        """Compatibility entry point for callers using the original plan API."""
        yield from self.run(context, message)

    def run(
        self, context: AgentContext, message: str
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        """Commit only the public answer, before the caller persists the turn."""
        context.defer_assistant_messages = True
        try:
            for event, payload in self._execute_plan(context, message):
                if event == "result" and isinstance(payload, ChatResponse):
                    context.defer_assistant_messages = False
                    context.add_assistant_message(payload.message)
                    yield event, payload
                    return
                yield event, payload
        finally:
            context.defer_assistant_messages = False

    def _execute_plan(
        self, context: AgentContext, message: str
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        context.add_user_message(message)
        warnings = list(self.engine.warnings())

        # Clear transient research fields from previous round to prevent cross-round leakage
        for key in ("researchSources", "researchEvidence", "currentResearchSources"):
            context.working_memory.pop(key, None)

        settings = get_settings()
        context.logger = AgentExecutionLogger(
            task_id=request_id_var.get(),
            log_dir=settings.log_dir if settings.agent_execution_log_enabled else None,
            enabled=settings.agent_execution_log_enabled,
        )

        context_text = self._context_summary(context, message)
        rag_catalog_text = ""
        try:
            from ...rag.management import enabled_rag_catalog_text as _rag_catalog
            rag_catalog_text = _rag_catalog()
        except Exception:
            pass
        context.working_memory["_rag_catalog_text"] = rag_catalog_text
        intent_plan = plan_intent(
            message=message,
            context_summary=context_text,
            engine=self.engine,
            rag_catalog_text=rag_catalog_text,
        )
        session_role = self._apply_session_target_from_plan(context, message, intent_plan)
        if session_role:
            logger.info("multi_agent.session_target_role role=%s session=%s source=%s", session_role, context.session_id, intent_plan.source)
        yield "trace", TraceStep(
            step="agent.intent_plan",
            status="completed",
            summary="Intent plan: " + intent_plan.primary_goal,
            metadata={
                "primaryGoal": intent_plan.primary_goal,
                "taskCount": len(intent_plan.tasks),
                "confidence": intent_plan.confidence,
                "source": intent_plan.source,
                "tasks": [
                    {"kind": t.kind, "goal": t.goal, "confidence": t.confidence}
                    for t in intent_plan.tasks
                ],
            },
        )

        # ── Direct reply path ────────────────────────────────────────
        if not intent_plan.should_call_tool and intent_plan.tasks:
            yield from self._final_reply(context, message, warnings, intent_plan.primary_goal)
            return

        stages = build_execution_plan(intent_plan)
        if not stages:
            yield from self._final_reply(context, message, warnings, intent_plan.primary_goal)
            return

        planned_kinds = {t.kind for t in intent_plan.tasks}

        yield "trace", TraceStep(
            step="agent.orchestrator.plan",
            status="completed",
            summary="Execution plan: " + str(len(stages)) + " stages",
            metadata={
                "stageCount": len(stages),
                "stages": [{"owner": s.owner, "taskKind": s.task_kind, "goal": s.goal} for s in stages],
            },
        )

        # ── Run stages, accumulate results ───────────────────────────
        accumulated_match: Any = None
        accumulated_resume: Any = None
        accumulated_interview: Any = None
        accumulated_actions: list[Any] = []
        all_traces: list[TraceStep] = []
        current_research_sources: list[dict] = []

        workflow_reply = None
        substantive = [s for s in stages if s.task_kind not in {"memory_context", "direct_reply"}]
        for stage in stages:
            if stage.owner == "answer":
                continue
            outcome = yield from self._collect_stage(stage, context, message, warnings, all_traces)
            _record_stage_result(stage, context, outcome)
            current_research_sources = _merge_sources(current_research_sources, outcome.sources) or []
            response = outcome.response
            if response:
                accumulated_actions = _merge_actions(accumulated_actions, response.actions)
                accumulated_match = response.match or accumulated_match
                accumulated_resume = response.resume or accumulated_resume
                accumulated_interview = response.interview or accumulated_interview
                if len(substantive) == 1 and stage.owner in {"workflow", "orchestrator"}:
                    workflow_reply = response
            if outcome.stops_plan:
                workflow_reply = response or ChatResponse(
                    sessionId=context.session_id, message=f"未能完成「{stage.goal}」，已停止后续步骤。"
                )
                if outcome.status == "failed":
                    workflow_reply.warnings.append(f"「{stage.goal}」执行失败。")
                break

        if workflow_reply is not None:
            sources = _merge_sources(workflow_reply.sources, current_research_sources)
            workflow_reply.message = ensure_source_links(workflow_reply.message, sources)
            workflow_reply.sources = sources
            workflow_reply.actions = _filter_actions_for_plan(accumulated_actions, planned_kinds)
            workflow_reply.match = accumulated_match
            workflow_reply.resume = accumulated_resume
            workflow_reply.interview = accumulated_interview
            workflow_reply.trace = all_traces
            workflow_reply.active_specialist = workflow_reply.active_specialist or "orchestrator"
            record_active_specialist(context, workflow_reply.active_specialist)
            yield "delta", workflow_reply.message
            yield "result", workflow_reply
            return

        # ── Generate and merge final reply ───────────────────────────
        final_stage = replace(
            _TASK_TO_STAGE["direct_reply"],
            goal="基于已完成结果生成回答",
        )
        for event, payload in self._final_reply_stage(
            final_stage, context, message, warnings, all_traces, current_research_sources
        ):
            if event == "result" and isinstance(payload, ChatResponse):
                merged_actions = _merge_actions(accumulated_actions, payload.actions)
                filtered_actions = _filter_actions_for_plan(merged_actions, planned_kinds)
                merged_sources = _merge_sources(payload.sources, current_research_sources)
                message = ensure_source_links(payload.message, merged_sources)
                merged = ChatResponse(
                    sessionId=context.session_id,
                    message=message,
                    actions=filtered_actions,
                    match=accumulated_match or payload.match,
                    resume=accumulated_resume or payload.resume,
                    interview=accumulated_interview or payload.interview,
                    activeSpecialist="orchestrator",
                    trace=all_traces + list(payload.trace),
                    warnings=payload.warnings,
                    sources=merged_sources,
                )
                record_active_specialist(context, "orchestrator")
                yield "result", merged
            elif event == "trace":
                all_traces.append(payload)
                yield event, payload
            else:
                yield event, payload

    def _collect_stage(
        self, stage: ExecutionStage, context: AgentContext, message: str,
        warnings: list[str], traces: list[TraceStep],
    ) -> Generator[tuple[str, TraceStep], None, StageResult]:
        """Stream progress while keeping each stage's result local to this turn."""
        start = len(context.tool_calls)
        response = None
        sources = []
        for event, value in self._run_stage(stage, context, message, warnings):
            if event == "trace":
                traces.append(value)
                yield event, value
            elif event == "result":
                response = value
            elif event == "research_sources":
                sources = _merge_sources(sources, value) or []

        calls = context.tool_calls[start:]
        status = "success"
        if response and any(
            a.action_type.startswith("confirm_tool:")
            or (stage.task_kind == "interview_start" and a.action_type == "start_interview")
            for a in response.actions
        ):
            status = "waiting_confirmation"
        elif stage.owner == "workflow":
            # A clarification or an unrelated successful tool is not the requested artifact.
            artifact = {
                "job_match": "match", "resume_optimize": "resume", "interview_start": "interview",
            }.get(stage.task_kind)
            if response is None or (artifact and getattr(response, artifact) is None):
                status = "failed"
        elif calls and not any(c.get("success") for c in calls):
            status = "failed"
        elif not calls and not response and not sources and stage.task_kind != "memory_context":
            status = "skipped"

        outcome = StageResult(status, response, calls, sources)
        label = {"success": "已完成", "skipped": "已跳过", "failed": "执行失败",
                 "waiting_confirmation": "等待确认"}[status]
        terminal = TraceStep(
            step=f"agent.stage.{stage.owner}", status="completed" if status == "success" else "warning",
            summary=f"{stage.goal}：{label}", metadata={"taskKind": stage.task_kind, "stageStatus": status},
        )
        traces.append(terminal)
        yield "trace", terminal
        return outcome

    def _run_stage(self, stage: ExecutionStage, context: AgentContext, message: str, warnings: list[str]):
        yield "trace", running_step(
            f"agent.stage.{stage.owner}", stage.goal,
            metadata={"owner": stage.owner, "taskKind": stage.task_kind, "workflowTool": stage.workflow_tool},
        )
        if stage.owner == "orchestrator" and stage.task_kind == "match_recall":
            intent = completed_step("agent.stage.orchestrator", stage.goal)
            yield from self._handle_match_recall(context, message, intent, warnings)
        elif stage.owner == "workflow" and stage.workflow_tool:
            specialist = specialist_id_for_tool(stage.workflow_tool)
            metadata = {"specialist": specialist, "taskKind": stage.task_kind}
            yield "trace", completed_step("agent.router", stage.goal, metadata=metadata)
            yield "trace", running_step(f"agent.specialist.{specialist}", stage.goal, metadata=metadata)
            yield from self._run_workflow_stage(stage, context, message, warnings)
        elif stage.owner == "memory":
            yield from self._run_memory_stage(stage, context, message, warnings)
        elif stage.owner == "research":
            yield from self._run_research_stage(stage, context, message, warnings)

    def _run_memory_stage(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
        warnings: list[str],
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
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
        if stage.task_kind == "profile_update" and packet.profile_write_enabled:
            yield from self._run_profile_update_stage(context, message)

    def _run_profile_update_stage(
        self,
        context: AgentContext,
        message: str,
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        from ..profile_update_planner import infer_profile_update_arguments

        specialist = self._make_scoped_specialist(frozenset({"propose_profile_update"}))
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
                    self._context_summary(context, message)
                    + "\n\nStructured profile update context JSON:\n"
                    + _profile_update_argument_context(context)
                ),
                system_hint=(
                    "\nFor propose_profile_update, output operation, path, new_value, evidence, confidence, and reason. "
                    "Only propose stable user facts or explicit update requests. "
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
                context_summary=self._context_summary(context, message),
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

        yield "trace", TraceStep(
            step="agent.tool.propose_profile_update",
            status="running",
            summary=specialist._tool_running_summary("propose_profile_update"),
            toolCalls=["propose_profile_update"],
            metadata={
                **specialist._tool_trace_metadata("propose_profile_update", args, context=context),
                "argumentSource": argument_source,
                "plannedArguments": planned_arguments,
            },
        )
        result = specialist._execute_tool("propose_profile_update", args, context)
        success = specialist._tool_result_success(result)
        summary = specialist._summarize_tool_result("propose_profile_update", result)
        tool_call_id = context.add_tool_call(
            "propose_profile_update",
            args,
            result,
            success=success,
            summary=summary,
        )
        context.add_observation(summary, tool_call_id=tool_call_id, data=result if isinstance(result, dict) else {})
        context.logger.log_tool_result("propose_profile_update", summary, success)
        yield "trace", TraceStep(
            step="agent.tool.propose_profile_update",
            status=specialist._tool_trace_status("propose_profile_update", result, success),
            summary=summary,
            toolCalls=["propose_profile_update"],
            warnings=specialist._tool_trace_warnings("propose_profile_update", result, success),
            metadata=specialist._tool_trace_metadata("propose_profile_update", args, result, context),
        )

    def _run_research_stage(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
        warnings: list[str],
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        from ..tool_scopes import RESEARCH_TOOL_NAMES

        tools = [
            t for t in (stage.research_tools or [])
            if t in RESEARCH_TOOL_NAMES
        ]
        planned_arguments: dict[str, dict[str, Any]] = {}

        if not tools:
            from ..research_planner import plan_research_tools

            rag_text = str(context.working_memory.get("_rag_catalog_text", "") or "")
            plan = plan_research_tools(
                message=message,
                context_summary=self._context_summary(context, message),
                rag_catalog_text=rag_text or None,
                engine=self.engine,
            )
            tools = [t for t in plan.tools if t in RESEARCH_TOOL_NAMES]
            planned_arguments = {
                call.tool: dict(call.arguments or {})
                for call in getattr(plan, "tool_calls", []) or []
                if call.tool in tools
            }
            if tools:
                forced_plan = list(tools)
            else:
                forced_plan = None
        else:
            forced_plan = list(tools)
        stage.research_tools = list(tools)
        if isinstance(stage.inputs, dict):
            raw_tool_args = stage.inputs.get("tool_arguments") or stage.inputs.get("toolArguments") or {}
            if isinstance(raw_tool_args, dict):
                for tool, args in raw_tool_args.items():
                    if str(tool) in tools and isinstance(args, dict):
                        planned_arguments[str(tool)] = dict(args)

        allowed_tools = frozenset(tools)
        specialist = self._make_scoped_specialist(allowed_tools) if tools else None

        argument_source = "stage_inputs" if planned_arguments else "fallback"
        if tools and getattr(self.engine, "mode", None) == "llm":
            from ..tool_argument_planner import plan_tool_arguments

            rag_text = str(context.working_memory.get("_rag_catalog_text", "") or "")
            argument_context = (
                self._context_summary(context, message)
                + "\n\nStructured prior execution context JSON:\n"
                + _research_argument_context(context)
            )
            arg_calls = plan_tool_arguments(
                engine=self.engine,
                registry=specialist.registry if specialist is not None else self.registry.subset(frozenset()),
                tools=tools,
                message=message,
                context_block=argument_context,
                system_hint=(
                    "\nFor research/search tools, resolve contextual references into concrete company, role, "
                    "job, technology, or topic keywords. Do not use the entire compound request as query."
                    + (f"\nRAG catalog:\n{rag_text}" if rag_text else "")
                ),
            )
            llm_arguments = {
                call.tool: dict(call.arguments or {})
                for call in arg_calls
                if call.tool in tools
            }
            if not llm_arguments:
                from ..research_planner import plan_research_arguments

                arg_plan = plan_research_arguments(
                    message=message,
                    tools=tools,
                    context_summary=argument_context,
                    rag_catalog_text=rag_text or None,
                    engine=self.engine,
                )
                llm_arguments = {
                    call.tool: dict(call.arguments or {})
                    for call in getattr(arg_plan, "tool_calls", []) or []
                    if call.tool in tools
                }
            if llm_arguments:
                planned_arguments.update(llm_arguments)
                argument_source = "llm"
            else:
                argument_source = "llm_empty"

        tool_results = getattr(context, "tool_results", None)
        if isinstance(tool_results, dict):
            for tool in tools:
                tool_results.pop(tool, None)

        yield "trace", completed_step(
            "agent.stage.research.selection",
            "Research tools selected: " + (", ".join(tools) if tools else "none"),
            metadata={
                "tools": list(tools),
                "forced": forced_plan is not None,
                "constraintSource": stage.tool_constraint_source or ("inferred" if forced_plan else "llm"),
                "argumentSource": argument_source,
                "plannedArguments": planned_arguments,
            },
        )

        if not tools:
            yield "trace", completed_step(
                "agent.stage.research.selection",
                "No research tools determined; skipping research stage",
                metadata={"tools": [], "forced": False, "constraintSource": "fallback"},
            )
            return

        if specialist is None:
            specialist = self._make_scoped_specialist(allowed_tools)

        for tool in tools:
            if tool not in allowed_tools or not specialist.registry.has(tool):
                yield "trace", TraceStep(
                    step=f"agent.stage.research.{tool}.warning",
                    status="warning",
                    summary=f"Research tool {tool} was selected but is not available.",
                    metadata={"tool": tool, "available": False},
                )
                continue
            yield from self._run_research_tool_direct(
                specialist,
                tool,
                context,
                message,
                planned_arguments.get(tool),
            )

        for tool in tools:
            if not _has_tool_result(context, tool) and specialist.registry.has(tool):
                yield "trace", completed_step(
                    f"agent.stage.research.{tool}.fallback",
                    f"Research tool {tool} was selected but not executed; running it directly.",
                    metadata={"tool": tool},
                )
                yield from self._run_research_tool_direct(
                    specialist,
                    tool,
                    context,
                    message,
                    planned_arguments.get(tool),
                )

        tool_results = getattr(context, "tool_results", {}) or {}
        for tool in tools:
            result = tool_results.get(tool)
            if isinstance(result, dict) and result.get("error"):
                yield "trace", TraceStep(
                    step=f"agent.stage.research.{tool}.warning",
                    status="warning",
                    summary=f"{tool} failed: {result.get('error')}",
                    metadata={"tool": tool, "error": result.get("error")},
                )

        result = extract_research_result_from_context(context, tool_names=set(tools))
        if result:
            apply_research_to_context(context, result)
            if result.sources:
                context.working_memory["currentResearchSources"] = result.sources
                yield "research_sources", result.sources
            yield "trace", completed_step(
                "agent.stage.research.result",
                f"Research: {result.summary[:120]}",
                metadata={
                    "evidenceCount": len(result.evidence),
                    "hasJob": result.selected_job is not None,
                    "hasJD": result.selected_jd is not None,
                    "sourceCount": len(result.sources),
                },
            )

    def _run_research_tool_direct(
        self,
        specialist: AgentCore,
        tool_name: str,
        context: AgentContext,
        message: str,
        planned_arguments: dict[str, Any] | None = None,
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        default_args = specialist._default_arguments(tool_name, context, message)
        if tool_name in {"web_search", "search_knowledge", "search_interview_questions", "search_interview_experiences", "search_interview_knowledge", "search_jobs", "search_external_jobs"}:
            query = str(default_args.get("query") or "").strip()
            if _is_bad_default_search_query(query, message):
                default_args.pop("query", None)
        context_args = self._research_arguments_from_context(tool_name, context, message)
        args: dict[str, Any] = {}
        argument_source = "fallback"
        if planned_arguments:
            argument_source = "llm_or_stage"
            for key, value in planned_arguments.items():
                if value in ("", None, []):
                    continue
                args[key] = value
        for key, value in context_args.items():
            if value in ("", None, []):
                continue
            if key not in args or (key == "query" and _is_contextual_research_query(str(args.get(key) or ""))):
                args[key] = value
                if argument_source == "fallback":
                    argument_source = "context_fallback"
                else:
                    argument_source += "+context_repair"
        for key, value in default_args.items():
            if value in ("", None, []):
                continue
            args.setdefault(key, value)
        resolved_args = specialist._resolve_arguments(tool_name, args, context)
        if _tool_requires_query(specialist, tool_name) and not str(resolved_args.get("query") or "").strip():
            yield "trace", TraceStep(
                step=f"agent.tool.{tool_name}",
                status="warning",
                summary=f"{tool_name} skipped because no concrete query could be resolved from context.",
                toolCalls=[tool_name],
                warnings=["missing_concrete_query"],
                metadata={
                    "argumentSource": argument_source,
                    "plannedArguments": planned_arguments or {},
                    "contextArguments": context_args,
                    "defaultArguments": default_args,
                },
            )
            return
        context.logger.log_tool_call(tool_name, resolved_args)
        yield "trace", TraceStep(
            step=f"agent.tool.{tool_name}",
            status="running",
            summary=specialist._tool_running_summary(tool_name),
            toolCalls=[tool_name],
            warnings=[],
            metadata={
                **specialist._tool_trace_metadata(tool_name, resolved_args, context=context),
                "argumentSource": argument_source,
                "plannedArguments": planned_arguments or {},
                "contextArguments": context_args,
            },
        )

        result = specialist._execute_tool(tool_name, resolved_args, context)
        success = specialist._tool_result_success(result)
        summary = specialist._summarize_tool_result(tool_name, result)
        tool_call_id = context.add_tool_call(
            tool_name,
            resolved_args,
            result,
            success=success,
            summary=summary,
        )
        context.add_observation(summary, tool_call_id=tool_call_id, data=result if isinstance(result, dict) else {})
        context.logger.log_tool_result(tool_name, summary, success)

        yield "trace", TraceStep(
            step=f"agent.tool.{tool_name}",
            status=specialist._tool_trace_status(tool_name, result, success),
            summary=summary,
            toolCalls=[tool_name],
            warnings=specialist._tool_trace_warnings(tool_name, result, success),
            metadata=specialist._tool_trace_metadata(tool_name, resolved_args, result, context),
        )

        if isinstance(result, dict) and isinstance(result.get("trace"), list):
            for item in result["trace"]:
                if isinstance(item, dict):
                    yield "trace", TraceStep.model_validate(item)

    def _research_arguments_from_context(
        self,
        tool_name: str,
        context: AgentContext,
        message: str,
    ) -> dict[str, Any]:
        wm = context.working_memory or {}
        max_jobs = 2 if _message_refers_to_multiple_prior_results(message) else 1
        active_jobs = _active_jobs_from_context(context, limit=max_jobs)
        top_job = active_jobs[0] if active_jobs else {}
        company = _first_non_empty(
            wm.get("activeCompany"),
            top_job.get("company"),
        )
        title = _first_non_empty(
            wm.get("activeJobTitle"),
            top_job.get("title"),
        )
        job_id = _first_non_empty(
            wm.get("activeJobId"),
            top_job.get("jobId"),
            top_job.get("canonicalJobId"),
        )
        args: dict[str, Any] = {}
        if tool_name in {"web_search", "search_knowledge", "search_interview_questions", "search_interview_experiences", "search_interview_knowledge"}:
            query_parts = []
            refers_to_prior = (
                _message_refers_to_prior_result(message)
                or _message_refers_to_multiple_prior_results(message)
            )
            if active_jobs and refers_to_prior:
                for job in active_jobs:
                    label = " ".join(
                        part
                        for part in [str(job.get("company") or ""), str(job.get("title") or "")]
                        if part
                    ).strip()
                    if label:
                        query_parts.append(label)
            else:
                if company:
                    query_parts.append(company)
                if title:
                    query_parts.append(title)
            if query_parts and refers_to_prior:
                query_parts.append(message)
                args["query"] = " ".join(query_parts).strip()
        elif tool_name in {"get_job_detail", "fetch_job_jd"} and job_id:
            args["job_id"] = job_id
            args["jobId"] = job_id
        return args

    def _run_workflow_stage(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
        warnings: list[str],
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        tool_name = stage.workflow_tool
        if not tool_name:
            return
        executor = WorkflowExecutor(self.engine, self.registry)
        yield from executor.run(
            tool_name=tool_name,
            context=context,
            message=message,
            goal=stage.goal,
        )

    def _final_reply(
        self,
        context: AgentContext,
        message: str,
        warnings: list[str],
        goal: str = "",
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        reply_specialist = self._make_specialist("chat")
        record_active_specialist(context, "chat")
        dummy_intent = TraceStep(step="agent.reply", status="completed", summary=goal or "Direct reply")
        for event, payload in reply_specialist.run_tail(
            context,
            message,
            intent_gate=IntentGateResult(
                intent="chat",
                confidence=1.0,
                should_call_tool=False,
                reasoning=goal or "Final reply.",
            ),
            intent_step=dummy_intent,
            forced_plan=[],
            warnings=warnings,
            specialist_id="chat",
        ):
            if event == "result" and isinstance(payload, ChatResponse):
                merged_sources = payload.sources
                msg = ensure_source_links(payload.message, merged_sources)
                merged = ChatResponse(
                    sessionId=context.session_id,
                    message=msg,
                    actions=payload.actions,
                    match=payload.match,
                    resume=payload.resume,
                    interview=payload.interview,
                    activeSpecialist="chat",
                    trace=payload.trace,
                    warnings=payload.warnings,
                    sources=merged_sources,
                )
                yield "result", merged
            else:
                yield event, payload

    def _final_reply_stage(
        self,
        stage: ExecutionStage,
        context: AgentContext,
        message: str,
        warnings: list[str],
        all_traces: list[TraceStep],
        current_research_sources: list[dict] | None = None,
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        stage_step = running_step(
            "agent.stage.answer",
            f"[answer] {stage.goal}",
            metadata={"owner": "answer", "taskKind": stage.task_kind},
        )
        yield "trace", stage_step
        all_traces.append(stage_step)

        empty_registry = self.registry.subset(frozenset())
        reply_specialist = AgentCore(
            engine=self.engine,
            registry=empty_registry,
            allowed_tools=frozenset(),
        )
        record_active_specialist(context, "orchestrator")
        dummy_intent = TraceStep(step="agent.reply", status="completed", summary=stage.goal)
        try:
            if current_research_sources:
                context.working_memory["currentResearchSources"] = current_research_sources
            for event, payload in reply_specialist.run_tail(
                context,
                message,
                intent_gate=IntentGateResult(
                    intent="chat",
                    confidence=1.0,
                    should_call_tool=False,
                    reasoning=stage.goal,
                ),
                intent_step=dummy_intent,
                forced_plan=[],
                warnings=warnings,
                specialist_id="orchestrator",
            ):
                if event == "trace" and isinstance(payload, TraceStep) and payload.step == "agent.plan":
                    payload = TraceStep(
                        step=payload.step,
                        status=payload.status,
                        summary="基于已完成的信息组织最终回答。",
                        toolCalls=payload.tool_calls,
                        warnings=payload.warnings,
                        metadata=payload.metadata,
                    )
                yield event, payload
        finally:
            context.working_memory.pop("currentResearchSources", None)

        all_traces.append(completed_step(
            "agent.stage.answer",
            f"[answer] {stage.goal} complete",
        ))

    def _context_summary(self, context: AgentContext, message: str) -> str:
        try:
            from ..context_composer import ContextComposer
            return ContextComposer().compose_for_plan(context, message)
        except Exception:
            return context.context_summary()

    def run_confirmed_tool(
        self,
        context: AgentContext,
        message: str,
        confirmed_action: dict[str, Any],
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        """Route confirmed tool execution to the owning specialist."""
        pending = context.pending_tool_confirmation or {}
        tool_name = str(pending.get("tool") or "")
        specialist_id: SpecialistId = specialist_id_for_tool(tool_name) if tool_name else "chat"

        router_step = completed_step(
            "agent.router",
            f"确认执行路由：交由{SPECIALIST_LABELS[specialist_id]}处理「{tool_name or '未知工具'}」",
            metadata={"specialist": specialist_id, "confirmedTool": tool_name},
        )
        yield "trace", router_step

        specialist_step = running_step(
            f"agent.specialist.{specialist_id}",
            f"已交由{SPECIALIST_LABELS[specialist_id]}执行确认操作…",
            metadata={"specialist": specialist_id, "confirmedTool": tool_name},
        )
        yield "trace", specialist_step

        specialist = self._make_specialist(specialist_id)
        for event, payload in specialist.run_confirmed_tool(
            context,
            message,
            confirmed_action,
            specialist_id=specialist_id,
            preamble_traces=[router_step, specialist_step],
        ):
            yield event, payload

    def _handle_match_recall(
        self,
        context: AgentContext,
        message: str,
        intent_step: TraceStep,
        warnings: list[str],
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        if has_stored_match_report(context):
            maybe_apply_active_job_from_recall(context, message)
            recall_text = format_match_recall_reply(context, message)
            context.add_assistant_message(recall_text)
            recall_step = completed_step(
                "agent.match_recall",
                "已根据本会话已有匹配结果直接回答，未重新执行 match_jobs。",
            )
            stored_match = context.get_tool_result("match_jobs")
            recalled_match = (
                MatchResponse.model_validate(stored_match)
                if isinstance(stored_match, dict) and stored_match.get("matches")
                else None
            )
            specialist = self._make_specialist("match")
            response_text = yield from specialist.stream_text_reply([intent_step, recall_step], recall_text)
            yield "result", ChatResponse(
                sessionId=context.session_id,
                message=response_text,
                actions=[],
                match=recalled_match,
                activeSpecialist="match",
                trace=[intent_step, recall_step],
                warnings=warnings,
            )
            return

        recall_text = "当前会话里还没有岗位匹配记录。你可以先说「帮我匹配岗位」。"
        context.add_assistant_message(recall_text)
        recall_step = completed_step("agent.match_recall", "用户询问匹配结果但会话内无历史匹配。")
        specialist = self._make_specialist("chat")
        response_text = yield from specialist.stream_text_reply([intent_step, recall_step], recall_text)
        yield "result", ChatResponse(
            sessionId=context.session_id,
            message=response_text,
            actions=[],
            trace=[intent_step, recall_step],
            warnings=warnings,
        )
