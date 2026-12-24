from fastapi import APIRouter

from ... import backend_api as handlers

router = APIRouter()

router.get("/jobs/search")(handlers.search_jobs)
router.get("/jobs/external-search")(handlers.search_external_jobs)
router.get("/jobs/{job_id}")(handlers.get_job)
router.post("/jobs/match")(handlers.match_jobs)
router.post("/jobs/match/stream")(handlers.match_jobs_stream)
