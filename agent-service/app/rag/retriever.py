from __future__ import annotations

import logging
from typing import Any

from ..config import Settings, get_settings
from .embeddings import EmbeddingConfigurationError, SiliconFlowEmbeddingProvider
from .management import is_rag_collection_enabled, list_enabled_rag_collections, physical_collection_name
from .store import ChromaKnowledgeStore
from .types import EmbeddingProvider, KnowledgeHit

logger = logging.getLogger(__name__)


class KnowledgeRetriever:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        embedding_provider: EmbeddingProvider | None = None,
        store: ChromaKnowledgeStore | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.embedding_provider = embedding_provider or SiliconFlowEmbeddingProvider(self.settings)
        self.store = store or ChromaKnowledgeStore(self.settings)

    def search(self, query: str, *, collection: str | None = None, top_k: int | None = None) -> list[KnowledgeHit]:
        query = str(query or "").strip()
        if not query:
            return []
        collection_name = str(collection or self.settings.rag_default_collection).strip()
        limit = max(1, min(int(top_k or self.settings.rag_top_k), 20))
        embedding = self.embedding_provider.embed_query(query)
        return self.store.query(
            collection_name,
            embedding,
            top_k=limit,
            min_score=float(self.settings.rag_min_score),
        )

    def search_many(self, query: str, *, collections: list[str], top_k: int | None = None) -> list[KnowledgeHit]:
        query = str(query or "").strip()
        if not query or not collections:
            return []
        limit = max(1, min(int(top_k or self.settings.rag_top_k), 20))
        embedding = self.embedding_provider.embed_query(query)
        hits: list[KnowledgeHit] = []
        for collection_name in collections:
            clean_name = str(collection_name or "").strip()
            if not clean_name:
                continue
            hits.extend(
                self.store.query(
                    clean_name,
                    embedding,
                    top_k=limit,
                    min_score=float(self.settings.rag_min_score),
                )
            )
        return sorted(hits, key=lambda hit: hit.score, reverse=True)[:limit]


def search_knowledge(query: str, collection: str | None = None, top_k: int | None = None) -> dict[str, Any]:
    settings = get_settings()
    requested_collection = str(collection or "").strip()
    if not settings.rag_enabled:
        return {
            "error": "RAG knowledge retrieval is disabled (RAG_ENABLED=false).",
            "query": query,
            "collection": requested_collection or "",
            "collectionsSearched": [],
            "results": [],
            "count": 0,
        }
    if requested_collection and not is_rag_collection_enabled(requested_collection):
        return {
            "error": f"知识库「{requested_collection}」已在工具管理页关闭。",
            "query": query,
            "collection": requested_collection,
            "collectionsSearched": [],
            "results": [],
            "count": 0,
        }
    if not settings.siliconflow_api_key:
        return {
            "error": "知识库检索未配置（缺少 SILICONFLOW_API_KEY）。",
            "query": query,
            "collection": requested_collection or "",
            "collectionsSearched": [],
            "results": [],
            "count": 0,
        }
    if requested_collection:
        collections = [requested_collection]
    else:
        try:
            collections = [item["name"] for item in list_enabled_rag_collections(settings=settings)]
        except Exception as exc:
            logger.exception("rag.collections.list_failed query=%s", query)
            return {
                "error": f"知识库列表读取失败：{exc}",
                "query": query,
                "collection": "",
                "collectionsSearched": [],
                "results": [],
                "count": 0,
            }
        if not collections:
            return {
                "error": "没有启用的知识库。请在工具管理页开启至少一个 RAG 数据库。",
                "query": query,
                "collection": "",
                "collectionsSearched": [],
                "results": [],
                "count": 0,
            }
    try:
        retriever = KnowledgeRetriever(settings)
        physical_collections = [physical_collection_name(c, settings=settings) for c in collections]
        if requested_collection:
            hits = retriever.search(query, collection=physical_collections[0], top_k=top_k)
        else:
            hits = retriever.search_many(query, collections=physical_collections, top_k=top_k)
    except EmbeddingConfigurationError as exc:
        return {
            "error": str(exc),
            "query": query,
            "collection": requested_collection or "",
            "collectionsSearched": collections,
            "results": [],
            "count": 0,
        }
    except Exception as exc:
        logger.exception("rag.search.failed collections=%s query=%s", collections, query)
        return {
            "error": f"知识库检索失败：{exc}",
            "query": query,
            "collection": requested_collection or "",
            "collectionsSearched": collections,
            "results": [],
            "count": 0,
        }

    return {
        "query": query,
        "collection": requested_collection or "",
        "collectionsSearched": collections,
        "results": [_hit_to_dict(hit, index + 1) for index, hit in enumerate(hits)],
        "count": len(hits),
    }


def _hit_to_dict(hit: KnowledgeHit, rank: int) -> dict[str, Any]:
    return {
        "id": hit.id,
        "rank": rank,
        "docId": hit.document_id,
        "title": hit.title,
        "section": hit.section,
        "url": hit.url,
        "snippet": hit.text[:800],
        "score": hit.score,
        "collection": hit.collection,
        "metadata": hit.metadata,
    }
