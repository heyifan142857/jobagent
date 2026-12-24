"""Build ordered, dependency-aware tasks for the chat orchestrator."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..llm import NarrativeEngine
from .intent_gate import classify_intent_by_rules, IntentGateResult, intent_text
from .prompts import get_current_date_string
from .profile_update_planner import message_requests_profile_update
from .research_planner import plan_research_tools

TASK_KINDS: frozenset[str] = frozenset({
    "memory_context",
    "research",
    "job_match",
    "resume_optimize",
    "interview_start",
    "profile_update",
    "match_recall",
    "direct_reply",
})

RESEARCH_TOOL_NAMES: frozenset[str] = frozenset({
    "search_jobs",
    "search_external_jobs",
    "get_job_detail",
    "fetch_job_jd",
    "search_knowledge",
    "search_interview_knowledge",
    "search_interview_questions",
    "search_interview_experiences",
    "web_search",
    "fetch_webpage",
})

_TASK_KIND_DISPLAY: dict[str, str] = {
    "memory_context": "读取上下文/画像",
    "research": "检索资料",
    "job_match": "岗位匹配",
    "resume_optimize": "简历优化",
    "interview_start": "模拟面试",
    "profile_update": "画像更新建议",
    "match_recall": "回顾匹配结果",
    "direct_reply": "直接回复",
}


@dataclass
class PlannedTask:
    kind: str
    goal: str
    confidence: float = 0.8
    inputs: dict[str, Any] = field(default_factory=dict)
    requires_confirmation: bool = False
    research_tools: list[str] = field(default_factory=list)
    tool_constraint_source: str = ""
    task_id: str = ""
    depends_on: list[str] = field(default_factory=list)


@dataclass
class IntentPlan:
    primary_goal: str
    tasks: list[PlannedTask] = field(default_factory=list)
    missing_slots: list[str] = field(default_factory=list)
    session_update: dict[str, Any] = field(default_factory=dict)
    should_call_tool: bool = True
    confidence: float = 0.8
    reasoning: str = ""
    source: str = "llm"


def _intent_to_task_kind(intent: str) -> str:
    _MAP: dict[str, str] = {
        "job_match": "job_match",
        "job_search": "research",
        "career_planning": "research",
        "resume_optimize": "resume_optimize",
        "interview_start": "interview_start",
        "full_workflow": "job_match",
        "web_search": "research",
        "knowledge_search": "research",
        "web_fetch": "research",
        "current_date": "direct_reply",
        "chat": "direct_reply",
        "resume_status_query": "direct_reply",
        "ambiguous": "direct_reply",
        "match_recall": "match_recall",
    }
    return _MAP.get(intent, "direct_reply")


def convert_rules_to_intent_plan(gate: IntentGateResult, rag_catalog_text: str | None = None) -> IntentPlan:
    if gate.intent == "full_workflow":
        tasks = [
            PlannedTask(kind="job_match", task_id="match", goal="执行岗位匹配", confidence=0.92),
            PlannedTask(kind="resume_optimize", task_id="resume", depends_on=["match"], goal="优化简历", confidence=0.92),
            PlannedTask(
                kind="interview_start",
                goal="准备模拟面试配置", task_id="interview", depends_on=["match", "resume"],
                confidence=0.86,
                requires_confirmation=True,
            ),
        ]
    elif gate.intent == "match_recall":
        tasks = [
            PlannedTask(kind="match_recall", goal="回顾本会话已有匹配结果", confidence=0.93),
        ]
    elif not gate.should_call_tool:
        tasks = [
            PlannedTask(kind="direct_reply", goal=gate.reasoning or "直接回答用户", confidence=gate.confidence),
        ]
    else:
        kind = _intent_to_task_kind(gate.intent)
        task = PlannedTask(kind=kind, goal=gate.reasoning or gate.intent, confidence=gate.confidence)
        if gate.intent in {"interview_start"}:
            task.requires_confirmation = True
        if kind == "research":
            tools = [t for t in gate.plan if t in RESEARCH_TOOL_NAMES]
            if not tools:
                tools = infer_research_tools_from_message(
                    str(gate.reasoning), rag_catalog_text=rag_catalog_text,
                )
            if tools:
                task.research_tools = tools
                task.tool_constraint_source = "rules"
        tasks = [task]

    total_confidence = max(
        gate.confidence,
        sum(t.confidence for t in tasks) / max(len(tasks), 1),
    )

    return IntentPlan(
        primary_goal=gate.reasoning or f"用户意图: {gate.intent}",
        tasks=tasks,
        missing_slots=[],
        should_call_tool=gate.should_call_tool,
        confidence=round(total_confidence, 2),
        reasoning=gate.reasoning,
        source="rules",
    )


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y"}
    return bool(value)


def _is_safe_session_target_role(role: str) -> bool:
    text = str(role or "").strip()
    if not text or len(text) > 60:
        return False
    bad_prefixes = ("帮我", "请帮", "麻烦", "准备", "我要", "我想")
    if any(text.startswith(prefix) for prefix in bad_prefixes):
        return False
    bad_markers = ("面试", "简历", "检索", "搜索", "分析", "准备", "重点", "，", "。", "\n")
    return not any(marker in text for marker in bad_markers)


def infer_research_tools_from_message(message: str, rag_catalog_text: str | None = None) -> list[str]:
    """Compatibility wrapper — delegates to research_planner.plan_research_tools()."""
    plan = plan_research_tools(message=message, rag_catalog_text=rag_catalog_text)
    return plan.tools


def _build_llm_prompt(message: str, context_summary: str, rag_catalog_text: str | None) -> str:
    kinds_list = "\n".join(
        f"  - {k}: {_TASK_KIND_DISPLAY.get(k, k)}" for k in sorted(TASK_KINDS)
    )
    prompt = (
        f"Current date: {get_current_date_string()}.\n"
        "You are a multi-task intent planner. Break user goals into 0-5 tasks.\n"
        "Output ONLY JSON, no explanation text.\n\n"
        "Task types (kind):\n"
        f"{kinds_list}\n\n"
        "Output JSON format:\n"
        "{\n"
        "  \"primary_goal\": \"short summary of user main goal\",\n"
        "  \"tasks\": [\n"
        "    {\"kind\": \"one of task types\", \"goal\": \"short task description\", \"confidence\": 0.0-1.0,"
        " \"research_tools\": [\"tool_name\"], \"tool_constraint_source\": \"explicit_user\"}\n"
        "  ],\n"
        "  \"missing_slots\": [\"missing information, or empty array\"],\n"
        "  \"session_update\": {\"shouldSetTargetRole\": false, \"targetRole\": \"\", \"reason\": \"\"},\n"
        "  \"should_call_tool\": true/false,\n"
        "  \"confidence\": 0.0-1.0,\n"
        "  \"reasoning\": \"brief reasoning\"\n"
        "}\n\n"
        "Planning rules:\n"
        "- Give every task a unique string id and a depends_on array of prerequisite task ids. "
        "Only declare a dependency when the later task needs the earlier output.\n"
        "- For distinct searches use separate research tasks with specific goals and inputs.query. "
        "Keep workflow tasks unique per kind.\n"
        "- Chat/greetings/who-are-you → kind=direct_reply, should_call_tool=false\n"
        "- Do NOT use direct_reply when the user asks to perform an action with available tools.\n"
        "  Tool-backed requests must produce task(s), even if the final answer will be natural language.\n"
        "- Must create kind=research when the user asks to search/query/retrieve/use knowledge base, RAG, imported docs, web, webpage, JD, company information, interview questions, interview experiences, or technical references.\n"
        "- Must create kind=job_match when the user asks to match/recommend/rank/score suitable jobs based on profile/resume/preferences/suitability.\n"
        "- Must create kind=resume_optimize when the user asks to review/analyze/optimize/rewrite/customize a resume.\n"
        "- Must create kind=interview_start when the user asks to start/prepare/configure a mock interview or interview practice.\n"
        "- Must create kind=profile_update when the user explicitly asks to update/save/remember/write stable facts into profile, long-term memory, or career portrait.\n"
        "- If the user asks multiple actions in one message, preserve all required tasks in dependency order; do not collapse them into direct_reply.\n"
        "- If a phrase refers to prior results such as first job/top match/this company/that role, use context_summary to resolve it through later tool arguments; do not direct_reply only because the reference is contextual.\n"
        "- Research/trends/knowledge/jobs → kind=research\n"
        "- User expresses future career direction without immediate action → kind=profile_update (do NOT auto-commit)\n"
        "- Explicit job matching request → kind=job_match\n"
        "- Distinguish job retrieval from personal matching:\n"
        "  * Use kind=job_match when the user asks to match/recommend/rank/score jobs based on their profile, resume, preferences, or suitability.\n"
        "  * Use kind=research with research_tools=[\"search_external_jobs\"] when the user asks to find/search/list openings with explicit conditions such as company, city, role, industry, tech stack, or salary.\n"
        "  * If the user asks to first find jobs and then rank/match them against their profile, preserve that dependency order: research(search_external_jobs) before job_match.\n"
        "  * Do not use job_match for pure job retrieval; do not treat '根据我的画像/简历' as profile_update because it means read/use the profile, not update it.\n"
        "- Explicit resume optimization/review → kind=resume_optimize\n"
        "- Explicit mock interview request → kind=interview_start\n"
        "- User asks about previous match results in this session → kind=match_recall\n"
        "- Compound needs: allow multiple tasks and preserve the user's dependency order.\n"
        "- Session target update rules:\n"
        "  * Set session_update.shouldSetTargetRole=true only when the user explicitly changes the current-session job target, e.g. 'this time look at frontend roles', 'temporarily switch to algorithm roles', 'change this round target to Java backend'.\n"
        "  * Keep shouldSetTargetRole=false for interview preparation, resume optimization, JD analysis, job search, company research, or profile-update requests. Put role/company details into the relevant task/tool arguments later, not into session target.\n"
        "  * Do not write imperative fragments such as 'help me prepare ByteDance backend' as targetRole.\n"
        "- If a later task depends on workflow output (e.g. research the top matched company), put job_match before research.\n"
        "- If a later task updates profile from prior output, put the producer task(s) before profile_update.\n"
        "- memory_context may be first; job_match before resume_optimize/interview_start when those depend on matched jobs.\n"
        "- If insufficient info for specific workflow (e.g. just 'I want to prepare for interview'),\n"
        "  use research/direct_reply, fill missing_slots, do NOT force interview_start\n"
        "- Empty task list is OK when should_call_tool=false\n"
        "- Confidence reflects your certainty about the plan\n\n"
"- If no explicit source named, leave research_tools empty; ResearchPlanner will determine tools\n"
         "- tool_constraint_source: \"explicit_user\" when user names a source, \"llm\" when LLM chooses, "
         "\"rules\" when inferred, \"\" otherwise\n\n"
        + (f"\n{rag_catalog_text}\n" if rag_catalog_text else "")
        + f"User message:\n{message}\n\n"
        f"Context summary:\n{context_summary}\n"
    )
    return prompt


def _parse_llm_response(raw: str) -> IntentPlan | None:
    parsed = _parse_json_object(raw)
    if not parsed:
        return None

    primary_goal = str(parsed.get("primary_goal") or "").strip() or "User request"
    reasoning = str(parsed.get("reasoning") or "").strip()

    try:
        confidence = float(parsed.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
    confidence = max(0.0, min(1.0, confidence))

    should_call_tool = _coerce_bool(parsed.get("should_call_tool", True))

    raw_tasks = parsed.get("tasks")
    if not isinstance(raw_tasks, list):
        raw_tasks = []

    tasks: list[PlannedTask] = []
    for item in raw_tasks[:5]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip()
        if kind not in TASK_KINDS:
            continue
        goal = str(item.get("goal") or "").strip()
        try:
            item_confidence = float(item.get("confidence", 0.5))
        except (TypeError, ValueError):
            item_confidence = 0.5
        item_confidence = max(0.0, min(1.0, item_confidence))

        raw_tools = item.get("research_tools") or item.get("preferred_tools") or item.get("tools") or []
        research_tools: list[str] = []
        if isinstance(raw_tools, list):
            research_tools = [
                str(t).strip() for t in raw_tools
                if isinstance(t, str) and str(t).strip() in RESEARCH_TOOL_NAMES
            ]
        source = str(item.get("tool_constraint_source") or "").strip()
        if source not in {"explicit_user", "llm", "rules"}:
            source = "llm" if research_tools else ""

        task_id = item.get("id", "")
        dependencies = item.get("depends_on", [])
        if not isinstance(task_id, str) or not isinstance(dependencies, list) or not all(
            isinstance(dep, str) and dep.strip() for dep in dependencies
        ):
            return None
        # Only accept a search phrase. Tool permissions, URLs and session IDs stay server-owned.
        inputs = item.get("inputs")
        query = inputs.get("query") if isinstance(inputs, dict) and kind == "research" else None
        tasks.append(PlannedTask(
            kind=kind, goal=goal, confidence=item_confidence,
            task_id=task_id.strip(), depends_on=[dep.strip() for dep in dependencies],
            inputs={"query": query.strip()[:256]} if isinstance(query, str) and query.strip() else {},
            research_tools=research_tools, tool_constraint_source=source,
        ))

    missing_slots: list[str] = []
    raw_slots = parsed.get("missing_slots")
    if isinstance(raw_slots, list):
        missing_slots = [str(s) for s in raw_slots if isinstance(s, str)]

    if should_call_tool and not tasks:
        tasks = [PlannedTask(kind="direct_reply", goal="Conversation", confidence=0.5)]
        should_call_tool = False

    session_update: dict[str, Any] = {}
    raw_session = parsed.get("session_update") or parsed.get("sessionUpdate") or {}
    if isinstance(raw_session, dict) and _coerce_bool(raw_session.get("shouldSetTargetRole") or raw_session.get("should_set_target_role")):
        role = str(raw_session.get("targetRole") or raw_session.get("target_role") or "").strip()
        if _is_safe_session_target_role(role):
            session_update = {
                "shouldSetTargetRole": True,
                "targetRole": role[:60],
                "reason": str(raw_session.get("reason") or "").strip()[:180],
            }

    return IntentPlan(
        primary_goal=primary_goal,
        tasks=tasks,
        missing_slots=missing_slots,
        session_update=session_update,
        should_call_tool=should_call_tool,
        confidence=round(confidence, 2),
        reasoning=reasoning,
        source="llm",
    )


def plan_intent(
    *,
    message: str,
    context_summary: str = "",
    engine: NarrativeEngine | None = None,
    rag_catalog_text: str | None = None,
) -> IntentPlan:
    message = (message or "").strip()
    if not message:
        return IntentPlan(
            primary_goal="Empty message",
            tasks=[PlannedTask(kind="direct_reply", goal="Empty message, reply directly", confidence=1.0)],
            should_call_tool=False,
            confidence=1.0,
            source="rules",
        )

    explicit_research_tools = infer_research_tools_from_message(
        message,
        rag_catalog_text=rag_catalog_text,
    )

    llm_available = engine is not None and engine.mode == "llm"
    if not llm_available:
        compound_request = _message_requests_multiple_tasks(message)

        if message_requests_profile_update(message) and not compound_request:
            return IntentPlan(
                primary_goal="Profile update requested",
                tasks=[
                    PlannedTask(
                        kind="profile_update",
                        goal="用户明确要求更新长期画像。",
                        confidence=0.94,
                    )
                ],
                should_call_tool=True,
                confidence=0.94,
                reasoning="User explicitly requested a profile/memory update.",
                source="rules",
            )

        if explicit_research_tools and not compound_request:
            return IntentPlan(
                primary_goal="Research requested source",
                tasks=[
                    PlannedTask(
                        kind="research",
                        goal="Use requested research source",
                        confidence=0.92,
                        research_tools=explicit_research_tools,
                        tool_constraint_source="rules",
                    )
                ],
                should_call_tool=True,
                confidence=0.92,
                reasoning="User explicitly requested a research source.",
                source="rules",
            )

    if llm_available:
        prompt = _build_llm_prompt(message, context_summary, rag_catalog_text)
        raw = engine.render(
            system_message="You are a multi-task career intent planner. Break user requests into 0-5 ordered tasks.",
            human_message=prompt,
            fallback=lambda: "",
        )
        if raw:
            llm_plan = _parse_llm_response(raw)
            if llm_plan is not None:
                return llm_plan

    gate = classify_intent_by_rules(message, rag_catalog_text=rag_catalog_text)
    return _repair_compound_plan(
        message,
        convert_rules_to_intent_plan(gate, rag_catalog_text=rag_catalog_text),
        explicit_research_tools=explicit_research_tools,
    )


def _message_requests_multiple_tasks(message: str) -> bool:
    text = intent_text(message)
    raw = (message or "").lower()
    task_hits = 0
    task_groups = (
        (
            "match",
            "匹配",
            "岗位匹配",
            "推荐岗位",
            "找岗位",
            "找工作",
            "岗位",
        ),
        (
            "research",
            "search",
            "检索",
            "搜索",
            "查询",
            "查一下",
            "公司信息",
            "岗位信息",
            "相关信息",
            "知识库",
            "网上",
            "联网",
        ),
        (
            "profile",
            "memory",
            "更新画像",
            "记住",
            "保存",
            "加入",
        ),
        (
            "resume",
            "简历",
            "优化简历",
        ),
        (
            "interview",
            "面试",
            "模拟面试",
        ),
    )
    for group in task_groups:
        if any(marker in raw or marker in text for marker in group):
            task_hits += 1
    return task_hits >= 2


def _repair_compound_plan(
    message: str,
    plan: IntentPlan,
    *,
    explicit_research_tools: list[str] | None = None,
) -> IntentPlan:
    if not _message_requests_multiple_tasks(message):
        return plan

    existing = {task.kind for task in plan.tasks}
    inferred: list[tuple[int, PlannedTask]] = []
    for kind, markers in (
        ("job_match", ("匹配", "岗位匹配", "推荐岗位", "找岗位", "找工作")),
        ("research", ("检索", "搜索", "查询", "查一下", "公司信息", "岗位信息", "相关信息", "知识库", "联网", "网上")),
        ("profile_update", ("画像", "求职画像", "更新画像", "记住", "保存", "加入")),
        ("resume_optimize", ("简历", "优化简历")),
        ("interview_start", ("面试", "模拟面试")),
    ):
        if kind in existing:
            continue
        if kind == "profile_update" and not message_requests_profile_update(message):
            continue
        pos = _first_marker_position(message, markers)
        if pos < 0:
            continue
        task = PlannedTask(kind=kind, goal=f"Compound request task: {kind}", confidence=0.78)
        if kind == "research":
            task.research_tools = list(explicit_research_tools or [])
            task.tool_constraint_source = "rules" if task.research_tools else ""
        if kind == "interview_start":
            task.requires_confirmation = True
        inferred.append((pos, task))

    if not inferred:
        return plan

    positioned: list[tuple[int, int, PlannedTask]] = []
    for index, task in enumerate(plan.tasks):
        positioned.append((_task_position(message, task.kind), index, task))
    base_index = len(positioned)
    for offset, (pos, task) in enumerate(inferred):
        positioned.append((pos, base_index + offset, task))
    positioned.sort(key=lambda item: (item[0] if item[0] >= 0 else 10_000, item[1]))

    plan.tasks = [task for _, _, task in positioned[:5]]
    plan.should_call_tool = True
    plan.reasoning = (plan.reasoning + " " if plan.reasoning else "") + "Compound plan repaired from explicit task cues."
    return plan


def _task_position(message: str, kind: str) -> int:
    marker_map = {
        "job_match": ("匹配", "岗位匹配", "推荐岗位", "找岗位", "找工作"),
        "research": ("检索", "搜索", "查询", "查一下", "公司信息", "岗位信息", "相关信息", "知识库", "联网", "网上"),
        "profile_update": ("画像", "求职画像", "更新画像", "记住", "保存", "加入"),
        "resume_optimize": ("简历", "优化简历"),
        "interview_start": ("面试", "模拟面试"),
        "memory_context": ("",),
    }
    if kind == "memory_context":
        return -1
    return _first_marker_position(message, marker_map.get(kind, ()))


def _first_marker_position(message: str, markers: tuple[str, ...]) -> int:
    raw = message or ""
    positions = [raw.find(marker) for marker in markers if marker and raw.find(marker) >= 0]
    return min(positions) if positions else -1
