from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from docx import Document
from pypdf import PdfReader

from ..backend_store import BackendStore, get_backend_store
from ..config import Settings, get_settings
from ..web_fetch import fetch_webpage
from .chunking import chunk_documents
from .embeddings import SiliconFlowEmbeddingProvider
from .index_manager import publication
from .management import owner_scope, physical_collection_name
from .store import ChromaKnowledgeStore
from .types import SourceDocument

COLLECTION_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{2,64}$")
MAX_IMPORT_FILE_BYTES = 20 * 1024 * 1024
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".md", ".markdown"}


@dataclass(frozen=True)
class ImportFile:
    filename: str
    content_type: str
    data: bytes


def validate_collection_name(value: str) -> str:
    collection_name = str(value or "").strip()
    if not COLLECTION_NAME_RE.fullmatch(collection_name):
        raise ValueError("collectionName must be 2-64 characters and contain only letters, numbers, underscores, or hyphens.")
    return collection_name


def normalize_topics(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        candidates = re.split(r"[,，;；|、]", value)
    elif isinstance(value, (list, tuple, set)):
        candidates = []
        for item in value:
            candidates.extend(normalize_topics(item))
    else:
        candidates = [str(value)]

    topics: list[str] = []
    for item in candidates:
        topic = str(item).strip()
        if topic and topic not in topics:
            topics.append(topic[:80])
    return topics[:20]


def create_rag_import_task(
    *,
    collection_name: str,
    source_type: str,
    total_items: int,
    backend_store: BackendStore | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    store = backend_store or get_backend_store()
    return store.create_rag_import_task(
        task_id=uuid4().hex,
        collection_name=validate_collection_name(collection_name),
        source_type=source_type,
        total_items=total_items,
        user_id=user_id,
    )


def run_rag_import_task(
    *,
    task_id: str,
    collection_name: str,
    source_type: str,
    files: list[ImportFile] | None = None,
    urls: list[str] | None = None,
    description: str = "",
    topics: list[str] | None = None,
    rebuild: bool = False,
    settings: Settings | None = None,
    backend_store: BackendStore | None = None,
    rag_store: ChromaKnowledgeStore | None = None,
    embedding_provider: SiliconFlowEmbeddingProvider | None = None,
    webpage_fetcher: Callable[..., dict[str, Any]] = fetch_webpage,
    user_id: str | None = None,
    logical_collection_name: str | None = None,
) -> dict[str, Any] | None:
    settings = settings or get_settings()
    backend = backend_store or get_backend_store()
    user_id = owner_scope(user_id)
    logical_name = validate_collection_name(logical_collection_name or collection_name)
    expected = physical_collection_name(logical_name, user_id, settings=settings)
    if logical_collection_name is not None and collection_name != expected:
        raise PermissionError("Collection does not match import owner")
    collection_name = expected
    topics = normalize_topics(topics or [])
    documents: list[SourceDocument] = []
    processed_items = 0
    chunk_count = 0

    try:
        if not (settings.siliconflow_api_key or "").strip():
            raise RuntimeError("SILICONFLOW_API_KEY is not configured. Configure it before importing a RAG database.")

        task = backend.update_rag_import_task(task_id, user_id=user_id, status="running", error="")
        if task is None:
            return None

        if source_type == "upload":
            for item in files or []:
                documents.append(_source_document_from_file(item, collection_name=collection_name))
                processed_items += 1
                backend.update_rag_import_task(
                    task_id, user_id=user_id,
                    processed_items=processed_items,
                    document_count=len(documents),
                )
        elif source_type == "url":
            for url in urls or []:
                documents.append(_source_document_from_url(url, collection_name=collection_name, fetcher=webpage_fetcher, settings=settings))
                processed_items += 1
                backend.update_rag_import_task(
                    task_id, user_id=user_id,
                    processed_items=processed_items,
                    document_count=len(documents),
                )
        else:
            raise ValueError("sourceType must be upload or url.")

        if not documents:
            raise ValueError("No documents were provided for import.")

        chunks = chunk_documents(
            documents,
            chunk_chars=int(settings.rag_chunk_chars),
            overlap=int(settings.rag_chunk_overlap),
        )
        if not chunks:
            raise ValueError("No importable text chunks were found in the provided sources.")

        store = rag_store or ChromaKnowledgeStore(settings)
        with publication(store, collection_name, rebuild) as target:
            provider = embedding_provider or SiliconFlowEmbeddingProvider(settings)
            batch_size = 32
            for start in range(0, len(chunks), batch_size):
                batch = chunks[start:start + batch_size]
                embeddings = provider.embed_texts([chunk.text for chunk in batch])
                chunk_count += store.upsert_chunks(target, batch, embeddings, batch_size=batch_size)
                backend.update_rag_import_task(task_id, user_id=user_id, chunk_count=chunk_count)

            collection_metadata = {
                "kind": "jobagent_rag",
                "description": description.strip(),
                "topics": ", ".join(topics),
                "source": "user_import",
                "source_type": source_type,
            }
            if hasattr(store, "set_collection_metadata"):
                store.set_collection_metadata(target, collection_metadata)
        backend.set_rag_collection_enabled(collection_name=logical_name, enabled=True, user_id=user_id)
        return backend.update_rag_import_task(
            task_id, user_id=user_id,
            status="succeeded",
            processed_items=processed_items,
            document_count=len(documents),
            chunk_count=chunk_count,
            error="",
        )
    except Exception as exc:
        return backend.update_rag_import_task(
            task_id, user_id=user_id,
            status="failed",
            processed_items=processed_items,
            document_count=len(documents),
            chunk_count=chunk_count,
            error=str(exc),
        )


def _source_document_from_file(item: ImportFile, *, collection_name: str) -> SourceDocument:
    filename = Path(item.filename or "document.md").name
    suffix = Path(filename).suffix.lower()
    content_type = (item.content_type or "").lower()
    data = item.data
    if not data:
        raise ValueError(f"{filename} is empty.")
    if len(data) > MAX_IMPORT_FILE_BYTES:
        raise ValueError(f"{filename} exceeds the 20MB file size limit.")
    if suffix not in SUPPORTED_EXTENSIONS and "pdf" not in content_type and "wordprocessingml" not in content_type and content_type not in ("text/markdown", "text/x-markdown"):
        raise ValueError(f"{filename} is not supported. Upload PDF, DOCX, or MD files.")

    try:
        if suffix == ".pdf" or "pdf" in content_type:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
        elif suffix == ".docx" or "wordprocessingml" in content_type:
            document = Document(io.BytesIO(data))
            text = "\n".join(paragraph.text for paragraph in document.paragraphs).strip()
        else:
            text = data.decode("utf-8", errors="ignore").strip()
    except Exception as exc:
        raise ValueError(f"Could not parse {filename}: {exc}") from exc
    if not text:
        raise ValueError(f"Could not extract text from {filename}.")

    return SourceDocument(
        id=_stable_doc_id("file", filename, text),
        title=filename,
        text=text,
        path=filename,
        metadata={
            "collection": collection_name,
            "source": "user_import",
            "source_type": "upload",
            "file_name": filename,
        },
    )


def _source_document_from_url(
    url: str,
    *,
    collection_name: str,
    fetcher: Callable[..., dict[str, Any]],
    settings: Settings,
) -> SourceDocument:
    clean_url = str(url or "").strip()
    if not clean_url:
        raise ValueError("URL must not be empty.")
    result = fetcher(clean_url, _settings=settings)
    error = str(result.get("error") or result.get("js_render_error") or "").strip()
    if error:
        raise ValueError(f"Failed to fetch {clean_url}: {error}")
    text = str(result.get("text") or "").strip()
    if not text:
        raise ValueError(f"No readable text was found at {clean_url}.")
    resolved_url = str(result.get("url") or clean_url)
    title = str(result.get("title") or resolved_url).strip()
    return SourceDocument(
        id=_stable_doc_id("url", resolved_url, text),
        title=title[:200],
        text=text,
        url=resolved_url,
        path=resolved_url,
        metadata={
            "collection": collection_name,
            "source": "user_import",
            "source_type": "url",
            "url": resolved_url,
            "title": title[:200],
            "status_code": int(result.get("status_code") or 0),
            "render_method": str(result.get("render_method") or ""),
        },
    )


def _stable_doc_id(prefix: str, key: str, text: str) -> str:
    digest = hashlib.sha256(f"{key}\n{text}".encode("utf-8")).hexdigest()[:20]
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", key).strip("_")[:80]
    return f"import:{prefix}:{slug}:{digest}"
