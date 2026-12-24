import io
import json
import logging
import re
from typing import Any
from urllib.parse import quote

from docx import Document
from fastapi import APIRouter, BackgroundTasks, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader

from .backend_store import get_backend_store
from .data_store import get_data_store
from .job_identity import PROVIDER_LOCAL
from .profile_update_quality import (
    build_memory_summary_structured,
    build_stable_memory_summary,
    clean_skills,
    create_pending_from_suggestion,
    estimate_name_confidence,
    estimate_role_confidence,
    infer_resolved_weak_points,
    is_actionable_weak_point,
    is_valid_name,
    merge_interview_weak_point_items,
    normalize_weak_points,
    ProfileUpdateSuggestion,
    render_memory_summary,
    resolve_or_improve_weak_point_items,
    summary_changed_significantly,
)
from .rate_limit import create_limiter
from .models import (
    CandidateInput,
    CandidateProfile,
    ChatRequest,
    ExportResumeApiPayload,
    FullCycleApiPayload,
    InterviewEarlyExitApiPayload,
    InterviewReplyApiPayload,
    InterviewRequest,
    InterviewStartApiPayload,
    InterviewTurn,
    JobDescriptionAnalysis,
    MatchApiPayload,
    MatchRequest,
    MatchResponse,
    ResumeApiPayload,
    ResumeRequest,
    ResumeResponse,
    ResumeReviewItem,
    RewriteReviewItemRequest,
    RewriteReviewItemResponse,
    StructuredResume,
    UpdateInterviewApiPayload,
    UpdateResumeApiPayload,
    WorkflowRequest,
)
from .streaming import delta_event, error_event, result_event, trace_event
from .tools import parse_resume_text, search_external_jobs as search_external_job_tool
from .workflows.chat import abandon_conversation_interviews, iter_chat_events, run_chat
from .api.router import router as _api_router


logger = logging.getLogger(__name__)


def _build_profile_summary(profile: dict | None) -> str:
    if not profile:
        return "name=同学"
    parts: list[str] = []
    basic_info = profile.get("basicInfo") or {}
    career_goals = profile.get("careerGoals") or {}
    if basic_info.get("name"):
        parts.append(f"name={basic_info['name']}")
    if career_goals.get("targetRoles"):
        parts.append("target roles: " + ", ".join(map(str, career_goals.get("targetRoles", [])[:5])))
    if profile.get("skills"):
        parts.append("skills: " + ", ".join(map(str, profile.get("skills", [])[:8])))
    if profile.get("memorySummary"):
        parts.append(str(profile.get("memorySummary"))[:240])
    return " | ".join(parts) if parts else "name=同学"


