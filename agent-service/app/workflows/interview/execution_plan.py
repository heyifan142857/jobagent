from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from .interview_plan import InterviewPlanSpec


PlanStepStatus = Literal["pending", "active", "completed", "retrying", "skipped"]
MAX_INTERVIEW_ROUNDS = 20


def _clamp_direction_attempts(min_attempts: int, max_attempts: int | None = None) -> tuple[int, int]:
    minimum = max(1, min(3, int(min_attempts or 1)))
    if max_attempts is None:
        maximum = minimum + 1
    else:
        maximum = int(max_attempts or minimum)
    maximum = max(minimum, min(3, maximum))
    return minimum, maximum


@dataclass
class InterviewPlanStep:
    index: int
    competency_id: str
    objective: str
    depth: int = 1
    min_attempts: int = 1
    max_attempts: int = 3
    optional: bool = False
    status: PlanStepStatus = "pending"
    attempts: int = 0
    last_score: int | None = None
    evidence: list[str] = field(default_factory=list)
    missing_points: list[str] = field(default_factory=list)
    next_probe: str | None = None
    questions: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "competency_id": self.competency_id,
            "objective": self.objective,
            "depth": self.depth,
            "min_attempts": self.min_attempts,
            "max_attempts": self.max_attempts,
            "optional": self.optional,
            "status": self.status,
            "attempts": self.attempts,
            "last_score": self.last_score,
            "evidence": list(self.evidence),
            "missing_points": list(self.missing_points),
            "next_probe": self.next_probe,
            "questions": [dict(q) for q in self.questions if isinstance(q, dict)],
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict) -> InterviewPlanStep:
        min_attempts_raw = int(data.get("min_attempts", data.get("minAttempts", 1)))
        max_attempts_raw = int(data.get("max_attempts", data.get("maxAttempts", max(2, min_attempts_raw + 1))))
        min_attempts, max_attempts = _clamp_direction_attempts(min_attempts_raw, max_attempts_raw)
        questions = data.get("questions") or []
        if not isinstance(questions, list):
            questions = []
        return cls(
            index=int(data.get("index", 0)),
            competency_id=str(data.get("competency_id", "")),
            objective=str(data.get("objective", "")),
            depth=int(data.get("depth", 1)),
            min_attempts=min_attempts,
            max_attempts=max_attempts,
            optional=bool(data.get("optional", False)),
            status=data.get("status", "pending"),
            attempts=int(data.get("attempts", 0)),
            last_score=data.get("last_score") if data.get("last_score") is not None else None,
            evidence=list(data.get("evidence", [])),
            missing_points=list(data.get("missing_points") or data.get("missingPoints") or []),
            next_probe=data.get("next_probe") or data.get("nextProbe"),
            questions=[dict(q) for q in questions if isinstance(q, dict)],
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class InterviewExecutionPlan:
    interview_type: str
    target_rounds: int
    steps: list[InterviewPlanStep] = field(default_factory=list)
    current_step_index: int = 0

    def to_dict(self) -> dict:
        return {
            "interview_type": self.interview_type,
            "target_rounds": self.target_rounds,
            "steps": [s.to_dict() for s in self.steps],
            "current_step_index": self.current_step_index,
        }

    @classmethod
    def from_dict(cls, data: dict) -> InterviewExecutionPlan:
        steps_data = data.get("steps", [])
        if isinstance(steps_data, list):
            steps = [InterviewPlanStep.from_dict(s) for s in steps_data]
        else:
            steps = []
        return cls(
            interview_type=str(data.get("interview_type", "simple")),
            target_rounds=int(data.get("target_rounds", 7)),
            steps=steps,
            current_step_index=int(data.get("current_step_index", 0)),
        )


def execution_plan_summary(plan: InterviewExecutionPlan) -> str:
    parts = [f"本轮共 {plan.target_rounds} 轮"]
    for s in plan.steps:
        parts.append(f"{s.index + 1}. {s.objective}")
    return "；".join(parts)


def _step_objective(competency, depth: int, total_depth: int, interview_type: str = "simple") -> str:
    from .interview_plan import get_strategy

    name = competency.name
    rubric = [r for r in (competency.rubric or []) if r.strip()]
    hints = [h for h in (competency.probe_hints or []) if h.strip()]
    strategy = get_strategy(interview_type)
    type_objectives = strategy.depth_objectives

    if depth == 1:
        if rubric:
            return f"{name} — {rubric[0]}"
        if type_objectives:
            return f"{name} — {type_objectives[0]}"
        return f"{name} — 结合经历建立考察切入点"
    if depth < total_depth:
        if len(rubric) > 1:
            return f"{name} — {rubric[min(depth - 1, len(rubric) - 1)]}"
        if hints:
            return f"{name} — {hints[min(depth - 2, len(hints) - 1)][:40]}"
        if type_objectives:
            return f"{name} — {type_objectives[min(depth - 1, len(type_objectives) - 1)]}"
        return f"{name} — 深入追问证据链 ({depth})"
    if hints:
        return f"{name} — {hints[-1][:40]}"
    if len(rubric) > 1:
        return f"{name} — {rubric[-1]}"
    if type_objectives:
        return f"{name} — {type_objectives[min(depth - 1, len(type_objectives) - 1)]}"
    return f"{name} — 综合评估与复盘"


def _type_phase_label(interview_type: str, depth: int) -> str:
    from .interview_plan import get_strategy

    strategy = get_strategy(interview_type)
    flow = strategy.step_flow
    if flow and depth <= len(flow):
        return flow[depth - 1]
    return f"方向 {depth}"


def _build_step_metadata(competency, depth: int, plan_spec) -> dict[str, Any]:
    from .interview_plan import get_strategy

    strategy = get_strategy(plan_spec.interview_type)
    return {
        "interviewType": plan_spec.interview_type,
        "typePhase": _type_phase_label(plan_spec.interview_type, depth),
        "questionConstraints": list(strategy.question_constraints),
        "scoringFocus": list(strategy.scoring_focus),
        "forbidden": list(strategy.forbidden),
        "coveredCriteria": strategy.covered_criteria,
    }


def build_execution_plan(plan_spec) -> InterviewExecutionPlan:
    required = [c for c in plan_spec.competencies if c.required]
    if not required:
        required = list(plan_spec.competencies)
    if not required:
        from .interview_plan import InterviewCompetencySpec

        required = [
            InterviewCompetencySpec(
                id="custom.general",
                name="自定义综合考察",
                category="custom",
                description="根据用户自定义要求进行综合追问",
                required=True,
                question_style="custom",
                rubric=["目标贴合", "证据具体", "结果可验证"],
            )
        ]

    target = max(1, min(MAX_INTERVIEW_ROUNDS, plan_spec.target_rounds))
    step_count = max(target, len(required))

    competency_round_counts: dict[str, int] = {}
    for i in range(step_count):
        comp = required[i % len(required)]
        competency_round_counts[comp.id] = competency_round_counts.get(comp.id, 0) + 1

    depth_tracker: dict[str, int] = {}
    steps: list[InterviewPlanStep] = []
    for i in range(step_count):
        comp = required[i % len(required)]
        depth_tracker[comp.id] = depth_tracker.get(comp.id, 0) + 1
        depth = depth_tracker[comp.id]
        total = competency_round_counts[comp.id]
        objective = _step_objective(comp, depth, total, plan_spec.interview_type)
        min_attempts = 2 if depth == 1 and total > 1 else 1
        min_attempts, max_attempts = _clamp_direction_attempts(min_attempts)
        steps.append(InterviewPlanStep(
            index=i,
            competency_id=comp.id,
            objective=objective,
            depth=depth,
            min_attempts=min_attempts,
            max_attempts=max_attempts,
            metadata=_build_step_metadata(comp, depth, plan_spec),
        ))

    if steps:
        steps[0].status = "active"

    return InterviewExecutionPlan(
        interview_type=plan_spec.interview_type,
        target_rounds=target,
        steps=steps,
        current_step_index=0,
    )


# ── plan progression helpers ──────────────────────────────────────────────


def current_plan_step(state) -> InterviewPlanStep | None:
    plan = state.execution_plan
    if plan is None:
        return None
    if 0 <= plan.current_step_index < len(plan.steps):
        return plan.steps[plan.current_step_index]
    return None


def plan_completed(state) -> bool:
    plan = state.execution_plan
    if plan is None:
        return True
    return all(s.status in ("completed", "skipped") or s.optional for s in plan.steps)


def advance_plan_step(state) -> None:
    plan = state.execution_plan
    if plan is None:
        return
    plan.current_step_index += 1
    if plan.current_step_index < len(plan.steps):
        next_step = plan.steps[plan.current_step_index]
        if next_step.status == "pending":
            next_step.status = "active"
        state.current_competency_id = next_step.competency_id


def append_question_to_current_step(
    state,
    question: str,
    *,
    kind: str = "follow_up",
    source: str | None = None,
) -> None:
    step = current_plan_step(state)
    if step is None:
        return
    text = (question or "").strip()
    if not text:
        return
    step.questions.append({
        "kind": kind,
        "question": text,
        "source": source or "interview_agent",
        "status": "asked",
    })


def apply_answer_to_plan(state, evaluation) -> None:
    step = current_plan_step(state)
    if step is None:
        return

    step.attempts += 1
    step.last_score = evaluation.score
    step.evidence.append((evaluation.evidence_summary or state.latest_answer)[:200])
    step.missing_points = list(evaluation.missing_points or [])
    step.next_probe = evaluation.next_probe

    covered = evaluation.covered if evaluation.covered is not None else evaluation.score >= 70
    min_attempts, max_attempts = _clamp_direction_attempts(step.min_attempts, step.max_attempts)
    step.min_attempts = min_attempts
    step.max_attempts = max_attempts

    if covered and step.attempts < step.min_attempts:
        step.status = "active"
    elif covered:
        step.status = "completed"
        advance_plan_step(state)
    elif step.attempts < step.max_attempts:
        step.status = "retrying"
    else:
        step.status = "completed"
        advance_plan_step(state)

    sync_competency_states_from_plan(state)

    maybe_replan_after_answer(state, evaluation, answered_step=step)


def sync_competency_states_from_plan(state) -> None:
    plan = state.execution_plan
    if plan is None:
        return

    for cs in state.competency_states:
        steps = [s for s in plan.steps if s.competency_id == cs.spec_id and not s.optional]
        if not steps:
            continue
        completed = [s for s in steps if s.status == "completed"]
        retrying = [s for s in steps if s.status == "retrying"]
        if len(completed) == len(steps):
            weak_evidence = [s for s in completed if s.last_score is not None and s.last_score < 70]
            cs.status = "covered" if not weak_evidence else "probing"
            cs.attempts = max(cs.attempts, sum(s.attempts for s in steps))
            cs.score = max((s.last_score for s in steps if s.last_score is not None), default=cs.score)
        elif completed:
            cs.status = "probing"
            cs.attempts = max(cs.attempts, sum(s.attempts for s in steps))
        elif retrying:
            cs.status = "probing"
        # else uncovered


# ── replan hooks ───────────────────────────────────────────────────────────


def normalize_replan_objective(objective: str) -> str:
    """Public alias for display / prompt use (strips replan stacking noise)."""
    return _normalize_replan_objective(objective)


def _normalize_replan_objective(objective: str) -> str:
    text = (objective or "").strip()
    while text.startswith("换个角度："):
        text = text[len("换个角度：") :].strip()
    while text.endswith("基础概念"):
        text = text[: -len("基础概念")].strip()
    if "—" in text:
        text = text.split("—", 1)[0].strip()
    return text


def _step_objective_replan(step: InterviewPlanStep) -> str:
    name = _normalize_replan_objective(step.objective or "")
    if not name:
        return "基础概念"
    if name.endswith("基础概念"):
        return name
    return f"{name}基础概念"


def _replan_insert_basic_step(state, plan, step) -> InterviewExecutionPlan | None:
    if len(plan.steps) >= MAX_INTERVIEW_ROUNDS:
        return None
    if (step.objective or "").startswith("换个角度："):
        return None

    new_steps: list[InterviewPlanStep] = []
    inserted = False
    shift = 0
    for i, s in enumerate(plan.steps):
        if not inserted and i == plan.current_step_index:
            s.status = "completed"
            new_steps.append(s)
            new_steps.append(InterviewPlanStep(
                index=i + 1,
                competency_id=s.competency_id,
                objective=f"换个角度：{_step_objective_replan(s)}",
                depth=0,
                min_attempts=1,
                status="active",
            ))
            inserted = True
            shift += 1
            continue
        if inserted:
            s.index = i + shift
        new_steps.append(s)

    if not inserted:
        return None

    return InterviewExecutionPlan(
        interview_type=plan.interview_type,
        target_rounds=len(new_steps),
        steps=new_steps,
        current_step_index=plan.current_step_index + 1,
    )


def _step_objective_replan(step: InterviewPlanStep) -> str:
    if step.next_probe:
        return _clean_replan_objective(step.next_probe[:60])
    if step.missing_points:
        return _clean_replan_objective(f"围绕{step.missing_points[0][:40]}补充验证")
    name = _clean_replan_objective(step.objective or "")
    name = name.split("—")[0].strip() if "—" in name else name
    return f"{name}基础概念" if name else "补充验证基础概念"


def _clean_replan_objective(value: str) -> str:
    text = str(value or "").strip()
    prefixes = ("换个角度：", "换个角度:", "换个方向：", "换个方向:")
    changed = True
    while changed:
        changed = False
        for prefix in prefixes:
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
                changed = True
    return text


def _replan_skip_covered_optional(plan, state) -> InterviewExecutionPlan | None:
    modified = False
    for s in plan.steps:
        if s.status == "pending" and s.optional:
            cs = next((c for c in state.competency_states if c.spec_id == s.competency_id), None)
            if cs and cs.status == "covered":
                s.status = "skipped"
                modified = True
    if not modified:
        return None
    return plan


def _replan_insert_targeted_step(state, plan, answered_step: InterviewPlanStep, evaluation) -> InterviewExecutionPlan | None:
    if len(plan.steps) >= MAX_INTERVIEW_ROUNDS:
        return None
    if not (evaluation.missing_points or evaluation.next_probe):
        return None
    if evaluation.score >= 82 and evaluation.covered is not False:
        return None
    if answered_step.status != "completed":
        return None

    probe = evaluation.next_probe or (evaluation.missing_points[0] if evaluation.missing_points else "")
    if not probe:
        return None
    insert_at = max(0, min(plan.current_step_index, len(plan.steps)))
    for s in plan.steps:
        if s.index >= insert_at:
            s.index += 1
            if s.status == "active":
                s.status = "pending"

    new_step = InterviewPlanStep(
        index=insert_at,
        competency_id=answered_step.competency_id,
        objective=f"补充验证：{probe[:40]}",
        depth=answered_step.depth + 1,
        min_attempts=1,
        status="active",
        missing_points=list(evaluation.missing_points or []),
        next_probe=evaluation.next_probe,
    )
    plan.steps.insert(insert_at, new_step)
    plan.current_step_index = insert_at
    plan.target_rounds = len(plan.steps)
    state.current_competency_id = new_step.competency_id
    return plan


def maybe_replan_after_answer(state, evaluation, answered_step: InterviewPlanStep | None = None) -> InterviewExecutionPlan | None:
    plan = state.execution_plan
    if plan is None:
        return None
    current = answered_step or current_plan_step(state)
    if current is None:
        return None

    skip_result = _replan_skip_covered_optional(plan, state)
    if skip_result is not None:
        sync_competency_states_from_plan(state)
        return skip_result

    return None


# ── LLM-assisted plan generation ──────────────────────────────────────────


def _llm_plan_prompt(plan_spec) -> str:
    import json
    from .interview_plan import get_strategy

    strategy = get_strategy(plan_spec.interview_type)

    comps = [
        {
            "id": c.id,
            "name": c.name,
            "description": c.description or "",
            "category": c.category,
            "required": c.required,
            "question_style": c.question_style,
            "rubric": list(c.rubric or []),
            "probe_hints": list(c.probe_hints or []),
        }
        for c in plan_spec.competencies
    ]
    profile = plan_spec.prompt_profile
    focus = getattr(profile, "focus_instructions", None) or []
    avoid = getattr(profile, "avoid_instructions", None) or []
    custom = getattr(profile, "custom_instructions", None) or ""
    type_guidance = strategy.llm_plan_guidance
    return (
        "你是一名面试计划专家。根据以下信息生成一个面试执行计划。\n"
        "返回严格 JSON，不要 markdown 标记。\n\n"
        "Schema:\n"
        '{"steps":[{"index":0,"competency_id":"...","objective":"...","depth":1,"min_attempts":1,"max_attempts":3}]}\n\n'
        f"面试类型: {plan_spec.interview_type}\n"
        f"类型策略: {type_guidance}\n"
        f"目标岗位: {plan_spec.target_role or '未指定'}\n"
        f"计划轮数: {max(1, min(MAX_INTERVIEW_ROUNDS, plan_spec.target_rounds))}\n"
        f"重点关注: {json.dumps(focus, ensure_ascii=False)}\n"
        f"避免方向: {json.dumps(avoid, ensure_ascii=False)}\n"
        f"用户自定义指令: {custom or '（无）'}\n"
        f"能力点列表:\n{json.dumps(comps, ensure_ascii=False, indent=2)}\n\n"
        "要求:\n"
        "- 步骤数必须等于 plan target_rounds。\n"
        "- competency_id 必须来自上述能力点列表。\n"
        "- 每个 required 能力点至少出现一次；轮数较多时按重要性递进重复。\n"
        "- objective 用中文写，明确到本轮要问的方向(不超过50字)，不能只是能力点名称。\n"
        "- objective 必须体现面试类型策略；custom 类型必须体现用户自定义指令或自定义能力点原意。\n"
        "- depth 从1开始递增，同一 competency 多次出现时 depth 递增。\n"
        "- min_attempts 表示该计划方向内至少追问几次；重点方向可设为2，普通方向设为1。\n"
        "- optional steps 仅用于低优先级补充方向。\n"
        "只返回 JSON。"
    )


def _parse_llm_plan_steps(raw: str, competency_ids: set) -> list[dict] | None:
    import json
    from ...agent.control import parse_json_object

    parsed = parse_json_object(raw)
    if not parsed:
        return None
    steps = parsed.get("steps")
    if not isinstance(steps, list):
        return None
    return [{k: v for k, v in s.items() if isinstance(s, dict)} for s in steps]


def validate_execution_plan_steps(steps_data: list[dict], plan_spec) -> list[str]:
    errors: list[str] = []
    competency_ids = {c.id for c in plan_spec.competencies}
    required_ids = {c.id for c in plan_spec.competencies if c.required}
    target = max(1, min(MAX_INTERVIEW_ROUNDS, plan_spec.target_rounds))

    if len(steps_data) != target:
        errors.append(f"step count {len(steps_data)} != target {target}")

    seen_required: set = set()
    for i, s in enumerate(steps_data):
        cid = str(s.get("competency_id", ""))
        if cid not in competency_ids:
            errors.append(f"step[{i}].competency_id '{cid}' not in plan competencies")
        if cid in required_ids:
            seen_required.add(cid)
        obj = str(s.get("objective", "")).strip()
        if not obj or len(obj) > 80:
            errors.append(f"step[{i}].objective empty or too long")

    if required_ids and not required_ids.issubset(seen_required):
        missing = required_ids - seen_required
        errors.append(f"required competencies not covered: {missing}")

    return errors


def generate_execution_plan_with_llm(plan_spec, state=None) -> InterviewExecutionPlan | None:
    if state is not None and not hasattr(plan_spec, "competencies") and hasattr(state, "competencies"):
        plan_spec, state = state, plan_spec
    from ...llm import NarrativeEngine, render_result

    engine = NarrativeEngine()
    if getattr(engine, "mode", "heuristic") != "llm":
        return None

    raw = render_result(
        engine,
        system_message="You are an interview planning expert. Output valid JSON only.",
        human_message=_llm_plan_prompt(plan_spec),
        fallback=lambda: "",
    ).text

    if not raw.strip():
        return None

    steps_data = _parse_llm_plan_steps(raw, {c.id for c in plan_spec.competencies})
    if not steps_data:
        return None

    errors = validate_execution_plan_steps(steps_data, plan_spec)
    if errors:
        return None

    steps: list[InterviewPlanStep] = []
    for i, s in enumerate(steps_data):
        min_attempts, max_attempts = _clamp_direction_attempts(
            int(s.get("min_attempts", s.get("minAttempts", 1))),
            int(s.get("max_attempts", s.get("maxAttempts", 0)) or 0) or None,
        )
        comp = next((c for c in plan_spec.competencies if c.id == str(s["competency_id"])), None)
        steps.append(InterviewPlanStep(
            index=i,
            competency_id=str(s["competency_id"]),
            objective=str(s.get("objective", "")),
            depth=int(s.get("depth", 1)),
            min_attempts=min_attempts,
            max_attempts=max_attempts,
            optional=bool(s.get("optional", False)),
            metadata=_build_step_metadata(comp, int(s.get("depth", 1)), plan_spec) if comp else {},
        ))

    if steps:
        steps[0].status = "active"

    return InterviewExecutionPlan(
        interview_type=plan_spec.interview_type,
        target_rounds=len(steps),
        steps=steps,
        current_step_index=0,
    )


def build_execution_plan_with_llm_fallback(plan_spec, state=None) -> InterviewExecutionPlan:
    llm_plan = generate_execution_plan_with_llm(plan_spec, state=state)
    if llm_plan is not None:
        return llm_plan
    return build_execution_plan(plan_spec)
