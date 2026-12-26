from __future__ import annotations

from dataclasses import dataclass, field

from ...models import InterviewTurn
from .execution_plan import (
    InterviewExecutionPlan, InterviewPlanStep,
    apply_answer_to_plan,
    build_execution_plan_with_llm_fallback,
    current_plan_step,
)
from .interview_plan import (
    InterviewCompetencySpec,
    InterviewCompetencyState,
    InterviewPlanSpec,
    InterviewPromptProfile,
    build_custom_plan_spec,
    build_default_plan_spec,
)
from .types import InterviewAnswerEvaluation


@dataclass
class InterviewSessionState:
    """Runtime state for one interview session -- the agent's internal decision layer.

    Built by ``from_context()``.  Combines the interview plan (what to assess),
    competency progress (how each area is going), and current conversation state.
    """

    phase: str
    plan_spec: InterviewPlanSpec
    competency_states: list[InterviewCompetencyState] = field(default_factory=list)
    current_competency_id: str | None = None
    latest_answer: str = ""
    asked_questions: list[str] = field(default_factory=list)
    answered_rounds: int = 0
    target_rounds: int = 7
    current_question: str | None = None
    avoid_openings: list[str] = field(default_factory=list)
    resume_text: str | None = None
    execution_plan: InterviewExecutionPlan | None = None

    @classmethod
    def from_context(cls, context, persisted_state: dict | None = None) -> InterviewSessionState:
        answered_rounds = context.answered_rounds
        plan_rounds = context.plan_rounds

        if answered_rounds == 0:
            phase = "opening"
        elif context.current_question and context.answer:
            phase = "scoring"
        else:
            phase = "probing"

        persisted_state = persisted_state or {}
        plan_spec = _restore_plan_spec(persisted_state) or _build_plan_spec(context, plan_rounds)
        _apply_custom_instructions(plan_spec, context)
        asked_questions = _extract_asked_questions(context.history)
        competency_states = _init_competency_states(plan_spec, context.history)
        merged = _merge_persisted_state(plan_spec, competency_states, persisted_state)
        competency_states, current_id = merged

        execution_plan = _restore_or_build_execution_plan(persisted_state, plan_spec)

        if execution_plan is not None and current_id is None:
            step = current_plan_step_from_dict(execution_plan)
            if step is not None:
                current_id = step.competency_id

        return cls(
            phase=phase,
            plan_spec=plan_spec,
            competency_states=competency_states,
            current_competency_id=current_id or (competency_states[0].spec_id if competency_states else None),
            latest_answer=context.answer,
            asked_questions=asked_questions,
            answered_rounds=answered_rounds,
            target_rounds=plan_rounds,
            current_question=context.current_question,
            avoid_openings=list(context.avoid_openings),
            resume_text=context.resume_text,
            execution_plan=execution_plan,
        )


def _extract_asked_questions(history: list[InterviewTurn]) -> list[str]:
    out: list[str] = []
    for turn in history:
        if turn.speaker != "agent":
            continue
        if turn.score is not None:
            continue
        content = (turn.content or "").strip()
        if len(content) >= 10:
            out.append(content)
    return out


def _init_competency_states(
    plan_spec: InterviewPlanSpec,
    history: list[InterviewTurn],
) -> list[InterviewCompetencyState]:
    states = [
        InterviewCompetencyState(spec_id=c.id)
        for c in plan_spec.competencies
    ]
    if not states:
        return states

    questions = _extract_asked_questions(history)
    if questions:
        states[0].status = "probing"
        states[0].last_question = questions[0]
        states[0].attempts = 1

    return states


