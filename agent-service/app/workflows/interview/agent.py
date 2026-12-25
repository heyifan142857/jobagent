from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from typing import Any

from ...agent.context_adapter import InterviewContextAdapter
from ...agent.control import parse_control_json, parse_json_object
from ...agent.registry import get_global_registry
from ...agent.runtime import BaseAgentRuntime
from ...agent.tool_scopes import INTERVIEW_AGENT_TOOL_NAMES
from ...llm import NarrativeEngine, render_result
from ...models import InterviewRequest, InterviewResponse, InterviewTurn, TraceStep
from ...tools import (
    PARSE_RESUME_TOOL,
    SEARCH_INTERVIEW_EXPERIENCES_TOOL,
    SEARCH_INTERVIEW_QUESTIONS_TOOL,
)
from ...workflow_tool_audit import invoke_tool_logged
from .context import InterviewContextBuilder, InterviewRuntimeContext
from .questioning import (
    extract_single_question as _extract_single_question,
    follow_up_hints_from_bank as _follow_up_hints_from_bank,
    interview_plan as _interview_plan,
    norm_opening_key as _norm_opening_key,
    opening_similar_to_any as _opening_similar_to_any,
    pick_non_colliding_follow_up as _pick_non_colliding_follow_up,
    pick_non_colliding_opening as _pick_non_colliding_opening,
    reply_recent_dialogue_excerpt as _reply_recent_dialogue_excerpt,
)
from .scoring import score_answer_evaluation_with_llm
from .state import InterviewSessionState, compute_competency_coverage
from .interview_prompting import InterviewPromptComposer
from .interview_store import DefaultInterviewStateStore, InterviewStateRef, InterviewStateStore
from .tool_execution import InterviewToolExecutor
from .types import (
    InterviewAgentDecision,
    InterviewAgentStep,
    InterviewAnswerEvaluation,
    InterviewBankSearch,
    InterviewFinalReflection,
    InterviewOpeningPlan,
    InterviewQuestionGeneration,
    InterviewResumeAnalysis,
    InterviewStepDecision,
    InterviewToolDecision,
)

logger = logging.getLogger(__name__)

DEFAULT_INTERVIEW_ROUNDS = 7
InterviewContext = InterviewRuntimeContext
SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME = "search_interview_knowledge"


def _interview_knowledge_trace_metadata(result: Any) -> dict[str, Any]:
    if not isinstance(result, dict):
        return {}
    metadata: dict[str, Any] = {
        "query": result.get("query"),
        "stage": result.get("stage"),
        "collection": result.get("collection"),
        "collectionsSearched": result.get("collectionsSearched") or [],
        "hitCount": result.get("count", 0),
    }
    if result.get("error"):
        metadata["error"] = str(result.get("error"))
    hits: list[dict[str, Any]] = []
    for item in (result.get("results") or [])[:3]:
        if not isinstance(item, dict):
            continue
        hits.append(
            {
                "title": item.get("title"),
                "section": item.get("section"),
                "collection": item.get("collection"),
                "score": item.get("score"),
                "url": item.get("url"),
                "snippet": str(item.get("snippet") or "")[:180],
            }
        )
    if hits:
        metadata["hits"] = hits
    return {key: value for key, value in metadata.items() if value not in (None, "", [])}


def _interview_memory_trace_step(context: InterviewContext, state: InterviewSessionState) -> TraceStep | None:
    requested = context.request.use_interview_memory
    profile = context.memory_profile_used or {}
    items = profile.get("interviewWeakPointItems") or []
    weak_points = [
        item["label"]
        for item in items
        if item.get("status") in {"active", "improving"}
    ]
    if not weak_points:
        weak_points = [str(item) for item in (profile.get("interviewWeakPoints") or []) if str(item).strip()]
    latest_asset = context.memory_resume_asset_used or {}
    if context.use_interview_memory:
        if weak_points and latest_asset:
            summary = "已读取长期画像，使用过往面试薄弱点和最近简历定制本场面试。"
        elif weak_points:
            summary = "已读取长期画像，并将过往面试薄弱点作为本场关注方向。"
        elif latest_asset:
            summary = "已读取长期画像，并使用最近简历补充本场面试上下文。"
        else:
            summary = "已读取长期画像，本场未发现可注入的面试薄弱点或简历内容。"
    elif context.memory_disabled_reason == "disabled_by_interview_request":
        summary = "本场面试已关闭长期记忆，仅使用当前请求上下文。"
    elif context.memory_disabled_reason == "disabled_by_shared_memory":
        summary = "共享记忆已关闭，本场面试不读取长期画像。"
    else:
        summary = "本场面试未使用长期记忆。"
    return TraceStep(
        step="memory.context",
        status="completed",
        summary=summary,
        toolCalls=[],
        warnings=[],
        metadata={
            "requestedUseInterviewMemory": requested,
            "effectiveUseInterviewMemory": bool(context.use_interview_memory),
            "memorySharingEnabled": bool(context.memory_sharing_enabled),
            "disabledReason": context.memory_disabled_reason,
            "interviewWeakPoints": weak_points[:8],
            "activeResumeAssetId": latest_asset.get("id"),
            "activeResumeTitle": latest_asset.get("title") or latest_asset.get("fileName"),
            "focusInstructions": list(state.plan_spec.prompt_profile.focus_instructions if state.plan_spec.prompt_profile else []),
        },
    )


def _type_trace_metadata(state) -> dict[str, Any]:
    from .execution_plan import current_plan_step

    step = current_plan_step(state)
    if step and step.metadata:
        return {
            "interviewType": step.metadata.get("interviewType"),
            "typePhase": step.metadata.get("typePhase"),
            "questionConstraints": step.metadata.get("questionConstraints"),
            "scoringFocus": step.metadata.get("scoringFocus"),
        }
    from .interview_plan import get_strategy

    strategy = get_strategy(state.plan_spec.interview_type if state.plan_spec else "simple")
    return {
        "interviewType": state.plan_spec.interview_type if state.plan_spec else "simple",
        "typePhase": "",
        "questionConstraints": strategy.question_constraints,
        "scoringFocus": strategy.scoring_focus,
    }


def _competency_context(state: InterviewSessionState) -> tuple[str | None, list[str] | None, list[str] | None]:
    current_id = state.current_competency_id
    if not current_id:
        return None, None, None
    for spec in state.plan_spec.competencies:
        if spec.id == current_id:
            return spec.name, list(spec.rubric), list(spec.probe_hints)
    return None, None, None


def _coverage_summary_text(state: InterviewSessionState) -> str | None:
    from .state import compute_competency_coverage

    covered = [cs for cs in state.competency_states if cs.status == "covered"]
    covered_names: list[str] = []
    for cs in covered:
        for spec in state.plan_spec.competencies:
            if spec.id == cs.spec_id:
                covered_names.append(spec.name)
                break
    probing = [cs for cs in state.competency_states if cs.status == "probing"]
    probing_names: list[str] = []
    for cs in probing:
        for spec in state.plan_spec.competencies:
            if spec.id == cs.spec_id:
                probing_names.append(spec.name)
                break
    weak = [cs for cs in state.competency_states if cs.status == "weak"]
    weak_names: list[str] = []
    for cs in weak:
        for spec in state.plan_spec.competencies:
            if spec.id == cs.spec_id:
                weak_names.append(spec.name)
                break
    parts: list[str] = []
    if covered_names:
        parts.append(f"已覆盖：{', '.join(covered_names)}")
    if probing_names:
        parts.append(f"考察中：{', '.join(probing_names)}")
    if weak_names:
        parts.append(f"薄弱：{', '.join(weak_names)}")
    uncovered = [
        spec.name for spec in state.plan_spec.competencies
        if spec.id not in {cs.spec_id for cs in state.competency_states if cs.status != "uncovered"}
    ]
    if uncovered:
        parts.append(f"待考察：{', '.join(uncovered)}")
    coverage = compute_competency_coverage(state)
    parts.append(f"覆盖率：{coverage:.0%}")
    return "；".join(parts)


