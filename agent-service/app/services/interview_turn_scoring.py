from __future__ import annotations

from typing import Any

from ..backend_store import get_backend_store
from ..llm import NarrativeEngine
from ..workflows.interview.execution_plan import InterviewExecutionPlan
from ..workflows.interview.interview_plan import build_default_plan_spec
from ..workflows.interview.scoring import (
    score_answer_evaluation_with_llm,
    score_answer_heuristic,
)
from ..workflows.interview.state import InterviewSessionState, _restore_plan_spec
from .interview_state import (
    _parse_json_obj,
    _target_role,
    _target_rounds,
    _turn_lock,
    _update_meta,
    logger,
)


def _last_question_before(turns: list[dict[str, Any]], candidate_index: int) -> str:
    for i in range(candidate_index - 1, -1, -1):
        t = turns[i]
        if t.get("speaker") == "agent" and t.get("score") is None and str(t.get("content") or "").strip():
            return str(t["content"])
    return "当前面试题"


def _build_turn_scoring_state(
    row: Any, istate: dict[str, Any], question: str, answer: str
) -> InterviewSessionState:
    plan_spec = _restore_plan_spec({"plan_spec": istate.get("plan_spec")}) or build_default_plan_spec(
        str(istate.get("plan_spec", {}).get("interview_type") or "simple")
        if isinstance(istate.get("plan_spec"), dict)
        else "simple",
        _target_role(row),
        _target_rounds(row),
    )
    ep_dict = istate.get("execution_plan") if isinstance(istate.get("execution_plan"), dict) else None
    execution_plan = InterviewExecutionPlan.from_dict(ep_dict) if ep_dict else None
    q_ctx = (istate.get("question_context_map") or {}).get(question) or {}
    step_index = q_ctx.get("step_index")
    if (
        execution_plan is not None
        and isinstance(step_index, int)
        and 0 <= step_index < len(execution_plan.steps)
    ):
        execution_plan.current_step_index = step_index
        comp_id = execution_plan.steps[step_index].competency_id
    else:
        comp_id = (
            q_ctx.get("competency_id") or q_ctx.get("competencyId") or istate.get("current_competency_id")
        )
    comp_name = q_ctx.get("competency")
    comp_ids = {c.id: c.name for c in plan_spec.competencies}
    if q_ctx.get("competency_id") in comp_ids:
        comp_id = str(q_ctx["competency_id"])
    if comp_name in comp_ids.values():
        comp_id = next(c.id for c in plan_spec.competencies if c.name == comp_name)
    return InterviewSessionState(
        phase="scoring",
        plan_spec=plan_spec,
        competency_states=[],
        current_competency_id=comp_id,
        latest_answer=answer,
        asked_questions=list(istate.get("asked_questions") or []),
        answered_rounds=int(istate.get("answered_rounds") or 0),
        target_rounds=_target_rounds(row, {"interview_state": istate}),
        current_question=question,
        resume_text=row["resume_text"],
        execution_plan=execution_plan,
    )


def _compute_turn_eval(
    session_id: int, cand_idx: int, question: str, answer: str, *, require_in_progress: bool
) -> dict[str, Any] | None:
    store = get_backend_store()
    with _turn_lock(session_id, cand_idx):
        row = store.get_interview_session(session_id)
        if row is None:
            return None
        if require_in_progress and row["status"] != "in_progress":
            return None
        meta = _parse_json_obj(row["metadata_json"])
        istate = meta.get("interview_state") or {}
        cached = (istate.get("turn_evaluations") or {}).get(str(cand_idx))
        if isinstance(cached, dict):
            return cached

        turns_now = store.get_interview_turns(session_id)
        if 0 <= cand_idx < len(turns_now) and turns_now[cand_idx].get("speaker") == "candidate":
            if turns_now[cand_idx].get("content") != answer:
                return None
        state = _build_turn_scoring_state(row, istate, question, answer)
        try:
            engine = NarrativeEngine(timeout_override=12.0, retries_override=0)
            ev = score_answer_evaluation_with_llm(
                engine, answer, _target_role(row), row["resume_text"], state=state
            )
            entry = {
                "score": int(ev.score),
                "feedback": ev.feedback or "",
                "evaluation": {
                    "covered": ev.covered,
                    "missingPoints": list(ev.missing_points or []),
                    "evidenceSummary": ev.evidence_summary,
                    "nextProbe": ev.next_probe,
                },
            }
        except Exception as exc:
            logger.warning(
                "interview.background_score_failed session=%s turn=%s error=%s", session_id, cand_idx, exc
            )
            score, feedback = score_answer_heuristic(answer, state=state)
            entry = {
                "score": score,
                "feedback": feedback,
                "evaluation": {
                    "covered": score >= 70,
                    "missingPoints": [],
                    "evidenceSummary": answer[:120],
                    "nextProbe": None,
                },
            }

        def _mut(m: dict[str, Any]) -> None:
            st = m.setdefault("interview_state", {})
            te = st.setdefault("turn_evaluations", {})
            te[str(cand_idx)] = entry

        _update_meta(session_id, _mut)
        return entry


def _background_score_safe(session_id: int, cand_idx: int, question: str, answer: str) -> None:
    try:
        _compute_turn_eval(session_id, cand_idx, question, answer, require_in_progress=True)
    except Exception as exc:
        logger.warning("interview.background_task_error session=%s error=%s", session_id, exc)