def _merge_persisted_state(
    plan_spec: InterviewPlanSpec,
    competency_states: list[InterviewCompetencyState],
    persisted_state: dict,
) -> tuple[list[InterviewCompetencyState], str | None]:
    if not persisted_state:
        return competency_states, None

    saved_states = persisted_state.get("competency_states") or []
    if not saved_states:
        return competency_states, persisted_state.get("current_competency_id")

    saved_by_id = {cs["spec_id"]: cs for cs in saved_states if "spec_id" in cs}
    for cs in competency_states:
        if cs.spec_id in saved_by_id:
            saved = saved_by_id[cs.spec_id]
            cs.status = saved.get("status", cs.status)
            cs.score = saved.get("score")
            cs.attempts = max(cs.attempts, saved.get("attempts", 0))
            cs.last_question = saved.get("last_question") or cs.last_question
            if saved.get("evidence"):
                cs.evidence = list(saved["evidence"])

    return competency_states, persisted_state.get("current_competency_id")


def _apply_custom_instructions(plan_spec: InterviewPlanSpec, context) -> None:
    focus = getattr(context, "focus_instructions", None)
    avoid = getattr(context, "avoid_instructions", None)
    custom = getattr(context, "custom_instructions", None)
    if not any([focus, avoid, custom]):
        return
    if plan_spec.prompt_profile is None:
        plan_spec.prompt_profile = InterviewPromptProfile(
            id="pp_custom", name="自定义", source="user",
        )
    if focus:
        plan_spec.prompt_profile.focus_instructions = list(focus)
    if avoid:
        plan_spec.prompt_profile.avoid_instructions = list(avoid)
    if custom:
        plan_spec.prompt_profile.custom_instructions = custom


def _build_plan_spec(context, plan_rounds: int) -> InterviewPlanSpec:
    interview_type = getattr(context, "interview_type", "simple") or "simple"
    competencies = getattr(context, "competencies", None)
    if interview_type == "custom" and competencies:
        return build_custom_plan_spec(
            target_role=context.target_role,
            target_rounds=plan_rounds,
            competencies=competencies,
        )
    return build_default_plan_spec(
        interview_type=interview_type,
        target_role=context.target_role,
        target_rounds=plan_rounds,
    )


def _restore_plan_spec(persisted_state: dict) -> InterviewPlanSpec | None:
    raw = persisted_state.get("plan_spec") if persisted_state else None
    if not isinstance(raw, dict):
        execution_plan = persisted_state.get("execution_plan") if persisted_state else None
        if isinstance(execution_plan, dict) and execution_plan.get("interview_type"):
            return None
        return None

    competencies: list[InterviewCompetencySpec] = []
    for c in raw.get("competencies") or []:
        if not isinstance(c, dict):
            continue
        competencies.append(InterviewCompetencySpec(
            id=str(c.get("id") or c.get("name") or "competency"),
            name=str(c.get("name") or c.get("id") or "能力点"),
            category=str(c.get("category") or "technical"),
            description=c.get("description"),
            source=str(c.get("source") or "persisted"),
            weight=float(c.get("weight", 1.0)),
            required=bool(c.get("required", True)),
            question_style=str(c.get("question_style") or c.get("questionStyle") or "mixed"),
            rubric=list(c.get("rubric") or []),
            probe_hints=list(c.get("probe_hints") or c.get("probeHints") or []),
        ))

    profile_raw = raw.get("prompt_profile")
    profile = None
    if isinstance(profile_raw, dict):
        profile = InterviewPromptProfile(
            id=str(profile_raw.get("id") or "pp_persisted"),
            name=str(profile_raw.get("name") or "持久化面试"),
            source=str(profile_raw.get("source") or "persisted"),
            tone=str(profile_raw.get("tone") or "专业友善"),
            question_style=str(profile_raw.get("question_style") or profile_raw.get("questionStyle") or "mixed"),
            focus_instructions=list(profile_raw.get("focus_instructions") or profile_raw.get("focusInstructions") or []),
            avoid_instructions=list(profile_raw.get("avoid_instructions") or profile_raw.get("avoidInstructions") or []),
            scoring_instructions=list(profile_raw.get("scoring_instructions") or profile_raw.get("scoringInstructions") or []),
            reflection_instructions=list(profile_raw.get("reflection_instructions") or profile_raw.get("reflectionInstructions") or []),
            custom_instructions=profile_raw.get("custom_instructions") or profile_raw.get("customInstructions"),
        )

    return InterviewPlanSpec(
        id=str(raw.get("id") or "plan"),
        title=str(raw.get("title") or "面试计划"),
        interview_type=str(raw.get("interview_type") or raw.get("interviewType") or "simple"),
        target_role=raw.get("target_role") or raw.get("targetRole"),
        target_rounds=int(raw.get("target_rounds") or raw.get("targetRounds") or 7),
        competencies=competencies,
        prompt_profile=profile,
        user_instructions=raw.get("user_instructions") or raw.get("userInstructions"),
        source=str(raw.get("source") or "persisted"),
    )


