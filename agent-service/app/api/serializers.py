import json
from typing import Any

from ..backend_store import get_backend_store
from ..data_store import get_data_store
from ..models import CandidateProfile, ChatRequest

from .interview_sync import interview_response, patch_conversation_active_interview, persist_interview


def dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True)
    return value


def trace_list(trace: list[Any]) -> list[dict[str, Any]]:
    return [dump(item) for item in trace or []]


def optional_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def candidate_from_payload(payload: dict[str, Any]) -> CandidateProfile:
    from ..target_role_normalize import normalize_target_role

    data = dict(payload)
    tr = data.get("targetRole") if "targetRole" in data else data.get("target_role")
    if isinstance(tr, str):
        data["targetRole"] = normalize_target_role(tr)
    return CandidateProfile.model_validate(data)


def job_map() -> dict[str, dict[str, Any]]:
    return {job.id: job.model_dump(by_alias=True) for job in get_data_store().load_jobs()}


def job_summary(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job.get("id"),
        "title": job.get("title"),
        "company": job.get("company"),
        "city": job.get("city"),
        "jobType": job.get("jobType"),
        "skills": job.get("skills") or [],
        "educationRequirement": job.get("educationRequirement"),
        "description": job.get("description"),
        "tags": job.get("tags") or [],
        "url": job.get("url") or "",
    }


def job_summary_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    ref = snapshot.get("jobRef") or {}
    return {
        "id": ref.get("providerJobId") or "",
        "title": snapshot.get("title") or ref.get("title") or "",
        "company": snapshot.get("company") or ref.get("company") or "",
        "city": "",
        "jobType": "",
        "skills": snapshot.get("skills") or [],
        "educationRequirement": "",
        "description": snapshot.get("summaryOrJD") or "",
        "tags": [],
        "url": (ref.get("url") or "") if isinstance(ref, dict) else "",
    }


def match_response(candidate_id: int | None, response: Any, persist: bool = True) -> dict[str, Any]:
    jobs = job_map()
    trace = trace_list(response.trace)
    root_profile_hints: list[dict[str, Any]] = []
    if hasattr(response, "model_dump"):
        root_profile_hints = response.model_dump(by_alias=True).get("profileUpdateHints") or []
    matches = []
    for item in response.matches:
        raw = item.model_dump(by_alias=True)
        snapshot = raw.get("jobSnapshot")
        job_ref = raw.get("jobRef") or ((snapshot or {}).get("jobRef"))
        persist_key = (job_ref or {}).get("canonicalJobId") or raw["jobId"]
        job = jobs.get(raw["jobId"])
        if job is None:
            if snapshot:
                job_summary_payload = job_summary_from_snapshot(snapshot)
            else:
                summary_text = str(raw.get("summary") or "").strip()
                title_guess = summary_text.split("（")[0].strip()[:80] if summary_text else ""
                job_summary_payload = {
                    "id": str(raw["jobId"]),
                    "title": title_guess or str(raw["jobId"]),
                    "company": "",
                    "city": "",
                    "jobType": "",
                    "skills": [],
                    "educationRequirement": "",
                    "description": summary_text or "",
                    "tags": [],
                    "url": "",
                }
        else:
            job_summary_payload = job_summary(job)
        matches.append(
            {
                "job": job_summary_payload,
                "score": raw["score"],
                "summary": raw["summary"],
                "strengths": raw.get("strengths") or [],
                "gapAnalysis": raw.get("gapAnalysis") or [],
                "jobRef": job_ref,
                "jobSnapshot": snapshot,
                "profileUpdateHints": raw.get("profileUpdateHints") or [],
            }
        )
        if persist:
            get_backend_store().save_match_report(
                candidate_id=candidate_id,
                job_id=persist_key,
                score=raw["score"],
                summary=raw["summary"],
                strengths=raw.get("strengths") or [],
                gap_analysis=raw.get("gapAnalysis") or [],
                trace=trace,
                job_snapshot=snapshot,
            )
    return {
        "candidateId": candidate_id,
        "matches": matches,
        "trace": trace,
        "warnings": response.warnings,
        "profileUpdateHints": root_profile_hints,
    }


