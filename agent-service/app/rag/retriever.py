from __future__ import annotations

import logging
from typing import Any

from ..config import Settings, get_settings
from .embeddings import EmbeddingConfigurationError, SiliconFlowEmbeddingProvider
from .management import (
    is_rag_collection_enabled,
    list_enabled_rag_collections,
    physical_collection_name,
)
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

    def search(
        self, query: str, *, collection: str | None = None, top_k: int | None = None
    ) -> list[KnowledgeHit]:
        return self.search_many(
            query, collections=[collection or self.settings.rag_default_collection], top_k=top_k
        )

    def search_many(
        self, query: str, *, collections: list[str], top_k: int | None = None
    ) -> list[KnowledgeHit]:
        """Search already authorized physical names. Resolve both routes against one generation."""
        from concurrent.futures import ThreadPoolExecutor
        from time import perf_counter

        from .fusion import reciprocal_rank_fusion
        from .index_manager import LOCK
        from .rerankers import LocalReranker, RemoteReranker, rerank

        start = perf_counter()
        s = self.settings
        strategy = s.rag_strategy
        trace = self.trace = {"strategy": strategy, "reranker": "off", "failures": {}, "counts": {}}
        names = list(dict.fromkeys(n.strip() for n in collections if n.strip()))
        from ..db import request_user_id_var
        from .index_manager import STAGING
        from .management import DEFAULT_USER_ID, owner_token

        owner = request_user_id_var.get()
        for name in names:
            if name.startswith(STAGING):
                raise PermissionError("Index is not published")
            if owner and owner != DEFAULT_USER_ID and name != s.rag_default_collection:
                if not name.startswith(f"u_{owner_token(owner)}__"):
                    raise PermissionError("Collection outside account scope")
        query = query.strip()
        if not names or not query:
            return []
        limit = max(1, min(int(top_k or s.rag_top_k), 20))
        depth = max(limit, s.rag_candidates)
        sparse, dense = [], []
        errors = []

        def failed(stage, exc):
            trace["failures"][stage] = type(exc).__name__
            errors.append(exc)
            logger.warning("rag.stage_failed stage=%s error=%s", stage, type(exc).__name__)

        use_sparse = strategy != "dense" and hasattr(self.store, "sparse_query")
        use_dense = strategy != "sparse"
        with ThreadPoolExecutor(max_workers=1) as pool:
            from contextvars import copy_context

            vector = (
                pool.submit(copy_context().run, self.embedding_provider.embed_query, query)
                if use_dense
                else None
            )

            # Capture generations before and after the network call. A changed index
            # invalidates the first sparse result; never fuse across versions.
            def lexical():
                return [h for name in names for h in self.store.sparse_query(name, query, depth)]

            with LOCK:
                generation = getattr(self.store, "generation", None)
                if use_sparse:
                    try:
                        sparse = lexical()
                    except Exception as exc:
                        failed("sparse", exc)
            embedding = None
            if vector:
                try:
                    embedding = vector.result()
                except Exception as exc:
                    failed("dense", exc)
            with LOCK:
                if use_sparse and generation != getattr(self.store, "generation", None):
                    sparse = lexical()
                if embedding is not None:
                    try:
                        dense = [
                            h
                            for name in names
                            for h in self.store.query(name, embedding, top_k=depth, min_score=s.rag_min_score)
                        ]
                    except Exception as exc:
                        failed("dense", exc)
        if errors and len(errors) == int(use_sparse) + int(use_dense):
            raise errors[0]
        dense.sort(key=lambda h: h.score, reverse=True)
        sparse.sort(key=lambda h: h.score, reverse=True)
        trace["counts"].update(dense=len(dense), sparse=len(sparse))
        if strategy == "hybrid" and use_sparse and not sparse and "sparse" not in trace["failures"]:
            # No lexical evidence. Strong semantic matches can still answer paraphrases.
            dense = [h for h in dense if h.score >= s.rag_dense_only_min]
            trace["semanticOnlyThreshold"] = s.rag_dense_only_min
        if dense and sparse:
            hits = reciprocal_rank_fusion([dense[:depth], sparse[:depth]], s.rag_rrf_k)
        else:
            hits = dense or sparse
        hits = hits[:depth]
        trace["retrievalMs"] = round((perf_counter() - start) * 1000, 2)
        if hits and strategy == "hybrid" and s.rag_reranker != "off" and use_sparse:
            try:
                model = LocalReranker() if s.rag_reranker == "local" else RemoteReranker(s)
                weight = s.rag_remote_rank_weight if s.rag_reranker == "remote" else 1.0
                hits = rerank(query, hits, model, s.rag_rerank_min, weight=weight)
                trace["rankWeight"] = weight
                trace["reranker"] = s.rag_reranker
            except Exception as exc:
                failed("rerank", exc)
        trace["totalMs"] = round((perf_counter() - start) * 1000, 2)
        trace["counts"]["returned"] = len(hits[:limit])
        return hits[:limit]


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
    if not settings.siliconflow_api_key and settings.rag_strategy == "dense":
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
            logger.warning("rag.collections.list_failed")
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
        logger.warning("rag.search.failed type=%s", type(exc).__name__)
        return {
            "error": "知识库检索失败，请稍后重试。",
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
        "results": [
            {
                **_hit_to_dict(hit, index + 1),
                "collection": dict(zip(physical_collections, collections)).get(
                    hit.collection, hit.collection
                ),
            }
            for index, hit in enumerate(hits)
        ],
        "count": len(hits),
        "retrievalTrace": getattr(retriever, "trace", {}),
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
