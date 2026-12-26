from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..config import Settings, get_settings
from .index_manager import LOCK, STAGING, index_for, invalidate
from .tokenization import VERSION
from .types import KnowledgeHit, TextChunk

logger = logging.getLogger(__name__)


class ChromaKnowledgeStore:
    generation = 0

    def __init__(self, settings: Settings | None = None, *, path: str | None = None) -> None:
        self.settings = settings or get_settings()
        self.path = Path(path or self.settings.rag_chroma_dir).resolve()
        self.path.mkdir(parents=True, exist_ok=True)
        try:
            import chromadb
            from chromadb.config import Settings as ChromaSettings
        except Exception as exc:  # pragma: no cover - depends on optional package install
            raise RuntimeError("chromadb is not installed. Run pip install -r requirements.txt.") from exc
        self._client = chromadb.PersistentClient(
            path=str(self.path),
            settings=ChromaSettings(
                anonymized_telemetry=False,
                chroma_product_telemetry_impl="app.rag.chroma_telemetry.NoopTelemetry",
                chroma_telemetry_impl="app.rag.chroma_telemetry.NoopTelemetry",
            ),
        )

    def _existing(self, name):
        try:
            return self._client.get_collection(name)
        except Exception as exc:
            if type(exc).__name__ in {"InvalidCollectionException", "NotFoundError"}:
                return None
            raise

    def reset_collection(self, name: str) -> None:
        with LOCK:
            coll = self._existing(name)
            if coll is not None:
                self._client.delete_collection(name)
                type(self).generation += 1
                invalidate(coll)

    def publish(self, stage, name):
        staged = self._client.get_collection(stage)
        if not staged.count():
            raise ValueError("Cannot publish an empty index")
        index_for(staged)
        backup = STAGING + uuid4().hex
        with LOCK:
            old = self._existing(name)
            if old is not None:
                old.modify(name=backup)
            try:
                staged.modify(name=name)
                type(self).generation += 1
                invalidate(staged)
            except BaseException:
                if old is not None:
                    old.modify(name=name)
                raise
            if old is not None:
                try:
                    self.reset_collection(backup)
                except Exception:
                    logger.warning("rag.backup_cleanup_failed")

    def sparse_query(self, name, query, limit):
        with LOCK:
            coll = self._existing(name)
            return index_for(coll).search(query, limit) if coll is not None else []

    def set_collection_metadata(self, name: str, metadata: dict[str, Any]) -> None:
        clean_metadata = _clean_metadata(metadata)
        collection = self._get_or_create_collection(
            name=name,
            metadata={"hnsw:space": "cosine", **clean_metadata},
        )
        try:
            existing = {
                key: value
                for key, value in dict(getattr(collection, "metadata", None) or {}).items()
                if not str(key).startswith("hnsw:")
            }
            collection.modify(metadata=_clean_metadata({**existing, **clean_metadata}))
        except Exception:
            logger.debug("rag.chroma.collection_metadata_update_failed name=%s", name, exc_info=True)

    def existing_chunk_ids(self, collection: str, ids: list[str]) -> set[str]:
        if not ids:
            return set()
        coll = self._get_or_create_collection(
            name=collection,
            metadata={"hnsw:space": "cosine", "kind": "jobagent_rag"},
        )
        existing: set[str] = set()
        for start in range(0, len(ids), 1000):
            result = coll.get(ids=ids[start : start + 1000], include=[])
            existing.update(str(item) for item in result.get("ids") or [])
        return existing

    def list_collections(self) -> list[dict[str, Any]]:
        with LOCK:
            return self._list_collections()

    def _list_collections(self) -> list[dict[str, Any]]:
        collections: list[dict[str, Any]] = []
        for item in self._client.list_collections():
            collection = self._collection_from_list_item(item)
            name = str(getattr(collection, "name", item))
            if name.startswith(STAGING):
                continue
            metadata = getattr(collection, "metadata", None) or {}
            try:
                document_count = int(collection.count())
            except Exception:
                logger.debug("rag.chroma.collection_count_failed name=%s", name, exc_info=True)
                document_count = 0
            collections.append(
                {
                    "name": name,
                    "documentCount": document_count,
                    "metadata": _clean_metadata(dict(metadata)),
                }
            )
        return sorted(collections, key=lambda entry: str(entry["name"]))

    def _collection_from_list_item(self, item: Any) -> Any:
        if hasattr(item, "count") and hasattr(item, "name"):
            return item
        return self._client.get_collection(str(item))

    def upsert_chunks(
        self,
        collection: str,
        chunks: list[TextChunk],
        embeddings: list[list[float]],
        *,
        batch_size: int = 128,
    ) -> int:
        if len(chunks) != len(embeddings):
            raise ValueError("chunks and embeddings length mismatch")
        if not chunks:
            return 0

        coll = self._get_or_create_collection(
            name=collection,
            metadata={"hnsw:space": "cosine", "kind": "jobagent_rag"},
        )
        count = 0
        for start in range(0, len(chunks), batch_size):
            part = chunks[start : start + batch_size]
            part_embeddings = embeddings[start : start + batch_size]
            with LOCK:
                type(self).generation += 1
                invalidate(coll)
                coll.upsert(
                    ids=[chunk.id for chunk in part],
                    documents=[chunk.text for chunk in part],
                    embeddings=part_embeddings,
                    metadatas=[_clean_metadata(chunk.metadata) for chunk in part],
                )
            count += len(part)
        return count

    def query(
        self,
        collection: str,
        query_embedding: list[float],
        *,
        top_k: int = 5,
        where: dict[str, Any] | None = None,
        min_score: float = 0.0,
    ) -> list[KnowledgeHit]:
        coll = self._existing(collection)
        if coll is None:
            return []
        result = coll.query(
            query_embeddings=[query_embedding],
            n_results=max(1, min(coll.count(), int(top_k))),
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        ids = (result.get("ids") or [[]])[0]
        documents = (result.get("documents") or [[]])[0]
        metadatas = (result.get("metadatas") or [[]])[0]
        distances = (result.get("distances") or [[]])[0]

        hits: list[KnowledgeHit] = []
        for idx, raw_id in enumerate(ids):
            metadata = dict(metadatas[idx] or {}) if idx < len(metadatas) else {}
            distance = float(distances[idx]) if idx < len(distances) else 1.0
            score = max(0.0, 1.0 - distance)
            if score < min_score:
                continue
            hits.append(
                KnowledgeHit(
                    id=str(raw_id),
                    document_id=str(metadata.get("doc_id") or ""),
                    title=str(metadata.get("title") or ""),
                    section=str(metadata.get("section") or ""),
                    text=str(documents[idx] if idx < len(documents) else ""),
                    url=str(metadata.get("url") or ""),
                    score=score,
                    collection=collection,
                    metadata=_clean_metadata(metadata),
                )
            )
        return hits

    def _get_or_create_collection(self, *, name: str, metadata: dict[str, Any] | None = None) -> Any:
        with LOCK:
            return self._client.get_or_create_collection(
                name=name, metadata={**(metadata or {}), "tokenizer_version": VERSION}
            )


def _clean_metadata(metadata: dict[str, Any]) -> dict[str, str | int | float | bool]:
    clean: dict[str, str | int | float | bool] = {}
    for key, value in metadata.items():
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            clean[key] = value
        else:
            clean[key] = str(value)
    return clean
