import json
from typing import Any

from ..backend_store import get_backend_store
from ..models import InterviewReplyApiPayload


def interview_response(session_id: int | None, response: Any) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    out = {
        "sessionId": session_id,
        "status": payload.get("status"),
        "planSummary": payload.get("planSummary"),
        "nextQuestion": payload.get("nextQuestion"),
        "overallScore": payload.get("overallScore"),
        "turns": payload.get("turns") or [],
        "reflection": payload.get("reflection"),
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
    }
    if session_id is not None:
        row = get_backend_store().get_interview_session(session_id)
        if row is not None:
            out["resumeAssetId"] = row["resume_asset_id"]
            out["conversationSessionId"] = row["conversation_session_id"]
            meta = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            out["metadata"] = meta
            out["executionPlan"] = meta.get("interview_state", {}).get("execution_plan")
            out["currentPlanStep"] = payload.get("currentPlanStep")
            out["planSpec"] = meta.get("interview_state", {}).get("plan_spec")
    return out


def patch_conversation_active_interview(conversation_session_id: int | None, interview_backend_id: int | None) -> None:
    if conversation_session_id is None:
        return
    saved = get_backend_store().get_conversation(conversation_session_id)
    if not saved:
        return
    from ..agent.context import AgentContext

    ctx = AgentContext.from_dict(saved["context"])
    ctx.active_interview_session_id = interview_backend_id
    ctx.refresh_working_memory()
    get_backend_store().update_conversation(conversation_session_id, ctx.to_dict())


