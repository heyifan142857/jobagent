from __future__ import annotations

import argparse
import logging
import shutil
import sys
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from ..config import Settings, get_settings
from ..rag.chunking import chunk_documents
from ..rag.embeddings import SiliconFlowEmbeddingProvider
from ..rag.store import ChromaKnowledgeStore
from ..rag.types import SourceDocument

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PreparedSource:
    root: Path
    source_version: str = ""
    document_version: str = ""


@dataclass(frozen=True)
class IngestSpec:
    collection: str
    description: str
    topics: tuple[str, ...]
    source: str
    source_type: str
    source_url: str
    license: str = ""
    default_ref: str = ""
    prepare_source: Callable[[argparse.Namespace, Path, Settings], PreparedSource] | None = None
    load_documents: Callable[[Path, str], list[SourceDocument]] | None = None
    extra_metadata: dict[str, str] = field(default_factory=dict)


def run_ingest(spec: IngestSpec, argv: list[str] | None = None) -> None:
    parser = _build_parser(spec)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s - %(message)s")
    settings = get_settings()
    collection = args.collection or spec.collection
    if not spec.prepare_source:
        raise SystemExit(f"{spec.source} does not define a source preparer.")
    if not spec.load_documents:
        raise SystemExit(f"{spec.source} does not define a document loader.")

    with tempfile.TemporaryDirectory(prefix=f"jobagent-{spec.collection}-") as tmp:
        prepared = spec.prepare_source(args, Path(tmp), settings)
        source_version = args.source_version or prepared.source_version
        document_version = prepared.document_version or source_version
        documents = spec.load_documents(prepared.root, document_version)
        if args.max_docs and args.max_docs > 0:
            documents = documents[: int(args.max_docs)]
        chunks = chunk_documents(
            documents,
            chunk_chars=int(settings.rag_chunk_chars),
            overlap=int(settings.rag_chunk_overlap),
        )
        logger.info(
            "rag_ingest.parsed source=%s documents=%s chunks=%s root=%s",
            spec.source,
            len(documents),
            len(chunks),
            prepared.root,
        )

        if args.dry_run:
            return
        if not settings.siliconflow_api_key:
            raise SystemExit("SILICONFLOW_API_KEY is required for ingestion.")
        if not chunks:
            raise SystemExit(f"No importable chunks found for {spec.source}.")

        store = ChromaKnowledgeStore(settings)
        from ..rag.index_manager import publication

        with publication(store, collection, args.rebuild) as target:
            store.set_collection_metadata(target, _collection_metadata(spec, args, source_version))

            provider = SiliconFlowEmbeddingProvider(settings)
            total = 0
            batch_size = max(1, int(args.batch_size))
            progress = _IngestProgress(
                enabled=_progress_enabled(args),
                source=spec.source,
                collection=collection,
                total=len(chunks),
            )
            try:
                for start in range(0, len(chunks), batch_size):
                    batch = chunks[start:start + batch_size]
                    skipped = 0
                    if args.resume:
                        existing_ids = store.existing_chunk_ids(target, [chunk.id for chunk in batch])
                        if existing_ids:
                            batch = [chunk for chunk in batch if chunk.id not in existing_ids]
                            skipped = len(existing_ids)
                            total += skipped
                        if not batch:
                            progress.update(total, skipped=skipped)
                            if not progress.enabled:
                                logger.info(
                                    "rag_ingest.upserted source=%s total=%s/%s collection=%s skipped=%s",
                                    spec.source,
                                    total,
                                    len(chunks),
                                    collection,
                                    skipped,
                                )
                            continue
                    embeddings = provider.embed_texts([chunk.text for chunk in batch])
                    embedded = store.upsert_chunks(target, batch, embeddings, batch_size=batch_size)
                    total += embedded
                    progress.update(total, embedded=embedded, skipped=skipped)
                    if not progress.enabled:
                        logger.info(
                            "rag_ingest.upserted source=%s total=%s/%s collection=%s skipped=%s",
                            spec.source,
                            total,
                            len(chunks),
                            collection,
                            skipped,
                        )
            finally:
                progress.close()


def prepare_archive_input(
    *,
    input_path: str | None,
    archive_url: str,
    tmp_dir: Path,
    default_archive_url: Callable[[], str],
    archive_prefix: str,
) -> PreparedSource:
    if input_path:
        path = Path(input_path).expanduser().resolve()
        if not path.exists():
            raise SystemExit(f"Input path not found: {path}")
        if path.is_dir():
            return PreparedSource(path)
        return PreparedSource(extract_archive(path, tmp_dir / "archive"))

    url = archive_url or default_archive_url()
    archive_path = tmp_dir / archive_prefix
    logger.info("rag_ingest.download url=%s", url)
    with httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as response:
        response.raise_for_status()
        archive_path = archive_path.with_suffix(suffix_from_url(url))
        with archive_path.open("wb") as fh:
            for chunk in response.iter_bytes():
                fh.write(chunk)
    return PreparedSource(extract_archive(archive_path, tmp_dir / "archive"))


