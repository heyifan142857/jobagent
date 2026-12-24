from fastapi import HTTPException, UploadFile

from app.api.upload_handlers import extract_upload_text
from app.rag.imports import SUPPORTED_EXTENSIONS, ImportFile, _source_document_from_file


def test_resume_upload_supports_markdown_and_rejects_txt() -> None:
    import io


    md_upload = UploadFile(
        filename="resume.md",
        file=io.BytesIO(b"# Jane\nPython developer"),
        headers={"content-type": "text/markdown"},
    )
    txt_upload = UploadFile(
        filename="resume.txt",
        file=io.BytesIO(b"Jane Python developer"),
        headers={"content-type": "text/plain"},
    )

    import asyncio

    assert asyncio.run(extract_upload_text(md_upload)) == "# Jane\nPython developer"
    try:
        asyncio.run(extract_upload_text(txt_upload))
        raise AssertionError("Expected .txt upload to be rejected")
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "Only PDF, DOCX, and MD" in str(exc.detail)


def test_rag_import_extensions_replace_txt_with_md() -> None:
    assert ".md" in SUPPORTED_EXTENSIONS
    assert ".txt" not in SUPPORTED_EXTENSIONS

    md_doc = _source_document_from_file(
        ImportFile(filename="notes.md", content_type="text/markdown", data=b"# Notes"),
        collection_name="notes",
    )
    assert md_doc.text == "# Notes"

    try:
        _source_document_from_file(
            ImportFile(filename="notes.txt", content_type="text/plain", data=b"plain"),
            collection_name="notes",
        )
        raise AssertionError("Expected RAG .txt import to be rejected")
    except ValueError as exc:
        assert "PDF, DOCX, or MD" in str(exc)
