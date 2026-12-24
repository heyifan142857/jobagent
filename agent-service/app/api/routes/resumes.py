import re
import uuid
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response

from ...backend_store import get_backend_store
from ...models import ExportResumeApiPayload, ResumeApiPayload, ResumeRequest, StructuredResume, UpdateResumeApiPayload
from ...services import get_context_factory, get_upload_service
from ...workflows.resume import iter_resume_events, run_resume
from ..deps import api_limiter
from ..http_stream import stream
from ..resume_export import render_docx, render_pdf
from ..serializers import candidate_from_payload, resume_response
from ..upload_handlers import extract_upload_text, upload_structured

router = APIRouter()


@router.post("/resumes/parse-upload")
async def parse_upload(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    targetRole: str | None = Form(default=None),
    sessionId: int | None = Form(default=None),
    quick: bool = Form(default=False),
) -> dict[str, Any]:
    upload_service = get_upload_service()
    extracted_text = await extract_upload_text(file)
    structured = upload_structured(extracted_text, targetRole)
    context = get_context_factory().load_or_create(sessionId, create_if_missing=quick)
    inferred_target_role = upload_service.infer_target_role(extracted_text, structured, targetRole, context)
    candidate_payload = upload_service.build_candidate_payload(context, extracted_text, structured, inferred_target_role)

    if quick:
        from ...upload_tasks import register_upload_task

        upload_task_id = str(uuid.uuid4())
        artifact = upload_service.apply_quick_context(
            context,
            extracted_text=extracted_text,
            structured=structured,
            candidate_payload=candidate_payload,
            file_name=file.filename,
            target_role_form=targetRole,
        )
        register_upload_task(upload_task_id, session_id=context.session_id, status="processing")
        background_tasks.add_task(
            upload_service.complete_background_persist,
            upload_task_id,
            extracted_text=extracted_text,
            structured=structured,
            file_name=file.filename,
            target_role_form=targetRole,
            session_id=context.session_id,
            candidate_payload=candidate_payload,
        )
        return {
            "uploadTaskId": upload_task_id,
            "persistStatus": "processing",
            "assetId": None,
            "sessionId": context.session_id,
            "artifactId": artifact["id"],
            "extractedText": extracted_text,
            "structuredResume": structured,
            "trace": upload_service.upload_trace("resume.parse_upload_quick"),
            "warnings": ["画像与简历资产正在后台写入，通常几秒内完成；对话可立即继续。"],
        }

    return upload_service.persist_with_response(
        extracted_text=extracted_text,
        structured=structured,
        file_name=file.filename,
        target_role_form=targetRole,
        session_id=sessionId,
        candidate_payload=candidate_payload,
        create_if_missing=False,
    )


@router.get("/resumes/upload-status/{upload_task_id}")
def upload_status(upload_task_id: str) -> dict[str, Any]:
    from ...upload_tasks import get_upload_task

    row = get_upload_task(upload_task_id)
    if not row:
        raise HTTPException(status_code=404, detail="Upload task not found")
    return row


@router.post("/resumes/extract-upload-preview")
async def extract_upload_preview(file: UploadFile = File(...), targetRole: str | None = None) -> dict[str, Any]:
    upload_service = get_upload_service()
    extracted_text = await extract_upload_text(file)
    return {
        "extractedText": extracted_text,
        "structuredResume": upload_structured(extracted_text, targetRole),
        "trace": upload_service.upload_trace("resume.preview_upload"),
        "warnings": [],
    }


@router.post("/resumes/generate")
@api_limiter.limit("20/minute")
def generate_resume(request: Request, payload: ResumeApiPayload = Body(...)) -> dict[str, Any]:
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    response = run_resume(
        ResumeRequest(
            candidate=candidate_from_payload(candidate_dict),
            structuredResume=StructuredResume.model_validate(payload.structuredResume) if payload.structuredResume else None,
            targetJobId=payload.targetJobId,
            resumeText=payload.resumeText,
            jobSnapshot=payload.jobSnapshot,
            conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        )
    )
    return resume_response(candidate_id, payload.targetJobId, response)


@router.post("/resumes/generate/stream")
@api_limiter.limit("20/minute")
def generate_resume_stream(request: Request, payload: ResumeApiPayload = Body(...)):
    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = get_backend_store().save_candidate(candidate_dict)
    resume_request = ResumeRequest(
        candidate=candidate_from_payload(candidate_dict),
        structuredResume=StructuredResume.model_validate(payload.structuredResume) if payload.structuredResume else None,
        targetJobId=payload.targetJobId,
        resumeText=payload.resumeText,
        jobSnapshot=payload.jobSnapshot,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
    )
    return stream(iter_resume_events(resume_request), lambda response: resume_response(candidate_id, payload.targetJobId, response))


@router.post("/resumes/export")
def export_resume(payload: ExportResumeApiPayload) -> Response:
    title = payload.title or "resume"
    markdown = payload.markdown or ""
    fmt = (payload.format or "DOCX").upper()
    safe_title = re.sub(r'[\\/:*?"<>|\s]+', "-", title).strip("-") or "resume"
    if fmt == "PDF":
        content = render_pdf(title, markdown)
        media_type = "application/pdf"
        filename = f"{safe_title}.pdf"
    else:
        content = render_docx(title, markdown)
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
