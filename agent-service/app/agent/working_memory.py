"""Structured working memory for the current session task state.

Four-layer context model (iter3):
  1. Short-term  — recent dialogue turns (conversation_messages, windowed in composer)
  2. Working     — this module; current task anchors (resume, job, interview, role)
  3. Session     — memory_summary, artifacts, tool_results (summarized refs in composer)
  4. Long-term   — user_profile / profile_summary (confirmed cross-session facts)
"""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from .context import AgentContext


def _infer_current_task(context: AgentContext) -> str | None:
    if context.active_interview_session_id:
        return "interview_practice"
    if context.pending_tool_confirmation:
        return "tool_confirmation"
    if context.plan and context.get_pending_steps():
        pending = context.get_pending_steps()[0].tool_name
        task_map = {
            "match_jobs": "job_matching",
            "search_jobs": "job_search",
            "search_external_jobs": "job_search",
            "generate_resume": "resume_optimization",
            "start_interview": "interview_start",
        }
        return task_map.get(pending, "in_progress")
    if "interview" in context.completed_workflows:
        return "interview_done"
    if context.target_job_id:
        return "job_focused"
    if context.active_resume_asset_id or context.get_active_artifact("resume"):
        return "resume_ready"
    return None


def _build_constraints(context: AgentContext) -> dict[str, str]:
    constraints: dict[str, str] = {}
    candidate = context.candidate or {}
    if candidate.get("preferredCity"):
        constraints["city"] = str(candidate["preferredCity"])
    profile = context.user_profile or {}
    basic = profile.get("basicInfo") or {}
    if basic.get("experienceLevel") and "experienceLevel" not in constraints:
        constraints["experienceLevel"] = str(basic["experienceLevel"])
    portrait = context.portrait or {}
    cities = portrait.get("preferredCities") or (profile.get("careerGoals") or {}).get("preferredCities") or []
    if cities and "city" not in constraints:
        constraints["city"] = str(cities[0])
    return constraints


def refresh_working_memory(context: AgentContext) -> dict[str, Any]:
    """Rebuild working_memory from legacy scattered fields and candidate overlay."""
    wm: dict[str, Any] = dict(context.working_memory or {})

    if context.active_resume_asset_id is not None:
        wm["activeResumeAssetId"] = context.active_resume_asset_id

    resume = context.get_active_artifact("resume")
    if resume:
        file_name = resume.get("fileName") or resume.get("title")
        if file_name:
            wm["activeResumeFileName"] = str(file_name)

    if context.active_interview_session_id is not None:
        wm["activeInterviewSessionId"] = context.active_interview_session_id
    elif "activeInterviewSessionId" in wm and context.active_interview_session_id is None:
        wm.pop("activeInterviewSessionId", None)

    job_ref = wm.get("activeJobRef") if isinstance(wm.get("activeJobRef"), dict) else {}
    if context.target_job_id:
        job_ref = {**job_ref, "jobId": context.target_job_id}
    elif not job_ref:
        job_ref = {}
    if job_ref:
        wm["activeJobRef"] = job_ref
    elif "activeJobRef" in wm and not context.target_job_id:
        wm.pop("activeJobRef", None)

    candidate = context.candidate or {}
    session_override = bool(wm.get("sessionTargetRoleOverride"))
    if session_override and wm.get("targetRole"):
        pass
    else:
        target_role = candidate.get("targetRole")
        if target_role:
            wm["targetRole"] = str(target_role)

    current_task = _infer_current_task(context)
    if current_task:
        wm["currentTask"] = current_task

    constraints = _build_constraints(context)
    if constraints:
        wm["constraints"] = constraints

    context.working_memory = wm
    return wm


def apply_active_job_from_match(context: AgentContext, match: dict[str, Any]) -> None:
    """Set active job ref from a match_jobs result item."""
    job_id = match.get("jobId") or match.get("job_id")
    if not job_id:
        return
    context.target_job_id = str(job_id)

    job_ref_payload = match.get("jobRef") if isinstance(match.get("jobRef"), dict) else {}
    snapshot = match.get("jobSnapshot") if isinstance(match.get("jobSnapshot"), dict) else {}

    active_ref: dict[str, Any] = {
        "jobId": str(job_id),
        "canonicalJobId": job_ref_payload.get("canonicalJobId") or snapshot.get("canonicalJobId"),
        "title": snapshot.get("title") or job_ref_payload.get("title") or match.get("title") or _title_from_summary(match.get("summary")),
        "company": snapshot.get("company") or job_ref_payload.get("company") or "",
    }
    active_ref = {k: v for k, v in active_ref.items() if v}

    wm = dict(context.working_memory or {})
    wm["activeJobRef"] = active_ref
    context.working_memory = wm
    refresh_working_memory(context)


def set_session_target_role(context: AgentContext, role: str) -> None:
    """Update session-scoped target role without mutating long-term user_profile."""
    from .session_target_role import is_plausible_target_role

    role = role.strip()
    if not role or not is_plausible_target_role(role):
        return
    from ..job_search_cache import clear_search_cache

    clear_search_cache()
    candidate = dict(context.candidate or {})
    candidate["targetRole"] = role
    context.candidate = candidate
    wm = dict(context.working_memory or {})
    wm["targetRole"] = role
    wm["sessionTargetRoleOverride"] = True
    context.working_memory = wm
    refresh_working_memory(context)


def working_memory_summary(context: AgentContext) -> str:
    """Human-readable one-block summary for trace, logs, and composer."""
    wm = refresh_working_memory(context)
    if not wm:
        return "No active working memory yet."

    parts: list[str] = []
    if wm.get("targetRole"):
        parts.append(f"targetRole={wm['targetRole']}")
    if wm.get("currentTask"):
        parts.append(f"currentTask={wm['currentTask']}")

    resume_id = wm.get("activeResumeAssetId")
    resume_name = wm.get("activeResumeFileName")
    if resume_id is not None:
        label = f"resume#{resume_id}"
        if resume_name:
            label += f" ({resume_name})"
        parts.append(f"activeResume={label}")

    job_ref = wm.get("activeJobRef") if isinstance(wm.get("activeJobRef"), dict) else None
    if job_ref:
        title = job_ref.get("title") or job_ref.get("jobId") or "job"
        company = job_ref.get("company")
        job_line = f"activeJob={title}"
        if company:
            job_line += f" @ {company}"
        if job_ref.get("jobId"):
            job_line += f" [id={job_ref['jobId']}]"
        parts.append(job_line)

    if wm.get("activeMatchReportId") is not None:
        parts.append(f"activeMatchReportId={wm['activeMatchReportId']}")

    interview_id = wm.get("activeInterviewSessionId")
    if interview_id is not None:
        parts.append(f"activeInterviewSessionId={interview_id}")

    constraints = wm.get("constraints") if isinstance(wm.get("constraints"), dict) else None
    if constraints:
        bits = [f"{k}={v}" for k, v in constraints.items()]
        parts.append("constraints: " + ", ".join(bits))

    return " | ".join(parts) if parts else "Working memory initialized."


def _title_from_summary(summary: Any) -> str:
    if not summary:
        return ""
    text = str(summary).strip()
    if "—" in text:
        return text.split("—", 1)[0].strip()
    if " - " in text:
        return text.split(" - ", 1)[0].strip()
    return text[:80]
