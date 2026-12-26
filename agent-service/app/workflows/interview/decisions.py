from __future__ import annotations

import json

from ...agent.control import parse_control_json, parse_json_object
from ...llm import render_result
from ...tools import SEARCH_INTERVIEW_QUESTIONS_TOOL
from .agent_support import (
    SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
    InterviewContext,
    _current_competency_state,
    _minimum_required_rounds,
)
from .interview_prompting import InterviewPromptComposer
from .state import InterviewSessionState, compute_competency_coverage
from .types import InterviewAgentDecision, InterviewStepDecision, InterviewToolDecision


class DecisionsMixin:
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
        rr = render_result(
            self.engine,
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
                        reason=str(
                            item.get("reason") or reason or "LLM selected question-bank retrieval"
                        ).strip(),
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
            if name == SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME and self.registry.has(
                SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME
            ):
                try:
                    top_k = int(arguments.get("top_k", 3))
                except (TypeError, ValueError):
                    top_k = 3
                focus_raw = arguments.get("focus") or []
                focus = (
                    [str(x).strip() for x in focus_raw if str(x).strip()]
                    if isinstance(focus_raw, list)
                    else []
                )
                tool_calls.append(
                    InterviewToolDecision(
                        name=SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME,
                        reason=str(
                            item.get("reason") or reason or "LLM selected interview knowledge retrieval"
                        ).strip(),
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
        rr = render_result(
            self.engine,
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
                    step = (
                        plan.steps[plan.current_step_index]
                        if plan.current_step_index < len(plan.steps)
                        else None
                    )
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
