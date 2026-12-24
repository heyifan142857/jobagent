from __future__ import annotations

import hashlib
import re

from .types import SourceDocument, TextChunk


def chunk_document(document: SourceDocument, *, chunk_chars: int = 900, overlap: int = 150) -> list[TextChunk]:
    text = _normalize_text(document.text)
    if not text:
        return []
    chunk_chars = max(200, int(chunk_chars))
    overlap = max(0, min(int(overlap), chunk_chars // 2))

    lines = text.splitlines()
    chunks: list[TextChunk] = []
    start_line = 0
    while start_line < len(lines):
        char_count = 0
        end_line = start_line
        while end_line < len(lines) and (char_count < chunk_chars or end_line == start_line):
            char_count += len(lines[end_line]) + 1
            end_line += 1

        chunk_lines = lines[start_line:end_line]
        chunk_text = "\n".join(chunk_lines).strip()
        if chunk_text:
            section = _infer_section(chunk_lines, fallback=document.title)
            chunk_id = _stable_chunk_id(document.id, start_line + 1, chunk_text)
            metadata = dict(document.metadata)
            metadata.update({
                "doc_id": document.id,
                "title": document.title,
                "section": section,
                "url": document.url,
                "path": document.path,
                "line_start": start_line + 1,
                "line_end": end_line,
            })
            chunks.append(
                TextChunk(
                    id=chunk_id,
                    document_id=document.id,
                    text=chunk_text,
                    title=document.title,
                    section=section,
                    url=document.url,
                    path=document.path,
                    line_start=start_line + 1,
                    line_end=end_line,
                    metadata=metadata,
                )
            )

        if end_line >= len(lines):
            break
        rewind_chars = 0
        next_start = end_line
        while next_start > start_line and rewind_chars < overlap:
            next_start -= 1
            rewind_chars += len(lines[next_start]) + 1
        start_line = max(start_line + 1, next_start)
    return chunks


def chunk_documents(documents: list[SourceDocument], *, chunk_chars: int, overlap: int) -> list[TextChunk]:
    chunks: list[TextChunk] = []
    for document in documents:
        chunks.extend(chunk_document(document, chunk_chars=chunk_chars, overlap=overlap))
    return chunks


def _normalize_text(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in str(text or "").splitlines()]
    compact: list[str] = []
    blank = False
    for line in lines:
        if not line:
            if not blank:
                compact.append("")
            blank = True
            continue
        compact.append(line)
        blank = False
    return "\n".join(compact).strip()


def _infer_section(lines: list[str], *, fallback: str) -> str:
    for line in lines[:8]:
        clean = line.strip().strip("#").strip()
        if clean and len(clean) <= 120:
            return clean
    return fallback


def _stable_chunk_id(document_id: str, line_start: int, text: str) -> str:
    digest = hashlib.sha256(f"{document_id}:{line_start}:{text}".encode("utf-8")).hexdigest()[:20]
    return f"{document_id}:{digest}"