def extract_archive(path: Path, target: Path) -> Path:
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)

    name = path.name.lower()
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            for member in zf.infolist():
                _ensure_safe_member(target, member.filename)
            zf.extractall(target)
        return _single_child_dir_or_self(target)

    if tarfile.is_tarfile(path) or any(name.endswith(ext) for ext in (".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz")):
        with tarfile.open(path) as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise SystemExit(f"Archive contains unsupported link: {member.name}")
                _ensure_safe_member(target, member.name)
            tf.extractall(target)
        return _single_child_dir_or_self(target)

    raise SystemExit(f"Unsupported archive format: {path}")


def suffix_from_url(url: str) -> str:
    lower = url.lower().split("?", 1)[0]
    for suffix in (".tar.xz", ".tar.gz", ".tgz", ".zip", ".tar", ".csv"):
        if lower.endswith(suffix):
            return suffix
    return ".zip"


def _build_parser(spec: IngestSpec) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"Ingest {spec.source} into the RAG vector store.")
    parser.add_argument("--input", help="Local source directory, archive, or source file.")
    parser.add_argument("--archive-url", default="", help="Archive or source URL used when --input is omitted.")
    parser.add_argument("--ref", default=spec.default_ref, help="Git ref/branch/tag for repository sources.")
    parser.add_argument("--collection", default=None, help=f"Target Chroma collection name. Defaults to {spec.collection}.")
    parser.add_argument("--rebuild", action="store_true", help="Delete the target collection before importing.")
    parser.add_argument("--resume", action="store_true", help="Skip chunks already present in the target collection.")
    parser.add_argument("--dry-run", action="store_true", help="Parse and chunk documents without embedding/upserting.")
    parser.add_argument("--batch-size", type=int, default=32, help="Embedding/upsert batch size.")
    parser.add_argument("--source-version", default="", help="Version label stored in metadata.")
    parser.add_argument("--max-docs", type=int, default=0, help="Limit parsed documents for smoke tests.")
    progress = parser.add_mutually_exclusive_group()
    progress.add_argument("--progress", action="store_true", help="Force a live terminal progress bar.")
    progress.add_argument("--no-progress", action="store_true", help="Disable the live terminal progress bar.")
    return parser


def _collection_metadata(spec: IngestSpec, args: argparse.Namespace, source_version: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "kind": "jobagent_rag",
        "description": spec.description,
        "topics": ", ".join(spec.topics),
        "source": spec.source,
        "source_type": spec.source_type,
        "source_url": spec.source_url,
        "source_ref": str(getattr(args, "ref", "") or ""),
        "source_version": source_version,
        "license": spec.license,
    }
    metadata.update(spec.extra_metadata)
    return {key: value for key, value in metadata.items() if value}


def _ensure_safe_member(target: Path, member_name: str) -> None:
    destination = (target / member_name).resolve()
    root = target.resolve()
    if destination != root and root not in destination.parents:
        raise SystemExit(f"Archive contains unsafe path: {member_name}")


def _single_child_dir_or_self(path: Path) -> Path:
    children = [child for child in path.iterdir()]
    if len(children) == 1 and children[0].is_dir():
        return children[0]
    return path


def _progress_enabled(args: argparse.Namespace) -> bool:
    if args.no_progress:
        return False
    if args.progress:
        return True
    return sys.stderr.isatty()


class _IngestProgress:
    def __init__(
        self,
        *,
        enabled: bool,
        source: str,
        collection: str,
        total: int,
        stream: Any | None = None,
    ) -> None:
        self.enabled = enabled
        self.source = source
        self.collection = collection
        self.total = max(1, int(total))
        self.stream = stream or sys.stderr
        self.started_at = time.monotonic()
        self.embedded = 0
        self.skipped = 0
        self._rendered = False

    def update(self, processed: int, *, embedded: int = 0, skipped: int = 0) -> None:
        self.embedded += int(embedded)
        self.skipped += int(skipped)
        if not self.enabled:
            return

        processed = min(max(0, int(processed)), self.total)
        ratio = processed / self.total
        width = 28
        filled = int(width * ratio)
        bar = "#" * filled + "-" * (width - filled)
        elapsed = max(0.001, time.monotonic() - self.started_at)
        rate = processed / elapsed
        message = (
            f"\r{self.source} -> {self.collection} "
            f"[{bar}] {ratio * 100:6.2f}% "
            f"{processed}/{self.total} chunks "
            f"embedded={self.embedded} skipped={self.skipped} "
            f"{rate:5.1f}/s elapsed={_format_duration(elapsed)}"
        )
        self.stream.write(message)
        self.stream.flush()
        self._rendered = True

    def close(self) -> None:
        if self.enabled and self._rendered:
            self.stream.write("\n")
            self.stream.flush()


def _format_duration(seconds: float) -> str:
    total_seconds = int(seconds)
    minutes, secs = divmod(total_seconds, 60)
    hours, mins = divmod(minutes, 60)
    if hours:
        return f"{hours:d}h{mins:02d}m{secs:02d}s"
    if mins:
        return f"{mins:d}m{secs:02d}s"
    return f"{secs:d}s"
