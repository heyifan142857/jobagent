from __future__ import annotations

import re

from ...tools import (
    PARSE_RESUME_TOOL,
    SEARCH_INTERVIEW_EXPERIENCES_TOOL,
    SEARCH_INTERVIEW_QUESTIONS_TOOL,
)
from .agent_support import SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME, InterviewContext
from .state import InterviewSessionState
from .types import InterviewToolDecision


class ToolPolicyMixin:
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
                should_ground_plan_step = plan_step is not None and (
                    plan_step.status == "retrying"
                    or plan_step.attempts == 0
                    or bool(plan_step.missing_points or plan_step.next_probe)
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
                    decisions.extend(
                        self._interview_knowledge_decisions(context, state, stage="question", topic=topic)
                    )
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
                    decisions.extend(
                        self._interview_knowledge_decisions(context, state, stage="question", topic=topic)
                    )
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
                    decisions.extend(
                        self._interview_knowledge_decisions(context, state, stage="question", topic=topic)
                    )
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
