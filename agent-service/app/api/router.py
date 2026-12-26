from fastapi import APIRouter, Depends

from .routes import chat_sessions, interviews, jobs, resumes, runtime, workflows

from ..auth.deps import get_current_user

router = APIRouter(prefix="/api", dependencies=[Depends(get_current_user)])
router.include_router(runtime.router)
router.include_router(jobs.router)
router.include_router(resumes.router)
router.include_router(interviews.router)
router.include_router(workflows.router)
router.include_router(chat_sessions.router)
