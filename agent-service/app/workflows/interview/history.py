from __future__ import annotations

from ...agent.context import AgentContext
from ...backend_store import get_backend_store
from ...models import InterviewRequest
from .questioning import norm_opening_key


def collect_avoid_opening_questions(request: InterviewRequest) -> list[str]:
    """Merge explicit avoid-list with prior opening questions from the same chat session."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in list(request.avoid_first_questions or []):
        text = (raw or "").strip()
        if not text:
            continue
        key = norm_opening_key(text)
        if key not in seen:
            seen.add(key)
            out.append(text)

    session_id = request.conversation_session_id
    if session_id:
        saved = get_backend_store().get_conversation(session_id)
        if saved:
            context = AgentContext.from_dict(saved["context"])
            for item in getattr(context, "interview_opening_question_history", None) or []:
                text = (item or "").strip()
                if not text:
                    continue
                key = norm_opening_key(text)
                if key not in seen:
                    seen.add(key)
                    out.append(text)
    return out[:15]


def append_opening_to_conversation_session(conversation_session_id: int | None, opening_question: str) -> None:
    question = (opening_question or "").strip()
    if not conversation_session_id or not question:
        return

    store = get_backend_store()
    saved = store.get_conversation(conversation_session_id)
    if not saved:
        return

    context = AgentContext.from_dict(saved["context"])
    history = list(getattr(context, "interview_opening_question_history", None) or [])
    if question not in history:
        history.append(question)
    context.interview_opening_question_history = history[-12:]
    store.update_conversation(conversation_session_id, context.to_dict())


def get_interview_type_from_session(conversation_session_id: int | None) -> str | None:
    if not conversation_session_id:
        return None
    saved = get_backend_store().get_conversation(conversation_session_id)
    if not saved:
        return None
    context = AgentContext.from_dict(saved["context"])
    return getattr(context, "interview_plan_type", None) or None


def get_interview_type_from_interview_session(interview_session_id: int | None) -> str | None:
    if not interview_session_id:
        return None
    row = get_backend_store().get_interview_session(interview_session_id)
    if not row:
        return None
    try:
        import json
        meta = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(meta, dict):
        return None
    state = meta.get("interview_state") or {}
    plan_spec = state.get("plan_spec") if isinstance(state, dict) else None
    if isinstance(plan_spec, dict) and plan_spec.get("interview_type"):
        return str(plan_spec["interview_type"])
    return meta.get("interview_type") or meta.get("interviewType") or None


def persist_interview_type_to_session(conversation_session_id: int | None, interview_type: str) -> None:
    if not conversation_session_id or not interview_type:
        return
    store = get_backend_store()
    saved = store.get_conversation(conversation_session_id)
    if not saved:
        return
    context = AgentContext.from_dict(saved["context"])
    context.interview_plan_type = interview_type
    store.update_conversation(conversation_session_id, context.to_dict())


def save_interview_state(conversation_session_id: int | None, state) -> None:
    if not conversation_session_id:
        return
    from .interview_store import ConversationInterviewStateStore, InterviewStateRef

    ConversationInterviewStateStore().save(InterviewStateRef("conversation", conversation_session_id), state)


def load_interview_state(conversation_session_id: int | None) -> dict | None:
    if not conversation_session_id:
        return None
    from .interview_store import ConversationInterviewStateStore, InterviewStateRef

    return ConversationInterviewStateStore().load(InterviewStateRef("conversation", conversation_session_id))

