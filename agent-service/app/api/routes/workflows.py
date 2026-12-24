import json
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from ...backend_store import get_backend_store
from ...job_identity import PROVIDER_LOCAL
from ...models import FullCycleApiPayload, WorkflowRequest
from ...workflows.workflow import iter_workflow_events, run_workflow
from ..deps import api_limiter
from ..http_stream import stream
from ..serializers import candidate_from_payload, job_map, job_summary, job_summary_from_snapshot, workflow_response

router = APIRouter()


def recent_match_payloads() -> list[dict[str, Any]]:
    jobs = job_map()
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
            job_summary_payload = job_summary(job)
        elif snapshot:
            job_summary_payload = job_summary_from_snapshot(snapshot)
        else:
            continue
        payloads.append(
            {
                "job": job_summary_payload,
                "score": row["score"],
                "summary": row["summary"],
                "strengths": json.loads(row["strengths_json"] or "[]"),
                "gapAnalysis": json.loads(row["gap_analysis_json"] or "[]"),
                "jobRef": (snapshot or {}).get("jobRef"),
                "jobSnapshot": snapshot,
            }
        )
    return payloads


@router.get("/workflows/overview")
def overview() -> dict[str, Any]:
    from ...data_store import get_data_store

    return {
        "totalJobs": len(get_data_store().load_jobs()),
        "totalCandidates": get_backend_store().count_candidates(),
        "totalInterviewSessions": get_backend_store().count_interview_sessions(),
        "recentMatches": recent_match_payloads(),
    }


@router.post("/workflows/full-cycle")
@api_limiter.limit("10/minute")
def full_cycle(request: Request, payload: FullCycleApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_workflow(
        WorkflowRequest(
            candidate=candidate_from_payload(candidate_dict),
            resumeText=payload.resumeText,
            targetJobId=payload.targetJobId,
            conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        )
    )
    return workflow_response(candidate_id, response)


@router.post("/workflows/full-cycle/stream")
@api_limiter.limit("10/minute")
def full_cycle_stream(request: Request, payload: FullCycleApiPayload = Body(...)):
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    workflow_request = WorkflowRequest(
        candidate=candidate_from_payload(candidate_dict),
        resumeText=payload.resumeText,
        targetJobId=payload.targetJobId,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )
    return stream(iter_workflow_events(workflow_request), lambda response: workflow_response(candidate_id, response))
