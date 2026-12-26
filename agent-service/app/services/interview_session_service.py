from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from ..backend_store import get_backend_store
from ..db import ContextThreadPoolExecutor
from ..models import (
    CandidateProfile,
    InterviewReplyApiPayload,
    InterviewRequest,
    InterviewStartApiPayload,
    InterviewTurn,
    TraceStep,
)
from ..workflows.interview.scoring import score_answer_heuristic
from ..workflows.interview.workflow import DEFAULT_INTERVIEW_ROUNDS
from .interview_questions import (
    _background_refresh_reference_concepts,
    _clean_generated_question,
    _clean_reference_snippet,
    _competency_name_for_step,
    _compose_adaptive_prompt,
    _extract_resume_profile,
    _fetch_reference_concepts,
    _generate_adaptive_question,
    _next_slot,
    _personalized_fallback_question,
    _recent_qa_text,
    _resume_block,
)
from .interview_report import (
    _build_reflection_for_turns,
    _coerce_ms,
    _group_turns,
    _parse_dt_ms,
    build_interview_report,
    build_session_payload,
)
from .interview_state import (
    _AUX_EXECUTOR,
    _LOCKS_GUARD,
    _META_LOCK,
    _SCORER_EXECUTOR,
    _SESSION_LOCKS,
    _TURN_LOCKS,
    _candidate_count,
    _clean_turn_for_api,
    _ensure_istate,
    _now_iso,
    _parse_json_obj,
    _session_lock,
    _target_role,
    _target_rounds,
    _turn_lock,
    _update_meta,
    logger,
)
from .interview_turn_scoring import (
    _background_score_safe,
    _build_turn_scoring_state,
    _compute_turn_eval,
    _last_question_before,
)


def _target_role_from_plan(plan_spec: dict[str, Any], payload: InterviewStartApiPayload) -> str:
    return str(plan_spec.get("target_role") or payload.candidate.targetRole or "目标岗位")


def start_interview_session(
    payload: InterviewStartApiPayload, trace_out: list[TraceStep] | None = None
) -> dict[str, Any]:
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
    trace_steps: list[TraceStep] = []
    response = None
    resume_future = _AUX_EXECUTOR.submit(_extract_resume_profile, agent, request)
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
    current_step = response.current_plan_step if isinstance(response.current_plan_step, dict) else {}
    opening_comp_name = _competency_name_for_step(plan_spec, current_step)
    current_step_index = int(current_step.get("index") or 0)
    question_context_map = {
        opening_q: {
            "step_index": current_step_index,
            "competency": opening_comp_name,
            "competency_id": current_step.get("competency_id"),
        }
    }
    resume_profile = resume_future.result(timeout=10)
    skill_terms = list(resume_profile.get("skills") or [])[:5]
    rag_query = " ".join([_target_role_from_plan(plan_spec, payload), *skill_terms[:3]]).strip()
    ref_concepts = _fetch_reference_concepts(rag_query, top_k=4)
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
        "current_competency_id": current_step.get("competency_id")
        or (competency_states[0]["spec_id"] if competency_states else None),
        "competency_states": competency_states,
        "asked_questions": [opening_q],
        "answered_rounds": 0,
        "question_queue": [],
        "resume_profile": resume_profile,
        "reference_concepts": ref_concepts,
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
    target_role_for_title = str(
        candidate_dict.get("targetRole") or plan_spec.get("target_role") or "模拟面试"
    )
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
        turns=[
            {"speaker": "agent", "content": opening_q, "score": None, "feedback": None, "duration_ms": None}
        ],
        reflection=None,
        metadata=interview_metadata,
    )
    out = build_session_payload(session_id)
    out["trace"] = [t.model_dump(by_alias=True) for t in trace_steps]
    return out


