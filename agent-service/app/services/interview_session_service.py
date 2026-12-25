"""Interactive mock interview sessions: instant question switching, background scoring, final report."""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from ..agent.control import parse_json_object
from ..backend_store import get_backend_store
from ..llm import NarrativeEngine, render_result
from ..models import CandidateProfile, InterviewReplyApiPayload, InterviewRequest, InterviewTurn, InterviewStartApiPayload
from ..tools import pick_interview_questions
from ..workflows.interview.agent import InterviewAgent
from ..workflows.interview.execution_plan import InterviewExecutionPlan, build_execution_plan
from ..workflows.interview.interview_plan import build_default_plan_spec
from ..workflows.interview.questioning import opening_similar_to_any, pick_non_colliding_opening
from ..workflows.interview.reflection import build_reflexion_graph, review_answers_heuristic
from ..workflows.interview.scoring import score_answer_evaluation_with_llm, score_answer_heuristic
from ..workflows.interview.state import InterviewSessionState, _build_plan_spec, _restore_plan_spec
from ..workflows.interview.workflow import DEFAULT_INTERVIEW_ROUNDS, interview_target_rounds_from_plan_summary

logger = logging.getLogger(__name__)

_SCORER_EXECUTOR = ThreadPoolExecutor(max_workers=6, thread_name_prefix="interview-bg-score")
_POOL_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="interview-q-pool")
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
        (istate.get("plan_spec") or {}).get("target_rounds") if isinstance(istate.get("plan_spec"), dict) else None,
        (istate.get("execution_plan") or {}).get("target_rounds") if isinstance(istate.get("execution_plan"), dict) else None,
    ):
        try:
            if candidate is not None and int(candidate) > 0:
                return max(1, min(20, int(candidate)))
        except (TypeError, ValueError):
            continue
    return interview_target_rounds_from_plan_summary(row["plan_summary"] or "")


def _fallback_queue(target_role: str, count: int, avoid: list[str]) -> list[dict[str, Any]]:
    bank = [str(q).strip() for q in pick_interview_questions(target_role, count=max(30, count * 3)) if str(q or "").strip()]
    out: list[dict[str, Any]] = []
    used = list(avoid)
    for idx in range(count):
        q = pick_non_colliding_opening(bank, used) or f"围绕目标岗位，请再补充一个你主导解决过的具体问题（第 {idx + 1} 题）。"
        used.append(q)
        out.append({"question": q, "step_index": idx, "competency": "综合表现"})
    return out


def _ensure_istate(meta: dict[str, Any], row: Any) -> dict[str, Any]:
    raw = meta.get("interview_state")
    istate: dict[str, Any] = raw if isinstance(raw, dict) else {}
    meta["interview_state"] = istate
    target = _target_rounds(row, meta)
    if not isinstance(istate.get("plan_spec"), dict) or not istate["plan_spec"]:
        spec = build_default_plan_spec(str(meta.get("interviewType") or meta.get("interview_type") or "simple"), _target_role(row, meta), target)
        istate["plan_spec"] = asdict(spec)
    plan_spec = istate["plan_spec"]
    if not isinstance(istate.get("execution_plan"), dict) or not istate["execution_plan"].get("steps"):
        spec_obj = _restore_plan_spec({"plan_spec": plan_spec}) or build_default_plan_spec("simple", _target_role(row, meta), target)
        ep = build_execution_plan(spec_obj)
        if ep.steps:
            ep.steps[0].status = "active"
        istate["execution_plan"] = ep.to_dict()
    steps = istate["execution_plan"]["steps"]
    comps = plan_spec.get("competencies") if isinstance(plan_spec.get("competencies"), list) else []
    if not istate.get("competency_states"):
        istate["competency_states"] = [
            {"spec_id": c.get("id"), "status": "uncovered", "score": None, "attempts": 0, "last_question": None, "evidence": []}
            for c in comps if isinstance(c, dict)
        ]
        if istate["competency_states"]:
            istate["competency_states"][0]["status"] = "probing"
    istate.setdefault("competency_states", [])
    cur_step = steps[min(int(istate["execution_plan"].get("current_step_index") or 0), len(steps) - 1)]
    istate.setdefault("current_competency_id", cur_step.get("competency_id"))
    if not istate.get("current_competency_id"):
        istate["current_competency_id"] = cur_step.get("competency_id") or (comps[0].get("id") if comps and isinstance(comps[0], dict) else "competency.general")
    istate.setdefault("asked_questions", [])
    istate.setdefault("answered_rounds", 0)
    istate.setdefault("question_context_map", {})
    istate.setdefault("turn_evaluations", {})
    istate.setdefault("turn_question_map", {})
    queue = istate.get("question_queue")
    if not isinstance(queue, list) or not queue:
        istate["question_queue"] = _fallback_queue(_target_role(row, meta), target + 2, list(istate["asked_questions"]))
        for item in istate["question_queue"]:
            istate["question_context_map"].setdefault(item["question"], {"step_index": 0, "competency": item["competency"]})
    return istate


