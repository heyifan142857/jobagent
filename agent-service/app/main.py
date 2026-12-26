import logging
from sqlalchemy.exc import IntegrityError as SAIntegrityError, OperationalError as SAOperationalError
import time
from collections.abc import Callable, Iterator
from uuid import uuid4

from fastapi import Depends, FastAPI
from fastapi import HTTPException
from fastapi import Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.responses import StreamingResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from .logging_config import public_error_message, request_id_var, setup_logging
from .quota import LlmQuotaExceeded
from .rate_limit import create_limiter
from .models import (
    ChatRequest,
    ChatResponse,
    InterviewEarlyExitRequest,
    InterviewRequest,
    InterviewResponse,
    MatchRequest,
    MatchResponse,
    ResumeRequest,
    ResumeResponse,
    WorkflowRequest,
    WorkflowResponse,
)
from .streaming import delta_event, error_event, result_event, trace_event
from .api.router import router as backend_router
from .api.routes.auth import router as auth_router
from .auth.deps import get_current_user
from .config import get_settings
from .backend_store import ConversationConflict
from .workflows.chat import iter_chat_events, run_chat
from .workflows.interview import (
    _count_substantive_candidate_answers,
    iter_interview_events,
    run_interview,
    run_interview_early_exit_completion,
)
from .workflows.matching import iter_match_events, run_match
from .workflows.resume import iter_resume_events, run_resume
from .workflows.workflow import iter_workflow_events, run_workflow

setup_logging()
logger = logging.getLogger(__name__)

# ── Rate limiting ────────────────────────────────────────────────────────
# Prevents abuse: limits per-IP request rates on expensive agent endpoints.
# Default: 30 requests/minute for chat, 20/minute for other agent endpoints.
limiter = create_limiter()

app = FastAPI(
    title="Student Job Agent Service",
    version="1.0.0",
    description="LangChain/LangGraph powered agent service for student job hunting scenarios.",
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1):\d+",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
def _legacy_post(path: str, **kwargs):
    if not get_settings().enable_legacy_agent_routes:
        return lambda fn: fn
    return app.post(path, dependencies=[Depends(get_current_user)], **kwargs)


app.include_router(auth_router, prefix="/api")
app.include_router(backend_router)
_legacy_deps = [Depends(get_current_user)] if get_settings().enable_legacy_agent_routes else None
_legacy_enabled = get_settings().enable_legacy_agent_routes


@app.exception_handler(LlmQuotaExceeded)
async def llm_quota_exceeded_handler(request: Request, exception: LlmQuotaExceeded):
    return JSONResponse(status_code=429, content={"detail": str(exception)})


@app.exception_handler(ConversationConflict)
async def conversation_conflict_handler(request: Request, exception: ConversationConflict):
    return JSONResponse(status_code=409, content={"detail": str(exception)})


@app.exception_handler(SAIntegrityError)
async def pg_integrity_error_handler(request: Request, exception: SAIntegrityError):
    logger.warning("pg.integrity_error path=%s", request.url.path)
    return JSONResponse(status_code=409, content={"detail": "数据冲突或重复提交，请刷新后重试"})


@app.exception_handler(SAOperationalError)
async def pg_operational_error_handler(request: Request, exception: SAOperationalError):
    logger.error("pg.operational_error path=%s message=%s", request.url.path, exception)
    return JSONResponse(status_code=503, content={"detail": "数据库暂时不可用，请稍后重试"})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exception: Exception):
    logger.exception("http.unhandled_error path=%s message=%s", request.url.path, exception)
    return JSONResponse(status_code=500, content={"detail": "服务暂时不可用，请稍后重试"})


