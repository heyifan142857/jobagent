from fastapi import APIRouter

from ...services import job_service

router = APIRouter()

router.get("/jobs/search")(job_service.search_jobs)
router.get("/jobs/external-search")(job_service.search_external_jobs)
router.get("/jobs/{job_id}")(job_service.get_job)
router.post("/jobs/match")(job_service.match_jobs)
router.post("/jobs/match/stream")(job_service.match_jobs_stream)
