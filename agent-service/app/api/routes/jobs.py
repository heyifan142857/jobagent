from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request

from ...backend_store import get_backend_store
from ...data_store import get_data_store
from ...models import MatchApiPayload, MatchRequest
from ...workflows.matching import iter_match_events, run_match
from ..deps import api_limiter
from ..http_stream import stream
from ..serializers import candidate_from_payload, job_map, job_summary, match_response

router = APIRouter()


@router.get("/jobs/search")
def search_jobs(q: str | None = None) -> list[dict[str, Any]]:
    jobs = [job_summary(job.model_dump(by_alias=True)) for job in get_data_store().load_jobs()]
    if not q:
        return jobs
    lowered = q.lower()
    return [
        job
        for job in jobs
        if lowered in (job.get("title") or "").lower()
        or lowered in (job.get("company") or "").lower()
        or lowered in (job.get("jobType") or "").lower()
    ]


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = job_map().get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job_summary(job)


@router.post("/jobs/match")
@api_limiter.limit("20/minute")
def match_jobs(request: Request, payload: MatchApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_match(
        MatchRequest(
            candidate=candidate_from_payload(candidate_dict),
            resumeText=payload.resumeText,
            limit=payload.limit or 5,
            conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        )
    )
    return match_response(candidate_id, response)


@router.post("/jobs/match/stream")
@api_limiter.limit("20/minute")
def match_jobs_stream(request: Request, payload: MatchApiPayload = Body(...)):
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    match_request = MatchRequest(
        candidate=candidate_from_payload(candidate_dict),
        resumeText=payload.resumeText,
        limit=payload.limit or 5,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )
    return stream(iter_match_events(match_request), lambda response: match_response(candidate_id, response))
