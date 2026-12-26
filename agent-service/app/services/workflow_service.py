import json
from typing import Any

from fastapi import Body, Request
from fastapi.responses import StreamingResponse

from ..backend_store import get_backend_store
from ..data_store import get_data_store
from ..job_identity import PROVIDER_LOCAL
from ..models import FullCycleApiPayload, WorkflowRequest
from ..workflows.workflow import iter_workflow_events, run_workflow
from .api_common import _api_limiter, _candidate_from_payload, _stream
from .job_service import (
    _job_map,
    _job_summary,
    _job_summary_from_snapshot,
    _match_response,
)
from .resume_service import _resume_response


def overview() -> dict[str, Any]:
    return {
        "totalJobs": len(get_data_store().load_jobs()),
        "totalCandidates": get_backend_store().count_candidates(),
        "totalInterviewSessions": get_backend_store().count_interview_sessions(),
        "recentMatches": _recent_match_payloads(),
    }


def _recent_match_payloads() -> list[dict[str, Any]]:
    jobs = _job_map()
    payloads = []
    for row in get_backend_store().recent_matches():
        raw_snap = row["job_snapshot_json"]
        snapshot = json.loads(raw_snap) if raw_snap else None
        posting_id = row["job_posting_id"]
        job = jobs.get(posting_id)
        if job is None and snapshot:
            ref = snapshot.get("jobRef") or {}
            if ref.get("provider") == PROVIDER_LOCAL:
                job = jobs.get(ref.get("providerJobId"))
        if job is not None:
            job_summary = _job_summary(job)
        elif snapshot:
            job_summary = _job_summary_from_snapshot(snapshot)
        else:
            continue
        payloads.append(
            {
                "job": job_summary,
                "score": row["score"],
                "summary": row["summary"],
                "strengths": json.loads(row["strengths_json"] or "[]"),
                "gapAnalysis": json.loads(row["gap_analysis_json"] or "[]"),
                "jobRef": (snapshot or {}).get("jobRef"),
                "jobSnapshot": snapshot,
            }
        )
    return payloads


@_api_limiter.limit("10/minute")
def full_cycle(request: Request, payload: FullCycleApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_workflow(
        WorkflowRequest(
            candidate=_candidate_from_payload(candidate_dict),
            resumeText=payload.resumeText,
            targetJobId=payload.targetJobId,
            conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        )
    )
    return _workflow_response(candidate_id, response)


@_api_limiter.limit("10/minute")
def full_cycle_stream(request: Request, payload: FullCycleApiPayload = Body(...)) -> StreamingResponse:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    request = WorkflowRequest(
        candidate=_candidate_from_payload(candidate_dict),
        resumeText=payload.resumeText,
        targetJobId=payload.targetJobId,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )
    return _stream(iter_workflow_events(request), lambda response: _workflow_response(candidate_id, response))


def _workflow_response(candidate_id: int | None, response: Any) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    match_payload = _match_response(candidate_id, response.match, persist=True)
    resume_payload = _resume_response(candidate_id, None, response.resume, persist=True)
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
