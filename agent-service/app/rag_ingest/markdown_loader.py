from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..rag.types import SourceDocument


PathPredicate = Callable[[str], bool]


@dataclass(frozen=True)
class MarkdownSourceConfig:
    collection: str
    source: str
    source_url: str
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    topics: tuple[str, ...] = ()
    max_docs: int = 0


def make_markdown_loader(config: MarkdownSourceConfig) -> Callable[[Path, str], list[SourceDocument]]:
    def _load(root: Path, source_version: str = "") -> list[SourceDocument]:
        return load_markdown_documents(root, config=config, source_version=source_version)

    return _load


def load_markdown_documents(root: Path, *, config: MarkdownSourceConfig, source_version: str = "") -> list[SourceDocument]:
    root = Path(root).resolve()
    candidates = [root] if root.is_file() else sorted(
        path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in {".md", ".markdown"}
    )

    documents: list[SourceDocument] = []
    for path in candidates:
        rel_path = path.resolve().relative_to(root.parent if root.is_file() else root).as_posix()
        if not _included(rel_path, config.include, config.exclude):
            continue
        text = clean_markdown(path.read_text(encoding="utf-8", errors="ignore"))
        if not text:
            continue
        title = _extract_markdown_title(text, path)
        url = _github_blob_url(config.source_url, source_version, rel_path)
        metadata = {
            "collection": config.collection,
            "source": config.source,
            "source_type": "github",
            "source_version": source_version,
            "url": url,
            "path": rel_path,
        }
        documents.append(
            SourceDocument(
                id=_stable_doc_id(config.source, rel_path, url),
                title=title,
                text=text,
                url=url,
                path=rel_path,
                metadata={key: value for key, value in metadata.items() if value},
            )
        )
        if config.max_docs and len(documents) >= config.max_docs:
            break
    return documents


def clean_markdown(raw: str) -> str:
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    text = re.sub(r"!\[[^\]]*]\([^)]*\)", "", text)
    text = re.sub(r"<img\b[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</?(?:p|div|span|strong|em|b|i|sub|sup|center)[^>]*>", "", text, flags=re.IGNORECASE)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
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


def _included(rel_path: str, include: tuple[str, ...], exclude: tuple[str, ...]) -> bool:
    path = rel_path.replace("\\", "/")
    if include and not any(_matches_prefix(path, pattern) for pattern in include):
        return False
    return not any(_matches_prefix(path, pattern) for pattern in exclude)


def _matches_prefix(path: str, pattern: str) -> bool:
    clean = pattern.strip().replace("\\", "/")
    if not clean:
        return False
    if clean.endswith("/"):
        return path.startswith(clean)
    return path == clean or path.startswith(clean.rstrip("/") + "/")


def _extract_markdown_title(text: str, path: Path) -> str:
    for line in text.splitlines()[:30]:
        clean = line.strip()
        if clean.startswith("#"):
            title = clean.lstrip("#").strip()
            if title:
                return title[:200]
    return path.stem.strip()[:200] or path.name


def _github_blob_url(source_url: str, ref: str, rel_path: str) -> str:
    if source_url.startswith("https://github.com/") and ref and rel_path:
        return f"{source_url.rstrip('/')}/blob/{ref}/{rel_path}"
    return source_url


def _stable_doc_id(source: str, path: str, url: str) -> str:
    digest = hashlib.sha256((url or path).encode("utf-8")).hexdigest()[:16]
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", path).strip("_")[:80]
    prefix = re.sub(r"[^a-zA-Z0-9_.-]+", "_", source).strip("_").lower()
    return f"{prefix}:{slug}:{digest}"

