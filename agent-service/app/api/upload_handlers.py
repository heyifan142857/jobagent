import io
from typing import Any

from docx import Document
from fastapi import HTTPException, UploadFile
from pypdf import PdfReader

from ..tools import parse_resume_text


async def extract_upload_text(file: UploadFile) -> str:
    data = await file.read()
    filename = (file.filename or "").lower()
    content_type = (file.content_type or "").lower()
    if not data:
        raise HTTPException(status_code=400, detail="Resume file is empty. Please upload a PDF, DOCX, or MD file with text content.")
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


def upload_structured(extracted_text: str, target_role: str | None) -> dict[str, Any]:
    candidate = {
        "name": "同学",
        "targetRole": target_role or "",
        "summary": extracted_text,
        "skills": [],
        "projects": [],
    }
    return parse_resume_text(extracted_text, candidate, fast=True)
