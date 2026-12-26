import io
import re
from typing import Any
from urllib.parse import quote

from docx import Document
from fastapi import Body, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pypdf import PdfReader

from ..api.resume_export import UnsupportedGlyph, render_docx, render_pdf
from ..backend_store import get_backend_store
from ..llm import NarrativeEngine
from ..models import (
    ExportResumeApiPayload,
    JobDescriptionAnalysis,
    ResumeApiPayload,
    ResumeRequest,
    ResumeReviewItem,
    RewriteReviewItemRequest,
    RewriteReviewItemResponse,
    StructuredResume,
    UpdateResumeApiPayload,
)
from ..target_role_normalize import normalize_resume_heading, normalize_resume_title
from ..tools import parse_resume_text
from ..workflows.resume import (
    _load_draft_state,
    _rewrite_bullet_with_supplement,
    _store_draft_state,
    iter_resume_events,
    run_resume,
)
from .api_common import _api_limiter, _candidate_from_payload, _stream, logger


def _resume_response(
    candidate_id: int | None, target_job_id: str | None, response: Any, persist: bool = True
) -> dict[str, Any]:
    payload = response.model_dump(by_alias=True)
    base_resume = payload.get("baseResume")
    targeted_resume = payload.get("targetedResume")
    optimized_resume = payload.get("optimizedResume")
    status = payload.get("status", "completed")
    base_asset_id = None
    targeted_asset_id = None
    optimized_asset_id = None
    store = get_backend_store()
    if persist and status != "needs_input":
        if base_resume:
            base_asset_id = store.save_resume_asset(
                candidate_id=candidate_id,
                target_job_id=target_job_id,
                source_type="GENERATED_BASE",
                structured_content=payload.get("structuredResume"),
                rendered_markdown=base_resume.get("markdown"),
            )
        if targeted_resume and targeted_resume.get("markdown"):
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
        "optimizationPlan": payload.get("optimizationPlan") or [],
        "chatContext": payload.get("chatContext"),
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
    if payload.get("status") == "completed" and payload.get("optimizedResume"):
        from ..agent.context import AgentContext

        agent = AgentContext.from_dict(context)
        agent.add_tool_result("generate_resume", payload)
        agent.mark_workflow_completed("generate_resume")
        pending = tool_results.get("generate_resume") or {}
        if pending.get("status") == "needs_input":
            from ..agent.tools import _response_generate_resume

            prompt = _response_generate_resume(pending, "")
            for messages in (agent.history, agent.conversation_messages):
                for message in reversed(messages):
                    if message.get("role") == "assistant" and message.get("content") == prompt:
                        message["content"] = "简历已更新，可以查看修改对照或继续告诉我想改哪里。"
                        break
        context.update(agent.to_dict())
    else:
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
    structured = (
        StructuredResume.model_validate(payload.structuredResume) if payload.structuredResume else None
    )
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
        planMode=payload.plan_mode,
        autoReview=payload.autoReview,
        clarifications=payload.clarifications,
        editInstructions=payload.editInstructions,
        reviewSessionId=payload.reviewSessionId,
    )


async def _extract_upload_text(file: UploadFile) -> str:
    data = await file.read()
    filename = (file.filename or "").lower()
    content_type = (file.content_type or "").lower()
    if not data:
        raise HTTPException(
            status_code=400,
            detail="Resume file is empty. Please upload a PDF, DOCX, or MD file with text content.",
        )
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Resume file must not exceed 20MB.")
    if filename.endswith(".pdf") or "pdf" in content_type:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    elif filename.endswith(".docx") or "wordprocessingml" in content_type:
        document = Document(io.BytesIO(data))
        text = "\n".join(paragraph.text for paragraph in document.paragraphs).strip()
    elif filename.endswith((".md", ".markdown")) or content_type in ("text/markdown", "text/x-markdown"):
        text = data.decode("utf-8", errors="ignore").strip()
    else:
        raise HTTPException(status_code=400, detail="Only PDF, DOCX, and MD resume files are supported.")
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


