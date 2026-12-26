from typing import Any

from fastapi import Body, HTTPException, Request
from fastapi.responses import StreamingResponse

from ..backend_store import get_backend_store
from ..data_store import get_data_store
from ..models import MatchApiPayload, MatchRequest
from ..tools import search_external_jobs as search_external_job_tool
from ..workflows.matching import iter_match_events, run_match
from .api_common import _api_limiter, _candidate_from_payload, _stream, _trace_list


def _job_map() -> dict[str, dict[str, Any]]:
    return {job.id: job.model_dump(by_alias=True) for job in get_data_store().load_jobs()}


def _job_summary(job: dict[str, Any]) -> dict[str, Any]:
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


def _job_summary_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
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


def _match_response(candidate_id: int | None, response: Any, persist: bool = True) -> dict[str, Any]:
    jobs = _job_map()
    trace = _trace_list(response.trace)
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
                job_summary = _job_summary_from_snapshot(snapshot)
            else:
                summary_text = str(raw.get("summary") or "").strip()
                title_guess = summary_text.split("（")[0].strip()[:80] if summary_text else ""
                job_summary = {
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
            job_summary = _job_summary(job)
        matches.append(
            {
                "job": job_summary,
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


def search_jobs(q: str | None = None) -> list[dict[str, Any]]:
    # ── When Zizai is configured, use external data exclusively ──
    from ..config import get_settings

    settings = get_settings()
    zai_configured = bool(getattr(settings, "zizai_configured", False))
    if zai_configured:
        search_query = (q or "").strip() or "工程师"
        try:
            ext_result = search_external_job_tool(
                query=search_query,
                preferred_skills=[],
                limit=30,
            )
            jobs: list[dict[str, Any]] = []
            for ext_job in ext_result.get("jobs") or []:
                if isinstance(ext_job, dict):
                    jobs.append(_job_summary(ext_job))
            return jobs
        except Exception:
            pass  # fall through to local data on error

    # Zizai not configured — use local data
    jobs = [_job_summary(job.model_dump(by_alias=True)) for job in get_data_store().load_jobs()]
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


def search_external_jobs(q: str, limit: int = 12) -> dict[str, Any]:
    query = (q or "").strip()
    if not query:
        return {"jobs": [], "count": 0, "query": "", "warnings": []}
    result = search_external_job_tool(query=query, preferred_skills=[], limit=max(1, min(limit, 30)))
    jobs = []
    for job in result.get("jobs") or []:
        if isinstance(job, dict):
            jobs.append(_job_summary(job))
    return {
        "jobs": jobs,
        "count": len(jobs),
        "query": result.get("query") or query,
        "warnings": result.get("warnings") or [],
    }


def get_job(job_id: str) -> dict[str, Any]:
    job = _job_map().get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_summary(job)


@_api_limiter.limit("20/minute")
def match_jobs(request: Request, payload: MatchApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_match(
        MatchRequest(
            candidate=_candidate_from_payload(candidate_dict),
            resumeText=payload.resumeText,
            limit=payload.limit or 5,
            conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        )
    )
    return _match_response(candidate_id, response)


@_api_limiter.limit("20/minute")
def match_jobs_stream(request: Request, payload: MatchApiPayload = Body(...)) -> StreamingResponse:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    request = MatchRequest(
        candidate=_candidate_from_payload(candidate_dict),
        resumeText=payload.resumeText,
        limit=payload.limit or 5,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )
    return _stream(iter_match_events(request), lambda response: _match_response(candidate_id, response))
