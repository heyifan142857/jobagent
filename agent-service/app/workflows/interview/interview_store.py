from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class InterviewStateRef:
    kind: Literal["conversation", "interview_session"]
    id: int


class InterviewStateStore:
    """Abstract store for persisting interview session state across rounds."""

    def save(self, ref: InterviewStateRef, state) -> None:
        raise NotImplementedError

    def load(self, ref: InterviewStateRef) -> dict | None:
        raise NotImplementedError


class ConversationInterviewStateStore(InterviewStateStore):
    """Persists interview state to the chat conversation's AgentContext."""

    def save(self, ref: InterviewStateRef, state) -> None:
        from ...agent.context import AgentContext
        from ...backend_store import get_backend_store

        store = get_backend_store()
        saved = store.get_conversation(ref.id)
        if not saved:
            return
        context = AgentContext.from_dict(saved["context"])
        context_dict = context.to_dict()
        context_dict["interview_state"] = serialize_interview_state(state)
        store.update_conversation(ref.id, context_dict)

    def load(self, ref: InterviewStateRef) -> dict | None:
        if not ref.id:
            return None
        from ...backend_store import get_backend_store

        saved = get_backend_store().get_conversation(ref.id)
        if not saved:
            return None
        context = saved["context"]
        return context.get("interview_state")


class InterviewSessionStateStore(InterviewStateStore):
    """Persists interview state to the interview session's metadata_json."""

    def save(self, ref: InterviewStateRef, state) -> None:
        from ...backend_store import get_backend_store

        store = get_backend_store()
        row = store.get_interview_session(ref.id)
        if not row:
            return
        meta = _parse_json(row["metadata_json"])

        if state.plan_spec is not None:
            meta["interview_type"] = state.plan_spec.interview_type
        meta["interview_state"] = serialize_interview_state(state)
        store.update_interview_session_metadata(ref.id, meta)

    def load(self, ref: InterviewStateRef) -> dict | None:
        if not ref.id:
            return None
        from ...backend_store import get_backend_store

        row = get_backend_store().get_interview_session(ref.id)
        if not row:
            return None
        meta = _parse_json(row["metadata_json"])
        return meta.get("interview_state")


class DefaultInterviewStateStore(InterviewStateStore):
    """Composite store that dispatches by InterviewStateRef.kind."""

    def save(self, ref: InterviewStateRef, state) -> None:
        if ref.kind == "conversation":
            ConversationInterviewStateStore().save(ref, state)
        elif ref.kind == "interview_session":
            InterviewSessionStateStore().save(ref, state)

    def load(self, ref: InterviewStateRef) -> dict | None:
        if ref.kind == "conversation":
            return ConversationInterviewStateStore().load(ref)
        elif ref.kind == "interview_session":
            return InterviewSessionStateStore().load(ref)
        return None


def serialize_interview_state(state) -> dict[str, Any]:
    return {
        "plan_spec": _serialize_plan_spec(state.plan_spec),
        "competency_states": [
            {
                "spec_id": cs.spec_id,
                "status": cs.status,
                "score": cs.score,
                "attempts": cs.attempts,
                "last_question": cs.last_question,
                "evidence": list(cs.evidence),
            }
            for cs in state.competency_states
        ],
        "current_competency_id": state.current_competency_id,
        "asked_questions": list(state.asked_questions),
        "answered_rounds": state.answered_rounds,
        "execution_plan": state.execution_plan.to_dict() if state.execution_plan else None,
    }


def _serialize_plan_spec(plan_spec) -> dict[str, Any] | None:
    if plan_spec is None:
        return None
    profile = plan_spec.prompt_profile
    return {
        "id": plan_spec.id,
        "title": plan_spec.title,
        "interview_type": plan_spec.interview_type,
        "target_role": plan_spec.target_role,
        "target_rounds": plan_spec.target_rounds,
        "source": plan_spec.source,
        "user_instructions": plan_spec.user_instructions,
        "prompt_profile": {
            "id": profile.id,
            "name": profile.name,
            "source": profile.source,
            "tone": profile.tone,
            "question_style": profile.question_style,
            "focus_instructions": list(profile.focus_instructions),
            "avoid_instructions": list(profile.avoid_instructions),
            "scoring_instructions": list(profile.scoring_instructions),
            "reflection_instructions": list(profile.reflection_instructions),
            "custom_instructions": profile.custom_instructions,
        } if profile else None,
        "competencies": [
            {
                "id": c.id,
                "name": c.name,
                "category": c.category,
                "description": c.description,
                "source": c.source,
                "weight": c.weight,
                "required": c.required,
                "question_style": c.question_style,
                "rubric": list(c.rubric),
                "probe_hints": list(c.probe_hints),
            }
            for c in plan_spec.competencies
        ],
    }


def _parse_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