async def parse_upload(
    file: UploadFile = File(...),
    targetRole: str | None = Form(default=None),
    sessionId: int | None = Form(default=None),
) -> dict[str, Any]:
    extracted_text = await _extract_upload_text(file)
    structured = _upload_structured(extracted_text, targetRole)
    from ..services.upload_service import get_upload_service

    return get_upload_service().persist_with_response(
        extracted_text=extracted_text,
        structured=structured,
        file_name=file.filename,
        target_role_form=targetRole,
        session_id=sessionId,
    )


async def extract_upload_preview(
    file: UploadFile = File(...), targetRole: str | None = None
) -> dict[str, Any]:
    extracted_text = await _extract_upload_text(file)
    return {
        "extractedText": extracted_text,
        "structuredResume": _upload_structured(extracted_text, targetRole),
        "trace": _upload_trace("resume.preview_upload"),
        "warnings": [],
    }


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
        structured_raw
        if isinstance(structured_raw, StructuredResume)
        else StructuredResume.model_validate(structured_raw)
    )
    jd = (
        jd_raw
        if isinstance(jd_raw, JobDescriptionAnalysis)
        else JobDescriptionAnalysis.model_validate(jd_raw)
    )

    # Call the LLM to rewrite with supplement
    engine = NarrativeEngine()
    try:
        rewritten = _rewrite_bullet_with_supplement(
            engine,
            original,
            section,
            supplement_text,
            structured,
            jd,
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

            target_norm = suggested.strip().replace("\n", " ").strip()
            lines = preview_md.splitlines()
            for li, line in enumerate(lines):
                bullet_body = _re2.sub(r"^\s*[-*]\s*", "", line.strip()).strip()
                if bullet_body == target_norm:
                    lines[li] = line.replace(suggested if suggested in line else bullet_body, rewritten, 1)
                    break
            preview_md = "\n".join(lines)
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
        trace=[
            {
                "step": "resume.review_item_rewrite",
                "status": "completed",
                "summary": "已根据补充说明重新生成当前审阅项建议。",
                "warnings": rewrite_warnings,
            }
        ],
        warnings=rewrite_warnings,
    ).model_dump(by_alias=True)


def export_resume(payload: ExportResumeApiPayload) -> Response:
    title = normalize_resume_title(payload.title or "resume") or "resume"
    markdown = normalize_resume_heading(payload.markdown or "")
    fmt = (payload.format or "DOCX").upper()
    safe_title = re.sub(r'[-\\/:*?"<>|\s]+', "-", title).strip("-") or "resume"
    if fmt == "PDF":
        try:
            content = render_pdf(
                title,
                markdown,
                font=payload.pdf_font,
                size=payload.pdf_size or 10.5,
                margin=payload.pdf_margin,
            )
        except UnsupportedGlyph as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        media_type = "application/pdf"
        filename = f"{safe_title}.pdf"
    else:
        content = render_docx(title, markdown)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        filename = f"{safe_title}.docx"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename=\"resume.{fmt.lower()}\"; filename*=UTF-8''{quote(filename, safe='')}"
        },
    )


def list_resumes(
    candidateId: int | None = None, limit: int = 20, includeArchived: bool = False
) -> list[dict[str, Any]]:
    return get_backend_store().list_resume_assets(
        candidate_id=candidateId, limit=limit, include_archived=includeArchived
    )


def delete_all_resumes() -> dict[str, int]:
    return {"deletedCount": get_backend_store().soft_delete_all_resume_assets()}


def get_resume(asset_id: int) -> dict[str, Any]:
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


def update_resume(asset_id: int, payload: UpdateResumeApiPayload = Body(...)) -> dict[str, Any]:
    updated = get_backend_store().update_resume_asset_metadata(
        asset_id,
        title=payload.title,
        target_role=payload.targetRole or payload.target_role,
        markdown=payload.markdown,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


def set_default_resume(asset_id: int) -> dict[str, Any]:
    updated = get_backend_store().set_default_resume_asset(asset_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


def archive_resume(asset_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_resume_asset(asset_id, archived=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset


def restore_resume(asset_id: int) -> dict[str, Any]:
    updated = get_backend_store().archive_resume_asset(asset_id, archived=False)
    if not updated:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    asset = get_backend_store().get_resume_asset(asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Resume asset not found")
    return asset
