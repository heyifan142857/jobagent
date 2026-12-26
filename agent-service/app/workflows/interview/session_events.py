from __future__ import annotations

from collections.abc import Iterator

from ...llm import NarrativeEngine
from ...models import InterviewRequest, InterviewResponse, InterviewTurn, TraceStep
from .agent_support import (
    SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
    _interview_memory_trace_step,
    _type_trace_metadata,
    logger,
)


class SessionEventsMixin:
    def iter_start_events(
        self, request: InterviewRequest
    ) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        from dataclasses import asdict

        from ...agent.tracing import completed_step, fallback_step, running_step
        from ...config import get_settings
        from ...tools import (
            PARSE_RESUME_TOOL,
            SEARCH_INTERVIEW_EXPERIENCES_TOOL,
            SEARCH_INTERVIEW_QUESTIONS_TOOL,
        )
        from .execution_plan import (
            append_question_to_current_step,
            current_plan_step,
            execution_plan_summary,
        )

        if request.candidate is None:
            raise ValueError("Interview start requires candidate information")

        context = self.build_context(request)
        plan_rounds = context.plan_rounds
        target_role = context.target_role
        company_name = context.company_name

        start_state = self.build_state(context)
        current_step = current_plan_step(start_state)
        plan_summary_text = (
            execution_plan_summary(start_state.execution_plan) if start_state.execution_plan else ""
        )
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

        yield (
            "trace",
            running_step(
                "interview.parse_resume",
                "正在读取简历内容，整理项目、实习和技能重点。",
                tool_calls=[PARSE_RESUME_TOOL.name],
            ),
        )
        resume_analysis = self.analyze_resume(context, tool_plan=tool_plan)
        parse_step = completed_step(
            "interview.parse_resume",
            "先读取简历，提取项目、实习和技能重点，作为本轮面试问题上下文。",
            tool_calls=[PARSE_RESUME_TOOL.name],
        )
        yield "trace", parse_step

        yield (
            "trace",
            running_step(
                "interview.bank_search",
                "正在检索面经、高频面试题与面试知识库素材。",
                tool_calls=[
                    SEARCH_INTERVIEW_EXPERIENCES_TOOL.name,
                    SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                    *(
                        [SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME]
                        if any(d.name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME for d in tool_plan)
                        else []
                    ),
                ],
            ),
        )
        bank_search = self.search_start_bank(context, tool_plan=tool_plan)
        bank_step = completed_step(
            "interview.bank_search",
            f"检索完成：面经 {len(bank_search.exp_items)} 条，题库 {len(bank_search.q_items)} 题，知识库 {len(bank_search.knowledge_items or [])} 条片段。",
            tool_calls=[
                SEARCH_INTERVIEW_EXPERIENCES_TOOL.name,
                SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
                *(
                    [SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME]
                    if any(d.name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME for d in tool_plan)
                    else []
                ),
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
        yield (
            "result",
            InterviewResponse(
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
            ),
        )

    def iter_reply_events(
        self, request: InterviewRequest
    ) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        from dataclasses import asdict

        from ...agent.tracing import completed_step, fallback_step, running_step
        from ...tools import pick_interview_questions
        from .execution_plan import (
            append_question_to_current_step,
            current_plan_step,
            execution_plan_summary,
        )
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
        prior_scores = [
            turn.score for turn in context.history if turn.speaker == "agent" and turn.score is not None
        ]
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
        scored_turns = [
            InterviewTurn(
                speaker="agent",
                content=feedback,
                score=answer_score,
                feedback=None,
                evaluation=evaluation_payload,
            )
        ]

        decision = self.decide_step(context, state=state)
        next_step = decision.step_decision
        dec_state = decision.state
        dec_target = (
            dec_state.target_rounds if hasattr(dec_state, "target_rounds") else reply_target_rounds(request)
        )
        bank_n = max(dec_target + 4, 12)
        questions = pick_interview_questions(target_role, count=bank_n)

        if next_step is None or next_step.action == "finish":
            yield "trace", running_step("reflexion.review", "正在整理本轮面试复盘建议。")
            final_reflection = self.generate_final_reflection(context)
            reflection = final_reflection.reflection
            reflection_step = final_reflection.trace_step
            reflection_step.metadata.update(
                {
                    "finishReason": (next_step.reason if next_step else "completed"),
                    "totalRounds": state.answered_rounds,
                    "coverage": compute_competency_coverage(state),
                }
            )
            yield "trace", reflection_step
            yield (
                "result",
                InterviewResponse(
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
                ),
            )
            return

        active_state = dec_state or state
        base_plan_summary = (request.base_plan_summary or "").strip()
        rnd = dec_state.answered_rounds if hasattr(dec_state, "answered_rounds") else 0
        ephemeral_plan_summary = f"第 {rnd} 轮 · 继续提问"
        plan_display = (
            execution_plan_summary(active_state.execution_plan)
            if active_state.execution_plan
            else (
                f"{base_plan_summary} · {ephemeral_plan_summary}"
                if base_plan_summary
                else ephemeral_plan_summary
            )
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
                "currentPlanStep": current_plan_step(active_state).to_dict()
                if current_plan_step(active_state)
                else None,
                "effectiveUseInterviewMemory": bool(getattr(context, "use_interview_memory", False)),
                "interviewWeakPoints": [
                    item["label"]
                    for item in (
                        (getattr(context, "memory_profile_used", None) or {}).get("interviewWeakPointItems")
                        or []
                    )
                    if item.get("status") in {"active", "improving"}
                ][:8],
                **_type_trace_metadata(active_state),
                **generated_question.tool_metadata,
            },
        )
        yield "trace", next_question_step
        yield (
            "result",
            InterviewResponse(
                status="in_progress",
                planSummary=plan_display,
                nextQuestion=next_question,
                overallScore=overall_score,
                turns=scored_turns,
                reflection=None,
                trace=[evaluate_step, next_question_step],
                warnings=[],
                executionPlan=active_state.execution_plan.to_dict() if active_state.execution_plan else None,
                currentPlanStep=current_plan_step(active_state).to_dict()
                if current_plan_step(active_state)
                else None,
                planSpec=asdict(active_state.plan_spec),
            ),
        )
