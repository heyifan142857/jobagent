from __future__ import annotations

from typing import Any

from ...models import CandidateProfile, InterviewRequest, ResumeRequest
from .context_access import candidate_from_session as _candidate_from_session
from .context_access import fallback_candidate as _fallback_candidate
from .context_access import load_context as _load_context
from .context_access import resume_text_from_session as _resume_text_from_session


def _run_match_jobs(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_role: str | None = None,
    limit: int = 15,
    session_id: int | None = None,
    preferred_city: str | None = None,
    use_external_jobs: bool | None = None,
    **extra: Any,
) -> dict:
    from .match_events import iter_match_events_as_dict, iter_match_tool_events

    args: dict[str, Any] = {
        "candidate": candidate,
        "resume_text": resume_text,
        "target_role": target_role,
        "limit": limit,
        "session_id": session_id,
        "preferred_city": preferred_city,
        **extra,
    }
    if use_external_jobs is not None:
        args["use_external_jobs"] = use_external_jobs
    return iter_match_events_as_dict(iter_match_tool_events(args))


def _build_resume_request(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_job_id: str | None = None,
    session_id: int | None = None,
    job_snapshot: dict | None = None,
    phase: str | None = None,
    review_session_id: str | None = None,
    reviewSessionId: str | None = None,
    target_role: str | None = None,
    resume_asset_id: int | None = None,
    modification_request: str | None = None,
    modificationRequest: str | None = None,
    supplement_text: str | None = None,
    supplementText: str | None = None,
    auto_review: bool = True,
    skip_clarification: bool = False,
    **_: Any,
) -> ResumeRequest:
    """Build a resume request anchored to the session's latest active draft."""
    context = _load_context(session_id)
    resume_text = (
        resume_text
        or (context.active_resume_text() if context else None)
        or _resume_text_from_session(session_id)
    )
    candidate = candidate or _candidate_from_session(session_id) or _fallback_candidate(target_role)
    if not isinstance(candidate, dict):
        candidate = _fallback_candidate(target_role)
    profile = CandidateProfile.model_validate(candidate)
    if target_role and target_role.strip():
        profile = profile.model_copy(update={"target_role": target_role.strip()})

    instruction = (modification_request or modificationRequest or "").strip()
    prior_result = (context.tool_results.get("generate_resume") or {}) if context else {}
    if not instruction and isinstance(prior_result, dict) and prior_result.get("optimizedResume") and context:
        messages = context.conversation_messages or context.history
        last_user = next(
            (str(m.get("content") or "").strip() for m in reversed(messages) if m.get("role") == "user"),
            "",
        )
        generic_starts = ("帮我优化", "优化一下简历", "帮我优化一下简历")
        if last_user and len(last_user) < 600 and not last_user.startswith(generic_starts):
            instruction = last_user

    supplement = (supplement_text or supplementText or "").strip()
    if supplement:
        resume_text = "\n\n".join(filter(None, [resume_text, f"【用户补充的真实经历】\n{supplement}"]))

    effective_phase = phase or "draft"
    plan_mode = "off"
    if effective_phase == "draft":
        # Do not interrupt a combined workflow, an explicit skip, or a style-only edit.
        skip = skip_clarification or any(
            word in instruction for word in ("跳过", "直接生成", "不要追问", "无需补充")
        )
        needs_details = not instruction or any(
            word in instruction
            for word in (
                "优化",
                "量化",
                "指标",
                "数据",
                "补充",
                "突出",
                "细节",
                "成果",
                "职责",
                "丰富",
            )
        )
        if skip or supplement:
            plan_mode = "continue"
        elif needs_details:
            plan_mode = "chat"
    return ResumeRequest(
        candidate=profile,
        resume_text=resume_text,
        target_job_id=target_job_id,
        structured_resume=None,
        job_snapshot=job_snapshot,
        resume_asset_id=resume_asset_id,
        conversation_session_id=session_id,
        phase=effective_phase,
        review_session_id=review_session_id or reviewSessionId,
        plan_mode=plan_mode,
        auto_review=bool(auto_review) if effective_phase == "draft" else False,
        edit_instructions=instruction or None,
    )


def _run_generate_resume(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_job_id: str | None = None,
    session_id: int | None = None,
    job_snapshot: dict | None = None,
    phase: str | None = None,
    review_session_id: str | None = None,
    reviewSessionId: str | None = None,
    **extra: Any,
) -> dict:
    from .resume_events import iter_resume_events_as_dict

    request = _build_resume_request(
        candidate=candidate,
        resume_text=resume_text,
        target_job_id=target_job_id,
        session_id=session_id,
        job_snapshot=job_snapshot,
        phase=phase,
        review_session_id=review_session_id,
        reviewSessionId=reviewSessionId,
        **extra,
    )
    return iter_resume_events_as_dict(request)


def _run_start_interview(
    candidate: dict | None = None,
    resume_text: str | None = None,
    target_job_id: str | None = None,
    target_role: str | None = None,
    targetRole: str | None = None,
    target_company: str | None = None,
    targetCompany: str | None = None,
    rounds: int = 7,
    session_id: int | None = None,
    interviewType: str | None = None,
    focusInstructions: list[str] | None = None,
    customInstructions: str | None = None,
    useInterviewMemory: bool | None = None,
    **_: Any,
) -> dict:
    from .interview_events import iter_interview_start_events_as_dict

    resume_text = resume_text or _resume_text_from_session(session_id)
    candidate = candidate or _candidate_from_session(session_id) or _fallback_candidate()
    if not isinstance(candidate, dict):
        candidate = _fallback_candidate()
    effective_role = (targetRole or target_role or "").strip()
    if effective_role and not (candidate.get("targetRole") or candidate.get("target_role")):
        candidate["targetRole"] = effective_role
    effective_company = (targetCompany or target_company or "").strip()
    focus = list(focusInstructions or [])
    if effective_company:
        company_focus = f"目标公司：{effective_company}"
        if company_focus not in focus:
            focus.append(company_focus)
    profile = CandidateProfile.model_validate(candidate)
    try:
        rounds_n = max(3, min(20, int(rounds)))
    except (TypeError, ValueError):
        rounds_n = 7
    request = InterviewRequest(
        action="start",
        candidate=profile,
        target_job_id=target_job_id,
        resume_text=resume_text,
        rounds=rounds_n,
        conversation_session_id=session_id,
        interview_type=interviewType or "simple",
        focus_instructions=focus,
        custom_instructions=customInstructions,
        use_interview_memory=useInterviewMemory,
    )
    return iter_interview_start_events_as_dict(request)
