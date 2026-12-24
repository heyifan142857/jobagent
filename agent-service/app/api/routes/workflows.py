from fastapi import APIRouter

from ... import backend_api as handlers

router = APIRouter()

router.get("/workflows/overview")(handlers.overview)
router.post("/workflows/full-cycle")(handlers.full_cycle)
router.post("/workflows/full-cycle/stream")(handlers.full_cycle_stream)