def _clean_turn_for_api(turn: dict[str, Any]) -> dict[str, Any]:
    t = dict(turn)
    if "duration_ms" not in t and "durationMs" in t:
        t["duration_ms"] = t.pop("durationMs")
    return InterviewTurn.model_validate(t).model_dump(by_alias=True)


def _candidate_count(turns: list[dict[str, Any]]) -> int:
    return sum(1 for t in turns if t.get("speaker") == "candidate" and str(t.get("content") or "").strip())


def _competency_name_for_step(plan_spec: dict[str, Any], step: dict[str, Any] | None) -> str:
    comps = plan_spec.get("competencies") if isinstance(plan_spec, dict) else None
    if isinstance(comps, list) and step:
        cid = step.get("competency_id")
        for c in comps:
            if isinstance(c, dict) and c.get("id") == cid and c.get("name"):
                return str(c["name"])
    if step and step.get("objective"):
        return str(step["objective"]).split(" — ")[0].strip()[:24]
    return "综合考察"


def _generate_question_pool(
    *,
    target_role: str,
    company_name: str | None,
    plan_spec: dict[str, Any],
    execution_plan: dict[str, Any],
    opening_question: str,
    count: int,
    focus: list[str] | None,
    avoid: list[str] | None,
    custom: str | None,
    resume_text: str | None,
) -> list[dict[str, Any]]:
    steps = execution_plan.get("steps") if isinstance(execution_plan.get("steps"), list) else []
    count = max(1, min(24, count))
    slot_templates: list[tuple[int, str, str]] = []
    for i in range(count):
        step = steps[i % len(steps)] if steps else {}
        step_idx = int(step.get("index", i % len(steps) if steps else 0)) if step else 0
        comp_name = _competency_name_for_step(plan_spec, step)
        depth_round = i // max(1, len(steps)) + 1
        objective = str(step.get("objective") or comp_name)
        slot_templates.append((step_idx, comp_name, f"{objective}（第 {depth_round} 轮考察）"))

    slot_lines = "\n".join(f"{idx + 1}. [{name}] {obj}" for idx, (_, name, obj) in enumerate(slot_templates))
    resume_hint = (resume_text or "").strip()[:600]
    sys_prompt = (
        "你是中文面试官，为整场模拟面试预先设计后续问题清单。只输出严格 JSON，不要 markdown。\n"
        'Schema: {"questions":["问题1","问题2"]}\n'
        "要求：按给定顺序每个考察槽位出一道题；每题一句话、具体可回答，结合候选人项目或技术经历；"
        "彼此不重复，不重复开场题；不要输出答案、点评或题号前缀。"
    )
    human_prompt = (
        f"目标岗位：{target_role}\n目标公司：{company_name or '未指定'}\n"
        f"面试类型：{plan_spec.get('interview_type') or 'simple'}\n"
        f"重点方向：{json.dumps(focus or [], ensure_ascii=False)}\n"
        f"避免方向：{json.dumps(avoid or [], ensure_ascii=False)}\n"
        f"自定义要求：{custom or '无'}\n"
        f"简历要点：{resume_hint or '（未提供，按岗位通用能力提问）'}\n"
        f"开场已问（勿重复）：{opening_question}\n\n考察槽位（共 {count} 个，须恰好返回 {count} 题）：\n{slot_lines}"
    )
    engine = NarrativeEngine(timeout_override=12.0, retries_override=0)
    rr = render_result(engine, system_message=sys_prompt, human_message=human_prompt, fallback=lambda: "")
    parsed = parse_json_object(rr.text or "")
    raw_questions: list[str] = []
    if parsed and isinstance(parsed.get("questions"), list):
        for item in parsed["questions"]:
            if isinstance(item, str):
                text = item.strip()
            elif isinstance(item, dict):
                text = str(item.get("question") or "").strip()
            else:
                text = ""
            if text:
                raw_questions.append(text)

    bank = pick_interview_questions(target_role, count=max(count * 2, 24))
    used_questions: list[str] = [opening_question]

    def _pick_fallback(start_idx: int) -> str:
        for offset in range(len(bank)):
            candidate = str(bank[(start_idx + offset) % len(bank)] or "").strip()
            if candidate and not opening_similar_to_any(candidate, used_questions):
                return candidate
        return f"结合你的项目经历，请具体讲讲你在{slot_templates[start_idx][1]}方面的实践与取舍。"

    pool: list[dict[str, Any]] = []
    q_iter = iter(raw_questions)
    for idx, (step_idx, comp_name, _obj) in enumerate(slot_templates):
        chosen: str | None = None
        for candidate in q_iter:
            if candidate and not opening_similar_to_any(candidate, used_questions):
                chosen = candidate
                break
        if chosen is None:
            chosen = _pick_fallback(idx)
        used_questions.append(chosen)
        pool.append({"question": chosen, "step_index": step_idx, "competency": comp_name})
    return pool