def update_competency_states_from_answer(
    state: InterviewSessionState,
    evaluation: InterviewAnswerEvaluation,
) -> None:
    """Mutate *state.competency_states* based on the latest scored answer.

    Reads *state.current_competency_id* to find the target competency,
    updates its score, evidence, attempts and status.
    """
    current_id = state.current_competency_id
    if not current_id:
        return
    for cs in state.competency_states:
        if cs.spec_id != current_id:
            continue
        cs.score = evaluation.score
        cs.evidence.append(state.latest_answer[:200])
        cs.attempts += 1
        cs.status = "weak" if evaluation.score < 70 else "covered"
        advance_current_competency(state)
        return


def advance_current_competency(state: InterviewSessionState) -> None:
    """Advance *state.current_competency_id* when the current one is sufficiently covered.

    Rules:
    - If the current competency is ``"covered"``, switch to the next
      ``"uncovered"`` or ``"weak"`` required competency.
    - If it is ``"weak"`` and has been attempted < 2 times, stay (allow one
      more probe).
    - If none remain, keep the current one (let coverage / budget end the
      session).
    """
    current_id = state.current_competency_id
    if not current_id:
        return

    current_cs = next((cs for cs in state.competency_states if cs.spec_id == current_id), None)
    if current_cs is None:
        return

    if current_cs.status == "weak" and current_cs.attempts < 2:
        return

    if current_cs.status not in ("covered", "weak"):
        return

    required_ids = {c.id for c in state.plan_spec.competencies if c.required}
    for cs in state.competency_states:
        if cs.spec_id not in required_ids:
            continue
        if cs.status in ("uncovered",) or (cs.status == "weak" and cs.attempts < 2):
            state.current_competency_id = cs.spec_id
            return


def compute_competency_coverage(state: InterviewSessionState) -> float:
    """Return the weighted fraction of required competencies covered.

    Weights: covered=1.0, probing=0.5, weak=0.0, uncovered=0.0.
    """
    required = [c.id for c in state.plan_spec.competencies if c.required]
    if not required:
        return 1.0

    def _weight(cs: InterviewCompetencyState) -> float:
        if cs.status == "covered":
            return 1.0
        if cs.status == "probing":
            return 0.5
        return 0.0

    total = sum(
        _weight(cs)
        for cs in state.competency_states
        if cs.spec_id in required
    )
    return total / len(required)


def _restore_or_build_execution_plan(persisted_state: dict, plan_spec: InterviewPlanSpec) -> InterviewExecutionPlan | None:
    if "execution_plan" in persisted_state and persisted_state["execution_plan"]:
        try:
            return InterviewExecutionPlan.from_dict(persisted_state["execution_plan"])
        except Exception:
            pass
    return build_execution_plan_with_llm_fallback(plan_spec)


def current_plan_step_from_dict(plan: InterviewExecutionPlan) -> InterviewPlanStep | None:
    if 0 <= plan.current_step_index < len(plan.steps):
        return plan.steps[plan.current_step_index]
    return None