@app.middleware("http")
async def log_request(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or str(uuid4())
    token = request_id_var.set(request_id)
    started_at = time.perf_counter()
    client = request.client.host if request.client else "unknown"
    query = str(request.url.query) if request.url.query else ""

    logger.debug(
        "http.request.start method=%s path=%s query=%s client=%s userAgent=%s",
        request.method,
        request.url.path,
        query,
        client,
        request.headers.get("user-agent"),
    )
    try:
        response = await call_next(request)
        response.headers["X-Request-Id"] = request_id
        logger.info(
            "http.request.end method=%s path=%s status=%s durationMs=%s",
            request.method,
            request.url.path,
            response.status_code,
            _duration_ms(started_at),
        )
        return response
    except Exception as exception:
        logger.exception(
            "http.request.error method=%s path=%s durationMs=%s message=%s",
            request.method,
            request.url.path,
            _duration_ms(started_at),
            exception,
        )
        raise
    finally:
        request_id_var.reset(token)


@app.get("/health")
def health() -> dict[str, str]:
    from .config import get_settings

    settings = get_settings()
    return {
        "status": "ok",
        "llmConfigured": "true" if settings.llm_configured else "false",
        "llmModel": settings.llm_model or "",
    }


@_legacy_post("/agent/match", response_model=MatchResponse)
@limiter.limit("20/minute")
def agent_match(request: Request, body: MatchRequest) -> MatchResponse:
    return run_match(body)


@_legacy_post("/agent/match/stream")
@limiter.limit("20/minute")
def agent_match_stream(request: Request, body: MatchRequest) -> StreamingResponse:
    return _stream_response("/agent/match/stream", lambda: iter_match_events(body))


@_legacy_post("/agent/resume", response_model=ResumeResponse)
@limiter.limit("20/minute")
def agent_resume(request: Request, body: ResumeRequest) -> ResumeResponse:
    return run_resume(body)


@_legacy_post("/agent/resume/stream")
@limiter.limit("20/minute")
def agent_resume_stream(request: Request, body: ResumeRequest) -> StreamingResponse:
    return _stream_response("/agent/resume/stream", lambda: iter_resume_events(body))


@_legacy_post("/agent/interview", response_model=InterviewResponse)
@limiter.limit("20/minute")
def agent_interview(request: Request, body: InterviewRequest) -> InterviewResponse:
    return run_interview(body)


@_legacy_post("/agent/interview/stream")
@limiter.limit("20/minute")
def agent_interview_stream(request: Request, body: InterviewRequest) -> StreamingResponse:
    return _stream_response("/agent/interview/stream", lambda: iter_interview_events(body))


@_legacy_post("/agent/interview/early-exit", response_model=InterviewResponse)
@limiter.limit("20/minute")
def agent_interview_early_exit(request: Request, body: InterviewEarlyExitRequest) -> InterviewResponse:
    if _count_substantive_candidate_answers(body.turns) == 0:
        raise HTTPException(status_code=400, detail="No substantive candidate answers")
    _merged, resp, _trace = run_interview_early_exit_completion(
        body.turns,
        body.target_role,
        body.resume_text,
        body.plan_summary,
    )
    return resp


@_legacy_post("/agent/workflow", response_model=WorkflowResponse)
@limiter.limit("20/minute")
def agent_workflow(request: Request, body: WorkflowRequest) -> WorkflowResponse:
    return run_workflow(body)


@_legacy_post("/agent/workflow/stream")
@limiter.limit("20/minute")
def agent_workflow_stream(request: Request, body: WorkflowRequest) -> StreamingResponse:
    return _stream_response("/agent/workflow/stream", lambda: iter_workflow_events(body))


@_legacy_post("/agent/chat", response_model=ChatResponse)
@limiter.limit("30/minute")
def agent_chat(request: Request, body: ChatRequest) -> ChatResponse:
    return run_chat(body)


@_legacy_post("/agent/chat/stream")
@limiter.limit("30/minute")
def agent_chat_stream(request: Request, body: ChatRequest) -> StreamingResponse:
    return _stream_response("/agent/chat/stream", lambda: iter_chat_events(body))


def _stream_response(path: str, iterator_factory: Callable[[], Iterator[tuple[str, object]]]) -> StreamingResponse:
    stream_request_id = request_id_var.get()

    def event_generator():
        request_id_var.set(stream_request_id)
        events = 0
        started_at = time.perf_counter()
        try:
            for event, payload in iterator_factory():
                events += 1
                if event == "trace":
                    yield trace_event(payload)
                elif event == "delta":
                    yield delta_event(str(payload))
                elif event == "result":
                    yield result_event(payload)
            logger.info("stream.end path=%s events=%s durationMs=%s", path, events, _duration_ms(started_at))
        except Exception as exception:  # pragma: no cover - defensive stream fallback
            logger.exception("stream.error path=%s events=%s durationMs=%s message=%s", path, events, _duration_ms(started_at), exception)
            yield error_event(public_error_message(exception))
        finally:
            request_id_var.set("no-request")

    return StreamingResponse(event_generator(), media_type="application/x-ndjson")


def _duration_ms(started_at: float) -> int:
    return int((time.perf_counter() - started_at) * 1000)
