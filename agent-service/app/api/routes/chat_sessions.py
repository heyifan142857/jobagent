from fastapi import APIRouter

from ...services import conversation_service

router = APIRouter()

router.get("/chat/sessions")(conversation_service.list_chat_sessions)
router.post("/chat/sessions")(conversation_service.create_chat_session)
router.get("/chat/sessions/{session_id}")(conversation_service.get_chat_session)
router.patch("/chat/sessions/{session_id}")(conversation_service.update_chat_session)
router.put("/chat/sessions/{session_id}/resume")(conversation_service.bind_chat_session_resume)
router.post("/chat/sessions/{session_id}/continue-resume")(conversation_service.continue_resume_in_chat)
router.post("/chat/sessions/{session_id}/archive")(conversation_service.archive_chat_session)
router.post("/chat/sessions/{session_id}/restore")(conversation_service.restore_chat_session)
router.delete("/chat/sessions")(conversation_service.delete_all_chat_sessions)
router.delete("/chat/sessions/{session_id}")(conversation_service.delete_chat_session)
router.post("/chat/sessions/{session_id}/abandon-interview")(conversation_service.abandon_chat_interview_session)
router.post("/chat")(conversation_service.chat)
router.post("/chat/stream")(conversation_service.chat_stream)
