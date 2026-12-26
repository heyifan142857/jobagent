from __future__ import annotations

import re
from typing import Any

from ...llm import NarrativeEngine, render_result
from ...models import TraceStep
from ...tools import SEARCH_INTERVIEW_QUESTIONS_TOOL
from .agent_support import (
    SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
    InterviewContext,
    _competency_context,
    _coverage_summary_text,
    _interview_knowledge_trace_metadata,
    logger,
)
from .interview_prompting import InterviewPromptComposer
from .questioning import extract_single_question as _extract_single_question
from .questioning import follow_up_hints_from_bank as _follow_up_hints_from_bank
from .questioning import opening_similar_to_any as _opening_similar_to_any
from .questioning import pick_non_colliding_follow_up as _pick_non_colliding_follow_up
from .questioning import reply_recent_dialogue_excerpt as _reply_recent_dialogue_excerpt
from .scoring import score_answer_evaluation_with_llm
from .state import InterviewSessionState, update_competency_states_from_answer
from .types import (
    InterviewAnswerEvaluation,
    InterviewFinalReflection,
    InterviewQuestionGeneration,
)


class AnsweringMixin:
    def _create_reply_engine(self) -> NarrativeEngine:
        from ...config import get_settings

        settings = get_settings()
        timeout = min(settings.llm_timeout_seconds, 10.0)
        return NarrativeEngine(timeout_override=timeout, retries_override=0)

    def apply_answer_result(
        self, context: InterviewContext, state: InterviewSessionState, evaluation: InterviewAnswerEvaluation
    ) -> None:
        if state.execution_plan:
            from .execution_plan import apply_answer_to_plan

            apply_answer_to_plan(state, evaluation)
        else:
            update_competency_states_from_answer(state, evaluation)
        self.save_state(context, state)

    def score_answer(
        self, context: InterviewContext, *, engine: NarrativeEngine
    ) -> InterviewAnswerEvaluation:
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
        rg_state = graph.invoke(
            {
                "history": context.history,
                "trace": [],
                "target_role": context.target_role,
                "resume_text": context.resume_text,
                "use_llm": True,
            }
        )
        reflection = rg_state["reflection"]
        graph_trace = rg_state.get("trace") or []
        reflection_step = (
            graph_trace[-1]
            if graph_trace
            else TraceStep(
                step="reflexion.review",
                status="completed",
                summary="复盘本轮回答质量，识别薄弱点并生成改进方向。",
                toolCalls=[],
                warnings=[],
            )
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
            topic_for_bank = (
                re.sub(r"\s+", " ", (answer or "").replace("\n", " ")).strip().lower()[:120] or None
            )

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
                "sampleQuestions": [
                    str(item.get("question") or "")[:120] for item in q_items[:3] if isinstance(item, dict)
                ],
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
                + (
                    "（本方向仍需继续追问一次，请不要跳到其他计划方向）"
                    if plan_step.status == "active" and plan_step.attempts > 0
                    else ""
                )
                + (
                    "（上一答较弱，请换一种更具体、更引导式的问题继续考察同一方向）"
                    if plan_step.status == "retrying"
                    else ""
                )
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
                sys_next_base
                + "若你即将输出的句子与「已出现过」列表中任一句高度相似，必须改为完全不同的切入点。"
                if attempt == 1
                else sys_next_base
            )
            forbid = ""
            if attempt == 1 and prior_questions:
                forbid = "\n\n【已出现过的追问，禁止重复或仅换说法复述】\n" + "\n".join(
                    f"- {(q or '')[:240]}" for q in prior_questions[-8:]
                )
            rr = render_result(
                engine,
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