def start_interview_session(payload: InterviewStartApiPayload, trace_out: list[TraceStep] | None = None) -> dict[str, Any]:
    from ..api.interview_sync import existing_interview_for_launch
    from ..workflows.interview import get_interview_agent

    store = get_backend_store()
    meta_in = dict(payload.metadata or {})
    launch_existing = existing_interview_for_launch({"metadata": meta_in})
    if launch_existing is not None:
        return build_session_payload(launch_existing)

    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = store.save_candidate(candidate_dict)
    resume_asset_id = payload.resumeAssetId if isinstance(payload.resumeAssetId, int) else None
    rounds = payload.rounds if payload.rounds and payload.rounds > 0 else DEFAULT_INTERVIEW_ROUNDS
    rounds = max(1, min(20, int(rounds)))
    interview_type = payload.interviewType or "simple"
    use_memory = payload.useInterviewMemory

    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile.model_validate(candidate_dict),
        targetJobId=payload.targetJobId,
        resumeText=payload.resumeText,
        rounds=rounds,
        avoidFirstQuestions=payload.avoidFirstQuestions,
        history=[],
        answer=None,
        finishAfterAnswer=False,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        interviewType=interview_type,
        focusInstructions=payload.focusInstructions,
        avoidInstructions=payload.avoidInstructions,
        customInstructions=payload.customInstructions,
        competencies=payload.competencies,
        useInterviewMemory=use_memory,
    )
    agent = get_interview_agent()
    ctx_for_pool = agent.build_context(request)
    pool_spec_obj = _build_plan_spec(ctx_for_pool, rounds)
    pool_spec_dict = asdict(pool_spec_obj)
    pool_target_role = ctx_for_pool.target_role or str(payload.candidate.targetRole or "目标岗位")

    def _run_pool(avoid_opening: str):
        slots_plan = execution_plan_preview
        return _generate_question_pool(
            target_role=pool_target_role,
            company_name=ctx_for_pool.company_name,
            plan_spec=pool_spec_dict,
            execution_plan=slots_plan,
            opening_question=avoid_opening,
            count=pool_size,
            focus=payload.focusInstructions,
            avoid=payload.avoidInstructions,
            custom=payload.customInstructions,
            resume_text=payload.resumeText,
        )

    execution_plan_preview = build_execution_plan(pool_spec_obj).to_dict()
    pool_steps = execution_plan_preview.get("steps") or []
    pool_size = min(24, max(rounds + 2, len(pool_steps)))
    pool_future = _POOL_EXECUTOR.submit(_run_pool, "")

    trace_steps: list[TraceStep] = []
    response = None
    for event, item in agent.iter_start_events(request):
        if event == "trace":
            trace_steps.append(item)
        elif event == "result":
            response = item
    assert response is not None
    if trace_out is not None:
        trace_out.extend(trace_steps)

    opening_q = (response.next_question or "").strip()
    plan_spec = response.plan_spec if isinstance(response.plan_spec, dict) else {}
    execution_plan = response.execution_plan if isinstance(response.execution_plan, dict) else {}
    steps = execution_plan.get("steps") if isinstance(execution_plan.get("steps"), list) else []

    try:
        pool_items = pool_future.result(timeout=22)
    except Exception as exc:
        logger.warning("interview.pool_generation_failed error=%s", exc)
        pool_items = []

    current_step = response.current_plan_step or {}
    current_step_index = int(current_step.get("index") or 0)
    current_comp_name = _competency_name_for_step(plan_spec, current_step if isinstance(current_step, dict) else None)
    question_context_map: dict[str, Any] = {
        opening_q: {"step_index": current_step_index, "competency": current_comp_name}
    }
    for item in pool_items:
        question_context_map[item["question"]] = {"step_index": item["step_index"], "competency": item["competency"]}

    comps = plan_spec.get("competencies") if isinstance(plan_spec.get("competencies"), list) else []
    competency_states = [
        {
            "spec_id": c.get("id"),
            "status": "probing" if idx == 0 else "uncovered",
            "score": None,
            "attempts": 0,
            "last_question": opening_q if idx == 0 else None,
            "evidence": [],
        }
        for idx, c in enumerate(comps)
        if isinstance(c, dict)
    ]

    istate = {
        "plan_spec": plan_spec,
        "execution_plan": execution_plan,
        "current_competency_id": current_step.get("competency_id") if isinstance(current_step, dict) else (competency_states[0]["spec_id"] if competency_states else None),
        "competency_states": competency_states,
        "asked_questions": [opening_q],
        "answered_rounds": 0,
        "question_queue": pool_items,
        "question_context_map": question_context_map,
        "turn_evaluations": {},
        "turn_question_map": {},
    }
    interview_metadata = {
        "source": meta_in.get("source") or "interview_page",
        "deliveryMode": meta_in.get("deliveryMode") or "page_structured",
        **meta_in,
        "interviewType": interview_type,
        "interview_type": plan_spec.get("interview_type") or interview_type,
        "useInterviewMemory": True if use_memory is None else bool(use_memory),
        "targetRounds": rounds,
        "startedAt": _now_iso(),
        "interview_state": istate,
    }

    conv_id = payload.conversationSessionId or payload.chatSessionId or payload.sessionId
    target_role_for_title = str(candidate_dict.get("targetRole") or plan_spec.get("target_role") or "模拟面试")
    session_id = store.create_interview_session(
        candidate_id=candidate_id,
        conversation_session_id=conv_id,
        resume_asset_id=resume_asset_id,
        target_job_id=payload.targetJobId,
        title=target_role_for_title,
        status="in_progress",
        plan_summary=response.plan_summary,
        current_question=opening_q,
        overall_score=None,
        resume_text=payload.resumeText,
        candidate=candidate_dict,
        turns=[{"speaker": "agent", "content": opening_q, "score": None, "feedback": None, "duration_ms": None}],
        reflection=None,
        metadata=interview_metadata,
    )
    out = build_session_payload(session_id)
    out["trace"] = [t.model_dump(by_alias=True) for t in trace_steps]
    return out


