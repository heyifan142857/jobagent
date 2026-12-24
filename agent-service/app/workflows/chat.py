import logging
import threading
import uuid
from weakref import WeakValueDictionary
from collections.abc import Iterator
from typing import Any

from ..agent import AgentContext, get_global_registry
from ..agent.cross_session_retrieval import attach_cross_session_history
from ..agent.multi_agent import MultiAgentOrchestrator
from ..backend_store import get_backend_store
from ..domain.profile.summary import build_profile_summary
from ..llm import NarrativeEngine
from ..logging_config import request_id_var
from ..models import ChatRequest, ChatResponse, TraceStep
from ..services import get_context_factory, get_interview_chat_bridge
from ..services.interview_chat_bridge import user_requests_exit_interview

logger = logging.getLogger(__name__)

# Backward-compatible re-exports for tests and API routes.
_user_requests_exit_interview = user_requests_exit_interview


# ── Per-session lock ──────────────────────────────────────────────────────
# Holders and waiters keep strong references until they leave the critical section.
_session_locks = WeakValueDictionary()
_session_locks_guard = threading.Lock()


def _acquire_session_lock(session_id: int | None):
    if session_id is None:
        return None
    with _session_locks_guard:
        lock = _session_locks.get(session_id)
        if lock is None:
            lock = threading.Lock()
            _session_locks[session_id] = lock
    lock.acquire()
    return lock


def _release_session_lock(lock):
    if lock is not None:
        lock.release()


def _build_profile_summary(profile: dict | None) -> str:
    return build_profile_summary(profile, fallback="")


def abandon_conversation_interviews(conversation_session_id: int) -> None:
    get_interview_chat_bridge().abandon_conversation(conversation_session_id)


def _memory_context_trace(context: AgentContext) -> TraceStep:
    profile = context.user_profile or {}
    goals = profile.get("careerGoals") or {}
    latest_resume = context.get_active_artifact("resume")
    pending_count = 0
    try:
        pending_count = len(get_backend_store().list_pending_profile_updates(user_id=context.profile_user_id or "default-user"))
    except Exception:
        pending_count = 0
    summary = (
        "已读取长期画像、会话画像和可用简历资产。"
        if context.memory_sharing_enabled
        else "共享记忆已关闭，本次仅使用当前会话上下文。"
    )
    return TraceStep(
        step="memory.context",
        status="completed",
        summary=summary,
        toolCalls=[],
        warnings=[],
        metadata={
            "memorySharingEnabled": context.memory_sharing_enabled,
            "profileWriteEnabled": context.profile_write_enabled,
            "targetRoles": list(goals.get("targetRoles") or [])[:5],
            "skillCount": len(profile.get("skills") or []),
            "interviewWeakPointCount": len(profile.get("interviewWeakPoints") or []),
            "activeResumeAssetId": context.active_resume_asset_id,
            "activeResumeTitle": latest_resume.get("title") if isinstance(latest_resume, dict) else None,
            "pendingMemoryUpdateCount": pending_count,
        },
    )


def _ensure_task_id() -> str:
    current = request_id_var.get(None)
    if current and current != "no-request":
        return current
    new_id = str(uuid.uuid4())
    request_id_var.set(new_id)
    return new_id


def _iter_direct_chat_response_events(engine: NarrativeEngine, response: ChatResponse) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
    for step in response.trace:
        yield "trace", step
    yield "trace", TraceStep(
        step="agent.answer",
        status="running",
        summary="正在组织回答...",
        toolCalls=[],
        warnings=[],
    )
    for delta in engine.chunk_text(response.message):
        yield "delta", delta
    completed = TraceStep(
        step="agent.answer",
        status="completed",
        summary="回答已生成。",
        toolCalls=[],
        warnings=[],
    )
    response.trace.append(completed)
    yield "trace", completed
    yield "result", response


def _apply_chat_preferences(context: AgentContext, request: ChatRequest) -> None:
    if request.cross_session_retrieval_enabled is None:
        return
    wm = dict(context.working_memory or {})
    wm["crossSessionRetrievalEnabled"] = request.cross_session_retrieval_enabled
    context.working_memory = wm


def _confirmed_tool_action(request: ChatRequest) -> dict[str, Any] | None:
    action = request.confirmed_action or {}
    if not isinstance(action, dict):
        return None
    action_type = str(action.get("actionType") or "")
    return action if action_type.startswith("confirm_tool:") else None


def iter_chat_events(request: ChatRequest) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
    task_id = _ensure_task_id()
    logger.info(
        "workflow.chat.start taskId=%s messageChars=%s historyCount=%s hasCandidate=%s resumeChars=%s targetJobId=%s",
        task_id,
        len(request.message),
        len(request.history),
        request.candidate is not None,
        len(request.resume_text or ""),
        request.target_job_id,
    )
    engine = NarrativeEngine()
    registry = get_global_registry()
    orchestrator = MultiAgentOrchestrator(engine=engine, registry=registry)
    interview_bridge = get_interview_chat_bridge()

    session_lock = _acquire_session_lock(request.session_id)
    try:
        context = _load_or_create_context(request)
        _apply_chat_preferences(context, request)
        yield "trace", _memory_context_trace(context)
        attach_cross_session_history(context, request.message)
        forced = interview_bridge.try_force_start(request, context)
        if forced is not None:
            _save_context(context)
            forced.session_id = context.session_id
            yield from _iter_direct_chat_response_events(engine, forced)
            logger.info("workflow.chat.force_interview_start session=%s", context.session_id)
            return

        confirmed_tool = _confirmed_tool_action(request)
        if confirmed_tool is not None:
            pending = context.pending_tool_confirmation or {}
            token = pending.get("confirmationId")
            tool = pending.get("tool")
            if (
                token and tool and context.session_id is not None and context.chat_revision is not None
                and confirmed_tool.get("confirmationId") == token
                and confirmed_tool.get("actionType") == f"confirm_tool:{tool}"
            ):
                get_backend_store().claim_confirmation(context.session_id, context.chat_revision, tool, token)
                context.chat_revision += 1
            for event, payload in orchestrator.run_confirmed_tool(context, request.message, confirmed_tool):
                if event == "result" and isinstance(payload, ChatResponse):
                    _save_context(context)
                    payload.session_id = context.session_id
                yield event, payload
            logger.info("workflow.chat.confirmed_tool session=%s action=%s", context.session_id, confirmed_tool.get("actionType"))
            return

        early = interview_bridge.try_reply(request, context)
        if early is not None:
            _save_context(context)
            early.session_id = context.session_id
            yield from _iter_direct_chat_response_events(engine, early)
            logger.info("workflow.chat.interview_reply session=%s interviewBackend=%s", context.session_id, early.interview_session_backend_id)
            return

        for event, payload in orchestrator.run(context=context, message=request.message):
            if event == "result" and isinstance(payload, ChatResponse):
                # save_after_chat may create the first session id.
                _save_context(context)
                payload.session_id = context.session_id
            yield event, payload
        logger.info("workflow.chat.end taskId=%s mode=%s", task_id, engine.mode)
    finally:
        _release_session_lock(session_lock)


def run_chat(request: ChatRequest) -> ChatResponse:
    final_result: ChatResponse | None = None
    for event, payload in iter_chat_events(request):
        if event == "result":
            final_result = payload

    if final_result is None:
        raise ValueError("Chat workflow did not produce a result")

    return final_result


def _load_or_create_context(request: ChatRequest) -> AgentContext:
    return get_context_factory().load_for_chat(request)


def _save_context(context: AgentContext) -> None:
    get_context_factory().save_after_chat(context)