def _minimum_required_rounds(state: InterviewSessionState) -> int:
    target = max(1, min(20, state.target_rounds or DEFAULT_INTERVIEW_ROUNDS))
    return min(target, 3)


def _current_competency_state(state: InterviewSessionState):
    current_id = state.current_competency_id
    if not current_id:
        return None
    return next((cs for cs in state.competency_states if cs.spec_id == current_id), None)


class InterviewToolbox:
    """Executes interview tools with workflow audit logging."""

    def execute(self, decision: InterviewToolDecision, session_id: int | None) -> Any:
        logger.info(
            "interview_agent.tool_call name=%s reason=%s source=%s",
            decision.name,
            decision.reason,
            decision.source,
        )
        return invoke_tool_logged(
            decision.tool,
            decision.arguments,
            source=decision.source,
            session_id=session_id,
        )


class InterviewAgent(BaseAgentRuntime):
    """Interview-specific agent boundary.

    The backend owns persistence and lifecycle. This agent owns interview
    context assembly, tool-use decisions, tool execution, question planning,
    answer evaluation and final reflection.
    """

    def __init__(self, toolbox: InterviewToolbox | None = None, engine: NarrativeEngine | None = None, state_store=None) -> None:
        super().__init__(
            engine=engine or NarrativeEngine(),
            registry=get_global_registry(),
            allowed_tools=INTERVIEW_AGENT_TOOL_NAMES,
            tool_running_summaries={
                "search_interview_questions": "正在检索面试题...",
                "search_interview_experiences": "正在检索面经...",
                "search_interview_knowledge": "正在检索面试知识库...",
                "read_portrait": "正在读取求职档案...",
                "read_user_profile": "正在读取长期档案...",
                "fetch_job_jd": "正在读取岗位 JD...",
            },
        )
        self.context_adapter = InterviewContextAdapter()
        self.context_builder = InterviewContextBuilder(
            default_rounds=DEFAULT_INTERVIEW_ROUNDS,
            avoid_key=_norm_opening_key,
        )
        self.toolbox = toolbox
        self._tool_executor = InterviewToolExecutor(self)
        self.workflow_toolbox = InterviewToolbox()
        self.state_store = state_store or DefaultInterviewStateStore()

    def build_context(self, request: InterviewRequest) -> InterviewContext:
        return self.context_builder.build(request)

    def build_state(self, context: InterviewContext) -> InterviewSessionState:
        persisted = self.load_state(context)
        return InterviewSessionState.from_context(context, persisted_state=persisted)

    def resolve_state_ref(self, context: InterviewContext) -> InterviewStateRef | None:
        request = context.request
        if request.interview_session_id:
            return InterviewStateRef("interview_session", request.interview_session_id)
        if request.conversation_session_id:
            return InterviewStateRef("conversation", request.conversation_session_id)
        return None

    def load_state(self, context: InterviewContext) -> dict | None:
        ref = self.resolve_state_ref(context)
        if ref is None:
            return None
        return self.state_store.load(ref)

    def save_state(self, context: InterviewContext, state: InterviewSessionState) -> None:
        ref = self.resolve_state_ref(context)
        if ref is not None:
            self.state_store.save(ref, state)

    def decide_step(
        self,
        context: InterviewContext,
        state: InterviewSessionState | None = None,
    ) -> InterviewAgentStep:
        """Unified decision entry point for the interview agent loop."""
        if state is None:
            state = self.build_state(context)
        phase = state.phase

        if phase == "opening":
            return InterviewAgentStep(
                phase="pending",
                next_action="pending",
                tool_decisions=[],
                step_decision=None,
                state=state,
            )

        tool_plan_phase = "reply_follow_up"
        step_decision = self.decide_next_step(context, state=state)
        if step_decision.action == "finish":
            return InterviewAgentStep(
                phase="completed",
                next_action="finish",
                tool_decisions=[],
                step_decision=step_decision,
                state=state,
            )
        tool_decisions = self.decide_tools(context, phase=tool_plan_phase, state=state)
        return InterviewAgentStep(
            phase=phase,
            next_action="follow_up",
            tool_decisions=tool_decisions,
            step_decision=step_decision,
            state=state,
        )

    def analyze_resume(
        self,
        context: InterviewContext,
        *,
        tool_plan: list[InterviewToolDecision] | None = None,
    ) -> InterviewResumeAnalysis:
        decisions = tool_plan if tool_plan is not None else self.decide_tools(context, phase="start")
        parse_decision = self.require_tool_decision(decisions, PARSE_RESUME_TOOL.name)
        structured_resume = self.call_tool(parse_decision, context)
        if not isinstance(structured_resume, dict):
            structured_resume = {}
        return InterviewResumeAnalysis(structured_resume=structured_resume)

    def search_start_bank(
        self,
        context: InterviewContext,
        *,
        tool_plan: list[InterviewToolDecision] | None = None,
    ) -> InterviewBankSearch:
        decisions = tool_plan if tool_plan is not None else self.decide_tools(context, phase="start")
        exp_decision = self.require_tool_decision(decisions, SEARCH_INTERVIEW_EXPERIENCES_TOOL.name)
        question_decision = self.require_tool_decision(decisions, SEARCH_INTERVIEW_QUESTIONS_TOOL.name)
        knowledge_decision = next((d for d in decisions if d.name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME), None)

        exp_wr = self.call_tool(exp_decision, context)
        q_wr = self.call_tool(question_decision, context)
        k_wr = self.call_tool(knowledge_decision, context) if knowledge_decision is not None else {}
        exp_items = exp_wr.get("items") if isinstance(exp_wr, dict) else []
        q_items = q_wr.get("items") if isinstance(q_wr, dict) else []
        knowledge_items = k_wr.get("results") if isinstance(k_wr, dict) else []
        exp_items = exp_items or []
        q_items = q_items or []
        knowledge_items = knowledge_items or []
        bank_questions = [str(it.get("question") or "").strip() for it in q_items if it.get("question")]
        follow_digest = _follow_up_hints_from_bank(q_items[:8])
        experience_digest = "\n".join(
            f"- [{it.get('company')}] {(str(it.get('summary') or '')[:200])}"
            for it in exp_items[:5]
        )
        knowledge_digest = str(k_wr.get("digest") or "").strip() if isinstance(k_wr, dict) else ""
        warnings = []
        if isinstance(exp_wr, dict):
            warnings.extend(exp_wr.get("warnings") or [])
        if isinstance(q_wr, dict):
            warnings.extend(q_wr.get("warnings") or [])
        knowledge_warnings: list[str] = []
        if isinstance(k_wr, dict) and k_wr.get("error"):
            knowledge_warnings.append(str(k_wr.get("error")))
        knowledge_metadata = _interview_knowledge_trace_metadata(k_wr)
        return InterviewBankSearch(
            exp_items=exp_items,
            q_items=q_items,
            bank_questions=bank_questions,
            follow_digest=follow_digest,
            experience_digest=experience_digest,
            warnings=warnings,
            knowledge_items=knowledge_items,
            knowledge_digest=knowledge_digest,
            knowledge_warnings=knowledge_warnings,
            knowledge_metadata=knowledge_metadata,
        )

    def generate_opening_plan(
        self,
        context: InterviewContext,
        *,
        engine: NarrativeEngine,
        resume_analysis: InterviewResumeAnalysis,
        bank_search: InterviewBankSearch,
        state: InterviewSessionState | None = None,
    ) -> InterviewOpeningPlan:
        state = state or self.build_state(context)
        request = context.request
        if request.candidate is None:
            raise ValueError("Interview start requires candidate information")

        from .execution_plan import current_plan_step as _cps
        plan_step = _cps(state)

        structured_resume = resume_analysis.structured_resume
        parsed_skills = structured_resume.get("skills", [])
        parsed_projects = structured_resume.get("projects", [])
        parsed_experience = structured_resume.get("experience", [])
        parsed_internships = structured_resume.get("internships", [])
        parsed_summary = structured_resume.get("summary", "")
        parsed_headline = structured_resume.get("headline") or ""
        parsed_education = structured_resume.get("education", [])

        plan_summary, questions = _interview_plan(
            state.plan_spec.target_role,
            context.company_name,
            state.target_rounds,
            bank_search.bank_questions,
            state.avoid_openings,
        )
        default_objective = plan_step.objective if plan_step else "候选人背景与岗位相关经历"
        default_question = (
            f"我们先围绕「{default_objective}」展开，请结合你最相关的一段经历讲清楚具体场景、你的职责和结果。"
        )

        avoid_block = ""
        if state.avoid_openings:
            lines: list[str] = []
            for i, text in enumerate(state.avoid_openings[:8], start=1):
                one = (text or "").strip().replace("\n", " ")
                if len(one) > 220:
                    one = one[:217] + "..."
                lines.append(f"{i}. {one}")
            avoid_block = (
                "【勿重复】下列开场第一问已在同一会话的先前模拟中使用过，本轮必须更换提问角度或简历切入点，禁止换汤不换药：\n"
                + "\n".join(lines)
                + "\n\n"
            )

        resume_plain = (request.resume_text or "").strip()
        resume_excerpt = resume_plain[:900] + ("..." if len(resume_plain) > 900 else "")
        edu_joined = "；".join(str(x) for x in (parsed_education or [])[:4]) if parsed_education else ""
        anchor_skills = ", ".join((parsed_skills or request.candidate.skills)[:12]) or "未提供"
        anchor_projects = "；".join((parsed_projects or request.candidate.projects)[:5]) or "未提供"
        anchor_exp = "；".join((parsed_experience + parsed_internships)[:5]) or "未提供"
        anchor_summary = (parsed_summary or request.candidate.summary or "").strip() or "未提供"

        anchor_lines = [
            f"标题/要点：{(parsed_headline or '未提供')[:240]}",
            f"概述：{anchor_summary[:400]}",
            f"技能：{anchor_skills}",
            f"项目：{anchor_projects}",
            f"经历（含实习）：{anchor_exp}",
            f"教育：{edu_joined or '未提供'}",
            f"简历原文摘录（用于点名经历；输出勿复述大段）：\n{resume_excerpt or '（无正文，仅用上方结构化字段）'}",
        ]
        bank_questions_excerpt = "; ".join(bank_search.bank_questions[:3]) or "（无）"

        opening_system = InterviewPromptComposer.compose_opening_system(state, plan_step=plan_step)
        opening_human = InterviewPromptComposer.compose_opening_human(
            target_role=state.plan_spec.target_role,
            company_name=context.company_name or "",
            anchor_lines=anchor_lines,
            experience_digest=bank_search.experience_digest,
            bank_questions_excerpt=bank_questions_excerpt,
            follow_digest=bank_search.follow_digest,
            knowledge_digest=bank_search.knowledge_digest,
            avoid_block=avoid_block,
        )

        rr = render_result(engine,
            system_message=opening_system,
            human_message=opening_human,
            fallback=lambda: default_question,
        )
        opening_question = _extract_single_question(rr.text)
        if _opening_similar_to_any(opening_question, state.avoid_openings):
            alt = _pick_non_colliding_opening(questions, state.avoid_openings)
            if alt:
                opening_question = alt
        if _opening_similar_to_any(opening_question, state.avoid_openings):
            combined_avoid = list(state.avoid_openings) + [opening_question]
            for question in questions:
                candidate_question = (question or "").strip()
                if candidate_question and not _opening_similar_to_any(candidate_question, combined_avoid):
                    opening_question = candidate_question
                    break

        from .history import append_opening_to_conversation_session, persist_interview_type_to_session

        append_opening_to_conversation_session(request.conversation_session_id, opening_question)
        persist_interview_type_to_session(request.conversation_session_id, state.plan_spec.interview_type)
        warnings = rr.warnings
        logger.info(
            "workflow.interview.plan_completed targetRole=%s questions=%s warnings=%s openingQuestionChars=%s",
            state.plan_spec.target_role,
            len(questions),
            len(warnings),
            len(opening_question),
        )
        return InterviewOpeningPlan(
            plan_summary=plan_summary,
            opening_question=opening_question,
            questions=questions,
            warnings=warnings,
        )

    def decide_tools(
        self,
        context: InterviewContext,
        phase: str,
        state: InterviewSessionState | None = None,
    ) -> list[InterviewToolDecision]:
        """Choose tools for the next interview step from the current context."""
        if phase == "reply_follow_up":
            llm_decision = self.decide_next_action_with_llm(context, phase=phase, state=state)
            if llm_decision is not None and llm_decision.action == "use_tools":
                return llm_decision.tool_calls
            if llm_decision is not None and llm_decision.action == "skip_tools":
                return []
        return self._heuristic_tool_decisions(context, phase, state=state)

    def _heuristic_tool_decisions(
        self,
        context: InterviewContext,
        phase: str,
        state: InterviewSessionState | None = None,
    ) -> list[InterviewToolDecision]:
        """Conservative fallback tool plan used when LLM planning is unavailable."""
        request = context.request
        target_role = context.target_role if state is None else state.plan_spec.target_role
        company_name = context.company_name
        answer_text = context.answer if state is None else state.latest_answer
        effective_phase = state.phase if state is not None else phase

        if effective_phase == "opening" or phase == "start":
            if request.candidate is None:
                return []
            decisions = [
                InterviewToolDecision(
                    name=PARSE_RESUME_TOOL.name,
                    reason="extract resume skills, projects and experience before planning the opening question",
                    tool=PARSE_RESUME_TOOL,
                    arguments={
                        "resume_text": context.resume_text,
                        "candidate": request.candidate.model_dump(by_alias=True),
                    },
                    source="interview_agent.start.parse_resume",
                ),
                InterviewToolDecision(
                    name=SEARCH_INTERVIEW_EXPERIENCES_TOOL.name,
                    reason="ground the interview plan in company and role interview experience",
                    tool=SEARCH_INTERVIEW_EXPERIENCES_TOOL,
                    arguments={
                        "query": target_role,
                        "company": company_name,
                        "role": target_role,
                        "limit": 8,
                    },
                    source="interview_agent.start.bank",
                ),
                InterviewToolDecision(
                    name=SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                    reason="retrieve candidate opening and follow-up questions for this role",
                    tool=SEARCH_INTERVIEW_QUESTIONS_TOOL,
                    arguments={"query": target_role, "topic": None, "limit": 16},
                    source="interview_agent.start.bank",
                ),
            ]
            if self.registry.has(SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME):
                focus = []
                if state is not None:
                    focus = [spec.name for spec in state.plan_spec.competencies[:5]]
                decisions.append(
                    InterviewToolDecision(
                        name=SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
                        reason="ground the opening plan with interview-relevant RAG knowledge",
                        tool=None,
                        arguments={
                            "query": f"{target_role} 面试 常见考察点 追问",
                            "stage": "plan",
                            "interviewType": state.plan_spec.interview_type if state is not None else None,
                            "targetRole": target_role,
                            "targetCompany": company_name,
                            "focus": focus,
                            "top_k": 3,
                        },
                        source="interview_agent.start.knowledge",
                    )
                )
            return decisions

        if effective_phase in ("probing", "scoring") or phase == "reply_follow_up":
            topic = None
            if (answer_text or "").strip():
                topic = re.sub(r"\s+", " ", answer_text.replace("\n", " ")).strip().lower()[:120] or None

            if state is not None:
                from .execution_plan import current_plan_step

                plan_step = current_plan_step(state) if state.execution_plan else None
                current_cs = next(
                    (cs for cs in state.competency_states if cs.spec_id == state.current_competency_id),
                    None,
                )
                should_ground_plan_step = (
                    plan_step is not None
                    and (
                        plan_step.status == "retrying"
                        or plan_step.attempts == 0
                        or bool(plan_step.missing_points or plan_step.next_probe)
                    )
                )
                if should_ground_plan_step:
                    decisions = [
                        InterviewToolDecision(
                            name=SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                            reason=f"plan step '{plan_step.objective}' needs grounded follow-up material",
                            tool=SEARCH_INTERVIEW_QUESTIONS_TOOL,
                            arguments={"query": target_role, "topic": topic, "limit": 8},
                            source="interview_agent.plan_step_grounding",
                        )
                    ]
                    decisions.extend(self._interview_knowledge_decisions(context, state, stage="question", topic=topic))
                    return decisions
                if current_cs and current_cs.status == "uncovered":
                    decisions = [
                        InterviewToolDecision(
                            name=SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                            reason=f"competency '{state.current_competency_id}' newly uncovered -- fetch question bank for grounding",
                            tool=SEARCH_INTERVIEW_QUESTIONS_TOOL,
                            arguments={"query": target_role, "topic": topic, "limit": 8},
                            source="interview_agent.competency_switch",
                        )
                    ]
                    decisions.extend(self._interview_knowledge_decisions(context, state, stage="question", topic=topic))
                    return decisions
                if current_cs and current_cs.status == "weak":
                    decisions = [
                        InterviewToolDecision(
                            name=SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                            reason="previous answer was weak -- fetch bank for better probes",
                            tool=SEARCH_INTERVIEW_QUESTIONS_TOOL,
                            arguments={"query": target_role, "topic": topic, "limit": 8},
                            source="interview_agent.weak_probe",
                        )
                    ]
                    decisions.extend(self._interview_knowledge_decisions(context, state, stage="question", topic=topic))
                    return decisions
                return []

            return [
                InterviewToolDecision(
                    name=SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                    reason="retrieve targeted probes only if another follow-up question is needed",
                    tool=SEARCH_INTERVIEW_QUESTIONS_TOOL,
                    arguments={"query": target_role, "topic": topic, "limit": 8},
                    source="interview_agent.reply_bank",
                )
            ]

        return []

    def _interview_knowledge_decisions(
        self,
        context: InterviewContext,
        state: InterviewSessionState,
        *,
        stage: str,
        topic: str | None = None,
    ) -> list[InterviewToolDecision]:
        if not self.registry.has(SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME):
            return []
        from .execution_plan import current_plan_step

        step = current_plan_step(state) if state.execution_plan else None
        comp = next((c for c in state.plan_spec.competencies if c.id == state.current_competency_id), None)
        focus = []
        if comp is not None:
            focus.append(comp.name)
            focus.extend(comp.rubric[:3])
        if step is not None:
            focus.append(step.objective)
            focus.extend(step.missing_points[:3])
        query_parts = [
            state.plan_spec.target_role,
            state.plan_spec.interview_type,
            comp.name if comp is not None else "",
            step.objective if step is not None else "",
            topic or "",
        ]
        query = " ".join(str(part).strip() for part in query_parts if str(part).strip())
        if not query:
            return []
        return [
            InterviewToolDecision(
                name=SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
                reason="retrieve interview knowledge to ground the next probe without teaching the answer",
                tool=None,
                arguments={
                    "query": query,
                    "stage": stage,
                    "interviewType": state.plan_spec.interview_type,
                    "targetRole": state.plan_spec.target_role,
                    "targetCompany": context.company_name,
                    "focus": focus[:8],
                    "top_k": 3,
                },
                source=f"interview_agent.{stage}.knowledge",
            )
        ]

    def decide_next_action_with_llm(
        self,
        context: InterviewContext,
        phase: str,
        state: InterviewSessionState | None = None,
    ) -> InterviewAgentDecision | None:
        """Ask the LLM for an interview control decision.

        The method is intentionally narrow for now: it can decide whether the
        reply follow-up phase should retrieve question-bank probes. Invalid or
        unavailable LLM output returns None so the caller can use heuristics.
        """
        if phase != "reply_follow_up":
            return None
        if getattr(self.engine, "mode", "heuristic") != "llm":
            return None

        target_role = context.target_role if state is None else state.plan_spec.target_role
        company_name = context.company_name
        answer_text = context.answer if state is None else state.latest_answer
        answered_rounds = context.answered_rounds if state is None else state.answered_rounds
        plan_rounds = context.plan_rounds if state is None else state.target_rounds

        available_tools = [
            {
                "name": SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                "description": "Retrieve interview questions and follow-up probes for the target role/topic.",
                "arguments": {"query": "target role", "topic": "optional answer topic", "limit": "1-8"},
            },
            {
                "name": SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
                "description": "Retrieve RAG knowledge to ground interview probes without teaching the answer.",
                "arguments": {
                    "query": "role + interview type + current topic",
                    "stage": "question",
                    "interviewType": "current interview type",
                    "targetRole": "target role",
                    "focus": ["optional weak points"],
                    "top_k": 3,
                },
            },
        ]
        recent_history = "\n".join(
            f"{turn.speaker}: {(turn.content or '').strip()[:500]}"
            for turn in context.history[-8:]
            if (turn.content or "").strip()
        )
        human_message = InterviewPromptComposer.compose_tool_decision_human(
            phase=phase,
            target_role=target_role,
            company_name=company_name or "",
            current_question=context.current_question or "",
            answer=answer_text or "",
            answered_rounds=answered_rounds,
            plan_rounds=plan_rounds,
            recent_history=recent_history,
            available_tools_json=json.dumps(available_tools, ensure_ascii=False),
        )
        rr = render_result(self.engine,
            system_message=InterviewPromptComposer.compose_tool_decision_system(state),
            human_message=human_message,
            fallback=lambda: "",
        )
        return self._parse_agent_decision_json(rr.text, context=context, phase=phase, state=state)

    def _parse_agent_decision_json(
        self,
        raw: str,
        *,
        context: InterviewContext,
        phase: str,
        state: InterviewSessionState | None = None,
    ) -> InterviewAgentDecision | None:
        parsed = parse_json_object(raw)
        if parsed is None:
            return None

        action = str(parsed.get("action") or "").strip()
        if action not in {"use_tools", "skip_tools"}:
            return None
        reason = str(parsed.get("reason") or parsed.get("reasoning") or "").strip()
        if action == "skip_tools":
            return InterviewAgentDecision(action=action, reason=reason, tool_calls=[])

        tool_calls: list[InterviewToolDecision] = []
        raw_calls = parsed.get("tool_calls") or parsed.get("tools") or []
        if not isinstance(raw_calls, list):
            return None
        for item in raw_calls:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("tool") or "").strip()
            if name not in {SEARCH_INTERVIEW_QUESTIONS_TOOL.name, SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME}:
                continue
            arguments = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
            query = str(arguments.get("query") or context.target_role or "").strip()
            topic = arguments.get("topic")
            if topic is not None:
                topic = str(topic).strip()[:160] or None
            if name == SEARCH_INTERVIEW_QUESTIONS_TOOL.name:
                try:
                    limit = int(arguments.get("limit", 8))
                except (TypeError, ValueError):
                    limit = 8
                tool_calls.append(
                    InterviewToolDecision(
                        name=SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                        reason=str(item.get("reason") or reason or "LLM selected question-bank retrieval").strip(),
                        tool=SEARCH_INTERVIEW_QUESTIONS_TOOL,
                        arguments={
                            "query": query or context.target_role,
                            "topic": topic,
                            "limit": max(1, min(8, limit)),
                        },
                        source=f"interview_agent.{phase}.llm",
                    )
                )
                continue
            if name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME and self.registry.has(SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME):
                try:
                    top_k = int(arguments.get("top_k", 3))
                except (TypeError, ValueError):
                    top_k = 3
                focus_raw = arguments.get("focus") or []
                focus = [str(x).strip() for x in focus_raw if str(x).strip()] if isinstance(focus_raw, list) else []
                tool_calls.append(
                    InterviewToolDecision(
                        name=SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
                        reason=str(item.get("reason") or reason or "LLM selected interview knowledge retrieval").strip(),
                        tool=None,
                        arguments={
                            "query": query or context.target_role,
                            "stage": "question",
                            "interviewType": state.plan_spec.interview_type if state is not None else None,
                            "targetRole": context.target_role,
                            "targetCompany": context.company_name,
                            "focus": focus[:8],
                            "top_k": max(1, min(5, top_k)),
                        },
                        source=f"interview_agent.{phase}.llm",
                    )
                )
        if not tool_calls:
            return None
        return InterviewAgentDecision(action=action, reason=reason, tool_calls=tool_calls)

    def decide_next_step(
        self,
        context: InterviewContext,
        *,
        answered_rounds: int | None = None,
        target_rounds: int | None = None,
        state: InterviewSessionState | None = None,
    ) -> InterviewStepDecision:
        """Decide whether the agent should continue probing or finish.

        Explicit *answered_rounds* / *target_rounds* always take priority.
        When omitted, falls back to *state* (or builds state from context).
        """
        state = state or self.build_state(context)
        if answered_rounds is None:
            answered_rounds = state.answered_rounds
        if target_rounds is None:
            target_rounds = state.target_rounds

        bounded_target = max(1, min(20, target_rounds))
        if context.request.finish_after_answer:
            return InterviewStepDecision(
                action="finish",
                reason="caller requested final reflection after this answer",
                target_rounds=bounded_target,
                answered_rounds=answered_rounds,
                coverage=compute_competency_coverage(state),
                current_competency_id=state.current_competency_id,
                finish_reason="user_request",
            )
        if state.execution_plan:
            from .execution_plan import plan_completed

            any_evaluated = any(s.attempts > 0 for s in state.execution_plan.steps)
            if any_evaluated:
                if plan_completed(state):
                    return InterviewStepDecision(
                        action="finish",
                        reason="all planned interview directions are complete",
                        target_rounds=bounded_target,
                        answered_rounds=answered_rounds,
                        coverage=compute_competency_coverage(state),
                        current_competency_id=state.current_competency_id,
                        finish_reason="plan_completed",
                    )
                if answered_rounds < bounded_target:
                    return InterviewStepDecision(
                        action="follow_up",
                        reason="execution plan still has active or pending directions",
                        target_rounds=bounded_target,
                        answered_rounds=answered_rounds,
                        coverage=compute_competency_coverage(state),
                        current_competency_id=state.current_competency_id,
                    )
        if answered_rounds >= bounded_target:
            decision = InterviewStepDecision(
                action="finish",
                reason="answered rounds reached the planned interview budget",
                target_rounds=bounded_target,
                answered_rounds=answered_rounds,
                coverage=compute_competency_coverage(state),
                current_competency_id=state.current_competency_id,
                finish_reason="budget_reached",
            )
            return self.apply_finish_guard(context, state, decision)
        min_rounds = max(2, bounded_target // 2)
        if answered_rounds >= min_rounds:
            coverage = compute_competency_coverage(state)
            if coverage >= 0.7:
                decision = InterviewStepDecision(
                    action="finish",
                    reason=f"coverage sufficient ({coverage:.0%}) for required competencies",
                    target_rounds=bounded_target,
                    answered_rounds=answered_rounds,
                    coverage=coverage,
                    current_competency_id=state.current_competency_id,
                    finish_reason="coverage_sufficient",
                )
                return self.apply_finish_guard(context, state, decision)
        llm_decision = self.decide_next_step_with_llm(
            context,
            answered_rounds=answered_rounds,
            target_rounds=bounded_target,
        )
        if llm_decision is not None:
            return self.apply_finish_guard(context, state, llm_decision)
        return InterviewStepDecision(
            action="follow_up",
            reason="more planned interview rounds remain",
            target_rounds=bounded_target,
            answered_rounds=answered_rounds,
            coverage=compute_competency_coverage(state),
            current_competency_id=state.current_competency_id,
        )

    def decide_next_step_with_llm(
        self,
        context: InterviewContext,
        *,
        answered_rounds: int,
        target_rounds: int,
    ) -> InterviewStepDecision | None:
        if getattr(self.engine, "mode", "heuristic") != "llm":
            return None

        state = self.build_state(context)
        recent_history = "\n".join(
            f"{turn.speaker}: {(turn.content or '').strip()[:500]}"
            for turn in context.history[-8:]
            if (turn.content or "").strip()
        )
        human_message = InterviewPromptComposer.compose_decision_human(
            target_role=state.plan_spec.target_role,
            answers_rounds=answered_rounds,
            target_rounds=target_rounds,
            current_question=context.current_question or "",
            answer=context.answer or "",
            recent_history=recent_history,
        )
        rr = render_result(self.engine,
            system_message=InterviewPromptComposer.compose_decision_system(state),
            human_message=human_message,
            fallback=lambda: "",
        )
        parsed = parse_control_json(rr.text, required_key="decision")
        if not parsed:
            return None
        action = str(parsed.get("decision") or parsed.get("action") or "").strip()
        if action not in {"follow_up", "finish"}:
            return None
        reason = str(parsed.get("reason") or parsed.get("reasoning") or "").strip()
        return InterviewStepDecision(
            action=action,
            reason=reason or "LLM selected the next interview step",
            target_rounds=target_rounds,
            answered_rounds=answered_rounds,
            coverage=compute_competency_coverage(state),
            current_competency_id=state.current_competency_id,
        )

    def apply_finish_guard(
        self,
        context: InterviewContext,
        state: InterviewSessionState,
        decision: InterviewStepDecision,
    ) -> InterviewStepDecision:
        if decision.action != "finish":
            return decision

        if context.request.finish_after_answer:
            return decision

        answered_rounds = decision.answered_rounds

        if state.execution_plan:
            from .execution_plan import plan_completed
            plan = state.execution_plan
            any_evaluated = any(s.attempts > 0 for s in plan.steps)
            if any_evaluated and decision.finish_reason != "budget_reached":
                if not plan_completed(state):
                    step = plan.steps[plan.current_step_index] if plan.current_step_index < len(plan.steps) else None
                    step_label = f"step {step.index + 1}/{len(plan.steps)}" if step else "unknown"
                    return InterviewStepDecision(
                        action="follow_up",
                        reason=f"finish blocked: execution plan not complete ({step_label})",
                        target_rounds=decision.target_rounds,
                        answered_rounds=answered_rounds,
                        coverage=decision.coverage,
                        current_competency_id=state.current_competency_id,
                        finish_reason=None,
                    )

                current = _current_competency_state(state)
                if current and current.status == "weak" and current.attempts < 2:
                    return InterviewStepDecision(
                        action="follow_up",
                        reason=f"finish blocked: weak competency '{current.spec_id}' needs another probe",
                        target_rounds=decision.target_rounds,
                        answered_rounds=answered_rounds,
                        coverage=decision.coverage,
                        current_competency_id=state.current_competency_id,
                        finish_reason=None,
                    )
                return decision

        min_rounds = _minimum_required_rounds(state)
        if answered_rounds < min_rounds:
            return InterviewStepDecision(
                action="follow_up",
                reason=f"finish blocked: minimum rounds not reached ({answered_rounds}/{min_rounds})",
                target_rounds=decision.target_rounds,
                answered_rounds=answered_rounds,
                coverage=decision.coverage,
                current_competency_id=state.current_competency_id,
                finish_reason=None,
            )

        current = _current_competency_state(state)
        if current and current.status == "weak" and current.attempts < 2:
            return InterviewStepDecision(
                action="follow_up",
                reason=f"finish blocked: weak competency '{current.spec_id}' needs another probe",
                target_rounds=decision.target_rounds,
                answered_rounds=answered_rounds,
                coverage=decision.coverage,
                current_competency_id=state.current_competency_id,
                finish_reason=None,
            )

        return decision

    def _create_reply_engine(self) -> NarrativeEngine:
        from ...config import get_settings

        settings = get_settings()
        timeout = min(settings.llm_timeout_seconds, 10.0)
        return NarrativeEngine(timeout_override=timeout, retries_override=0)

    def apply_answer_result(self, context: InterviewContext, state: InterviewSessionState, evaluation: InterviewAnswerEvaluation) -> None:
        if state.execution_plan:
            from .execution_plan import apply_answer_to_plan
            apply_answer_to_plan(state, evaluation)
        else:
            update_competency_states_from_answer(state, evaluation)
        self.save_state(context, state)

    def score_answer(self, context: InterviewContext, *, engine: NarrativeEngine) -> InterviewAnswerEvaluation:
        """Evaluate the latest candidate answer for the current interview turn."""
        state = self.build_state(context)
        evaluation = score_answer_evaluation_with_llm(
            engine,
            context.answer,
            state.plan_spec.target_role,
            context.resume_text,
            state=state,
        )
        logger.info(
            "workflow.interview.evaluate_completed targetRole=%s score=%s warnings=%s feedbackChars=%s",
            context.target_role,
            evaluation.score,
            len(evaluation.warnings),
            len(evaluation.feedback),
        )
        return evaluation

    def generate_final_reflection(self, context: InterviewContext) -> InterviewFinalReflection:
        """Generate the final interview reflection once the session should finish."""
        from .reflection import build_reflexion_graph

        graph = build_reflexion_graph()
        rg_state = graph.invoke({
            "history": context.history,
            "trace": [],
            "target_role": context.target_role,
            "resume_text": context.resume_text,
            "use_llm": True,
        })
        reflection = rg_state["reflection"]
        graph_trace = rg_state.get("trace") or []
        reflection_step = graph_trace[-1] if graph_trace else TraceStep(
            step="reflexion.review",
            status="completed",
            summary="复盘本轮回答质量，识别薄弱点并生成改进方向。",
            toolCalls=[],
            warnings=[],
        )
        logger.info(
            "workflow.interview.reflection_completed targetRole=%s weakPoints=%s warnings=%s",
            context.target_role,
            len(reflection.weak_points),
            len(reflection_step.warnings or []),
        )
        return InterviewFinalReflection(reflection=reflection, trace_step=reflection_step)

    def generate_next_question(
        self,
        context: InterviewContext,
        *,
        engine: NarrativeEngine,
        questions: list[str],
        total_rounds: int,
        state: InterviewSessionState | None = None,
    ) -> InterviewQuestionGeneration:
        """Generate the next focused follow-up question for an in-progress interview."""
        state = state or self.build_state(context)

        history = context.history
        answer = state.latest_answer
        target_role = state.plan_spec.target_role
        resume_text = context.resume_text
        tool_plan = self.decide_tools(context, phase="reply_follow_up", state=state)

        idx = min(total_rounds, len(questions) - 1) if questions else 0
        conversational_context = _reply_recent_dialogue_excerpt(history, answer, max_turns=6)

        resume_hint = ""
        if resume_text:
            resume_hint = f"\n\n求职者简历要点：{resume_text[:400]}"

        topic_for_bank = None
        if (answer or "").strip():
            topic_for_bank = re.sub(r"\s+", " ", (answer or "").replace("\n", " ")).strip().lower()[:120] or None

        q_decision = next((d for d in tool_plan if d.name == SEARCH_INTERVIEW_QUESTIONS_TOOL.name), None)
        k_decision = next((d for d in tool_plan if d.name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME), None)
        follow_bank = ""
        tool_calls_used: list[str] = []
        tool_metadata: dict[str, Any] = {
            "toolDecisionSources": [d.source for d in tool_plan],
            "toolDecisionReasons": {d.name: d.reason for d in tool_plan},
        }
        if q_decision is not None:
            q_reply_wr = self.call_tool(
                self.with_arguments(q_decision, topic=topic_for_bank),
                context,
            )
            q_items = (q_reply_wr.get("items") or []) if isinstance(q_reply_wr, dict) else []
            follow_bank = _follow_up_hints_from_bank(q_items[:8])
            tool_calls_used.append(SEARCH_INTERVIEW_QUESTIONS_TOOL.name)
            tool_metadata["questionBank"] = {
                "query": q_decision.arguments.get("query"),
                "topic": topic_for_bank,
                "hitCount": len(q_items),
                "sampleQuestions": [str(item.get("question") or "")[:120] for item in q_items[:3] if isinstance(item, dict)],
            }
        knowledge_digest = ""
        if k_decision is not None:
            k_reply_wr = self.call_tool(k_decision, context)
            if isinstance(k_reply_wr, dict) and not k_reply_wr.get("error"):
                knowledge_digest = str(k_reply_wr.get("digest") or "").strip()
            tool_calls_used.append(SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME)
            tool_metadata["knowledge"] = _interview_knowledge_trace_metadata(k_reply_wr)

        prior_questions = list(state.asked_questions)

        sys_next_base = InterviewPromptComposer.compose_follow_up_system(state)

        from .execution_plan import current_plan_step as _cps

        current_name, current_rubric, current_hints = _competency_context(state)
        coverage_summary = _coverage_summary_text(state)

        plan_step = _cps(state) if state.execution_plan else None
        raw_objective = plan_step.objective if plan_step else (current_name or "当前考察方向")
        from .execution_plan import normalize_replan_objective

        objective = normalize_replan_objective(raw_objective) or raw_objective
        default_follow_up = (
            f"围绕「{objective}」，结合你刚才的回答，请补充一个更具体的细节、取舍依据或结果证据。"
        )
        plan_context_block = ""
        if plan_step:
            missing_block = ""
            if plan_step.missing_points:
                missing_block += f"上一答缺失点：{'；'.join(plan_step.missing_points[:3])}\n"
            if plan_step.next_probe:
                missing_block += f"建议下一问追问：{plan_step.next_probe}\n"
            plan_context_block = (
                f"本步计划目标：{objective}\n"
                f"对应能力点：{current_name or '技术考察'}\n"
                f"本方向已提问次数：{plan_step.attempts}/{plan_step.max_attempts}\n"
                f"{missing_block}"
                f"计划进度：第 {plan_step.index + 1}/{state.execution_plan.target_rounds} 个方向"
                + ("（本方向仍需继续追问一次，请不要跳到其他计划方向）" if plan_step.status == "active" and plan_step.attempts > 0 else "")
                + ("（上一答较弱，请换一种更具体、更引导式的问题继续考察同一方向）" if plan_step.status == "retrying" else "")
                + ("（上一答已覆盖，请进入下一个计划方向）" if plan_step.status == "completed" else "")
                + "\n\n"
            )

        def _human_next_question(forbid_block: str = "") -> str:
            return InterviewPromptComposer.compose_follow_up_human(
                target_role=target_role,
                answer=answer,
                conversational_context=conversational_context,
                resume_hint=resume_hint,
                follow_bank=follow_bank,
                knowledge_digest=knowledge_digest,
                forbid_block=forbid_block,
                current_competency_name=current_name,
                current_rubric=current_rubric,
                current_probe_hints=current_hints,
                coverage_summary=coverage_summary,
                plan_context_block=plan_context_block,
            )

        next_question = ""
        for attempt in range(2):
            sys_use = (
                sys_next_base + "若你即将输出的句子与「已出现过」列表中任一句高度相似，必须改为完全不同的切入点。"
                if attempt == 1
                else sys_next_base
            )
            forbid = ""
            if attempt == 1 and prior_questions:
                forbid = "\n\n【已出现过的追问，禁止重复或仅换说法复述】\n" + "\n".join(
                    f"- {(q or '')[:240]}" for q in prior_questions[-8:]
                )
            rr = render_result(engine,
                system_message=sys_use,
                human_message=_human_next_question(forbid),
                fallback=lambda: default_follow_up,
            )
            next_question = _extract_single_question(rr.text)
            if not _opening_similar_to_any(next_question, prior_questions):
                break

        if _opening_similar_to_any(next_question, prior_questions):
            alts: list[str] = [default_follow_up]
            for j in range(idx + 1, min(idx + 8, len(questions))):
                alts.append(questions[j])
            alts.extend(
                [
                    "结合你刚才提到的实现细节，当时遇到的最大异常或线上问题是什么，你如何定位并验证修复有效？",
                    "如果流量再放大一个数量级，你这套方案里最先可能成为瓶颈的是哪一环，你会如何观察与演进？",
                ],
            )
            picked = _pick_non_colliding_follow_up(alts, prior_questions)
            if picked:
                logger.info(
                    "workflow.interview.next_question_replaced_duplicate targetRole=%s priorCount=%s",
                    target_role,
                    len(prior_questions),
                )
                next_question = picked

        warnings = engine.warnings()
        logger.info(
            "workflow.interview.next_question_completed targetRole=%s warnings=%s questionChars=%s",
            target_role,
            len(warnings),
            len(next_question),
        )
        return InterviewQuestionGeneration(
            question=next_question,
            warnings=warnings,
            tool_calls=tool_calls_used,
            tool_metadata=tool_metadata,
        )

    def require_tool_decision(
        self,
        decisions: list[InterviewToolDecision],
        name: str,
    ) -> InterviewToolDecision:
        for decision in decisions:
            if decision.name == name:
                return decision
        raise ValueError(f"InterviewAgent did not choose required tool '{name}'")

    def with_arguments(self, decision: InterviewToolDecision, **updates: Any) -> InterviewToolDecision:
        arguments = dict(decision.arguments)
        arguments.update(updates)
        return InterviewToolDecision(
            name=decision.name,
            reason=decision.reason,
            tool=decision.tool,
            arguments=arguments,
            source=decision.source,
        )

    def call_tool(self, decision: InterviewToolDecision, context: InterviewContext) -> Any:
        return self._tool_executor.execute(decision, context)

    def iter_events(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        if request.action == "start":
            yield from self.start(request)
            return
        yield from self.reply(request)

    def start(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        yield from self.iter_start_events(request)

    def iter_start_events(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        from dataclasses import asdict
        from ...agent.tracing import completed_step, fallback_step, running_step
        from ...config import get_settings
        from ...tools import (
            PARSE_RESUME_TOOL,
            SEARCH_INTERVIEW_EXPERIENCES_TOOL,
            SEARCH_INTERVIEW_QUESTIONS_TOOL,
        )
        from .execution_plan import append_question_to_current_step, current_plan_step, execution_plan_summary

        if request.candidate is None:
            raise ValueError("Interview start requires candidate information")

        context = self.build_context(request)
        plan_rounds = context.plan_rounds
        target_role = context.target_role
        company_name = context.company_name

        start_state = self.build_state(context)
        current_step = current_plan_step(start_state)
        plan_summary_text = execution_plan_summary(start_state.execution_plan) if start_state.execution_plan else ""
        memory_step = _interview_memory_trace_step(context, start_state)
        if memory_step is not None:
            yield "trace", memory_step

        settings = get_settings()
        interview_timeout = min(settings.llm_timeout_seconds, 10.0)
        interview_retries = 0
        engine = NarrativeEngine(timeout_override=interview_timeout, retries_override=interview_retries)
        logger.info(
            "workflow.interview.start targetRole=%s targetJobId=%s company=%s rounds=%s mode=%s",
            target_role,
            request.target_job_id,
            company_name,
            plan_rounds,
            engine.mode,
        )
        tool_plan = self.decide_tools(context, phase="start", state=start_state)

        yield "trace", running_step("interview.parse_resume", "正在读取简历内容，整理项目、实习和技能重点。", tool_calls=[PARSE_RESUME_TOOL.name])
        resume_analysis = self.analyze_resume(context, tool_plan=tool_plan)
        parse_step = completed_step(
            "interview.parse_resume",
            "先读取简历，提取项目、实习和技能重点，作为本轮面试问题上下文。",
            tool_calls=[PARSE_RESUME_TOOL.name],
        )
        yield "trace", parse_step

        yield "trace", running_step(
            "interview.bank_search",
            "正在检索面经、高频面试题与面试知识库素材。",
            tool_calls=[
                SEARCH_INTERVIEW_EXPERIENCES_TOOL.name,
                SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                *([SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME] if any(d.name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME for d in tool_plan) else []),
            ],
        )
        bank_search = self.search_start_bank(context, tool_plan=tool_plan)
        bank_step = completed_step(
            "interview.bank_search",
            f"检索完成：面经 {len(bank_search.exp_items)} 条，题库 {len(bank_search.q_items)} 题，知识库 {len(bank_search.knowledge_items or [])} 条片段。",
            tool_calls=[
                SEARCH_INTERVIEW_EXPERIENCES_TOOL.name,
                SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                *([SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME] if any(d.name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME for d in tool_plan) else []),
            ],
            warnings=bank_search.warnings + list(bank_search.knowledge_warnings or []),
            metadata={
                "interviewExperienceCount": len(bank_search.exp_items),
                "interviewQuestionCount": len(bank_search.q_items),
                "knowledge": bank_search.knowledge_metadata or {},
                "toolDecisionSources": [d.source for d in tool_plan],
            },
        )
        yield "trace", bank_step

        yield "trace", running_step("interview.plan", "正在生成本轮模拟面试计划与开场问题。")
        opening_plan = self.generate_opening_plan(
            context,
            engine=engine,
            resume_analysis=resume_analysis,
            bank_search=bank_search,
            state=start_state,
        )
        opening_question = opening_plan.opening_question
        all_warnings = opening_plan.warnings
        bank_warnings = bank_search.warnings + list(bank_search.knowledge_warnings or [])
        turns = [InterviewTurn(speaker="agent", content=opening_question)]

        start_state.current_question = opening_question
        append_question_to_current_step(start_state, opening_question, kind="main", source="opening")
        current_step = current_plan_step(start_state)
        self.save_state(context, start_state)
        plan_step = (fallback_step if all_warnings else completed_step)(
            "interview.plan",
            "生成本轮模拟面试计划与开场问题。",
            warnings=all_warnings,
            metadata={
                "openingQuestion": opening_question,
                "currentPlanStep": current_step.to_dict() if current_step else None,
                "decisionSource": "llm" if engine.mode == "llm" else "heuristic",
                "knowledge": bank_search.knowledge_metadata or {},
                "effectiveUseInterviewMemory": bool(getattr(context, "use_interview_memory", False)),
                **_type_trace_metadata(start_state),
            },
        )
        yield "trace", plan_step
        yield "result", InterviewResponse(
            status="in_progress",
            planSummary=plan_summary_text,
            nextQuestion=opening_question,
            overallScore=0,
            turns=turns,
            reflection=None,
            trace=[step for step in [memory_step, parse_step, bank_step, plan_step] if step is not None],
            warnings=all_warnings + bank_warnings,
            executionPlan=start_state.execution_plan.to_dict() if start_state.execution_plan else None,
            currentPlanStep=current_step.to_dict() if current_step else None,
            planSpec=asdict(start_state.plan_spec),
        )

    def iter_reply_events(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        from dataclasses import asdict
        from ...agent.tracing import completed_step, fallback_step, running_step
        from ...tools import pick_interview_questions
        from .execution_plan import append_question_to_current_step, current_plan_step, execution_plan_summary
        from .state import compute_competency_coverage
        from .workflow import reply_target_rounds

        context = self.build_context(request)
        engine = self._create_reply_engine()
        target_role = context.target_role
        logger.info(
            "workflow.interview.reply.start targetRole=%s history=%s answerChars=%s finishAfterAnswer=%s mode=%s",
            target_role,
            len(context.history),
            len(context.answer),
            request.finish_after_answer,
            engine.mode,
        )

        state = self.build_state(context)

        yield "trace", running_step("interview.evaluate_answer", "正在分析你的回答表现。")

        evaluation = self.score_answer(context, engine=engine)
        answer_score = evaluation.score
        feedback = evaluation.feedback
        evaluate_warnings = evaluation.warnings
        evaluation_payload = {
            "covered": evaluation.covered,
            "missingPoints": list(evaluation.missing_points or []),
            "evidenceSummary": evaluation.evidence_summary,
            "nextProbe": evaluation.next_probe,
        }
        prior_scores = [turn.score for turn in context.history if turn.speaker == "agent" and turn.score is not None]
        overall_score = round(sum(prior_scores + [answer_score]) / (len(prior_scores) + 1))
        _plan_step = current_plan_step(state)
        evaluate_step = (fallback_step if evaluate_warnings else completed_step)(
            "interview.evaluate_answer",
            "对用户本轮回答进行评分并生成改进反馈。",
            warnings=evaluate_warnings,
            metadata={
                "score": answer_score,
                "covered": evaluation.covered,
                "missingPoints": list(evaluation.missing_points or []),
                "evidenceSummary": evaluation.evidence_summary,
                "nextProbe": evaluation.next_probe,
                "currentCompetencyId": state.current_competency_id,
                "answeredRounds": state.answered_rounds,
                "targetRounds": state.target_rounds,
                "currentPlanStep": _plan_step.to_dict() if _plan_step else None,
                **_type_trace_metadata(state),
            },
        )
        yield "trace", evaluate_step
        self.apply_answer_result(context, state, evaluation)
        scored_turns = [InterviewTurn(
            speaker="agent",
            content=feedback,
            score=answer_score,
            feedback=None,
            evaluation=evaluation_payload,
        )]

        decision = self.decide_step(context, state=state)
        next_step = decision.step_decision
        dec_state = decision.state
        dec_target = dec_state.target_rounds if hasattr(dec_state, "target_rounds") else reply_target_rounds(request)
        bank_n = max(dec_target + 4, 12)
        questions = pick_interview_questions(target_role, count=bank_n)

        if next_step is None or next_step.action == "finish":
            yield "trace", running_step("reflexion.review", "正在整理本轮面试复盘建议。")
            final_reflection = self.generate_final_reflection(context)
            reflection = final_reflection.reflection
            reflection_step = final_reflection.trace_step
            reflection_step.metadata.update({
                "finishReason": (next_step.reason if next_step else "completed"),
                "totalRounds": state.answered_rounds,
                "coverage": compute_competency_coverage(state),
            })
            yield "trace", reflection_step
            yield "result", InterviewResponse(
                status="completed",
                planSummary="面试结束",
                nextQuestion=None,
                overallScore=overall_score,
                turns=scored_turns,
                reflection=reflection,
                trace=[evaluate_step, reflection_step],
                warnings=[],
                executionPlan=state.execution_plan.to_dict() if state.execution_plan else None,
                currentPlanStep=current_plan_step(state).to_dict() if current_plan_step(state) else None,
                planSpec=asdict(state.plan_spec),
            )
            return

        active_state = dec_state or state
        base_plan_summary = (request.base_plan_summary or "").strip()
        rnd = dec_state.answered_rounds if hasattr(dec_state, "answered_rounds") else 0
        ephemeral_plan_summary = f"第 {rnd} 轮 · 继续提问"
        plan_display = execution_plan_summary(active_state.execution_plan) if active_state.execution_plan else (
            f"{base_plan_summary} · {ephemeral_plan_summary}"
            if base_plan_summary
            else ephemeral_plan_summary
        )

        yield "trace", running_step("interview.next_question", "正在生成下一道追问。")
        generated_question = self.generate_next_question(
            context,
            engine=engine,
            questions=questions,
            total_rounds=rnd,
            state=dec_state or state,
        )
        next_question = generated_question.question
        next_question_warnings = generated_question.warnings

        append_question_to_current_step(active_state, next_question, kind="follow_up", source="reply")
        if active_state.current_competency_id:
            for cs in active_state.competency_states:
                if cs.spec_id == active_state.current_competency_id:
                    cs.last_question = next_question
                    break
        self.save_state(context, active_state)

        scored_turns.append(InterviewTurn(speaker="agent", content=next_question))
        next_question_step = (fallback_step if next_question_warnings else completed_step)(
            "interview.next_question",
            "根据本轮回答质量继续追问，推动多轮面试进行。",
            tool_calls=generated_question.tool_calls,
            warnings=next_question_warnings,
            metadata={
                "currentCompetencyId": active_state.current_competency_id,
                "coverage": compute_competency_coverage(active_state),
                "decisionSource": "llm" if engine.mode == "llm" else "heuristic",
                "currentPlanStep": current_plan_step(active_state).to_dict() if current_plan_step(active_state) else None,
                "effectiveUseInterviewMemory": bool(getattr(context, "use_interview_memory", False)),
                "interviewWeakPoints": [
                    item["label"]
                    for item in ((getattr(context, "memory_profile_used", None) or {}).get("interviewWeakPointItems") or [])
                    if item.get("status") in {"active", "improving"}
                ][:8],
                **_type_trace_metadata(active_state),
                **generated_question.tool_metadata,
            },
        )
        yield "trace", next_question_step
        yield "result", InterviewResponse(
            status="in_progress",
            planSummary=plan_display,
            nextQuestion=next_question,
            overallScore=overall_score,
            turns=scored_turns,
            reflection=None,
            trace=[evaluate_step, next_question_step],
            warnings=[],
            executionPlan=active_state.execution_plan.to_dict() if active_state.execution_plan else None,
            currentPlanStep=current_plan_step(active_state).to_dict() if current_plan_step(active_state) else None,
            planSpec=asdict(active_state.plan_spec),
        )

    def reply(self, request: InterviewRequest) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        yield from self.iter_reply_events(request)

    def complete_early_exit(
        self,
        turns_raw: list[dict[str, Any]],
        target_role: str,
        resume_text: str | None,
        stored_plan_summary: str,
    ) -> tuple[list[dict[str, Any]], InterviewResponse, list[TraceStep]]:
        from .reflection import run_interview_early_exit_completion_impl

        return run_interview_early_exit_completion_impl(
            turns_raw,
            target_role,
            resume_text,
            stored_plan_summary,
        )

    def run(self, request: InterviewRequest) -> InterviewResponse:
        final_result: InterviewResponse | None = None
        for event, payload in self.iter_events(request):
            if event == "result":
                final_result = payload

        if final_result is None:
            raise ValueError("Interview workflow did not produce a result")

        return final_result




