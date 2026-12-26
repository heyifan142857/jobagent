import json
from typing import Any

from fastapi.responses import StreamingResponse

from ..backend_store import get_backend_store
from ..profile_update_quality import (
    build_memory_summary_structured,
    build_stable_memory_summary,
    infer_resolved_weak_points,
    is_actionable_weak_point,
    merge_interview_weak_point_items,
    normalize_weak_points,
    render_memory_summary,
    resolve_or_improve_weak_point_items,
    summary_changed_significantly,
)
from ..streaming import result_event
from .memory_service import _memory_owner


def _persist_interview(
    candidate_id: int | None,
    target_job_id: str | None,
    resume_text: str | None,
    candidate: dict[str, Any] | None,
    response: Any,
    conversation_session_id: int | None = None,
    resume_asset_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from ..api.interview_sync import persist_interview

    return persist_interview(
        candidate_id,
        target_job_id,
        resume_text,
        candidate,
        response,
        conversation_session_id,
        resume_asset_id,
        metadata,
    )


def _existing_interview_for_launch(payload: dict[str, Any]) -> int | None:
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    launch_id = str((metadata or {}).get("launchId") or "").strip()
    if not launch_id:
        return None
    return get_backend_store().find_interview_by_launch_id(launch_id)


def _single_result_stream(payload: dict[str, Any]) -> StreamingResponse:
    def generate():
        yield result_event(payload)

    return StreamingResponse(generate(), media_type="application/x-ndjson")


def _interview_memory_text(
    interview_session_id: int, payload: dict[str, Any], turns: list[dict[str, Any]]
) -> str:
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


def _merge_interview_weak_points(existing: list[str], incoming: list[str]) -> list[str]:
    return normalize_weak_points(incoming, existing)


def _build_interview_memory_summary(payload: dict[str, Any], turns: list[dict[str, Any]]) -> str:
    return build_stable_memory_summary(get_backend_store().read_user_profile(), payload, "simple")


def _truncate_memory_summary(current: str, new_block: str, max_chars: int = 1600) -> str:
    return str(new_block)[:max_chars] if new_block else str(current)[:max_chars]


def _apply_interview_result_to_context(
    context: Any,
    interview_session_id: int,
    payload: dict[str, Any],
    turns: list[dict[str, Any]],
    *,
    add_message: bool = True,
) -> bool:
    if payload.get("status") != "completed":
        return False
    memory_text = _interview_memory_text(interview_session_id, payload, turns)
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
        if add_message:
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
    return True


def _sync_interview_result_to_conversation(
    conversation_session_id: int | None,
    interview_session_id: int,
    payload: dict[str, Any],
    turns: list[dict[str, Any]],
) -> None:
    if payload.get("status") != "completed":
        return

    _apply_interview_profile_updates(interview_session_id, payload, conversation_session_id)

    if not conversation_session_id:
        return
    store = get_backend_store()
    saved = store.get_conversation(conversation_session_id)
    if not saved:
        return
    from ..agent.context import AgentContext

    context = AgentContext.from_dict(saved["context"])
    context.session_id = conversation_session_id
    if _apply_interview_result_to_context(context, interview_session_id, payload, turns):
        store.update_conversation(conversation_session_id, context.to_dict())


def _apply_interview_profile_updates(
    interview_session_id: int,
    payload: dict[str, Any],
    conversation_session_id: int | None = None,
) -> list[dict[str, Any]]:
    if payload.get("status") != "completed":
        return []
    store = get_backend_store()
    profile_write_enabled = store.is_profile_write_enabled()
    user_id = _memory_owner(None)
    if conversation_session_id:
        snapshot = store.load_memory_snapshot(session_id=conversation_session_id)
        if not snapshot["conversation"] or not snapshot["profileWriteEnabled"]:
            return []
        user_id = snapshot["userId"]
    if not profile_write_enabled:
        return []

    reflection = payload.get("reflection") or {}
    raw_weak_points = [
        str(item).strip()
        for item in (reflection.get("weakPoints") or reflection.get("weak_points") or [])
        if str(item).strip()
    ]
    weak_points = [w for w in raw_weak_points if is_actionable_weak_point(w)]
    overall_score = payload.get("overallScore")
    evidence_key = f"interview_session:{interview_session_id}"
    applied: list[dict[str, Any]] = []

    if overall_score is not None and int(overall_score) >= 85:
        weak_points = []

    if weak_points and not store.has_profile_event_by_evidence(
        evidence_key, user_id=user_id, path="interviewWeakPointItems"
    ):
        profile = store.read_user_profile(user_id)
        current_items = list(profile.get("interviewWeakPointItems") or [])
        next_items = merge_interview_weak_point_items(
            current_items,
            weak_points,
            session_id=interview_session_id,
            score=int(overall_score) if overall_score is not None else None,
            evidence_summary=str(reflection.get("suggestions") or ""),
        )
        result = store.commit_profile_update_if_changed(
            user_id=user_id,
            operation="update",
            path="interviewWeakPointItems",
            new_value=next_items,
            reason="面试复盘自动更新薄弱点",
            evidence=[evidence_key],
            confidence=0.78,
            session_id=conversation_session_id,
        )
        if result.get("applied"):
            applied.append(result)

    if overall_score is not None and int(overall_score) >= 85:
        if not store.has_profile_event_by_evidence(
            evidence_key, user_id=user_id, path="interviewWeakPointItems"
        ):
            profile = store.read_user_profile(user_id)
            current_items = list(profile.get("interviewWeakPointItems") or [])
            resolved = infer_resolved_weak_points(
                [str(w) for w in (profile.get("interviewWeakPoints") or [])],
                raw_weak_points,
                int(overall_score),
                payload.get("interviewType", "simple"),
            )
            if resolved:
                next_items = resolve_or_improve_weak_point_items(
                    current_items,
                    resolved,
                    session_id=interview_session_id,
                    score=int(overall_score),
                )
                result = store.commit_profile_update_if_changed(
                    user_id=user_id,
                    operation="update",
                    path="interviewWeakPointItems",
                    new_value=next_items,
                    reason=f"本次面试 ({overall_score} 分) 显示以下弱点已有改善：{'、'.join(resolved)}",
                    evidence=[evidence_key],
                    confidence=0.7,
                    session_id=conversation_session_id,
                )
                if result.get("applied"):
                    applied.append(result)

    if not store.has_profile_event_by_evidence(evidence_key, user_id=user_id, path="memorySummaryStructured"):
        profile = store.read_user_profile(user_id)
        current = profile.get("memorySummaryStructured") or {}
        next_summary = build_memory_summary_structured(profile, payload)
        new_text = render_memory_summary(next_summary)
        old_text = str(profile.get("memorySummary") or "").strip()
        if summary_changed_significantly(old_text, new_text):
            result = store.commit_profile_update_if_changed(
                user_id=user_id,
                operation="update",
                path="memorySummaryStructured",
                new_value=next_summary,
                reason="面试完成自动更新长期摘要",
                evidence=[evidence_key],
                confidence=0.72,
                session_id=conversation_session_id,
            )
            if result.get("applied"):
                applied.append(result)

    return applied