def _last_question_before(turns: list[dict[str, Any]], candidate_index: int) -> str:
    for i in range(candidate_index - 1, -1, -1):
        t = turns[i]
        if t.get("speaker") == "agent" and t.get("score") is None and str(t.get("content") or "").strip():
            return str(t["content"])
    return "当前面试题"


def _build_turn_scoring_state(row: Any, istate: dict[str, Any], question: str, answer: str) -> InterviewSessionState:
    plan_spec = _restore_plan_spec({"plan_spec": istate.get("plan_spec")}) or build_default_plan_spec(
        str(istate.get("plan_spec", {}).get("interview_type") or "simple") if isinstance(istate.get("plan_spec"), dict) else "simple",
        _target_role(row),
        _target_rounds(row),
    )
    ep_dict = istate.get("execution_plan") if isinstance(istate.get("execution_plan"), dict) else None
    execution_plan = InterviewExecutionPlan.from_dict(ep_dict) if ep_dict else None
    q_ctx = (istate.get("question_context_map") or {}).get(question) or {}
    step_index = q_ctx.get("step_index")
    if execution_plan is not None and isinstance(step_index, int) and 0 <= step_index < len(execution_plan.steps):
        execution_plan.current_step_index = step_index
        comp_id = execution_plan.steps[step_index].competency_id
    else:
        comp_id = q_ctx.get("competencyId") or istate.get("current_competency_id")
    comp_name = q_ctx.get("competency")
    comp_ids = {c.id: c.name for c in plan_spec.competencies}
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


