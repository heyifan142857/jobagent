from fastapi import APIRouter

from ...services import workflow_service

router = APIRouter()

router.get("/workflows/overview")(workflow_service.overview)
router.post("/workflows/full-cycle")(workflow_service.full_cycle)
router.post("/workflows/full-cycle/stream")(workflow_service.full_cycle_stream)