def resume_response(candidate_id: int | None, target_job_id: str | None, response: Any, persist: bool = True) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    optimized = payload.get("optimizedResume") or payload.get("targetedResume") or payload.get("baseResume")
    asset_id = None
    if persist and optimized:
        asset_id = get_backend_store().save_resume_asset(
            candidate_id=candidate_id,
            target_job_id=target_job_id,
            source_type="GENERATED_OPTIMIZED",
            structured_content=payload.get("structuredResume"),
            rendered_markdown=optimized.get("markdown"),
        )
    return {
        "candidateId": candidate_id,
        "baseResumeAssetId": asset_id,
        "targetedResumeAssetId": asset_id,
        "optimizedResumeAssetId": asset_id,
        "structuredResume": payload.get("structuredResume"),
        "baseResume": payload.get("baseResume"),
        "targetedResume": payload.get("targetedResume"),
        "optimizedResume": payload.get("optimizedResume"),
        "jobDescription": payload.get("jobDescription"),
        "gapAnalysis": payload.get("gapAnalysis"),
        "modifications": payload.get("modifications") or [],
        "atsKeywords": payload.get("atsKeywords") or [],
        "qualityChecks": payload.get("qualityChecks") or [],
        "suggestions": payload.get("suggestions") or [],
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
    }


def chat_interview_metadata(payload: ChatRequest) -> dict[str, Any]:
    action = payload.confirmed_action or {}
    if not isinstance(action, dict) or action.get("actionType") != "start_interview":
        return {"source": "chat", "deliveryMode": "chat_quick", "interviewType": "simple"}
    config = action.get("interviewConfig") or {}
    if not isinstance(config, dict):
        config = {}
    interview_type = str(config.get("interviewType") or "simple").strip() or "simple"
    if interview_type == "custom":
        interview_type = "simple"
    metadata: dict[str, Any] = {
        "source": "chat",
        "deliveryMode": action.get("deliveryMode") or "chat_quick",
        "interviewType": interview_type,
    }
    for source_key, target_key in (
        ("recommendationReason", "recommendationReason"),
        ("targetCompany", "targetCompany"),
        ("targetRole", "targetRole"),
    ):
        value = config.get(source_key)
        if value:
            metadata[target_key] = value
    return metadata


def chat_response(
    response: Any,
    *,
    candidate_id: int | None,
    target_job_id: str | None,
    resume_text: str | None,
    interview_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    chat_session_id = payload.get("sessionId")
    interview_dict: dict[str, Any] | None = None
    if response.interview:
        if response.interview_session_backend_id is not None:
            interview_dict = interview_response(response.interview_session_backend_id, response.interview)
            iid_reply = response.interview_session_backend_id
            if chat_session_id and response.interview.status == "in_progress":
                patch_conversation_active_interview(chat_session_id, int(iid_reply))
            elif chat_session_id and response.interview.status == "completed":
                patch_conversation_active_interview(chat_session_id, None)
        else:
            interview_dict = persist_interview(
                candidate_id,
                target_job_id,
                resume_text,
                None,
                response.interview,
                chat_session_id,
                metadata=interview_metadata or {"source": "chat", "deliveryMode": "chat_quick", "interviewType": "simple"},
            )
            iid = interview_dict.get("sessionId")
            if iid and chat_session_id and interview_dict.get("status") == "in_progress":
                patch_conversation_active_interview(chat_session_id, int(iid))
            elif chat_session_id and interview_dict.get("status") == "completed":
                patch_conversation_active_interview(chat_session_id, None)

    return {
        "sessionId": chat_session_id,
        "message": payload.get("message"),
        "actions": payload.get("actions") or [],
        "match": match_response(candidate_id, response.match, persist=True) if response.match else None,
        "resume": resume_response(candidate_id, target_job_id, response.resume, persist=True) if response.resume else None,
        "interview": interview_dict,
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
        "sources": payload.get("sources"),
    }


def workflow_response(candidate_id: int | None, response: Any) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    match_payload = match_response(candidate_id, response.match, persist=True)
    resume_payload = resume_response(candidate_id, None, response.resume, persist=True)
    interview_payload = payload.get("interview") or {}
    matches = match_payload.get("matches") or []
    return {
        "candidateId": candidate_id,
        "matchResults": matches,
        "baseResume": resume_payload.get("baseResume"),
        "targetedResume": resume_payload.get("targetedResume"),
        "optimizedResume": resume_payload.get("optimizedResume"),
        "interviewPlan": interview_payload.get("planSummary"),
        "openingQuestion": interview_payload.get("nextQuestion"),
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
    }


# Backward-compatible aliases for tests and legacy imports
_dump = dump
_trace_list = trace_list
_optional_int = optional_int
_candidate_from_payload = candidate_from_payload
_job_map = job_map
_job_summary = job_summary
_job_summary_from_snapshot = job_summary_from_snapshot
_match_response = match_response
_resume_response = resume_response
_chat_interview_metadata = chat_interview_metadata
_chat_response = chat_response
_workflow_response = workflow_response
