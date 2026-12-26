from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from ..backend_store import get_backend_store
from ..db import ContextThreadPoolExecutor
from ..models import InterviewTurn
from ..workflows.interview.execution_plan import build_execution_plan
from ..workflows.interview.interview_plan import build_default_plan_spec
from ..workflows.interview.state import _restore_plan_spec
from ..workflows.interview.workflow import interview_target_rounds_from_plan_summary

logger = logging.getLogger(__name__)


_SCORER_EXECUTOR = ContextThreadPoolExecutor(max_workers=6, thread_name_prefix="interview-bg-score")


_AUX_EXECUTOR = ContextThreadPoolExecutor(max_workers=2, thread_name_prefix="interview-aux")


_META_LOCK = threading.Lock()


_LOCKS_GUARD = threading.Lock()


_SESSION_LOCKS: dict[int, threading.Lock] = {}


_TURN_LOCKS: dict[tuple[int, int], threading.Lock] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _session_lock(session_id: int) -> threading.Lock:
    with _LOCKS_GUARD:
        return _SESSION_LOCKS.setdefault(session_id, threading.Lock())


def _turn_lock(session_id: int, turn_index: int) -> threading.Lock:
    with _LOCKS_GUARD:
        return _TURN_LOCKS.setdefault((session_id, turn_index), threading.Lock())


def _parse_json_obj(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _update_meta(session_id: int, mutator) -> None:
    store = get_backend_store()
    with _META_LOCK:
        row = store.get_interview_session(session_id)
        if row is None:
            return
        meta = _parse_json_obj(row["metadata_json"])
        mutator(meta)
        store.update_interview_session_metadata(session_id, meta)


def _target_role(row: Any, meta: dict[str, Any] | None = None) -> str:
    meta = meta if meta is not None else _parse_json_obj(row["metadata_json"])
    istate = meta.get("interview_state") or {}
    plan_spec = istate.get("plan_spec") or {}
    if isinstance(plan_spec, dict) and plan_spec.get("target_role"):
        return str(plan_spec["target_role"])
    cand = _parse_json_obj(row["candidate_json"])
    return str(cand.get("targetRole") or cand.get("target_role") or "目标岗位")


def _target_rounds(row: Any, meta: dict[str, Any] | None = None) -> int:
    meta = meta if meta is not None else _parse_json_obj(row["metadata_json"])
    istate = meta.get("interview_state") or {}
    for candidate in (
        meta.get("targetRounds"),
        (istate.get("plan_spec") or {}).get("target_rounds")
        if isinstance(istate.get("plan_spec"), dict)
        else None,
        (istate.get("execution_plan") or {}).get("target_rounds")
        if isinstance(istate.get("execution_plan"), dict)
        else None,
    ):
        try:
            if candidate is not None and int(candidate) > 0:
                return max(1, min(20, int(candidate)))
        except (TypeError, ValueError):
            continue
    return interview_target_rounds_from_plan_summary(row["plan_summary"] or "")


def _ensure_istate(meta: dict[str, Any], row: Any) -> dict[str, Any]:
    raw = meta.get("interview_state")
    istate: dict[str, Any] = raw if isinstance(raw, dict) else {}
    meta["interview_state"] = istate
    target = _target_rounds(row, meta)
    if not isinstance(istate.get("plan_spec"), dict) or not istate["plan_spec"]:
        spec = build_default_plan_spec(
            str(meta.get("interviewType") or meta.get("interview_type") or "simple"),
            _target_role(row, meta),
            target,
        )
        istate["plan_spec"] = asdict(spec)
    plan_spec = istate["plan_spec"]
    if not isinstance(istate.get("execution_plan"), dict) or not istate["execution_plan"].get("steps"):
        spec_obj = _restore_plan_spec({"plan_spec": plan_spec}) or build_default_plan_spec(
            "simple", _target_role(row, meta), target
        )
        ep = build_execution_plan(spec_obj)
        if ep.steps:
            ep.steps[0].status = "active"
        istate["execution_plan"] = ep.to_dict()
    steps = istate["execution_plan"]["steps"]
    comps = plan_spec.get("competencies") if isinstance(plan_spec.get("competencies"), list) else []
    if not istate.get("competency_states"):
        istate["competency_states"] = [
            {
                "spec_id": c.get("id"),
                "status": "uncovered",
                "score": None,
                "attempts": 0,
                "last_question": None,
                "evidence": [],
            }
            for c in comps
            if isinstance(c, dict)
        ]
        if istate["competency_states"]:
            istate["competency_states"][0]["status"] = "probing"
    istate.setdefault("competency_states", [])
    cur_step = steps[min(int(istate["execution_plan"].get("current_step_index") or 0), len(steps) - 1)]
    if not istate.get("current_competency_id"):
        istate["current_competency_id"] = cur_step.get("competency_id") or (
            comps[0].get("id") if comps and isinstance(comps[0], dict) else "competency.general"
        )
    istate.setdefault("asked_questions", [])
    istate.setdefault("answered_rounds", 0)
    istate.setdefault("question_context_map", {})
    istate.setdefault("turn_evaluations", {})
    istate.setdefault("turn_question_map", {})
    istate.setdefault("resume_profile", {})
    istate.setdefault("reference_concepts", [])
    return istate


def _clean_turn_for_api(turn: dict[str, Any]) -> dict[str, Any]:
    t = dict(turn)
    if "duration_ms" not in t and "durationMs" in t:
        t["duration_ms"] = t.pop("durationMs")
    return InterviewTurn.model_validate(t).model_dump(by_alias=True)


def _candidate_count(turns: list[dict[str, Any]]) -> int:
    return sum(1 for t in turns if t.get("speaker") == "candidate" and str(t.get("content") or "").strip())