def _compute_turn_eval(session_id: int, cand_idx: int, question: str, answer: str, *, require_in_progress: bool) -> dict[str, Any] | None:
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
            ev = score_answer_evaluation_with_llm(engine, answer, _target_role(row), row["resume_text"], state=state)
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
            logger.warning("interview.background_score_failed session=%s turn=%s error=%s", session_id, cand_idx, exc)
            score, feedback = score_answer_heuristic(answer, state=state)
            entry = {
                "score": score,
                "feedback": feedback,
                "evaluation": {"covered": score >= 70, "missingPoints": [], "evidenceSummary": answer[:120], "nextProbe": None},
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


def _pop_next_question(istate: dict[str, Any], target_role: str) -> dict[str, Any]:
    queue = istate.get("question_queue")
    if isinstance(queue, list) and queue:
        item = queue.pop(0)
        if isinstance(item, dict) and str(item.get("question") or "").strip():
            return item
        if isinstance(item, str) and item.strip():
            return {"question": item.strip(), "step_index": 0, "competency": "综合考察"}
    asked = list(istate.get("asked_questions") or [])
    bank = [str(q) for q in pick_interview_questions(target_role, count=30) if str(q or "").strip()]
    chosen = pick_non_colliding_opening(bank, asked)
    if not chosen:
        chosen = "请结合你最有代表性的项目经历，讲清楚你负责的核心模块、技术难点和最终成果。"
    return {"question": chosen, "step_index": 0, "competency": "综合考察"}


def _advance_plan_metadata(istate: dict[str, Any], next_q: str, next_competency: str) -> None:
    istate["asked_questions"] = list(istate.get("asked_questions") or []) + [next_q]
    ep = istate.get("execution_plan")
    if isinstance(ep, dict) and isinstance(ep.get("steps"), list) and ep["steps"]:
        idx = int(ep.get("current_step_index") or 0)
        if 0 <= idx < len(ep["steps"]):
            step = ep["steps"][idx]
            step["attempts"] = int(step.get("attempts") or 0) + 1
            min_att = int(step.get("min_attempts") or 1)
            if step["attempts"] >= max(1, min_att) and idx + 1 < len(ep["steps"]):
                ep["current_step_index"] = idx + 1
                step["status"] = "completed" if step.get("status") != "completed" else step.get("status")
                nxt = ep["steps"][ep["current_step_index"]]
                if nxt.get("status") == "pending":
                    nxt["status"] = "active"
        cur = ep["steps"][min(int(ep.get("current_step_index") or 0), len(ep["steps"]) - 1)]
        istate["current_competency_id"] = cur.get("competency_id") or istate.get("current_competency_id")


def reply_interview_session(
    session_id: int,
    payload: InterviewReplyApiPayload,
    *,
    sync_conversation: bool = True,
) -> dict[str, Any]:
    store = get_backend_store()
    answer_text = (payload.answer or "").strip()
    duration_ms = payload.answerDurationMs if isinstance(payload.answerDurationMs, int) and payload.answerDurationMs >= 0 else None

    should_finish = False
    cand_idx = -1
    cand_question = ""
    with _session_lock(session_id):
        row = store.get_interview_session(session_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Interview session not found")
        if row["status"] != "in_progress":
            raise HTTPException(status_code=400, detail="Interview not in progress")
        if not answer_text:
            raise HTTPException(status_code=400, detail="Answer cannot be empty")

        turns = store.get_interview_turns(session_id)
        turns.append({"speaker": "candidate", "content": answer_text, "score": None, "feedback": None, "duration_ms": duration_ms})
        cand_idx = len(turns) - 1
        cand_question = _last_question_before(turns, cand_idx)
        answered_count = _candidate_count(turns)
        meta = _parse_json_obj(row["metadata_json"])
        istate = _ensure_istate(meta, row)
        istate["answered_rounds"] = answered_count
        istate.setdefault("question_context_map", {})
        istate.setdefault("turn_question_map", {})[str(cand_idx)] = cand_question
        meta["interview_state"] = istate

        target_rounds = _target_rounds(row, meta)
        should_finish = bool(payload.finishAfterAnswer) or answered_count >= target_rounds

        next_q = row["current_question"] or ""
        if not should_finish:
            item = _pop_next_question(istate, _target_role(row, meta))
            next_q = str(item["question"])
            istate["question_context_map"][next_q] = {"step_index": item.get("step_index", 0), "competency": item.get("competency")}
            _advance_plan_metadata(istate, next_q, str(item.get("competency") or "综合考察"))
            turns.append({"speaker": "agent", "content": next_q, "score": None, "feedback": None, "duration_ms": None})
        store.update_interview_session_metadata(session_id, meta)
        store.update_interview_session(
            session_id,
            status="in_progress",
            plan_summary=row["plan_summary"] or "",
            current_question=next_q,
            overall_score=None,
            turns=turns,
            reflection=None,
        )

    if should_finish:
        return finalize_interview_session(
            session_id,
            early_exit=False,
            conversation_session_id=payload.conversationSessionId or payload.chatSessionId,
            sync_conversation=sync_conversation,
        )

    _SCORER_EXECUTOR.submit(_background_score_safe, session_id, cand_idx, cand_question, answer_text)
    return build_session_payload(session_id)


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
            if i + 1 < len(raw_turns) and raw_turns[i + 1].get("speaker") == "agent" and raw_turns[i + 1].get("score") is not None:
                fb = raw_turns[i + 1]
            groups.append(
                {
                    "cand_idx": i,
                    "q": last_q or "（面试问题未记录）",
                    "a": str(t.get("content") or ""),
                    "duration_ms": t.get("duration_ms") if t.get("duration_ms") is not None else t.get("durationMs"),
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


def finalize_interview_session(
    session_id: int,
    *,
    early_exit: bool = False,
    conversation_session_id: int | None = None,
    sync_conversation: bool = True,
) -> dict[str, Any]:
    store = get_backend_store()
    row = store.get_interview_session(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    if row["status"] == "completed" and row["reflection_json"]:
        if conversation_session_id is not None:
            _clear_conversation_binding(conversation_session_id)
        return build_session_payload(session_id)
    if row["status"] != "in_progress":
        raise HTTPException(status_code=400, detail="Interview not in progress")

    raw_turns = store.get_interview_turns(session_id)
    meta = _parse_json_obj(row["metadata_json"])
    istate = meta.get("interview_state") or {}
    turn_evals = dict(istate.get("turn_evaluations") or {})
    groups = _group_turns(raw_turns)

    to_score: list[dict[str, Any]] = []
    for g in groups:
        fb = g["fb"]
        if fb is not None and fb.get("score") is not None:
            ev = fb.get("evaluation") or {}
            g["resolved"] = {
                "score": int(fb["score"]),
                "feedback": fb.get("content") or "",
                "evaluation": {
                    "covered": ev.get("covered"),
                    "missingPoints": list(ev.get("missingPoints") or []),
                    "evidenceSummary": ev.get("evidenceSummary"),
                    "nextProbe": ev.get("nextProbe"),
                },
            }
            continue
        cached = turn_evals.get(str(g["cand_idx"]))
        if isinstance(cached, dict):
            g["resolved"] = cached
        else:
            to_score.append(g)

    if to_score:
        with ThreadPoolExecutor(max_workers=min(6, len(to_score)), thread_name_prefix="interview-final-score") as pool:
            futures = [
                pool.submit(_compute_turn_eval, session_id, g["cand_idx"], g["q"], g["a"], require_in_progress=False)
                for g in to_score
            ]
            for g, fut in zip(to_score, futures):
                entry = fut.result()
                if entry is not None:
                    g["resolved"] = entry

    merged_turns: list[dict[str, Any]] = []
    for g in groups:
        resolved = g.get("resolved")
        if resolved is None:
            score, feedback = score_answer_heuristic(g["a"])
            resolved = {
                "score": score,
                "feedback": feedback,
                "evaluation": {"covered": score >= 70, "missingPoints": [], "evidenceSummary": None, "nextProbe": None},
            }
        merged_turns.append({"speaker": "agent", "content": g["q"], "score": None, "feedback": None, "duration_ms": None})
        merged_turns.append({"speaker": "candidate", "content": g["a"], "score": None, "feedback": None, "duration_ms": g["duration_ms"]})
        merged_turns.append(
            {
                "speaker": "agent",
                "content": resolved["feedback"],
                "score": resolved["score"],
                "feedback": None,
                "evaluation": resolved["evaluation"],
                "duration_ms": None,
            }
        )

    scores = [int(f["score"]) for f in merged_turns if f["speaker"] == "agent" and f.get("score") is not None]
    overall_score = round(sum(scores) / len(scores)) if scores else None
    turns_models = [InterviewTurn.model_validate(t) for t in merged_turns]
    target_role = _target_role(row, meta)
    reflection = _build_reflection_for_turns(turns_models, target_role, row["resume_text"])
    reflection_dict = reflection.model_dump(by_alias=True)

    stored_plan = row["plan_summary"] or ""
    plan_for_db = f"{stored_plan} · 提前结束" if early_exit and stored_plan and "提前结束" not in stored_plan else (stored_plan or "面试已完成")

    def _mut(m: dict[str, Any]) -> None:
        m["finalizedAt"] = _now_iso()
        m["earlyExited"] = bool(early_exit)
        st = m.get("interview_state")
        if isinstance(st, dict):
            st.pop("turn_evaluations", None)

    _update_meta(session_id, _mut)
    store.update_interview_session(
        session_id,
        status="completed",
        plan_summary=plan_for_db,
        current_question=None,
        overall_score=overall_score,
        turns=merged_turns,
        reflection=reflection_dict,
    )

    conv_id = conversation_session_id or row["conversation_session_id"]
    out = build_session_payload(session_id)
    if sync_conversation:
        from ..backend_api import _sync_interview_result_to_conversation

        _clear_conversation_binding(conv_id)
        _sync_interview_result_to_conversation(conv_id, session_id, out, out["turns"])
    return out


def _clear_conversation_binding(conversation_session_id: int | None) -> None:
    if not conversation_session_id:
        return
    try:
        from ..api.interview_sync import patch_conversation_active_interview

        patch_conversation_active_interview(conversation_session_id, None)
    except Exception as exc:
        logger.warning("interview.clear_binding_failed error=%s", exc)


def early_exit_session(
    session_id: int,
    conversation_session_id: int | None = None,
    *,
    sync_conversation: bool = True,
) -> dict[str, Any]:
    store = get_backend_store()
    row = store.get_interview_session(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    if row["status"] != "in_progress":
        raise HTTPException(status_code=400, detail="Interview not in progress")

    conv_id = conversation_session_id or row["conversation_session_id"]
    raw_turns = store.get_interview_turns(session_id)
    if _candidate_count(raw_turns) == 0:
        store.mark_interview_session_abandoned(session_id)
        _clear_conversation_binding(conv_id)
        out = build_session_payload(session_id)
        out["warnings"] = ["没有可复盘的实质作答，面试已提前结束。"]
        return out

    return finalize_interview_session(
        session_id,
        early_exit=True,
        conversation_session_id=conv_id,
        sync_conversation=sync_conversation,
    )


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


def build_interview_report(row: Any, turns: list[dict[str, Any]], reflection: dict[str, Any] | None, meta: dict[str, Any]) -> dict[str, Any]:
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
    report = build_interview_report(row, raw_turns, reflection, meta) if row["status"] == "completed" else None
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
