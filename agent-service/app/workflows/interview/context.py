from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from ...data_store import get_data_store
from ...models import InterviewRequest, InterviewTurn, JobPosting
from .history import (
    get_interview_type_from_interview_session as _read_interview_type_from_interview_session,
    get_interview_type_from_session as _read_interview_type_from_session,
)


DEFAULT_CONTEXT_INTERVIEW_ROUNDS = 7
MAX_CONTEXT_INTERVIEW_ROUNDS = 20


@dataclass
class InterviewRuntimeContext:
    """Runtime context owned by InterviewAgent for one interview step."""

    request: InterviewRequest
    job_context: JobPosting | None
    target_role: str
    company_name: str | None
    plan_rounds: int
    interview_type: str = "simple"
    focus_instructions: list[str] | None = None
    avoid_instructions: list[str] | None = None
    custom_instructions: str | None = None
    competencies: list[dict] | None = None
    avoid_openings: list[str] = field(default_factory=list)
    history: list[InterviewTurn] = field(default_factory=list)
    answer: str = ""
    resume_text: str | None = None
    current_question: str | None = None
    answered_rounds: int = 0
    use_interview_memory: bool = False
    memory_sharing_enabled: bool = True
    memory_disabled_reason: str | None = None
    memory_profile_used: dict | None = None
    memory_resume_asset_used: dict | None = None


class InterviewContextBuilder:
    def __init__(
        self,
        *,
        default_rounds: int = DEFAULT_CONTEXT_INTERVIEW_ROUNDS,
        avoid_key: Callable[[str], str] | None = None,
    ) -> None:
        self.default_rounds = default_rounds
        self.avoid_key = avoid_key or _default_opening_key

    def build(self, request: InterviewRequest) -> InterviewRuntimeContext:
        job_context = self.resolve_job_context(request.target_job_id)
        if job_context:
            target_role = job_context.title
            company_name = job_context.company
        elif request.candidate:
            target_role = request.candidate.target_role
            company_name = None
        else:
            target_role = "目标岗位"
            company_name = None

        history = list(request.history or [])
        answer = request.answer or (history[-1].content if history else "")
        plan_rounds = request.rounds if request.rounds is not None and request.rounds > 0 else self.default_rounds

        interview_type = getattr(request, "interview_type", "simple") or "simple"
        if request.action == "reply" and interview_type == "simple":
            persisted = _read_interview_type_from_interview_session(request.interview_session_id)
            if not persisted:
                persisted = _read_interview_type_from_session(request.conversation_session_id)
            if persisted:
                interview_type = persisted

        focus_instructions = list(getattr(request, "focus_instructions", None) or [])
        resume_text = request.resume_text
        use_interview_memory = False
        memory_sharing_enabled = True
        memory_disabled_reason: str | None = None
        memory_profile_used: dict | None = None
        memory_resume_asset_used: dict | None = None
        requested_memory = getattr(request, "use_interview_memory", None)
        if requested_memory is False:
            memory_disabled_reason = "disabled_by_interview_request"
        else:
            from ...backend_store import get_backend_store

            snapshot = get_backend_store().load_memory_snapshot(session_id=request.conversation_session_id)
            memory_sharing_enabled = bool(snapshot.get("memoryEnabled", True))
            if not memory_sharing_enabled:
                memory_disabled_reason = "disabled_by_shared_memory"
            else:
                use_interview_memory = True
                profile = snapshot.get("userProfile") or {}
                memory_profile_used = profile
                items = profile.get("interviewWeakPointItems") or []
                weak_points = [
                    item["label"]
                    for item in items
                    if item.get("status") in {"active", "improving"}
                ]
                if not weak_points:
                    weak_points = [str(item).strip() for item in (profile.get("interviewWeakPoints") or []) if str(item).strip()]
                if weak_points:
                    focus_line = "结合过往面试薄弱点重点验证：" + "；".join(weak_points[:5])
                    if focus_line not in focus_instructions:
                        focus_instructions.append(focus_line)
                latest_asset = snapshot.get("latestResumeAsset") or {}
                if not resume_text and latest_asset.get("renderedMarkdown"):
                    resume_text = latest_asset.get("renderedMarkdown")
                    memory_resume_asset_used = latest_asset

        return InterviewRuntimeContext(
            request=request,
            job_context=job_context,
            target_role=target_role,
            company_name=company_name,
            plan_rounds=max(1, min(MAX_CONTEXT_INTERVIEW_ROUNDS, plan_rounds)),
            interview_type=interview_type,
            focus_instructions=focus_instructions or None,
            avoid_instructions=getattr(request, "avoid_instructions", None),
            custom_instructions=getattr(request, "custom_instructions", None),
            competencies=getattr(request, "competencies", None),
            avoid_openings=self.collect_avoid_opening_questions(request),
            history=history,
            answer=answer,
            resume_text=resume_text,
            current_question=self._last_agent_question(history),
            answered_rounds=self._answered_round_count(history),
            use_interview_memory=use_interview_memory,
            memory_sharing_enabled=memory_sharing_enabled,
            memory_disabled_reason=memory_disabled_reason,
            memory_profile_used=memory_profile_used,
            memory_resume_asset_used=memory_resume_asset_used,
        )

    def resolve_job_context(self, target_job_id: str | None) -> JobPosting | None:
        if not target_job_id:
            return None
        store = get_data_store()
        if str(target_job_id).startswith("sha256:"):
            from ...tools import get_job_detail

            try:
                detail = get_job_detail(canonical_job_id=str(target_job_id))
                clean = {k: v for k, v in detail.items() if k != "jobRef"}
                return JobPosting.model_validate(clean)
            except ValueError:
                return None
        for job in store.load_jobs():
            if job.id == target_job_id:
                return job
        return None

    def collect_avoid_opening_questions(self, request: InterviewRequest) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for raw in list(request.avoid_first_questions or []):
            self._append_unique(out, seen, raw)

        sid = request.conversation_session_id
        if sid:
            from ...agent.context import AgentContext
            from ...backend_store import get_backend_store

            saved = get_backend_store().get_conversation(sid)
            if saved:
                ctx = AgentContext.from_dict(saved["context"])
                for item in getattr(ctx, "interview_opening_question_history", None) or []:
                    self._append_unique(out, seen, item)
        return out[:15]

    def _append_unique(self, out: list[str], seen: set[str], raw: str | None) -> None:
        text = (raw or "").strip()
        if not text:
            return
        key = self.avoid_key(text)
        if key not in seen:
            seen.add(key)
            out.append(text)

    @staticmethod
    def _last_agent_question(history: list[InterviewTurn]) -> str | None:
        for turn in reversed(history):
            if turn.speaker == "agent" and turn.content:
                return turn.content
        return None

    @staticmethod
    def _answered_round_count(history: list[InterviewTurn]) -> int:
        return sum(1 for turn in history if turn.speaker == "candidate" and str(turn.content or "").strip())


def _default_opening_key(text: str) -> str:
    return re.sub(r"[\s，。,.、；;：:\"\"''（）()\[\]【】]+", "", (text or "").lower())[:200]


