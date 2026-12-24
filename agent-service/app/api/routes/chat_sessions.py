from fastapi import APIRouter

from ... import backend_api as handlers

router = APIRouter()

router.get("/chat/sessions")(handlers.list_chat_sessions)
router.post("/chat/sessions")(handlers.create_chat_session)
router.get("/chat/sessions/{session_id}")(handlers.get_chat_session)
router.patch("/chat/sessions/{session_id}")(handlers.update_chat_session)
router.put("/chat/sessions/{session_id}/resume")(handlers.bind_chat_session_resume)
router.post("/chat/sessions/{session_id}/continue-resume")(handlers.continue_resume_in_chat)
router.post("/chat/sessions/{session_id}/archive")(handlers.archive_chat_session)
router.post("/chat/sessions/{session_id}/restore")(handlers.restore_chat_session)
router.delete("/chat/sessions")(handlers.delete_all_chat_sessions)
router.delete("/chat/sessions/{session_id}")(handlers.delete_chat_session)
router.post("/chat/sessions/{session_id}/abandon-interview")(handlers.abandon_chat_interview_session)
router.post("/chat")(handlers.chat)
router.post("/chat/stream")(handlers.chat_stream)
