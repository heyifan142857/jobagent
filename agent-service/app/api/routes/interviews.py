from fastapi import APIRouter

from ... import backend_api as handlers

router = APIRouter()

router.get("/interviews")(handlers.list_interviews)
router.patch("/interviews/{session_id}")(handlers.update_interview)
router.post("/interviews/{session_id}/archive")(handlers.archive_interview)
router.post("/interviews/{session_id}/restore")(handlers.restore_interview)
router.post("/interviews/start")(handlers.start_interview)
router.post("/interviews/start/stream")(handlers.start_interview_stream)
router.post("/interviews/{session_id}/reply")(handlers.reply_interview)
router.post("/interviews/{session_id}/early-exit")(handlers.interview_early_exit)
router.post("/interviews/{session_id}/reply/stream")(handlers.reply_interview_stream)
router.get("/interviews/{session_id}")(handlers.get_interview)
