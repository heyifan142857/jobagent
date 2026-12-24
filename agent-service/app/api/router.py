from fastapi import APIRouter

from .routes import chat_sessions, interviews, jobs, resumes, runtime, workflows

router = APIRouter(prefix="/api")
router.include_router(runtime.router)
router.include_router(jobs.router)
router.include_router(resumes.router)
router.include_router(interviews.router)
router.include_router(workflows.router)
router.include_router(chat_sessions.router)