def reply_interview_session(
    session_id: int,
    payload: InterviewReplyApiPayload,
    *,
    sync_conversation: bool = True,
) -> dict[str, Any]:
    store = get_backend_store()
    answer_text = (payload.answer or "").strip()
    duration_ms = (
        payload.answerDurationMs
        if isinstance(payload.answerDurationMs, int) and payload.answerDurationMs >= 0
        else None
    )

    with _session_lock(session_id):
        row = store.get_interview_session(session_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Interview session not found")
        if row["status"] != "in_progress":
            raise HTTPException(status_code=400, detail="Interview not in progress")
        if not answer_text:
            raise HTTPException(status_code=400, detail="Answer cannot be empty")

        turns = store.get_interview_turns(session_id)
        if turns and turns[-1].get("speaker") == "candidate" and turns[-1].get("content") == answer_text:
            # duplicate click retry protection
            answered_count = _candidate_count(turns)
            cand_idx = len(turns) - 1
            cand_question = _last_question_before(turns, cand_idx)
            meta = _parse_json_obj(row["metadata_json"])
            istate = _ensure_istate(meta, row)
            target_rounds = _target_rounds(row, meta)
            should_finish = bool(payload.finishAfterAnswer) or answered_count >= target_rounds
        else:
            turns.append(
                {
                    "speaker": "candidate",
                    "content": answer_text,
                    "score": None,
                    "feedback": None,
                    "duration_ms": duration_ms,
                }
            )
            cand_idx = len(turns) - 1
            cand_question = _last_question_before(turns, cand_idx)
            answered_count = _candidate_count(turns)
            meta = _parse_json_obj(row["metadata_json"])
            istate = _ensure_istate(meta, row)
            if not istate.get("resume_profile"):
                try:
                    from ..workflows.interview import get_interview_agent

                    ag = get_interview_agent()
                    req = InterviewRequest(
                        action="reply",
                        candidate=CandidateProfile.model_validate(
                            _parse_json_obj(row["candidate_json"])
                            or {"name": "同学", "targetRole": _target_role(row)}
                        ),
                        resumeText=row["resume_text"],
                        rounds=_target_rounds(row, meta),
                    )
                    istate["resume_profile"] = _extract_resume_profile(ag, req)
                except Exception:
                    istate["resume_profile"] = {}

            target_rounds = _target_rounds(row, meta)
            should_finish = bool(payload.finishAfterAnswer) or answered_count >= target_rounds

            def _mut_candidate(m: dict[str, Any]) -> None:
                st = _ensure_istate(m, row)
                st["answered_rounds"] = answered_count
                st["turn_question_map"] = dict(st.get("turn_question_map") or {})
                st["turn_question_map"][str(cand_idx)] = cand_question

            _update_meta(session_id, _mut_candidate)
            store.update_interview_session(
                session_id,
                status="in_progress",
                plan_summary=row["plan_summary"] or "",
                current_question=row["current_question"],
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

    # Score in background while next question is composed concurrently on main thread
    _SCORER_EXECUTOR.submit(_background_score_safe, session_id, cand_idx, cand_question, answer_text)
    if answered_count == 2:
        _AUX_EXECUTOR.submit(_background_refresh_reference_concepts, session_id, answer_text)

    row_now = store.get_interview_session(session_id)
    meta_now = _parse_json_obj(row_now["metadata_json"])
    istate_now = meta_now.get("interview_state") or {}
    q_info = _generate_adaptive_question(
        row=row_now,
        istate=istate_now,
        turns=turns,
        latest_answer=answer_text,
        answered_count=answered_count,
    )
    next_q = str(q_info["question"])

    with _session_lock(session_id):
        row_after = store.get_interview_session(session_id)
        if row_after is None or row_after["status"] != "in_progress":
            return build_session_payload(session_id)
        turns_after = store.get_interview_turns(session_id)
        if len(turns_after) != len(turns):
            # Another concurrent reply already advanced the session
            return build_session_payload(session_id)
        turns_after.append(
            {"speaker": "agent", "content": next_q, "score": None, "feedback": None, "duration_ms": None}
        )
        store.update_interview_session(
            session_id,
            status="in_progress",
            plan_summary=row_after["plan_summary"] or "",
            current_question=next_q,
            overall_score=None,
            turns=turns_after,
            reflection=None,
        )

        def _mut_q(m: dict[str, Any]) -> None:
            st = _ensure_istate(m, row_after)
            st["asked_questions"] = list(st.get("asked_questions") or []) + [next_q]
            qcm = dict(st.get("question_context_map") or {})
            qcm[next_q] = {
                "step_index": int(q_info.get("step_index") or 0),
                "competency": q_info.get("competency"),
                "competency_id": q_info.get("competency_id"),
            }
            st["question_context_map"] = qcm
            if q_info.get("competency_id"):
                st["current_competency_id"] = q_info["competency_id"]
            ep = st.get("execution_plan")
            if isinstance(ep, dict) and ep.get("steps"):
                ep["current_step_index"] = min(
                    max(0, int(q_info.get("step_index") or 0)), len(ep["steps"]) - 1
                )

        _update_meta(session_id, _mut_q)

    return build_session_payload(session_id)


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
        with ContextThreadPoolExecutor(
            max_workers=min(6, len(to_score)), thread_name_prefix="interview-final-score"
        ) as pool:
            futures = [
                pool.submit(
                    _compute_turn_eval, session_id, g["cand_idx"], g["q"], g["a"], require_in_progress=False
                )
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
                "evaluation": {
                    "covered": score >= 70,
                    "missingPoints": [],
                    "evidenceSummary": None,
                    "nextProbe": None,
                },
            }
        merged_turns.append(
            {"speaker": "agent", "content": g["q"], "score": None, "feedback": None, "duration_ms": None}
        )
        merged_turns.append(
            {
                "speaker": "candidate",
                "content": g["a"],
                "score": None,
                "feedback": None,
                "duration_ms": g["duration_ms"],
            }
        )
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
    plan_for_db = (
        f"{stored_plan} · 提前结束"
        if early_exit and stored_plan and "提前结束" not in stored_plan
        else (stored_plan or "面试已完成")
    )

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
        from .interview_sync_service import _sync_interview_result_to_conversation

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
