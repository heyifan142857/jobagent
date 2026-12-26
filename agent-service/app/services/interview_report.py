from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from ..backend_store import get_backend_store
from ..models import InterviewTurn
from ..workflows.interview.reflection import (
    build_reflexion_graph,
    review_answers_heuristic,
)
from .interview_state import (
    _clean_turn_for_api,
    _parse_json_obj,
    _target_rounds,
    logger,
)


def _group_turns(raw_turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    last_q: str | None = None
    i = 0
    while i < len(raw_turns):
        t = raw_turns[i]
        if t.get("speaker") == "agent" and t.get("score") is None:
            if str(t.get("content") or "").strip():
                last_q = str(t["content"])
            i += 1
            continue
        if t.get("speaker") == "candidate":
            fb = None
            if (
                i + 1 < len(raw_turns)
                and raw_turns[i + 1].get("speaker") == "agent"
                and raw_turns[i + 1].get("score") is not None
            ):
                fb = raw_turns[i + 1]
            groups.append(
                {
                    "cand_idx": i,
                    "q": last_q or "（面试问题未记录）",
                    "a": str(t.get("content") or ""),
                    "duration_ms": t.get("duration_ms")
                    if t.get("duration_ms") is not None
                    else t.get("durationMs"),
                    "fb": fb,
                }
            )
            i += 2 if fb is not None else 1
            continue
        i += 1
    return groups


def _build_reflection_for_turns(turns_models: list[InterviewTurn], target_role: str, resume_text: str | None):
    try:
        graph = build_reflexion_graph()
        rg_state = graph.invoke(
            {
                "history": turns_models,
                "trace": [],
                "target_role": target_role,
                "resume_text": resume_text,
                "use_llm": True,
            }
        )
        return rg_state["reflection"]
    except Exception as exc:
        logger.warning("interview.reflection_failed error=%s", exc)
        return review_answers_heuristic(turns_models)


def _coerce_ms(value: Any) -> int | None:
    try:
        if value is not None and int(value) >= 0:
            return int(value)
    except (TypeError, ValueError):
        pass
    return None


def _parse_dt_ms(raw: Any) -> float | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() * 1000
    except ValueError:
        return None


def build_interview_report(
    row: Any, turns: list[dict[str, Any]], reflection: dict[str, Any] | None, meta: dict[str, Any]
) -> dict[str, Any]:
    istate = meta.get("interview_state") or {}
    q_ctx_map = istate.get("question_context_map") or {}
    groups = _group_turns(turns)
    items: list[dict[str, Any]] = []
    for idx, g in enumerate(groups):
        fb = g.get("fb") or {}
        ev = fb.get("evaluation") or {}
        q_text = g["q"]
        comp = (q_ctx_map.get(q_text) or {}).get("competency") or "综合表现"
        items.append(
            {
                "round": idx + 1,
                "question": q_text,
                "answer": g["a"],
                "score": fb.get("score"),
                "feedback": fb.get("content") or "",
                "durationMs": _coerce_ms(g.get("duration_ms")),
                "covered": ev.get("covered"),
                "missingPoints": list(ev.get("missingPoints") or []),
                "evidenceSummary": ev.get("evidenceSummary"),
                "nextProbe": ev.get("nextProbe"),
                "competency": str(comp),
            }
        )

    scored_items = [it for it in items if isinstance(it.get("score"), (int, float))]
    scores = [int(it["score"]) for it in scored_items]
    dims: list[dict[str, Any]] = []
    for it in items:
        name = it["competency"]
        existing = next((d for d in dims if d["name"] == name), None)
        if existing is None:
            dims.append({"name": name, "scores": [it["score"]] if it["score"] is not None else []})
        elif it["score"] is not None:
            existing["scores"].append(it["score"])
    dimensions = [
        {"name": d["name"], "score": round(sum(d["scores"]) / len(d["scores"])), "count": len(d["scores"])}
        for d in dims[:8]
        if d["scores"]
    ]

    durations = [int(it["durationMs"]) for it in items if it.get("durationMs") is not None]
    total_duration_ms = sum(durations) if durations else None
    if total_duration_ms is None:
        start_ms = _parse_dt_ms(meta.get("startedAt") or row["created_at"])
        end_ms = _parse_dt_ms(meta.get("finalizedAt") or row["updated_at"])
        if start_ms is not None and end_ms is not None and end_ms >= start_ms:
            total_duration_ms = int(end_ms - start_ms)

    overall = row["overall_score"]
    if overall is None and scores:
        overall = round(sum(scores) / len(scores))

    return {
        "overallScore": overall,
        "answeredCount": len(groups),
        "targetRounds": _target_rounds(row, meta),
        "avgScore": round(sum(scores) / len(scores)) if scores else None,
        "maxScore": max(scores) if scores else None,
        "minScore": min(scores) if scores else None,
        "totalDurationMs": total_duration_ms,
        "avgAnswerDurationMs": round(sum(durations) / len(durations)) if durations else None,
        "earlyExited": bool(meta.get("earlyExited")),
        "dimensions": dimensions,
        "scoreTrend": [
            {"round": it["round"], "score": it["score"], "durationMs": it["durationMs"]}
            for it in scored_items
        ],
        "items": items,
    }


def build_session_payload(session_id: int) -> dict[str, Any]:
    store = get_backend_store()
    row = store.get_interview_session(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    reflection = json.loads(row["reflection_json"]) if row["reflection_json"] else None
    tags = json.loads(row["tags_json"]) if row["tags_json"] else []
    meta = _parse_json_obj(row["metadata_json"])
    raw_turns = store.get_interview_turns(session_id)
    api_turns = [_clean_turn_for_api(t) for t in raw_turns]
    report = (
        build_interview_report(row, raw_turns, reflection, meta) if row["status"] == "completed" else None
    )
    return {
        "sessionId": session_id,
        "candidateId": row["candidate_profile_id"],
        "resumeAssetId": row["resume_asset_id"],
        "conversationSessionId": row["conversation_session_id"],
        "targetJobId": row["job_posting_id"],
        "title": row["title"],
        "status": row["status"],
        "planSummary": row["plan_summary"] or "",
        "nextQuestion": row["current_question"] if row["status"] == "in_progress" else None,
        "overallScore": row["overall_score"] if row["status"] != "in_progress" else None,
        "turns": api_turns,
        "reflection": reflection,
        "tags": tags,
        "metadata": meta,
        "executionPlan": meta.get("interview_state", {}).get("execution_plan"),
        "currentPlanStep": None,
        "planSpec": meta.get("interview_state", {}).get("plan_spec"),
        "report": report,
        "archivedAt": row["archived_at"],
        "deletedAt": row["deleted_at"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "trace": [],
        "warnings": [],
    }
