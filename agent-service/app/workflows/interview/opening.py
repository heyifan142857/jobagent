from __future__ import annotations

from ...llm import NarrativeEngine, render_result
from ...tools import (
    PARSE_RESUME_TOOL,
    SEARCH_INTERVIEW_EXPERIENCES_TOOL,
    SEARCH_INTERVIEW_QUESTIONS_TOOL,
)
from .agent_support import (
    SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
    InterviewContext,
    _interview_knowledge_trace_metadata,
    logger,
)
from .interview_prompting import InterviewPromptComposer
from .questioning import extract_single_question as _extract_single_question
from .questioning import follow_up_hints_from_bank as _follow_up_hints_from_bank
from .questioning import interview_plan as _interview_plan
from .questioning import opening_similar_to_any as _opening_similar_to_any
from .questioning import pick_non_colliding_opening as _pick_non_colliding_opening
from .state import InterviewSessionState
from .types import (
    InterviewBankSearch,
    InterviewOpeningPlan,
    InterviewResumeAnalysis,
    InterviewToolDecision,
)


class OpeningMixin:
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
        knowledge_decision = next(
            (d for d in decisions if d.name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME), None
        )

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
            f"- [{it.get('company')}] {(str(it.get('summary') or '')[:200])}" for it in exp_items[:5]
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

        rr = render_result(
            engine,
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

        from .history import (
            append_opening_to_conversation_session,
            persist_interview_type_to_session,
        )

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