def persist_interview(
    candidate_id: int | None,
    target_job_id: str | None,
    resume_text: str | None,
    candidate: dict[str, Any] | None,
    response: Any,
    conversation_session_id: int | None = None,
    resume_asset_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    explicit_metadata = metadata or {}
    launch_id = str(explicit_metadata.get("launchId") or "").strip()
    if launch_id:
        existing_id = get_backend_store().find_interview_by_launch_id(launch_id)
        if existing_id is not None:
            from .routes.interviews import get_interview

            return get_interview(existing_id)
    interview_metadata = {
        "source": explicit_metadata.get("source") or "interview_page",
        "deliveryMode": explicit_metadata.get("deliveryMode") or "page_structured",
        "interviewType": "simple",
        **explicit_metadata,
    }
    execution_plan = payload.get("executionPlan")
    if execution_plan:
        current_plan_step = payload.get("currentPlanStep") or {}
        interview_metadata["interview_state"] = {
            "plan_spec": payload.get("planSpec"),
            "execution_plan": execution_plan,
            "current_competency_id": current_plan_step.get("competency_id"),
            "asked_questions": [],
            "answered_rounds": 0,
            "competency_states": [],
        }
    session_id = get_backend_store().create_interview_session(
        candidate_id=candidate_id,
        conversation_session_id=conversation_session_id,
        resume_asset_id=resume_asset_id,
        target_job_id=target_job_id,
        title=f"{candidate.get('targetRole') or candidate.get('target_role') or '模拟面试'}" if candidate else None,
        status=payload.get("status"),
        plan_summary=payload.get("planSummary"),
        current_question=payload.get("nextQuestion"),
        overall_score=payload.get("overallScore"),
        resume_text=resume_text,
        candidate=candidate,
        turns=payload.get("turns") or [],
        reflection=payload.get("reflection"),
        metadata=interview_metadata,
    )
    return interview_response(session_id, response)


def existing_interview_for_launch(payload: dict[str, Any]) -> int | None:
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    launch_id = str((metadata or {}).get("launchId") or "").strip()
    if not launch_id:
        return None
    return get_backend_store().find_interview_by_launch_id(launch_id)


def interview_memory_text(interview_session_id: int, payload: dict[str, Any], turns: list[dict[str, Any]]) -> str:
    reflection = payload.get("reflection") or {}
    weak_points = reflection.get("weakPoints") or reflection.get("weak_points") or []
    suggestions = reflection.get("suggestions") or ""
    next_focus = reflection.get("nextFocus") or reflection.get("next_focus") or ""
    lines = [
        f"模拟面试已完成，interviewSessionId={interview_session_id}，最终得分：{payload.get('overallScore')}分。",
    ]
    if weak_points:
        lines.append(f"薄弱点：{'、'.join(str(item) for item in weak_points)}。")
    if suggestions:
        lines.append(f"改进建议：{suggestions}")
    if next_focus:
        lines.append(f"下一步重点：{next_focus}")
    if turns:
        lines.append(f"本次面试共记录 {len(turns)} 条问答/反馈。")
    return "\n".join(lines)


def sync_interview_result_to_conversation(
    conversation_session_id: int | None,
    interview_session_id: int,
    payload: dict[str, Any],
    turns: list[dict[str, Any]],
) -> None:
    if not conversation_session_id or payload.get("status") != "completed":
        return
    saved = get_backend_store().get_conversation(conversation_session_id)
    if not saved:
        return
    from ..agent.context import AgentContext

    context = AgentContext.from_dict(saved["context"])
    context.session_id = conversation_session_id
    memory_text = interview_memory_text(interview_session_id, payload, turns)
    marker = f"interview_result:{interview_session_id}"
    if not any(item.get("metadata", {}).get("marker") == marker for item in context.artifacts):
        context.add_observation(
            memory_text,
            data={
                "kind": "interview_result",
                "interviewSessionId": interview_session_id,
                "overallScore": payload.get("overallScore"),
                "reflection": payload.get("reflection"),
            },
        )
        context.add_assistant_message(memory_text)
        context.add_artifact(
            kind="interview_result",
            title=f"模拟面试结果 #{interview_session_id}",
            content=json.dumps(
                {
                    "sessionId": interview_session_id,
                    "status": payload.get("status"),
                    "overallScore": payload.get("overallScore"),
                    "planSummary": payload.get("planSummary"),
                    "reflection": payload.get("reflection"),
                    "turns": turns,
                },
                ensure_ascii=False,
            ),
            metadata={"marker": marker, "interviewSessionId": interview_session_id},
            active=True,
        )
        context.mark_workflow_completed("interview_completed")
        context.active_interview_session_id = None
        context.refresh_working_memory()
        context.maybe_update_session_summary()
        get_backend_store().update_conversation(conversation_session_id, context.to_dict())


def reply_stream_result(session_id: int, payload: InterviewReplyApiPayload, response: Any) -> dict[str, Any]:
    turns = get_backend_store().get_interview_turns(session_id)
    if not turns or turns[-1].get("content") != payload.answer:
        turns.append({"speaker": "candidate", "content": payload.answer or "", "score": None, "feedback": None})
    response_payload = response.model_dump(by_alias=True)
    merged_turns = turns + response_payload.get("turns", [])
    sess = get_backend_store().get_interview_session(session_id)
    stored_plan = (sess["plan_summary"] or "") if sess else ""
    out_status = response_payload.get("status") or "in_progress"
    if out_status == "completed":
        plan_for_db = (response_payload.get("planSummary") or "").strip() or stored_plan
    else:
        plan_for_db = stored_plan or (response_payload.get("planSummary") or "").strip()
    get_backend_store().update_interview_session(
        session_id,
        status=out_status,
        plan_summary=plan_for_db,
        current_question=response_payload.get("nextQuestion"),
        overall_score=response_payload.get("overallScore"),
        turns=merged_turns,
        reflection=response_payload.get("reflection"),
    )
    session = get_backend_store().get_interview_session(session_id)
    sync_interview_result_to_conversation(
        payload.conversationSessionId or payload.chatSessionId or (session["conversation_session_id"] if session else None),
        session_id,
        response_payload,
        merged_turns,
    )
    fresh_meta = json.loads(session["metadata_json"]) if session and session["metadata_json"] else {}
    return {
        "sessionId": session_id,
        "status": response_payload.get("status"),
        "planSummary": response_payload.get("planSummary"),
        "nextQuestion": response_payload.get("nextQuestion"),
        "overallScore": response_payload.get("overallScore"),
        "turns": merged_turns,
        "reflection": response_payload.get("reflection"),
        "trace": response_payload.get("trace") or [],
        "warnings": response_payload.get("warnings") or [],
        "metadata": fresh_meta,
        "executionPlan": response_payload.get("executionPlan") or fresh_meta.get("interview_state", {}).get("execution_plan"),
        "currentPlanStep": response_payload.get("currentPlanStep"),
    }


# Backward-compatible aliases
_patch_conversation_active_interview = patch_conversation_active_interview
_sync_interview_result_to_conversation = sync_interview_result_to_conversation
_persist_interview = persist_interview
_interview_response = interview_response
