from fastapi import APIRouter

from ...services import interview_api

router = APIRouter()

router.get("/interviews")(interview_api.list_interviews)
router.patch("/interviews/{session_id}")(interview_api.update_interview)
router.post("/interviews/{session_id}/archive")(interview_api.archive_interview)
router.post("/interviews/{session_id}/restore")(interview_api.restore_interview)
router.post("/interviews/start")(interview_api.start_interview)
router.post("/interviews/start/stream")(interview_api.start_interview_stream)
router.post("/interviews/{session_id}/reply")(interview_api.reply_interview)
router.post("/interviews/{session_id}/early-exit")(interview_api.interview_early_exit)
router.post("/interviews/{session_id}/reply/stream")(interview_api.reply_interview_stream)
router.get("/interviews/{session_id}")(interview_api.get_interview)