def _profile_memory_trace(stage: str, summary: str, payload: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [
        {
            "step": stage,
            "status": "completed",
            "summary": summary,
            "toolCalls": [],
            "warnings": [],
            **({"payload": payload} if payload is not None else {}),
        }
    ]
from .workflows.interview import DEFAULT_INTERVIEW_ROUNDS, interview_target_rounds_from_plan_summary, iter_interview_events, run_interview
from .workflows.matching import iter_match_events, run_match
from .llm import NarrativeEngine
from .workflows.resume import (
    _load_draft_state,
    _rewrite_bullet_with_supplement,
    _store_draft_state,
    iter_resume_events,
    run_resume,
)
from .workflows.workflow import iter_workflow_events, run_workflow

# Rate limiter for /api/* routes. Each endpoint must include ``request: Request``
# in its signature for slowapi to extract the client IP.
_api_limiter = create_limiter()

router = _api_router
# Keep the public router object shared with app.api.router for compatibility,
# but register the battle-tested backend_api routes in this merged build.
router.routes.clear()


@router.get("/runtime")
def runtime_status() -> dict[str, bool | str]:
    from .config import get_settings

    settings = get_settings()
    zizai_jobs_enabled = bool(getattr(settings, "zizai_jobs_enabled", True))
    zizai_configured = bool(getattr(settings, "zizai_configured", False))
    zizai_missing = bool(getattr(settings, "zizai_missing", zizai_jobs_enabled and not zizai_configured))
    return {
        "llmConfigured": settings.llm_configured,
        "llmModel": settings.llm_model or "",
        "zizaiJobsEnabled": zizai_jobs_enabled,
        "zizaiConfigured": zizai_configured,
        "zizaiMissing": zizai_missing,
        "zizaiProvider": getattr(settings, "zizai_provider_slug", "zizaiwork") or "zizaiwork",
        "zizaiApiBaseUrl": getattr(settings, "zizai_api_base_url", "") or "",
    }


@router.get("/tools/agent")
def list_agent_tools() -> dict[str, Any]:
    from .agent.tool_management import list_managed_agent_tools

    return {"tools": list_managed_agent_tools()}


@router.patch("/tools/agent/{tool_name}")
def update_agent_tool(tool_name: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .agent.tool_management import set_agent_tool_enabled

    if "enabled" not in payload:
        raise HTTPException(status_code=400, detail="enabled is required")
    try:
        tool = set_agent_tool_enabled(tool_name, bool(payload["enabled"]))
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown agent tool: {tool_name}") from None
    return {"tool": tool}


@router.get("/memory/config")
def get_memory_config() -> dict[str, Any]:
    store = get_backend_store()
    config = store.get_memory_config()
    return {"config": {"shared_memory": config.get("shared_memory", True), "profile_write": config.get("profile_write", True)}}


@router.patch("/memory/config")
def update_memory_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    allowed_keys = {"shared_memory", "profile_write"}
    if not any(key in payload for key in allowed_keys):
        raise HTTPException(status_code=400, detail="shared_memory or profile_write is required")
    store = get_backend_store()
    current = store.get_memory_config()
    next_config = {
        "shared_memory": current.get("shared_memory", True),
        "profile_write": current.get("profile_write", True),
    }
    for key in allowed_keys:
        if key in payload:
            next_config[key] = bool(payload[key])
            store.set_memory_config_enabled(config_key=key, enabled=next_config[key])
    return {"config": next_config}


@router.get("/rag/collections")
def list_rag_collections() -> dict[str, Any]:
    from .rag.management import list_managed_rag_collections

    return {"collections": list_managed_rag_collections()}


@router.patch("/rag/collections/{collection_name}")
def update_rag_collection(collection_name: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    from .rag.management import set_rag_collection_enabled, update_rag_collection_metadata

    if not any(key in payload for key in ("enabled", "description", "topics")):
        raise HTTPException(status_code=400, detail="enabled, description, or topics is required")
    try:
        collection = None
        if "description" in payload or "topics" in payload:
            collection = update_rag_collection_metadata(
                collection_name,
                description=payload.get("description") if "description" in payload else None,
                topics=payload.get("topics") if "topics" in payload else None,
            )
        if "enabled" in payload:
            collection = set_rag_collection_enabled(collection_name, bool(payload["enabled"]))
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown RAG collection: {collection_name}") from None
    if collection is None:
        raise HTTPException(status_code=400, detail="No collection update was applied")
    return {"collection": collection}


@router.delete("/rag/collections/{collection_name}")
def delete_rag_collection_route(collection_name: str) -> dict[str, Any]:
    from .rag.management import delete_rag_collection

    try:
        result = delete_rag_collection(collection_name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown RAG collection: {collection_name}") from None
    return {"collection": result}


@router.get("/rag/imports")
def list_rag_imports(limit: int = 10) -> dict[str, Any]:
    return {"tasks": get_backend_store().list_rag_import_tasks(limit=limit)}


@router.get("/rag/imports/{task_id}")
def get_rag_import(task_id: str) -> dict[str, Any]:
    task = get_backend_store().get_rag_import_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Unknown RAG import task: {task_id}")
    return {"task": task}


@router.post("/rag/imports", status_code=202)
async def create_rag_import(request: Request, background_tasks: BackgroundTasks) -> dict[str, Any]:
    from .rag.imports import (
        MAX_IMPORT_FILE_BYTES,
        ImportFile,
        create_rag_import_task,
        normalize_topics,
        run_rag_import_task,
        validate_collection_name,
    )

    content_type = request.headers.get("content-type", "").lower()
    description = ""
    rebuild = False
    topics: list[str] = []
    files: list[ImportFile] = []
    urls: list[str] = []

    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        try:
            collection_name = validate_collection_name(str(form.get("collectionName") or form.get("collection_name") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        description = str(form.get("description") or "")
        topics = normalize_topics(form.get("topics"))
        rebuild = _truthy(form.get("rebuild"))
        raw_files = [*form.getlist("files"), *form.getlist("file"), *form.getlist("documents")]
        for raw_file in raw_files:
            if not hasattr(raw_file, "read"):
                continue
            data = await raw_file.read()
            filename = str(getattr(raw_file, "filename", "") or "document")
            if len(data) > MAX_IMPORT_FILE_BYTES:
                raise HTTPException(status_code=400, detail=f"{filename} exceeds the 20MB file size limit.")
            files.append(
                ImportFile(
                    filename=filename,
                    content_type=str(getattr(raw_file, "content_type", "") or ""),
                    data=data,
                )
            )
        if not files:
            raise HTTPException(status_code=400, detail="At least one PDF, DOCX, TXT, or MD file is required.")
        source_type = "upload"
        total_items = len(files)
    else:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="JSON body is required.")
        try:
            collection_name = validate_collection_name(str(payload.get("collectionName") or payload.get("collection_name") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        description = str(payload.get("description") or "")
        topics = normalize_topics(payload.get("topics"))
        rebuild = _truthy(payload.get("rebuild"))
        raw_urls = payload.get("urls") or payload.get("url") or []
        if isinstance(raw_urls, str):
            urls = [item.strip() for item in re.split(r"[\n,，]+", raw_urls) if item.strip()]
        elif isinstance(raw_urls, list):
            urls = [str(item).strip() for item in raw_urls if str(item).strip()]
        if not urls:
            raise HTTPException(status_code=400, detail="At least one URL is required.")
        source_type = "url"
        total_items = len(urls)

    try:
        task = create_rag_import_task(
            collection_name=collection_name,
            source_type=source_type,
            total_items=total_items,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(
        run_rag_import_task,
        task_id=task["taskId"],
        collection_name=collection_name,
        source_type=source_type,
        files=files,
        urls=urls,
        description=description,
        topics=topics,
        rebuild=rebuild,
    )
    return {"task": task}


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True)
    return value


def _trace_list(trace: list[Any]) -> list[dict[str, Any]]:
    return [_dump(item) for item in trace or []]


def _optional_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _candidate_from_payload(payload: dict[str, Any]) -> CandidateProfile:
    from .target_role_normalize import normalize_target_role

    data = dict(payload)
    tr = data.get("targetRole") if "targetRole" in data else data.get("target_role")
    if isinstance(tr, str):
        data["targetRole"] = normalize_target_role(tr)
    return CandidateProfile.model_validate(data)


def _job_map() -> dict[str, dict[str, Any]]:
    return {job.id: job.model_dump(by_alias=True) for job in get_data_store().load_jobs()}


def _job_summary(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": job.get("id"),
        "title": job.get("title"),
        "company": job.get("company"),
        "city": job.get("city"),
        "jobType": job.get("jobType"),
        "skills": job.get("skills") or [],
        "educationRequirement": job.get("educationRequirement"),
        "description": job.get("description"),
        "tags": job.get("tags") or [],
        "url": job.get("url") or "",
    }


def _job_summary_from_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    ref = snapshot.get("jobRef") or {}
    return {
        "id": ref.get("providerJobId") or "",
        "title": snapshot.get("title") or ref.get("title") or "",
        "company": snapshot.get("company") or ref.get("company") or "",
        "city": "",
        "jobType": "",
        "skills": snapshot.get("skills") or [],
        "educationRequirement": "",
        "description": snapshot.get("summaryOrJD") or "",
        "tags": [],
        "url": (ref.get("url") or "") if isinstance(ref, dict) else "",
    }


def _match_response(candidate_id: int | None, response: Any, persist: bool = True) -> dict[str, Any]:
    jobs = _job_map()
    trace = _trace_list(response.trace)
    root_profile_hints: list[dict[str, Any]] = []
    if hasattr(response, "model_dump"):
        root_profile_hints = response.model_dump(by_alias=True).get("profileUpdateHints") or []
    matches = []
    for item in response.matches:
        raw = item.model_dump(by_alias=True)
        snapshot = raw.get("jobSnapshot")
        job_ref = raw.get("jobRef") or ((snapshot or {}).get("jobRef"))
        persist_key = (job_ref or {}).get("canonicalJobId") or raw["jobId"]
        job = jobs.get(raw["jobId"])
        if job is None:
            if snapshot:
                job_summary = _job_summary_from_snapshot(snapshot)
            else:
                summary_text = str(raw.get("summary") or "").strip()
                title_guess = summary_text.split("（")[0].strip()[:80] if summary_text else ""
                job_summary = {
                    "id": str(raw["jobId"]),
                    "title": title_guess or str(raw["jobId"]),
                    "company": "",
                    "city": "",
                    "jobType": "",
                    "skills": [],
                    "educationRequirement": "",
                    "description": summary_text or "",
                    "tags": [],
                    "url": "",
                }
        else:
            job_summary = _job_summary(job)
        matches.append(
            {
                "job": job_summary,
                "score": raw["score"],
                "summary": raw["summary"],
                "strengths": raw.get("strengths") or [],
                "gapAnalysis": raw.get("gapAnalysis") or [],
                "jobRef": job_ref,
                "jobSnapshot": snapshot,
                "profileUpdateHints": raw.get("profileUpdateHints") or [],
            }
        )
        if persist:
            get_backend_store().save_match_report(
                candidate_id=candidate_id,
                job_id=persist_key,
                score=raw["score"],
                summary=raw["summary"],
                strengths=raw.get("strengths") or [],
                gap_analysis=raw.get("gapAnalysis") or [],
                trace=trace,
                job_snapshot=snapshot,
            )
    return {
        "candidateId": candidate_id,
        "matches": matches,
        "trace": trace,
        "warnings": response.warnings,
        "profileUpdateHints": root_profile_hints,
    }


def _resume_response(candidate_id: int | None, target_job_id: str | None, response: Any, persist: bool = True) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    base_resume = payload.get("baseResume")
    targeted_resume = payload.get("targetedResume")
    optimized_resume = payload.get("optimizedResume")
    status = payload.get("status", "completed")
    base_asset_id = None
    targeted_asset_id = None
    optimized_asset_id = None
    store = get_backend_store()
    if persist:
        if base_resume:
            base_asset_id = store.save_resume_asset(
                candidate_id=candidate_id,
                target_job_id=target_job_id,
                source_type="GENERATED_BASE",
                structured_content=payload.get("structuredResume"),
                rendered_markdown=base_resume.get("markdown"),
            )
        if targeted_resume:
            targeted_asset_id = store.save_resume_asset(
                candidate_id=candidate_id,
                target_job_id=target_job_id,
                source_type="GENERATED_TARGETED",
                structured_content=payload.get("structuredResume"),
                rendered_markdown=targeted_resume.get("markdown"),
            )
        # Only save GENERATED_OPTIMIZED when the status is "completed" (finalize phase)
        if optimized_resume and status == "completed":
            optimized_asset_id = store.save_resume_asset(
                candidate_id=candidate_id,
                target_job_id=target_job_id,
                source_type="GENERATED_OPTIMIZED",
                structured_content=payload.get("structuredResume"),
                rendered_markdown=optimized_resume.get("markdown"),
            )
    return {
        "candidateId": candidate_id,
        "baseResumeAssetId": base_asset_id,
        "targetedResumeAssetId": targeted_asset_id or base_asset_id,
        "optimizedResumeAssetId": optimized_asset_id or None,  # null in draft phase
        "status": status,
        "structuredResume": payload.get("structuredResume"),
        "baseResume": base_resume,
        "targetedResume": targeted_resume,
        "optimizedResume": optimized_resume,
        "jobDescription": payload.get("jobDescription"),
        "gapAnalysis": payload.get("gapAnalysis"),
        "modifications": payload.get("modifications") or [],
        "atsKeywords": payload.get("atsKeywords") or [],
        "qualityChecks": payload.get("qualityChecks") or [],
        "suggestions": payload.get("suggestions") or [],
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
        # ── New review workflow fields ──
        "reviewItems": payload.get("reviewItems") or [],
        "factChecks": payload.get("factChecks") or [],
        "typoChecks": payload.get("typoChecks") or [],
        "scoreBreakdown": payload.get("scoreBreakdown"),
        "needsUserInput": payload.get("needsUserInput") or [],
        "reviewPreviewResume": payload.get("reviewPreviewResume"),
        "reviewSessionId": payload.get("reviewSessionId"),
    }


def _persist_resume_result_to_chat_session(session_id: int | None, response: Any) -> None:
    if session_id is None:
        return
    saved = get_backend_store().get_conversation(session_id)
    if saved is None:
        return
    context = dict(saved.get("context") or {})
    tool_results = dict(context.get("tool_results") or {})
    payload = response.model_dump(by_alias=True) if hasattr(response, "model_dump") else response
    tool_results["generate_resume"] = payload
    context["tool_results"] = tool_results
    get_backend_store().update_conversation(session_id, context, saved.get("candidateId"))


def _resume_response_with_chat_persist(
    candidate_id: int | None,
    target_job_id: str | None,
    response: Any,
    conversation_session_id: int | None,
) -> dict[str, Any]:
    out = _resume_response(candidate_id, target_job_id, response)
    _persist_resume_result_to_chat_session(conversation_session_id, response)
    return out


def _structured_resume_from_asset(asset_id: int | None) -> StructuredResume | None:
    if asset_id is None:
        return None
    asset = get_backend_store().get_resume_asset(asset_id)
    if not asset:
        return None
    structured = asset.get("structuredContent")
    if not structured:
        return None
    try:
        return StructuredResume.model_validate(structured)
    except Exception:
        return None


def _resume_request_from_payload(payload: ResumeApiPayload, candidate_dict: dict[str, Any]) -> ResumeRequest:
    structured = StructuredResume.model_validate(payload.structuredResume) if payload.structuredResume else None
    if structured is None and payload.resumeAssetId is not None:
        structured = _structured_resume_from_asset(payload.resumeAssetId)
    return ResumeRequest(
        candidate=_candidate_from_payload(candidate_dict),
        structuredResume=structured,
        targetJobId=payload.targetJobId,
        targetCompany=payload.targetCompany,
        resumeText=payload.resumeText,
        jobSnapshot=payload.jobSnapshot,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        resumeAssetId=payload.resumeAssetId,
        structuredResumeEdited=payload.structuredResumeEdited,
        reviewDecisions=payload.reviewDecisions or [],
        userSupplements=payload.userSupplements or [],
        phase=payload.phase,
        reviewSessionId=payload.reviewSessionId,
    )


def _interview_response(session_id: int | None, response: Any) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    out = {
        "sessionId": session_id,
        "status": payload.get("status"),
        "planSummary": payload.get("planSummary"),
        "nextQuestion": payload.get("nextQuestion"),
        "overallScore": payload.get("overallScore"),
        "turns": payload.get("turns") or [],
        "reflection": payload.get("reflection"),
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
    }
    if session_id is not None:
        row = get_backend_store().get_interview_session(session_id)
        if row is not None:
            out["resumeAssetId"] = row["resume_asset_id"]
            out["conversationSessionId"] = row["conversation_session_id"]
            meta = json.loads(row["metadata_json"]) if row["metadata_json"] else {}
            out["metadata"] = meta
            out["executionPlan"] = meta.get("interview_state", {}).get("execution_plan")
            out["currentPlanStep"] = payload.get("currentPlanStep")
            out["planSpec"] = meta.get("interview_state", {}).get("plan_spec")
    return out


def _patch_conversation_active_interview(conversation_session_id: int | None, interview_backend_id: int | None) -> None:
    if conversation_session_id is None:
        return
    saved = get_backend_store().get_conversation(conversation_session_id)
    if not saved:
        return
    from .agent.context import AgentContext

    ctx = AgentContext.from_dict(saved["context"])
    ctx.active_interview_session_id = interview_backend_id
    get_backend_store().update_conversation(conversation_session_id, ctx.to_dict())


def _chat_interview_metadata(payload: ChatRequest) -> dict[str, Any]:
    action = payload.confirmed_action or {}
    if not isinstance(action, dict) or action.get("actionType") != "start_interview":
        return {"source": "chat", "deliveryMode": "chat_quick", "interviewType": "simple"}
    config = action.get("interviewConfig") or {}
    if not isinstance(config, dict):
        config = {}
    interview_type = str(config.get("interviewType") or "simple").strip() or "simple"
    if interview_type == "custom":
        interview_type = "simple"
    metadata: dict[str, Any] = {
        "source": "chat",
        "deliveryMode": action.get("deliveryMode") or "chat_quick",
        "interviewType": interview_type,
        "useInterviewMemory": bool(config.get("useInterviewMemory", True)),
    }
    for source_key, target_key in (
        ("recommendationReason", "recommendationReason"),
        ("targetCompany", "targetCompany"),
        ("targetRole", "targetRole"),
    ):
        value = config.get(source_key)
        if value:
            metadata[target_key] = value
    return metadata


def _chat_response(
    response: Any,
    *,
    candidate_id: int | None,
    target_job_id: str | None,
    resume_text: str | None,
    interview_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    chat_session_id = payload.get("sessionId")
    interview_dict: dict[str, Any] | None = None
    if response.interview:
        if response.interview_session_backend_id is not None:
            interview_dict = _interview_response(response.interview_session_backend_id, response.interview)
            iid_reply = response.interview_session_backend_id
            if chat_session_id and response.interview.status == "in_progress":
                _patch_conversation_active_interview(chat_session_id, int(iid_reply))
            elif chat_session_id and response.interview.status == "completed":
                _patch_conversation_active_interview(chat_session_id, None)
        else:
            interview_dict = _persist_interview(
                candidate_id,
                target_job_id,
                resume_text,
                None,
            response.interview,
            chat_session_id,
            metadata=interview_metadata or {"source": "chat", "deliveryMode": "chat_quick", "interviewType": "simple"},
        )
            iid = interview_dict.get("sessionId")
            if iid and chat_session_id and interview_dict.get("status") == "in_progress":
                _patch_conversation_active_interview(chat_session_id, int(iid))
            elif chat_session_id and interview_dict.get("status") == "completed":
                _patch_conversation_active_interview(chat_session_id, None)

    return {
        "sessionId": chat_session_id,
        "message": payload.get("message"),
        "actions": payload.get("actions") or [],
        "match": _match_response(candidate_id, response.match, persist=True) if response.match else None,
        "resume": _resume_response(candidate_id, target_job_id, response.resume, persist=True) if response.resume else None,
        "interview": interview_dict,
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
        "sources": payload.get("sources"),
    }


def _persist_interview(
    candidate_id: int | None,
    target_job_id: str | None,
    resume_text: str | None,
    candidate: dict[str, Any] | None,
    response: Any,
    conversation_session_id: int | None = None,
    resume_asset_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    explicit_metadata = metadata or {}
    launch_id = str(explicit_metadata.get("launchId") or "").strip()
    if launch_id:
        existing_id = get_backend_store().find_interview_by_launch_id(launch_id)
        if existing_id is not None:
            return get_interview(existing_id)
    interview_metadata = {
        "source": explicit_metadata.get("source") or "interview_page",
        "deliveryMode": explicit_metadata.get("deliveryMode") or "page_structured",
        "interviewType": "simple",
        **explicit_metadata,
    }
    execution_plan = payload.get("executionPlan")
    if execution_plan:
        current_plan_step = payload.get("currentPlanStep") or {}
        interview_metadata["interview_state"] = {
            "plan_spec": payload.get("planSpec"),
            "execution_plan": execution_plan,
            "current_competency_id": current_plan_step.get("competency_id"),
            "asked_questions": [],
            "answered_rounds": 0,
            "competency_states": [],
        }
    session_id = get_backend_store().create_interview_session(
        candidate_id=candidate_id,
        conversation_session_id=conversation_session_id,
        resume_asset_id=resume_asset_id,
        target_job_id=target_job_id,
        title=f"{candidate.get('targetRole') or candidate.get('target_role') or '模拟面试'}" if candidate else None,
        status=payload.get("status"),
        plan_summary=payload.get("planSummary"),
        current_question=payload.get("nextQuestion"),
        overall_score=payload.get("overallScore"),
        resume_text=resume_text,
        candidate=candidate,
        turns=payload.get("turns") or [],
        reflection=payload.get("reflection"),
        metadata=interview_metadata,
    )
    return _interview_response(session_id, response)


def _existing_interview_for_launch(payload: dict[str, Any]) -> int | None:
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    launch_id = str((metadata or {}).get("launchId") or "").strip()
    if not launch_id:
        return None
    return get_backend_store().find_interview_by_launch_id(launch_id)


def _single_result_stream(payload: dict[str, Any]) -> StreamingResponse:
    def generate():
        yield result_event(payload)

    return StreamingResponse(generate(), media_type="application/x-ndjson")


def _interview_memory_text(interview_session_id: int, payload: dict[str, Any], turns: list[dict[str, Any]]) -> str:
    reflection = payload.get("reflection") or {}
    weak_points = reflection.get("weakPoints") or reflection.get("weak_points") or []
    suggestions = reflection.get("suggestions") or ""
    next_focus = reflection.get("nextFocus") or reflection.get("next_focus") or ""
    lines = [
        f"模拟面试已完成，interviewSessionId={interview_session_id}，最终得分：{payload.get('overallScore')}分。",
    ]
    if weak_points:
        lines.append(f"薄弱点：{'、'.join(str(item) for item in weak_points)}。")
    if suggestions:
        lines.append(f"改进建议：{suggestions}")
    if next_focus:
        lines.append(f"下一步重点：{next_focus}")
    if turns:
        lines.append(f"本次面试共记录 {len(turns)} 条问答/反馈。")
    return "\n".join(lines)


def _merge_interview_weak_points(existing: list[str], incoming: list[str]) -> list[str]:
    return normalize_weak_points(incoming, existing)


def _build_interview_memory_summary(payload: dict[str, Any], turns: list[dict[str, Any]]) -> str:
    return build_stable_memory_summary(get_backend_store().read_user_profile(), payload, "simple")


def _truncate_memory_summary(current: str, new_block: str, max_chars: int = 1600) -> str:
    return str(new_block)[:max_chars] if new_block else str(current)[:max_chars]


def _sync_interview_result_to_conversation(
    conversation_session_id: int | None,
    interview_session_id: int,
    payload: dict[str, Any],
    turns: list[dict[str, Any]],
) -> None:
    if payload.get("status") != "completed":
        return

    _create_interview_pending_updates(interview_session_id, payload, conversation_session_id)

    if not conversation_session_id:
        return
    store = get_backend_store()
    saved = store.get_conversation(conversation_session_id)
    if not saved:
        return
    from .agent.context import AgentContext

    context = AgentContext.from_dict(saved["context"])
    context.session_id = conversation_session_id
    memory_text = _interview_memory_text(interview_session_id, payload, turns)
    marker = f"interview_result:{interview_session_id}"
    if not any(item.get("metadata", {}).get("marker") == marker for item in context.artifacts):
        context.add_observation(
            memory_text,
            data={
                "kind": "interview_result",
                "interviewSessionId": interview_session_id,
                "overallScore": payload.get("overallScore"),
                "reflection": payload.get("reflection"),
            },
        )
        context.add_assistant_message(memory_text)
        context.add_artifact(
            kind="interview_result",
            title=f"模拟面试结果 #{interview_session_id}",
            content=json.dumps(
                {
                    "sessionId": interview_session_id,
                    "status": payload.get("status"),
                    "overallScore": payload.get("overallScore"),
                    "planSummary": payload.get("planSummary"),
                    "reflection": payload.get("reflection"),
                    "turns": turns,
                },
                ensure_ascii=False,
            ),
            metadata={"marker": marker, "interviewSessionId": interview_session_id},
            active=True,
        )
        context.mark_workflow_completed("interview_completed")
        store.update_conversation(conversation_session_id, context.to_dict())


def _create_interview_pending_updates(
    interview_session_id: int,
    payload: dict[str, Any],
    conversation_session_id: int | None = None,
) -> None:
    if payload.get("status") != "completed":
        return
    store = get_backend_store()
    reflection = payload.get("reflection") or {}
    raw_weak_points = [str(item).strip() for item in (reflection.get("weakPoints") or reflection.get("weak_points") or []) if str(item).strip()]
    weak_points = [w for w in raw_weak_points if is_actionable_weak_point(w)]
    evidence_key = f"interview_session:{interview_session_id}"
    profile_write_enabled = store.is_profile_write_enabled()
    WEAK_POINTS_CONFIDENCE = 0.78
    SUMMARY_CONFIDENCE = 0.72

    overall_score = payload.get("overallScore")
    if overall_score is not None and int(overall_score) >= 85:
        weak_points = []

    profile = store.read_user_profile()
    current_items = list(profile.get("interviewWeakPointItems") or [])

    if profile_write_enabled and weak_points and WEAK_POINTS_CONFIDENCE >= 0.6:
        existing = store.find_pending_update_by_evidence(evidence_key, path="interviewWeakPointItems")
        if existing is None:
            evidence_text = str(reflection.get("suggestions") or "")
            next_items = merge_interview_weak_point_items(
                current_items,
                weak_points,
                session_id=interview_session_id,
                score=int(overall_score) if overall_score is not None else None,
                evidence_summary=evidence_text,
            )
            if next_items != current_items:
                store.create_pending_profile_update(
                    source_type="interview_reflection",
                    operation="update",
                    path="interviewWeakPointItems",
                    new_value=next_items,
                    old_value=current_items,
                    reason="面试复盘发现薄弱点，请确认后写入长期画像",
                    evidence=[evidence_key],
                    confidence=WEAK_POINTS_CONFIDENCE,
                    session_id=conversation_session_id,
                )

    if profile_write_enabled and overall_score is not None and int(overall_score) >= 85:
        resolved = infer_resolved_weak_points(
            [str(w) for w in (profile.get("interviewWeakPoints") or [])],
            raw_weak_points,
            int(overall_score),
            payload.get("interviewType", "simple"),
        )
        if resolved:
            next_items = resolve_or_improve_weak_point_items(
                current_items,
                resolved,
                session_id=interview_session_id,
                score=int(overall_score),
            )
            existing_ev = store.find_pending_update_by_evidence(evidence_key, path="interviewWeakPointItems")
            if existing_ev is None and next_items != current_items:
                store.create_pending_profile_update(
                    source_type="interview_reflection",
                    operation="update",
                    path="interviewWeakPointItems",
                    new_value=next_items,
                    old_value=current_items,
                    reason=f"本次面试 ({overall_score} 分) 显示以下弱点已有改善：{'、'.join(resolved)}",
                    evidence=[evidence_key],
                    confidence=0.7,
                    session_id=conversation_session_id,
                )

    if profile_write_enabled and SUMMARY_CONFIDENCE >= 0.6:
        existing = store.find_pending_update_by_evidence(evidence_key, path="memorySummaryStructured")
        if existing is None:
            current = profile.get("memorySummaryStructured") or {}
            next_summary = build_memory_summary_structured(profile, payload)
            new_text = render_memory_summary(next_summary)
            old_text = str(profile.get("memorySummary") or "").strip()
            if summary_changed_significantly(old_text, new_text):
                store.create_pending_profile_update(
                    source_type="interview_reflection",
                    operation="update",
                    path="memorySummaryStructured",
                    new_value=next_summary,
                    old_value=current,
                    reason="面试完成，摘要可能改进长期画像，请确认后写入",
                    evidence=[evidence_key],
                    confidence=SUMMARY_CONFIDENCE,
                    session_id=conversation_session_id,
                )


def _stream(iterator, mapper):
    def generate():
        try:
            for event, payload in iterator:
                if event == "trace":
                    yield trace_event(payload)
                elif event == "delta":
                    yield delta_event(str(payload))
                elif event == "result":
                    yield result_event(mapper(payload))
        except Exception as exc:  # pragma: no cover - defensive API boundary
            logger.exception("api.stream.error message=%s", exc)
            yield error_event(str(exc))

    return StreamingResponse(generate(), media_type="application/x-ndjson")


@router.get("/jobs/search")
def search_jobs(q: str | None = None) -> list[dict[str, Any]]:
    # ── When Zizai is configured, use external data exclusively ──
    from .config import get_settings

    settings = get_settings()
    zai_configured = bool(getattr(settings, "zizai_configured", False))
    if zai_configured:
        search_query = (q or "").strip() or "工程师"
        try:
            ext_result = search_external_job_tool(
                query=search_query, preferred_skills=[], limit=30,
            )
            jobs: list[dict[str, Any]] = []
            for ext_job in (ext_result.get("jobs") or []):
                if isinstance(ext_job, dict):
                    jobs.append(_job_summary(ext_job))
            return jobs
        except Exception:
            pass  # fall through to local data on error

    # Zizai not configured — use local data
    jobs = [_job_summary(job.model_dump(by_alias=True)) for job in get_data_store().load_jobs()]
    if not q:
        return jobs
    lowered = q.lower()
    return [
        job for job in jobs
        if lowered in (job.get("title") or "").lower()
        or lowered in (job.get("company") or "").lower()
        or lowered in (job.get("jobType") or "").lower()
    ]


@router.get("/jobs/external-search")
def search_external_jobs(q: str, limit: int = 12) -> dict[str, Any]:
    query = (q or "").strip()
    if not query:
        return {"jobs": [], "count": 0, "query": "", "warnings": []}
    result = search_external_job_tool(query=query, preferred_skills=[], limit=max(1, min(limit, 30)))
    jobs = []
    for job in result.get("jobs") or []:
        if isinstance(job, dict):
            jobs.append(_job_summary(job))
    return {
        "jobs": jobs,
        "count": len(jobs),
        "query": result.get("query") or query,
        "warnings": result.get("warnings") or [],
    }


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict[str, Any]:
    job = _job_map().get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_summary(job)


@router.post("/jobs/match")
@_api_limiter.limit("20/minute")
def match_jobs(request: Request, payload: MatchApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_match(
        MatchRequest(
            candidate=_candidate_from_payload(candidate_dict),
            resumeText=payload.resumeText,
            limit=payload.limit or 5,
            conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        )
    )
    return _match_response(candidate_id, response)


@router.post("/jobs/match/stream")
@_api_limiter.limit("20/minute")
def match_jobs_stream(request: Request, payload: MatchApiPayload = Body(...)) -> StreamingResponse:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    request = MatchRequest(
        candidate=_candidate_from_payload(candidate_dict),
        resumeText=payload.resumeText,
        limit=payload.limit or 5,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )
    return _stream(iter_match_events(request), lambda response: _match_response(candidate_id, response))


async def _extract_upload_text(file: UploadFile) -> str:
    data = await file.read()
    filename = (file.filename or "").lower()
    content_type = (file.content_type or "").lower()
    if not data:
        raise HTTPException(status_code=400, detail="Resume file is empty. Please upload a PDF, DOCX, or TXT file with text content.")
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Resume file must not exceed 20MB.")
    if filename.endswith(".pdf") or "pdf" in content_type:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    elif filename.endswith(".docx") or "wordprocessingml" in content_type:
        document = Document(io.BytesIO(data))
        text = "\n".join(paragraph.text for paragraph in document.paragraphs).strip()
    elif filename.endswith(".txt") or content_type.startswith("text/"):
        text = data.decode("utf-8", errors="ignore").strip()
    else:
        raise HTTPException(status_code=400, detail="Only PDF, DOCX, and TXT resume files are supported.")
    if not text:
        raise HTTPException(status_code=400, detail="Could not extract text from the resume file.")
    return text


def _upload_structured(extracted_text: str, target_role: str | None) -> dict[str, Any]:
    candidate = {
        "name": "同学",
        "targetRole": target_role or "",
        "summary": extracted_text,
        "skills": [],
        "projects": [],
    }
    return parse_resume_text(extracted_text, candidate)


def _upload_trace(step: str) -> list[dict[str, Any]]:
    return [
        {
            "step": step,
            "status": "completed",
            "summary": "Uploaded resume text was extracted and converted into a structured preview.",
            "toolCalls": [],
            "warnings": [],
        }
    ]


def _profile_trace(store, stage: str, summary: str, payload: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return store.profile_memory_trace(stage, summary, payload)


def _load_or_create_agent_context(session_id: int | None, *, create_if_missing: bool = True):
    from .agent.context import AgentContext

    store = get_backend_store()
    snapshot = store.load_memory_snapshot(session_id=session_id)
    user_profile = snapshot["userProfile"] or {}
    latest_asset = snapshot["latestResumeAsset"]
    if snapshot["conversation"]:
        context = AgentContext.from_dict(snapshot["conversation"]["context"])
        context.session_id = snapshot["conversation"]["id"]
    else:
        context = AgentContext()
        if create_if_missing:
            context.session_id = store.create_conversation(context.to_dict())
    context.memory_sharing_enabled = bool(snapshot.get("memoryEnabled", True))
    context.profile_write_enabled = bool(snapshot.get("profileWriteEnabled", store.is_profile_write_enabled()))
    if not context.memory_sharing_enabled:
        context.user_profile = snapshot["userProfile"]
    elif not context.user_profile or not store.is_meaningful_profile(context.user_profile):
        context.user_profile = user_profile
    if latest_asset and latest_asset.get("renderedMarkdown"):
        context.active_resume_asset_id = latest_asset.get("id")
        context.resume_text = context.resume_text or latest_asset["renderedMarkdown"]
        if not context.get_active_artifact("resume"):
            context.add_artifact(
                kind="resume",
                title=latest_asset.get("fileName") or "Imported resume",
                file_name=latest_asset.get("fileName"),
                content=latest_asset.get("renderedMarkdown") or "",
                structured=latest_asset.get("structuredContent") or {},
                metadata={"source": "persisted_asset", "assetId": latest_asset.get("id")},
                artifact_id=f"resume_{latest_asset.get('id')}",
                active=True,
            )
    context.portrait = snapshot["portrait"]
    context.profile_summary = _build_profile_summary(context.user_profile)
    if not snapshot["conversation"] and create_if_missing:
        context.session_id = store.create_conversation(context.to_dict())
    return context


def _save_agent_context(
    context: Any,
    candidate_id: int | None = None,
    *,
    persist_user_profile: bool = True,
) -> None:
    store = get_backend_store()
    if persist_user_profile and context.profile_write_enabled and context.user_profile and store.is_meaningful_profile(context.user_profile):
        store.save_user_profile(context.user_profile)
    if context.session_id is None:
        context.session_id = store.create_conversation(context.to_dict(), candidate_id=candidate_id)
    store.update_conversation(context.session_id, context.to_dict(), candidate_id=candidate_id)


@router.get("/memory/pending")
def list_pending_memory_updates(evidence: str | None = None, sourceType: str | None = None) -> dict[str, Any]:
    store = get_backend_store()
    return {"items": store.list_pending_profile_updates(evidence=evidence, source_type=sourceType)}


@router.post("/memory/pending/{update_id}/accept")
def accept_pending_memory_update(update_id: int) -> dict[str, Any]:
    store = get_backend_store()
    item = store.accept_pending_profile_update(update_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Pending memory update not found")
    return {"item": item}


@router.post("/memory/pending/{update_id}/reject")
def reject_pending_memory_update(update_id: int) -> dict[str, Any]:
    store = get_backend_store()
    item = store.reject_pending_profile_update(update_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Pending memory update not found")
    return {"item": item}


@router.get("/memory/pending/{update_id}")
def get_pending_memory_update(update_id: int) -> dict[str, Any]:
    store = get_backend_store()
    item = store.get_pending_profile_update(update_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Pending memory update not found")
    return {"item": item}


@router.get("/memory/profile")
def get_memory_profile() -> dict[str, Any]:
    store = get_backend_store()
    config = store.get_memory_config()
    return {
        "profile": store.read_user_profile(),
        "config": {
            "shared_memory": config.get("shared_memory", True),
            "profile_write": config.get("profile_write", True),
        },
    }


def _profile_path_value(profile: dict[str, Any], path: str) -> Any:
    current: Any = profile
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


@router.patch("/memory/profile")
def update_memory_profile(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    operation = str(payload.get("operation") or "update").strip()
    path = str(payload.get("path") or "").strip()
    if not path:
        raise HTTPException(status_code=400, detail="path is required")
    if operation not in {"add", "update", "remove", "merge"}:
        raise HTTPException(status_code=400, detail="operation must be add, update, remove, or merge")

    store = get_backend_store()
    current = store.read_user_profile()
    old_value = _profile_path_value(current, path)
    result = store.commit_profile_update(
        operation=operation,
        path=path,
        old_value=old_value,
        new_value=payload.get("value"),
        reason=str(payload.get("reason") or "手动编辑记忆画像"),
        evidence=["memory_management_page"],
        confidence=1.0,
    )
    return result


@router.get("/memory/events")
def list_memory_events(limit: int = 50) -> dict[str, Any]:
    return {"items": get_backend_store().list_user_profile_events(limit=limit)}


def _sync_portrait_for_session(store, candidate_id: int, session_id: int | None, data: dict[str, Any]) -> None:
    if session_id is None or candidate_id is None:
        return
    store.update_portrait(
        candidate_id=candidate_id,
        session_id=session_id,
        summary=str(data.get("summary") or ""),
        skills=list(data.get("skills") or []),
        target_roles=[data["targetRole"]] if data.get("targetRole") else [],
    )


@router.post("/resumes/parse-upload")
async def parse_upload(
    file: UploadFile = File(...),
    targetRole: str | None = Form(default=None),
    sessionId: int | None = Form(default=None),
) -> dict[str, Any]:
    extracted_text = await _extract_upload_text(file)
    structured = _upload_structured(extracted_text, targetRole)
    context = _load_or_create_agent_context(sessionId, create_if_missing=False)
    inferred_target_role = targetRole or (context.candidate or {}).get("targetRole") or structured.get("headline", "")
    inferred_target_role = _normalize_target_role(inferred_target_role, fallback="")
    if not inferred_target_role:
        inferred_target_role = _normalize_target_role((structured.get("headline") or "") if isinstance(structured, dict) else "", fallback="")
    summary_snip = extracted_text[:1000]
    if not inferred_target_role:
        inferred_target_role = _normalize_target_role(summary_snip, fallback="")
    candidate_payload = {
        "name": (context.candidate or {}).get("name") or "同学",
        "targetRole": inferred_target_role,
        "summary": summary_snip,
        "skills": structured.get("skills") or [],
        "projects": structured.get("projects") or [],
    }
    candidate_id = get_backend_store().save_candidate(candidate_payload)
    store = get_backend_store()
    if context.session_id is None:
        context.session_id = store.create_conversation(context.to_dict())
    profile = store.read_user_profile()
    profile.setdefault("basicInfo", {})
    profile.setdefault("careerGoals", {})
    profile["basicInfo"]["name"] = candidate_payload["name"] or profile["basicInfo"].get("name") or "同学"
    if structured.get("education"):
        profile["basicInfo"]["education"] = [str(item) for item in structured.get("education", []) if str(item).strip()]
    if inferred_target_role:
        profile["careerGoals"]["targetRoles"] = [inferred_target_role]
    else:
        profile["careerGoals"]["targetRoles"] = _filter_target_roles([
            candidate_payload["targetRole"],
            structured.get("headline"),
            candidate_payload["summary"],
        ])
    profile["careerGoals"]["preferredIndustries"] = list(dict.fromkeys(profile["careerGoals"].get("preferredIndustries", []) + (["互联网"] if structured.get("skills") else [])))
    profile["skills"] = clean_skills(sorted({*map(str, profile.get("skills", [])), *map(str, candidate_payload["skills"]), *map(str, structured.get("skills", []))}))
    profile["strengths"] = list(dict.fromkeys(profile.get("strengths", []) + ["具备结构化简历内容", "有项目与实习经历"]))
    profile["resumeIssues"] = list(dict.fromkeys(profile.get("resumeIssues", []) + ["目标岗位信息待明确"]))
    profile["memorySummary"] = _build_resume_memory_summary(structured, extracted_text)
    profile["updatedAt"] = profile.get("updatedAt") or profile.get("updated_at")
    previous_profile = store.read_user_profile()
    asset_id = get_backend_store().save_resume_asset(
        candidate_id=candidate_id,
        session_id=context.session_id,
        source_type="UPLOAD",
        file_name=file.filename,
        original_content=extracted_text,
        structured_content=structured,
    )
    context.active_resume_asset_id = asset_id
    profile_write_enabled = bool(getattr(context, "profile_write_enabled", store.is_profile_write_enabled()))
    pending_updates = []
    if profile_write_enabled:
        resumed_name = str(profile["basicInfo"]["name"] or "")
        if is_valid_name(resumed_name):
            pending_updates.append(store.create_pending_profile_update(
                source_type="resume_upload",
                operation="update",
                path="basicInfo.name",
                new_value=resumed_name,
                old_value=(previous_profile.get("basicInfo") or {}).get("name"),
                reason="简历上传同步姓名",
                evidence=[f"resume_asset:{asset_id}"],
                confidence=estimate_name_confidence(resumed_name),
                session_id=context.session_id,
            ))
        target_roles = profile["careerGoals"].get("targetRoles", [])
        role_conf = estimate_role_confidence(target_roles, from_llm=not bool(inferred_target_role))
        if role_conf >= 0.6:
            pending_updates.append(store.create_pending_profile_update(
                source_type="resume_upload",
                operation="update",
                path="careerGoals.targetRoles",
                new_value=target_roles,
                old_value=(previous_profile.get("careerGoals") or {}).get("targetRoles", []),
                reason="简历上传同步目标岗位",
                evidence=[f"resume_asset:{asset_id}"],
                confidence=role_conf,
                session_id=context.session_id,
            ))
        cleaned_skills = profile["skills"]
        if cleaned_skills:
            pending_updates.append(store.create_pending_profile_update(
                source_type="resume_upload",
                operation="update",
                path="skills",
                new_value=cleaned_skills,
                old_value=previous_profile.get("skills", []),
                reason="简历上传同步技能",
                evidence=[f"resume_asset:{asset_id}"],
                confidence=0.85,
                session_id=context.session_id,
            ))
        new_summary = profile["memorySummary"]
        old_summary = str(previous_profile.get("memorySummary", ""))
        if summary_changed_significantly(old_summary, new_summary):
            pending_updates.append(store.create_pending_profile_update(
                source_type="resume_upload",
                operation="update",
                path="memorySummary",
                new_value=new_summary,
                old_value=old_summary,
                reason="简历上传同步记忆摘要",
                evidence=[f"resume_asset:{asset_id}"],
                confidence=0.8,
                session_id=context.session_id,
            ))
    context.candidate = candidate_payload
    _sync_portrait_for_session(store, candidate_id, context.session_id, {
        "summary": _build_resume_memory_summary(structured, extracted_text),
        "skills": candidate_payload["skills"],
        "targetRole": candidate_payload["targetRole"],
    })
    artifact = context.add_artifact(
        kind="resume",
        title=file.filename or "Uploaded resume",
        file_name=file.filename,
        content=extracted_text,
        structured=structured,
        metadata={"resumeAssetId": asset_id, "sourceType": "UPLOAD", "targetRole": targetRole},
        active=True,
    )
    context.memory_summary = f"User uploaded active resume {artifact['id']} ({artifact.get('fileName')}, {artifact.get('charCount')} chars)."
    context.profile_summary = _build_profile_summary(store.read_user_profile())
    _save_agent_context(context, candidate_id=candidate_id, persist_user_profile=False)
    return {
        "assetId": asset_id,
        "sessionId": context.session_id,
        "artifactId": artifact["id"],
        "extractedText": extracted_text,
        "structuredResume": structured,
        "pendingUpdates": pending_updates,
        "trace": [
            *_upload_trace("resume.parse_upload"),
            *_profile_trace(
                store,
                "profile_update_pending",
                "简历上传已生成待确认记忆更新，尚未写入长期画像",
                {
                    "sessionId": context.session_id,
                    "candidateId": candidate_id,
                    "pendingUpdateCount": len(pending_updates),
                    "pendingUpdateIds": [item.get("id") for item in pending_updates],
                },
            ),
        ],
        "warnings": [],
    }


@router.post("/resumes/extract-upload-preview")
async def extract_upload_preview(file: UploadFile = File(...), targetRole: str | None = None) -> dict[str, Any]:
    extracted_text = await _extract_upload_text(file)
    return {
        "extractedText": extracted_text,
        "structuredResume": _upload_structured(extracted_text, targetRole),
        "trace": _upload_trace("resume.preview_upload"),
        "warnings": [],
    }


@router.post("/resumes/generate")
@_api_limiter.limit("20/minute")
def generate_resume(request: Request, payload: ResumeApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_resume(_resume_request_from_payload(payload, candidate_dict))
    return _resume_response_with_chat_persist(
        candidate_id,
        payload.targetJobId,
        response,
        payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )


@router.post("/resumes/generate/stream")
@_api_limiter.limit("20/minute")
def generate_resume_stream(request: Request, payload: ResumeApiPayload = Body(...)) -> StreamingResponse:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    resume_request = _resume_request_from_payload(payload, candidate_dict)
    return _stream(
        iter_resume_events(resume_request),
        lambda response: _resume_response_with_chat_persist(
            candidate_id,
            payload.targetJobId,
            response,
            payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        ),
    )


def _markdown_lines(title: str, markdown: str) -> list[str]:
    text = markdown.strip() or title
    lines = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped:
            lines.append("")
            continue
        stripped = re.sub(r"^#{1,6}\s*", "", stripped)
        stripped = re.sub(r"^\s*[-*+]\s+", "- ", stripped)
        stripped = stripped.replace("**", "").replace("__", "").replace("`", "")
        lines.append(stripped)
    return lines or [title]


def _render_docx(title: str, markdown: str) -> bytes:
    document = Document()
    for line in _markdown_lines(title, markdown):
        if not line:
            document.add_paragraph("")
        elif line.startswith("- "):
            document.add_paragraph(line[2:], style="List Bullet")
        else:
            document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _escape_pdf_text(value: str) -> str:
    return value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if draw.textlength(candidate, font=font) <= max_width or not current:
            current = candidate
            continue
        lines.append(current)
        current = char.strip() if char.isspace() else char
    if current:
        lines.append(current)
    return lines or [""]


def _reportlab_font_path() -> str:
    candidates = [
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simsun.ttc",
    ]
    for path in candidates:
        try:
            with open(path, "rb"):
                return path
        except OSError:
            continue
    raise FileNotFoundError("No CJK font found for PDF export")


def _render_pdf_text(title: str, markdown: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    font_name = "JobAgentCJK"
    bold_font_name = "JobAgentCJKBold"
    font_path = _reportlab_font_path()
    if font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font_name, font_path))
    if bold_font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(bold_font_name, font_path))

    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=title,
    )
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "JobAgentBody",
        parent=styles["BodyText"],
        fontName=font_name,
        fontSize=10.5,
        leading=16,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=6,
        wordWrap="CJK",
    )
    bullet_style = ParagraphStyle(
        "JobAgentBullet",
        parent=body_style,
        leftIndent=14,
        firstLineIndent=-8,
    )
    heading_style = ParagraphStyle(
        "JobAgentHeading",
        parent=body_style,
        fontName=bold_font_name,
        fontSize=13,
        leading=18,
        spaceBefore=10,
        spaceAfter=8,
    )
    title_style = ParagraphStyle(
        "JobAgentTitle",
        parent=heading_style,
        fontSize=18,
        leading=24,
        alignment=1,
        spaceBefore=0,
        spaceAfter=12,
    )

    flowables = []

    raw_markdown = markdown.strip() or f"# {title}"
    for raw in raw_markdown.splitlines():
        stripped = raw.strip()
        if not stripped:
            flowables.append(Spacer(1, 4))
            continue
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            text = re.sub(r"^#{1,6}\s*", "", stripped)
            flowables.append(Paragraph(_pdf_markup(text), title_style if level == 1 else heading_style))
            continue
        if re.match(r"^\s*[-*+]\s+", stripped):
            text = re.sub(r"^\s*[-*+]\s+", "", stripped)
            flowables.append(Paragraph(f"- {_pdf_markup(text)}", bullet_style))
            continue
        flowables.append(Paragraph(_pdf_markup(stripped), body_style))

    document.build(flowables)
    return output.getvalue()


def _pdf_markup(text: str) -> str:
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("**", "")
        .replace("__", "")
        .replace("`", "")
    )
    return escaped


def _render_pdf(title: str, markdown: str) -> bytes:
    try:
        return _render_pdf_text(title, markdown)
    except Exception:
        return _render_pdf_image(title, markdown)


def _render_pdf_image(title: str, markdown: str) -> bytes:
    width, height = 1240, 1754
    margin_x, margin_y = 96, 88
    max_width = width - margin_x * 2
    line_gap = 12
    body_font = _pdf_font(28)
    bullet_font = _pdf_font(28)
    heading_font = _pdf_font(34, bold=True)
    title_font = _pdf_font(42, bold=True)

    pages: list[Image.Image] = []
    page = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(page)
    y = margin_y

    def new_page() -> None:
        nonlocal page, draw, y
        pages.append(page)
        page = Image.new("RGB", (width, height), "white")
        draw = ImageDraw.Draw(page)
        y = margin_y

    raw_markdown = markdown.strip() or f"# {title}"
    for raw in raw_markdown.splitlines():
        stripped = raw.strip()
        if not stripped:
            y += 18
            continue
        is_heading = stripped.startswith("#")
        is_bullet = bool(re.match(r"^\s*[-*+]\s+", stripped))
        level = len(stripped) - len(stripped.lstrip("#")) if is_heading else 0
        text = re.sub(r"^#{1,6}\s*", "", stripped)
        text = re.sub(r"^\s*[-*+]\s+", "• ", text)
        text = text.replace("**", "").replace("__", "").replace("`", "")
        font = title_font if level == 1 else heading_font if is_heading else bullet_font if is_bullet else body_font
        spacing_after = 20 if is_heading else 10
        for wrapped in _wrap_text(draw, text, font, max_width):
            bbox = draw.textbbox((margin_x, y), wrapped, font=font)
            line_height = bbox[3] - bbox[1] + line_gap
            if y + line_height > height - margin_y:
                new_page()
            draw.text((margin_x, y), wrapped, fill=(15, 23, 42), font=font)
            y += line_height
        y += spacing_after

    pages.append(page)
    output = io.BytesIO()
    first, rest = pages[0], pages[1:]
    first.save(output, format="PDF", save_all=True, append_images=rest, resolution=150.0)
    return output.getvalue()


@router.post("/resumes/review-item/rewrite")
def rewrite_review_item(payload: RewriteReviewItemRequest) -> dict[str, Any]:
    """Instant rewrite of a single review item based on user supplement text.

    Loads the draft session, finds the review item, calls the LLM to rewrite
    the bullet incorporating the user's supplement, then updates the draft
    state and returns the updated review item.
    """
    session_id = payload.review_session_id
    item_id = payload.item_id
    supplement_text = (payload.supplement_text or "").strip()

    if not supplement_text:
        raise HTTPException(status_code=400, detail="补充说明不能为空。")

    draft_state = _load_draft_state(session_id)
    if draft_state is None:
        raise HTTPException(status_code=404, detail="草稿会话已过期或不存在，请重新生成草稿。")

    # Find the review item in the draft state
    review_items: list[dict] = draft_state.get("review_items", [])
    target_item: dict | None = None
    for item in review_items:
        if item.get("id") == item_id:
            target_item = item
            break

    if target_item is None:
        raise HTTPException(status_code=404, detail=f"审阅项 {item_id} 不存在。")

    # Items are stored with model_dump(by_alias=True) → camelCase keys.
    # Normalize for internal use by trying alias names first, then field names.
    def _get_field(d: dict, *names: str, default: str = "") -> str:
        for n in names:
            val = d.get(n)
            if val is not None and val != "":
                return str(val)
        return default

    original = _get_field(target_item, "originalSentence", "original_sentence")
    suggested = _get_field(target_item, "suggestedSentence", "suggested_sentence")
    section = _get_field(target_item, "section", default="project")

    # Reconstruct structured and jd for the rewrite function
    structured_raw = draft_state.get("structured")
    jd_raw = draft_state.get("jd")

    structured = (
        structured_raw if isinstance(structured_raw, StructuredResume)
        else StructuredResume.model_validate(structured_raw)
    )
    jd = (
        jd_raw if isinstance(jd_raw, JobDescriptionAnalysis)
        else JobDescriptionAnalysis.model_validate(jd_raw)
    )

    # Call the LLM to rewrite with supplement
    engine = NarrativeEngine()
    try:
        rewritten = _rewrite_bullet_with_supplement(
            engine, original, section, supplement_text, structured, jd,
        )
    except Exception as exc:
        logger.exception("rewrite_review_item: LLM rewrite failed itemId=%s", item_id)
        raise HTTPException(status_code=502, detail=f"补充说明改写失败：{exc}")

    # Update the draft state: replace suggestedSentence in raw_sections
    raw_sections: list[str] = draft_state.get("raw_sections", [])
    found_in_raw = False
    for i, sec in enumerate(raw_sections):
        if isinstance(sec, str) and suggested in sec:
            raw_sections[i] = sec.replace(suggested, rewritten, 1)
            found_in_raw = True

    # Also update review_preview_markdown if it exists in draft state
    preview_md: str | None = draft_state.get("review_preview_markdown")
    if preview_md:
        if suggested in preview_md:
            preview_md = preview_md.replace(suggested, rewritten)
        elif not found_in_raw:
            # For fact_check items whose sentences are in the preview markdown
            # but NOT in raw_sections, try per-line normalized matching
            import re as _re2
            target_norm = suggested.strip().replace('\n', ' ').strip()
            lines = preview_md.splitlines()
            for li, line in enumerate(lines):
                bullet_body = _re2.sub(r"^\s*[-*]\s*", "", line.strip()).strip()
                if bullet_body == target_norm:
                    lines[li] = line.replace(suggested if suggested in line else bullet_body, rewritten, 1)
                    break
            preview_md = '\n'.join(lines)
        draft_state["review_preview_markdown"] = preview_md

    # Update the review item in place (using camelCase alias keys to match stored format)
    target_item["suggestedSentence"] = rewritten
    target_item["status"] = "pending_review"
    target_item["decision"] = None
    target_item["supplementText"] = supplement_text

    # Persist the updated draft state
    _store_draft_state(session_id, draft_state)

    # Build the response review item
    updated_item = ResumeReviewItem.model_validate(target_item)
    rewrite_warnings = engine.warnings()

    return RewriteReviewItemResponse(
        review_item=updated_item,
        trace=[{
            "step": "resume.review_item_rewrite",
            "status": "completed",
            "summary": "已根据补充说明重新生成当前审阅项建议。",
            "warnings": rewrite_warnings,
        }],
        warnings=rewrite_warnings,
    ).model_dump(by_alias=True)


@router.post("/resumes/export")
def export_resume(payload: ExportResumeApiPayload) -> Response:
    title = payload.title or "resume"
    markdown = payload.markdown or ""
    fmt = (payload.format or "DOCX").upper()
    safe_title = re.sub(r'[\\/:*?"<>|\s]+', "-", title).strip("-") or "resume"
    if fmt == "PDF":
        content = _render_pdf(title, markdown)
        media_type = "application/pdf"
        filename = f"{safe_title}.pdf"
    else:
        content = _render_docx(title, markdown)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        filename = f"{safe_title}.docx"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=\"resume.{fmt.lower()}\"; filename*=UTF-8''{quote(filename, safe='')}"},
    )


@router.get("/resumes")
def list_resumes(candidateId: int | None = None, limit: int = 20, includeArchived: bool = False) -> list[dict[str, Any]]:
    return get_backend_store().list_resume_assets(candidate_id=candidateId, limit=limit, include_archived=includeArchived)


@router.get("/resumes/{asset_id}")
def get_resume(asset_id: int) -> dict[str, Any]:
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


@router.patch("/resumes/{asset_id}")
def update_resume(asset_id: int, payload: UpdateResumeApiPayload = Body(...)) -> dict[str, Any]:
    updated = get_backend_store().update_resume_asset_metadata(
        asset_id,
        title=payload.title,
        target_role=payload.targetRole or payload.target_role,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


@router.post("/resumes/{asset_id}/default")
def set_default_resume(asset_id: int) -> dict[str, Any]:
    updated = get_backend_store().set_default_resume_asset(asset_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


@router.post("/resumes/{asset_id}/archive")
def archive_resume(asset_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_resume_asset(asset_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


@router.post("/resumes/{asset_id}/restore")
def restore_resume(asset_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_resume_asset(asset_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


@router.get("/interviews")
def list_interviews(
    candidateId: int | None = None,
    status: str | None = None,
    limit: int = 20,
    includeArchived: bool = False,
) -> list[dict[str, Any]]:
    return get_backend_store().list_interview_sessions(
        candidate_id=candidateId,
        status=status,
        limit=limit,
        include_archived=includeArchived,
    )


@router.patch("/interviews/{session_id}")
def update_interview(session_id: int, payload: UpdateInterviewApiPayload = Body(...)) -> dict[str, Any]:
    updated = get_backend_store().update_interview_metadata(
        session_id,
        title=payload.title,
        tags=payload.tags,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


@router.post("/interviews/{session_id}/archive")
def archive_interview(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_interview_session(session_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


@router.post("/interviews/{session_id}/restore")
def restore_interview(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_interview_session(session_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return get_interview(session_id)


@router.post("/interviews/start")
@_api_limiter.limit("20/minute")
def start_interview(request: Request, payload: InterviewStartApiPayload = Body(...)) -> dict[str, Any]:
    existing_id = _existing_interview_for_launch(payload.model_dump(by_alias=True))
    if existing_id is not None:
        return get_interview(existing_id)
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    resume_asset_id = _optional_int(payload.resumeAssetId)
    avoid_list = payload.avoidFirstQuestions
    rounds = payload.rounds if payload.rounds > 0 else DEFAULT_INTERVIEW_ROUNDS
    metadata = dict(payload.metadata or {})
    metadata.setdefault("useInterviewMemory", True if payload.useInterviewMemory is None else bool(payload.useInterviewMemory))
    request = InterviewRequest(
        action="start",
        candidate=_candidate_from_payload(candidate_dict),
        targetJobId=payload.targetJobId,
        resumeText=payload.resumeText,
        rounds=rounds,
        avoidFirstQuestions=avoid_list or None,
        history=[],
        answer=None,
        finishAfterAnswer=False,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        interviewType=payload.interviewType or "simple",
        focusInstructions=payload.focusInstructions,
        avoidInstructions=payload.avoidInstructions,
        customInstructions=payload.customInstructions,
        competencies=payload.competencies,
        useInterviewMemory=payload.useInterviewMemory,
    )
    conv_session_id = payload.conversationSessionId or payload.chatSessionId or payload.sessionId
    return _persist_interview(
        candidate_id,
        payload.targetJobId,
        payload.resumeText,
        candidate_dict,
        run_interview(request),
        conv_session_id,
        resume_asset_id,
        metadata,
    )


@router.post("/interviews/start/stream")
@_api_limiter.limit("20/minute")
def start_interview_stream(request: Request, payload: InterviewStartApiPayload = Body(...)) -> StreamingResponse:
    existing_id = _existing_interview_for_launch(payload.model_dump(by_alias=True))
    if existing_id is not None:
        return _single_result_stream(get_interview(existing_id))
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    resume_asset_id = _optional_int(payload.resumeAssetId)
    avoid_list = payload.avoidFirstQuestions
    rounds = payload.rounds if payload.rounds > 0 else DEFAULT_INTERVIEW_ROUNDS
    metadata = dict(payload.metadata or {})
    metadata.setdefault("useInterviewMemory", True if payload.useInterviewMemory is None else bool(payload.useInterviewMemory))
    request = InterviewRequest(
        action="start",
        candidate=_candidate_from_payload(candidate_dict),
        targetJobId=payload.targetJobId,
        resumeText=payload.resumeText,
        rounds=rounds,
        avoidFirstQuestions=avoid_list or None,
        history=[],
        answer=None,
        finishAfterAnswer=False,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        interviewType=payload.interviewType or "simple",
        focusInstructions=payload.focusInstructions,
        avoidInstructions=payload.avoidInstructions,
        customInstructions=payload.customInstructions,
        competencies=payload.competencies,
        useInterviewMemory=payload.useInterviewMemory,
    )
    conv_session_id = payload.conversationSessionId or payload.chatSessionId or payload.sessionId
    return _stream(
        iter_interview_events(request),
        lambda response: _persist_interview(
            candidate_id,
            payload.targetJobId,
            payload.resumeText,
            candidate_dict,
            response,
            conv_session_id,
            resume_asset_id,
            metadata,
        ),
    )


@router.post("/interviews/{session_id}/reply")
@_api_limiter.limit("20/minute")
def reply_interview(request: Request, session_id: int, payload: InterviewReplyApiPayload) -> dict[str, Any]:
    session = get_backend_store().get_interview_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    turns = get_backend_store().get_interview_turns(session_id)
    turns.append({"speaker": "candidate", "content": payload.answer or "", "score": None, "feedback": None})
    candidate_json = json.loads(session["candidate_json"]) if session["candidate_json"] else None
    pr = payload.plannedRounds or payload.rounds
    stored_plan = session["plan_summary"] or ""
    session_metadata = json.loads(session["metadata_json"]) if session["metadata_json"] else {}
    reply_rounds = int(pr) if isinstance(pr, int) and pr > 0 else interview_target_rounds_from_plan_summary(stored_plan)
    conv_id = payload.conversationSessionId or payload.chatSessionId or session["conversation_session_id"]
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile.model_validate(candidate_json) if candidate_json else None,
        targetJobId=session["job_posting_id"],
        resumeText=session["resume_text"],
        rounds=reply_rounds,
        basePlanSummary=stored_plan,
        history=[InterviewTurn.model_validate(turn) for turn in turns],
        answer=payload.answer,
        finishAfterAnswer=payload.finishAfterAnswer,
        conversationSessionId=conv_id,
        interviewSessionId=session_id,
        useInterviewMemory=bool(session_metadata.get("useInterviewMemory", True)),
    )
    response = run_interview(request)
    response_payload = response.model_dump(by_alias=True)
    merged_turns = turns + response_payload.get("turns", [])
    out_status = response_payload.get("status") or "in_progress"
    if out_status == "completed":
        plan_for_db = (response_payload.get("planSummary") or "").strip() or stored_plan
    else:
        plan_for_db = stored_plan or (response_payload.get("planSummary") or "").strip()
    get_backend_store().update_interview_session(
        session_id,
        status=out_status,
        plan_summary=plan_for_db,
        current_question=response_payload.get("nextQuestion"),
        overall_score=response_payload.get("overallScore"),
        turns=merged_turns,
        reflection=response_payload.get("reflection"),
    )
    _sync_interview_result_to_conversation(
        conv_id,
        session_id,
        response_payload,
        merged_turns,
    )
    fresh_row = get_backend_store().get_interview_session(session_id)
    fresh_meta = json.loads(fresh_row["metadata_json"]) if fresh_row and fresh_row["metadata_json"] else {}
    return {
        "sessionId": session_id,
        "status": response_payload.get("status"),
        "planSummary": response_payload.get("planSummary"),
        "nextQuestion": response_payload.get("nextQuestion"),
        "overallScore": response_payload.get("overallScore"),
        "turns": merged_turns,
        "reflection": response_payload.get("reflection"),
        "trace": response_payload.get("trace") or [],
        "warnings": response_payload.get("warnings") or [],
        "metadata": fresh_meta,
        "executionPlan": response_payload.get("executionPlan") or fresh_meta.get("interview_state", {}).get("execution_plan"),
        "currentPlanStep": response_payload.get("currentPlanStep"),
    }


@router.post("/interviews/{session_id}/early-exit")
def interview_early_exit(
    session_id: int,
    payload: InterviewEarlyExitApiPayload = Body(default_factory=InterviewEarlyExitApiPayload),
) -> dict[str, Any]:
    """与对话内「结束面试」一致：不追加当前输入框答案，直接补点评与复盘或标记放弃。"""
    store = get_backend_store()
    session_row = store.get_interview_session(session_id)
    if session_row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    if session_row["status"] != "in_progress":
        raise HTTPException(status_code=400, detail="Interview not in progress")

    turns_before = store.get_interview_turns(session_id)
    from .workflows.interview import _count_substantive_candidate_answers, run_interview_early_exit_completion

    cand_n = _count_substantive_candidate_answers(turns_before)
    conv_raw = payload.conversationSessionId or payload.chatSessionId or session_row["conversation_session_id"]
    try:
        conv_int = int(conv_raw) if conv_raw is not None else None
    except (TypeError, ValueError):
        conv_int = None

    if cand_n == 0:
        store.mark_interview_session_abandoned(session_id)
        _patch_conversation_active_interview(conv_int, None)
        return {
            "sessionId": session_id,
            "status": "abandoned",
            "planSummary": "面试已提前结束（尚无实质作答）",
            "nextQuestion": None,
            "overallScore": None,
            "turns": turns_before,
            "reflection": None,
            "trace": [],
            "warnings": ["没有可复盘的实质作答，面试已提前结束。"],
        }

    cand_json = session_row["candidate_json"]
    tr = ""
    if cand_json:
        try:
            data = json.loads(cand_json)
            tr = (data.get("targetRole") or data.get("target_role") or "").strip()
        except (json.JSONDecodeError, TypeError):
            tr = ""
    target_role = tr or "目标岗位"

    merged_turns, resp, _trace_steps = run_interview_early_exit_completion(
        turns_before,
        target_role,
        session_row["resume_text"],
        session_row["plan_summary"] or "",
    )
    payload_out = resp.model_dump(by_alias=True)
    plan_for_db = (payload_out.get("planSummary") or "").strip() or (session_row["plan_summary"] or "")
    store.update_interview_session(
        session_id,
        status="completed",
        plan_summary=plan_for_db,
        current_question=None,
        overall_score=payload_out.get("overallScore"),
        turns=merged_turns,
        reflection=payload_out.get("reflection"),
    )
    _patch_conversation_active_interview(conv_int, None)
    _sync_interview_result_to_conversation(conv_int, session_id, payload_out, merged_turns)
    return {
        "sessionId": session_id,
        "status": payload_out.get("status"),
        "planSummary": payload_out.get("planSummary"),
        "nextQuestion": payload_out.get("nextQuestion"),
        "overallScore": payload_out.get("overallScore"),
        "turns": merged_turns,
        "reflection": payload_out.get("reflection"),
        "trace": payload_out.get("trace") or [],
        "warnings": payload_out.get("warnings") or [],
    }


@router.post("/interviews/{session_id}/reply/stream")
@_api_limiter.limit("20/minute")
def reply_interview_stream(request: Request, session_id: int, payload: InterviewReplyApiPayload) -> StreamingResponse:
    def mapper(response: Any) -> dict[str, Any]:
        return _reply_stream_result(session_id, payload, response)

    session = get_backend_store().get_interview_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    turns = get_backend_store().get_interview_turns(session_id)
    turns.append({"speaker": "candidate", "content": payload.answer or "", "score": None, "feedback": None})
    candidate_json = json.loads(session["candidate_json"]) if session["candidate_json"] else None
    pr = payload.plannedRounds or payload.rounds
    stored_plan = session["plan_summary"] or ""
    session_metadata = json.loads(session["metadata_json"]) if session["metadata_json"] else {}
    reply_rounds = int(pr) if isinstance(pr, int) and pr > 0 else interview_target_rounds_from_plan_summary(stored_plan)
    conv_id = payload.conversationSessionId or payload.chatSessionId or session["conversation_session_id"]
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile.model_validate(candidate_json) if candidate_json else None,
        targetJobId=session["job_posting_id"],
        resumeText=session["resume_text"],
        rounds=reply_rounds,
        basePlanSummary=stored_plan,
        history=[InterviewTurn.model_validate(turn) for turn in turns],
        answer=payload.answer,
        finishAfterAnswer=payload.finishAfterAnswer,
        conversationSessionId=conv_id,
        interviewSessionId=session_id,
        useInterviewMemory=bool(session_metadata.get("useInterviewMemory", True)),
    )
    return _stream(iter_interview_events(request), mapper)


def _reply_stream_result(session_id: int, payload: InterviewReplyApiPayload, response: Any) -> dict[str, Any]:
    turns = get_backend_store().get_interview_turns(session_id)
    if not turns or turns[-1].get("content") != payload.answer:
        turns.append({"speaker": "candidate", "content": payload.answer or "", "score": None, "feedback": None})
    response_payload = response.model_dump(by_alias=True)
    merged_turns = turns + response_payload.get("turns", [])
    sess = get_backend_store().get_interview_session(session_id)
    stored_plan = (sess["plan_summary"] or "") if sess else ""
    out_status = response_payload.get("status") or "in_progress"
    if out_status == "completed":
        plan_for_db = (response_payload.get("planSummary") or "").strip() or stored_plan
    else:
        plan_for_db = stored_plan or (response_payload.get("planSummary") or "").strip()
    get_backend_store().update_interview_session(
        session_id,
        status=out_status,
        plan_summary=plan_for_db,
        current_question=response_payload.get("nextQuestion"),
        overall_score=response_payload.get("overallScore"),
        turns=merged_turns,
        reflection=response_payload.get("reflection"),
    )
    session = get_backend_store().get_interview_session(session_id)
    _sync_interview_result_to_conversation(
        payload.conversationSessionId or payload.chatSessionId or (session["conversation_session_id"] if session else None),
        session_id,
        response_payload,
        merged_turns,
    )
    fresh_meta = json.loads(session["metadata_json"]) if session and session["metadata_json"] else {}
    return {
        "sessionId": session_id,
        "status": response_payload.get("status"),
        "planSummary": response_payload.get("planSummary"),
        "nextQuestion": response_payload.get("nextQuestion"),
        "overallScore": response_payload.get("overallScore"),
        "turns": merged_turns,
        "reflection": response_payload.get("reflection"),
        "trace": response_payload.get("trace") or [],
        "warnings": response_payload.get("warnings") or [],
        "metadata": fresh_meta,
        "executionPlan": response_payload.get("executionPlan") or fresh_meta.get("interview_state", {}).get("execution_plan"),
        "currentPlanStep": response_payload.get("currentPlanStep"),
    }


@router.get("/interviews/{session_id}")
def get_interview(session_id: int) -> dict[str, Any]:
    session = get_backend_store().get_interview_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    reflection = json.loads(session["reflection_json"]) if session["reflection_json"] else None
    tags = json.loads(session["tags_json"]) if session["tags_json"] else []
    metadata = json.loads(session["metadata_json"]) if session["metadata_json"] else {}
    return {
        "sessionId": session_id,
        "candidateId": session["candidate_profile_id"],
        "resumeAssetId": session["resume_asset_id"],
        "conversationSessionId": session["conversation_session_id"],
        "targetJobId": session["job_posting_id"],
        "title": session["title"],
        "status": session["status"],
        "planSummary": session["plan_summary"],
        "nextQuestion": session["current_question"],
        "overallScore": session["overall_score"],
        "turns": get_backend_store().get_interview_turns(session_id),
        "reflection": reflection,
        "tags": tags,
        "metadata": metadata,
        "executionPlan": metadata.get("interview_state", {}).get("execution_plan"),
        "archivedAt": session["archived_at"],
        "deletedAt": session["deleted_at"],
        "createdAt": session["created_at"],
        "updatedAt": session["updated_at"],
        "trace": [],
        "warnings": [],
    }


@router.get("/workflows/overview")
def overview() -> dict[str, Any]:
    return {
        "totalJobs": len(get_data_store().load_jobs()),
        "totalCandidates": get_backend_store().count_candidates(),
        "totalInterviewSessions": get_backend_store().count_interview_sessions(),
        "recentMatches": _recent_match_payloads(),
    }


def _recent_match_payloads() -> list[dict[str, Any]]:
    jobs = _job_map()
    payloads = []
    for row in get_backend_store().recent_matches():
        raw_snap = row["job_snapshot_json"]
        snapshot = json.loads(raw_snap) if raw_snap else None
        posting_id = row["job_posting_id"]
        job = jobs.get(posting_id)
        if job is None and snapshot:
            ref = snapshot.get("jobRef") or {}
            if ref.get("provider") == PROVIDER_LOCAL:
                job = jobs.get(ref.get("providerJobId"))
        if job is not None:
            job_summary = _job_summary(job)
        elif snapshot:
            job_summary = _job_summary_from_snapshot(snapshot)
        else:
            continue
        payloads.append(
            {
                "job": job_summary,
                "score": row["score"],
                "summary": row["summary"],
                "strengths": json.loads(row["strengths_json"] or "[]"),
                "gapAnalysis": json.loads(row["gap_analysis_json"] or "[]"),
                "jobRef": (snapshot or {}).get("jobRef"),
                "jobSnapshot": snapshot,
            }
        )
    return payloads


@router.post("/workflows/full-cycle")
@_api_limiter.limit("10/minute")
def full_cycle(request: Request, payload: FullCycleApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_workflow(
        WorkflowRequest(
            candidate=_candidate_from_payload(candidate_dict),
            resumeText=payload.resumeText,
            targetJobId=payload.targetJobId,
            conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        )
    )
    return _workflow_response(candidate_id, response)


@router.post("/workflows/full-cycle/stream")
@_api_limiter.limit("10/minute")
def full_cycle_stream(request: Request, payload: FullCycleApiPayload = Body(...)) -> StreamingResponse:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    request = WorkflowRequest(
        candidate=_candidate_from_payload(candidate_dict),
        resumeText=payload.resumeText,
        targetJobId=payload.targetJobId,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )
    return _stream(iter_workflow_events(request), lambda response: _workflow_response(candidate_id, response))


def _workflow_response(candidate_id: int | None, response: Any) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    match_payload = _match_response(candidate_id, response.match, persist=True)
    resume_payload = _resume_response(candidate_id, None, response.resume, persist=True)
    interview_payload = payload.get("interview") or {}
    matches = match_payload.get("matches") or []
    return {
        "candidateId": candidate_id,
        "matchResults": matches,
        "baseResume": resume_payload.get("baseResume"),
        "targetedResume": resume_payload.get("targetedResume"),
        "optimizedResume": resume_payload.get("optimizedResume"),
        "interviewPlan": interview_payload.get("planSummary"),
        "openingQuestion": interview_payload.get("nextQuestion"),
        "trace": payload.get("trace") or [],
        "warnings": payload.get("warnings") or [],
    }


def _session_messages(context: dict[str, Any]) -> list[dict[str, str]]:
    messages = []
    for item in context.get("conversation_messages") or context.get("history") or []:
        role = item.get("role")
        content = item.get("content")
        if role not in {"user", "assistant"} or not content:
            continue
        if role == "assistant" and str(content).startswith("[Observation]"):
            continue
        messages.append({"role": role, "content": str(content)})
    return messages


def _session_user_profile(context: dict[str, Any], session_id: int | None = None) -> dict[str, Any]:
    store = get_backend_store()
    if not bool(context.get("memory_sharing_enabled", True)):
        profile = store._default_user_profile("default-user")
    else:
        profile = store.read_user_profile()
    if session_id is not None and profile and not profile.get("sessionId"):
        profile = dict(profile)
        profile["sessionId"] = session_id
    return profile


def _filter_target_roles(values: list[Any] | None) -> list[str]:
    roles: list[str] = []
    for item in values or []:
        role = _normalize_target_role(item, fallback="")
        if role and role not in roles:
            roles.append(role)
    if not roles:
        roles.append("后端工程师")
    return roles[:5]


def _clean_summary_text(text: str) -> str:
    value = str(text or "").strip()
    if not value:
        return ""
    for marker in ("性别:", "出生年月", "教育背景", "项目", "实习", "工作经历", "个人主⻚", "个人主页"):
        value = value.replace(marker, "")
    value = " ".join(value.split())
    return value[:180].strip()


def _normalize_target_role(value: Any, *, fallback: str = "") -> str:
    text = _clean_summary_text(value)
    if not text:
        return fallback
    if len(text) > 80:
        return fallback
    from .target_role_normalize import REJECT_MARKERS
    if any(marker in text for marker in REJECT_MARKERS):
        return fallback
    if re.search(r"\d{4}\.\d{2}", text):
        return fallback

    normalized = re.sub(r"\s*[|｜/\\>]+\s*", " - ", text)
    parts = [part.strip() for part in re.split(r"\s*[-—–·]\s*", normalized) if part.strip()]
    role_keywords = ("后端工程师", "后端开发", "后端", "前端", "全栈", "测试", "运维", "算法", "产品", "研发", "工程师", "开发")
    tech_keywords = ("java", "go", "python", "c++", "c#", "node", "android", "ios", "flutter", "php", "rust", "kotlin", "scala")

    for part in parts[::-1]:
        lowered = part.lower()
        if any(keyword in part for keyword in role_keywords):
            return part
        if any(keyword in lowered for keyword in tech_keywords):
            if "后端" in text and "后端" not in part:
                return "后端工程师"
            return part

    if any(keyword in text for keyword in role_keywords):
        if "后端" in text:
            return "后端工程师"
        return text
    if any(keyword in text.lower() for keyword in tech_keywords):
        if "后端" in text:
            return "后端工程师"
        return text
    return fallback


def _build_resume_memory_summary(structured: dict[str, Any], extracted_text: str) -> str:
    parts: list[str] = []
    headline = _clean_summary_text(structured.get("headline") or "")
    if headline:
        parts.append(headline)
    skills = [str(item).strip() for item in structured.get("skills") or [] if str(item).strip()][:5]
    if skills:
        parts.append(f"技能：{'、'.join(skills)}")
    projects = [str(item).strip() for item in structured.get("projects") or [] if str(item).strip()][:2]
    if projects:
        parts.append(f"项目：{'；'.join(projects)}")
    if not parts:
        fallback = _clean_summary_text(extracted_text[:240])
        if fallback:
            parts.append(fallback)
    return " | ".join(parts)[:180]


def _display_profile_from_session(context: dict[str, Any], user_profile: dict[str, Any], portrait: dict[str, Any], *, session_id: int | None = None, candidate_id: int | None = None) -> dict[str, Any]:
    shared_memory_enabled = bool(context.get("memory_sharing_enabled", True))
    candidate = context.get("candidate") or {}

    candidate_target = candidate.get("targetRole")
    portrait_targets = portrait.get("targetRoles") or []
    profile_targets = user_profile.get("careerGoals", {}).get("targetRoles") or [] if shared_memory_enabled else []

    raw_target = candidate_target or (portrait_targets[0] if portrait_targets else "") or (profile_targets[0] if profile_targets else "")
    target_role = raw_target if isinstance(raw_target, str) and len(raw_target.strip()) <= 50 and not any(marker in raw_target for marker in ("性别:", "出生年月", "教育背景", "个人主⻚", "个人主页", "简历", "项目", "实习", "工作经历")) else ""

    candidate_skills = candidate.get("skills") or []
    portrait_skills = portrait.get("skills") or []
    profile_skills = user_profile.get("skills") if shared_memory_enabled else []

    skills = candidate_skills or portrait_skills or profile_skills

    name = candidate.get("name") or user_profile.get("basicInfo", {}).get("name") or "同学"
    memory_summary = str(user_profile.get("memorySummary") or "").strip()
    if any(marker in memory_summary for marker in ("性别:", "出生年月", "教育背景", "项目", "实习", "工作经历")):
        memory_summary = ""
    if len(memory_summary) > 180:
        memory_summary = memory_summary[:180].rstrip()
    upload_file_name: str | None = None
    active_resume_artifact_id = context.get("active_artifacts", {}).get("resume")
    if active_resume_artifact_id:
        for artifact in context.get("artifacts") or []:
            if artifact.get("id") == active_resume_artifact_id:
                upload_file_name = artifact.get("fileName") or None
                break
    return {
        "candidateId": candidate_id,
        "sessionId": session_id,
        "name": name,
        "targetRole": _normalize_target_role(target_role, fallback=""),
        "skills": [str(item).strip() for item in skills or [] if str(item).strip()][:12],
        # 仅当有会话简历文本或活跃简历 artifact 时视为已上传；memorySummary 仅用于摘要，不能代表文件已上传
        "resumeUploaded": bool(context.get("resume_text") or context.get("active_artifacts", {}).get("resume")),
        "uploadFileName": upload_file_name,
        "memorySummary": memory_summary,
    }


def _agent_preferences_from_context(context: dict[str, Any]) -> dict[str, Any]:
    working_memory = context.get("working_memory") if isinstance(context, dict) else {}
    if not isinstance(working_memory, dict):
        working_memory = {}
    return {
        "crossSessionRetrievalEnabled": bool(working_memory.get("crossSessionRetrievalEnabled", True)),
    }


@router.get("/chat/sessions")
def list_chat_sessions(limit: int = 20, includeArchived: bool = False) -> list[dict[str, Any]]:
    sessions = get_backend_store().list_conversations(limit=limit, include_archived=includeArchived)
    store = get_backend_store()
    enriched: list[dict[str, Any]] = []
    for session in sessions:
        saved = store.get_conversation(session["id"])
        context = saved["context"] if saved else {}
        # 跳过没有实际对话内容的空会话
        dialogue = context.get("conversation_messages") or context.get("history") or []
        if not dialogue:
            continue
        user_profile = _session_user_profile(context, session["id"])
        portrait = context.get("portrait") or store.read_portrait(session_id=session["id"])
        if not portrait or not (portrait.get("skills") or portrait.get("targetRoles") or portrait.get("summary")):
            portrait = {
                "candidateId": saved.get("candidateId") if saved else None,
                "sessionId": session["id"],
                "summary": user_profile.get("memorySummary") or user_profile.get("basicInfo", {}).get("name") or "",
                "skills": user_profile.get("skills") or [],
                "strengths": user_profile.get("strengths") or [],
                "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
                "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
            }
        enriched.append({
            **session,
            "displayProfile": _display_profile_from_session(context, user_profile, portrait, session_id=session["id"], candidate_id=saved.get("candidateId") if saved else None),
            "portrait": portrait,
            "agentPreferences": _agent_preferences_from_context(context),
        })
    return enriched


@router.post("/chat/sessions")
def create_chat_session() -> dict[str, Any]:
    from .agent.context import AgentContext

    store = get_backend_store()
    config = store.get_memory_config()
    context = AgentContext(
        memory_sharing_enabled=bool(config.get("shared_memory", True)),
        profile_write_enabled=bool(config.get("profile_write", True)),
    )
    user_profile = store.read_user_profile() if context.memory_sharing_enabled else store._default_user_profile("default-user")
    context.user_profile = user_profile
    context.portrait = {
        "candidateId": None,
        "sessionId": None,
        "summary": user_profile.get("memorySummary") or user_profile.get("basicInfo", {}).get("name") or "",
        "skills": user_profile.get("skills") or [],
        "strengths": user_profile.get("strengths") or [],
        "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
        "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
    }
    session_id = store.create_conversation(context.to_dict())
    context.session_id = session_id
    portrait = {**(context.portrait or {}), "sessionId": session_id}
    return {
        "id": session_id,
        "sessionId": session_id,
        "title": "新会话",
        "summary": "",
        "messages": [],
        "profile": user_profile,
        "userProfile": user_profile,
        "displayProfile": _display_profile_from_session(context.to_dict(), user_profile, portrait, session_id=session_id, candidate_id=None),
        "resumeText": None,
        "portrait": portrait,
        "archivedAt": None,
        "pinnedAt": None,
        "stage": None,
        "tags": [],
        "memorySharingEnabled": context.memory_sharing_enabled,
        "profileWriteEnabled": context.profile_write_enabled,
        "agentPreferences": _agent_preferences_from_context(context.to_dict()),
        "trace": [],
    }


@router.get("/chat/sessions/{session_id}")
def get_chat_session(session_id: int) -> dict[str, Any]:
    saved = get_backend_store().get_conversation(session_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    context = saved["context"]
    user_profile = _session_user_profile(context, session_id)
    portrait = context.get("portrait") or get_backend_store().read_portrait(session_id=session_id)
    if not portrait or not (portrait.get("skills") or portrait.get("targetRoles") or portrait.get("summary")):
        portrait = {
            "candidateId": saved.get("candidateId"),
            "sessionId": saved["id"],
            "summary": user_profile.get("memorySummary") or user_profile.get("basicInfo", {}).get("name") or "",
            "skills": user_profile.get("skills") or [],
            "strengths": user_profile.get("strengths") or [],
            "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
            "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
        }
    display_profile = _display_profile_from_session(context, user_profile, portrait, session_id=saved["id"], candidate_id=saved.get("candidateId"))
    # 从 tool_results 中提取匹配结果，转换回 MatchResponse 再经 _match_response 得到前端可用的结构（含 job 字段）
    match_result_transformed = None
    raw_match = (context.get("tool_results") or {}).get("match_jobs")
    if raw_match and isinstance(raw_match, dict) and raw_match.get("matches"):
        try:
            match_obj = MatchResponse.model_validate(raw_match)
            match_result_transformed = _match_response(saved.get("candidateId"), match_obj, persist=False)
        except Exception:
            pass

    # 从 tool_results 中提取简历优化结果，避免前端导航回来后富消息丢失
    resume_result_transformed = None
    raw_resume = (context.get("tool_results") or {}).get("generate_resume")
    if raw_resume and isinstance(raw_resume, dict) and raw_resume.get("structuredResume"):
        try:
            resume_obj = ResumeResponse.model_validate(raw_resume)
            resume_result_transformed = _resume_response(
                saved.get("candidateId"),
                context.get("target_job_id"),
                resume_obj,
                persist=False,
            )
        except Exception:
            pass
    return {
        "id": saved["id"],
        "sessionId": saved["id"],
        "candidateId": saved.get("candidateId"),
        "title": saved.get("title"),
        "summary": saved.get("summary"),
        "messages": _session_messages(context),
        "profile": context.get("candidate") or user_profile,
        "userProfile": user_profile,
        "displayProfile": display_profile,
        "resumeText": context.get("resume_text"),
        "activeResumeAssetId": context.get("active_resume_asset_id"),
        "artifacts": context.get("artifacts") or [],
        "activeArtifacts": context.get("active_artifacts") or {},
        "targetJobId": context.get("target_job_id"),
        "completedWorkflows": context.get("completed_workflows") or [],
        "matchResult": match_result_transformed,
        "resumeResult": resume_result_transformed,
        "portrait": portrait,
        "archivedAt": saved.get("archivedAt"),
        "pinnedAt": saved.get("pinnedAt"),
        "stage": saved.get("stage"),
        "tags": saved.get("tags") or [],
        "memorySharingEnabled": bool(context.get("memory_sharing_enabled", True)),
        "profileWriteEnabled": bool(context.get("profile_write_enabled", True)),
        "agentPreferences": _agent_preferences_from_context(context),
        "createdAt": saved.get("createdAt"),
        "updatedAt": saved.get("updatedAt"),
    }


@router.patch("/chat/sessions/{session_id}")
def update_chat_session(session_id: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    tags = payload.get("tags")
    if tags is not None:
        if not isinstance(tags, list):
            raise HTTPException(status_code=400, detail="tags must be a list")
        tags = [str(item).strip() for item in tags if str(item).strip()]
    store = get_backend_store()
    updated = store.update_conversation_metadata(
        session_id,
        title=str(payload["title"]) if "title" in payload and payload["title"] is not None else None,
        pinned=bool(payload["pinned"]) if "pinned" in payload else None,
        stage=str(payload["stage"]) if "stage" in payload and payload["stage"] is not None else None,
        tags=tags,
    )
    flags_payload = {
        key: payload[key]
        for key in ("memorySharingEnabled", "profileWriteEnabled")
        if key in payload
    }
    if flags_payload:
        store.update_conversation_context_flags(
            session_id,
            memory_sharing_enabled=flags_payload.get("memorySharingEnabled") if "memorySharingEnabled" in flags_payload else None,
            profile_write_enabled=flags_payload.get("profileWriteEnabled") if "profileWriteEnabled" in flags_payload else None,
        )
        updated = True
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    saved = get_backend_store().get_conversation(session_id)
    if saved is None:
        raise HTTPException(status_code=404, detail="Chat session not found")
    context = saved["context"]
    user_profile = _session_user_profile(context, session_id)
    portrait = context.get("portrait") or store.read_portrait(session_id=session_id)
    if not portrait or not (portrait.get("skills") or portrait.get("targetRoles") or portrait.get("summary")):
        portrait = {
            "candidateId": saved.get("candidateId"),
            "sessionId": saved["id"],
            "summary": user_profile.get("memorySummary") or user_profile.get("basicInfo", {}).get("name") or "",
            "skills": user_profile.get("skills") or [],
            "strengths": user_profile.get("strengths") or [],
            "weakPoints": user_profile.get("weakPoints") or user_profile.get("weaknesses") or [],
            "targetRoles": user_profile.get("careerGoals", {}).get("targetRoles") or [],
        }
    display_profile = _display_profile_from_session(context, user_profile, portrait, session_id=saved["id"], candidate_id=saved.get("candidateId"))
    return {
        "id": saved["id"],
        "candidateId": saved.get("candidateId"),
        "title": saved.get("title"),
        "summary": saved.get("summary"),
        "archivedAt": saved.get("archivedAt"),
        "pinnedAt": saved.get("pinnedAt"),
        "stage": saved.get("stage"),
        "tags": saved.get("tags") or [],
        "createdAt": saved.get("createdAt"),
        "updatedAt": saved.get("updatedAt"),
        "displayProfile": display_profile,
        "memorySharingEnabled": bool(context.get("memory_sharing_enabled", True)),
        "profileWriteEnabled": bool(context.get("profile_write_enabled", True)),
        "agentPreferences": _agent_preferences_from_context(context),
    }


@router.post("/chat/sessions/{session_id}/archive")
def archive_chat_session(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_conversation(session_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"archived": True, "sessionId": session_id}


@router.post("/chat/sessions/{session_id}/restore")
def restore_chat_session(session_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_conversation(session_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"archived": False, "sessionId": session_id}


@router.delete("/chat/sessions/{session_id}")
def delete_chat_session(session_id: int) -> dict[str, Any]:
    deleted = get_backend_store().delete_conversation(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Chat session not found")
    return {"deleted": True, "sessionId": session_id}


@router.post("/chat/sessions/{session_id}/abandon-interview")
def abandon_chat_interview_session(session_id: int) -> dict[str, Any]:
    """结束指定聊天会话上助手侧的进行中模拟面试（例如面试页已独立结束一场面试）。"""
    if not get_backend_store().get_conversation(session_id):
        raise HTTPException(status_code=404, detail="Chat session not found")
    abandon_conversation_interviews(session_id)
    return {"ok": True, "sessionId": session_id}


@router.post("/chat")
@_api_limiter.limit("30/minute")
def chat(request: Request, payload: ChatRequest = Body(...)) -> dict[str, Any]:
    candidate_payload = payload.candidate.model_dump(by_alias=True) if payload.candidate else None
    candidate_id = get_backend_store().save_candidate(candidate_payload)
    response = run_chat(payload)
    return _chat_response(
        response,
        candidate_id=candidate_id,
        target_job_id=payload.target_job_id,
        resume_text=payload.resume_text,
        interview_metadata=_chat_interview_metadata(payload),
    )


@router.post("/chat/stream")
@_api_limiter.limit("30/minute")
def chat_stream(request: Request, payload: ChatRequest = Body(...)) -> StreamingResponse:
    candidate_payload = payload.candidate.model_dump(by_alias=True) if payload.candidate else None
    candidate_id = get_backend_store().save_candidate(candidate_payload)
    return _stream(
        iter_chat_events(payload),
        lambda response: _chat_response(
            response,
            candidate_id=candidate_id,
            target_job_id=payload.target_job_id,
            resume_text=payload.resume_text,
            interview_metadata=_chat_interview_metadata(payload),
        ),
    )
