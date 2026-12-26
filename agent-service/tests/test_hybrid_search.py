from collections import Counter
from unittest.mock import Mock

import pytest

from app.config import Settings
from app.db import request_user_id_var
from app.rag.fusion import reciprocal_rank_fusion
from app.rag.index_manager import publication
from app.rag.management import physical_collection_name
from app.rag.rerankers import RemoteReranker, rerank
from app.rag.retriever import KnowledgeRetriever
from app.rag.store import ChromaKnowledgeStore
from app.rag.tokenization import tokens
from app.rag.types import KnowledgeHit, TextChunk
from jobagent_eval.rag_benchmark import dataset


def hit(key, collection="docs"):
    return KnowledgeHit(key, key, key, "", key, "", 1, collection)


def test_technical_terms():
    result = tokens("JavaScript、C++、C# 和 Spring Cloud网关")
    assert "java" not in result
    assert {"c++", "c#", "spring cloud", "spring", "cloud"}.issubset(result)


def test_rrf_collisions_only_within_collection():
    a, b, other = hit("a"), hit("b"), hit("a", "other")
    result = reciprocal_rank_fusion([[a, b, b], [b, other]], 60)
    assert [(h.collection, h.id) for h in result] == [("docs", "b"), ("docs", "a"), ("other", "a")]
    assert result[0].score == pytest.approx(1 / 61 + 1 / 62)


def test_remote_reorders_and_rejects_partial_results(monkeypatch):
    response = Mock()
    monkeypatch.setattr("app.rag.rerankers.httpx.post", lambda *a, **kw: response)
    remote = RemoteReranker(Settings(_env_file=None, SILICONFLOW_API_KEY="fake"))
    response.json.return_value = {
        "results": [{"index": 1, "relevance_score": 0.9}, {"index": 0, "relevance_score": 0.1}]
    }
    assert [h.id for h in rerank("test", [hit("a"), hit("b")], remote, 0.2)] == ["b", "a"]
    with pytest.raises(ValueError):
        remote.scores("test", [hit("a")])


def test_rebuild_failure_update_delete_and_fallback(tmp_path, monkeypatch):
    cfg = Settings(_env_file=None, RAG_CHROMA_DIR=tmp_path.as_posix(), RAG_RERANKER="remote")
    store = ChromaKnowledgeStore(cfg)
    provider = Mock()
    provider.embed_query.side_effect = TimeoutError()
    retriever = KnowledgeRetriever(cfg, store=store, embedding_provider=provider)
    monkeypatch.setattr(RemoteReranker, "scores", Mock(side_effect=TimeoutError()))

    def insert(name, word):
        chunk = TextChunk("k", "doc", word, "", "", "", "", 1, 1, {"doc_id": "doc"})
        store.upsert_chunks(name, [chunk], [[1.0, 0.0]])

    insert("docs", "Java")
    assert retriever.search("Java", collection="docs")[0].document_id == "doc"
    assert set(retriever.trace["failures"]) == {"dense", "rerank"}
    with pytest.raises(RuntimeError), publication(store, "docs", True) as temp:
        insert(temp, "C++")
        raise RuntimeError("incomplete rebuild")
    assert store.sparse_query("docs", "Java", 5)
    with publication(store, "docs", True) as temp:
        insert(temp, "Redis")
    assert not store.sparse_query("docs", "Java", 5)
    assert store.sparse_query("docs", "Redis", 5)
    insert("docs", "Kafka")
    assert not store.sparse_query("docs", "Redis", 5)
    assert store.sparse_query("docs", "Kafka", 5)
    store.reset_collection("docs")
    assert not store.sparse_query("docs", "Kafka", 5)
    assert not store.query("docs", [1.0, 0.0])
    assert store.list_collections() == []


def test_scope_before_retrieval_and_draft_cache():
    from app.workflows.resume.state import _load_draft_state, _store_draft_state

    cfg = Settings(_env_file=None)
    foreign = physical_collection_name("private", "b", settings=cfg)
    store = Mock()
    token = request_user_id_var.set("a")
    try:
        with pytest.raises(PermissionError):
            KnowledgeRetriever(cfg, store=store).search("test", collection=foreign)
        assert not store.mock_calls
        _store_draft_state("shared", {"roles": ["A"]})
        _load_draft_state("shared")["roles"].clear()
        assert _load_draft_state("shared")["roles"] == ["A"]
        request_user_id_var.set("b")
        assert _load_draft_state("shared") is None
    finally:
        request_user_id_var.reset(token)


def test_specialist_dataset_contract():
    corpus, cases = dataset()
    assert len(set(corpus.values())) == 200
    assert len({q for _, q, _, _ in cases}) == 100
    assert Counter(row[0] for row in cases) == {
        "exact": 20,
        "confusion": 15,
        "semantic": 15,
        "combo": 15,
        "graded": 15,
        "absent": 10,
        "isolation": 10,
    }
    assert all(set(grades) <= corpus.keys() for category, _, grades, _ in cases if category != "isolation")


def test_weak_vector_only_match_abstains_unless_lexical_index_failed():
    cfg = Settings(_env_file=None, RAG_STRATEGY="hybrid", RAG_DENSE_ONLY_MIN=0.5)
    store, provider = Mock(), Mock()
    store.sparse_query.return_value = []
    store.query.return_value = [KnowledgeHit("x", "x", "a", "", "b", "", 0.12)]
    search = KnowledgeRetriever(cfg, store=store, embedding_provider=provider)
    assert not search.search("unrelated")
    store.query.return_value = [hit("strong")]
    assert search.search("paraphrase")[0].id == "strong"
    store.sparse_query.side_effect = RuntimeError()
    assert search.search("fallback")
    assert search.trace["failures"] == {"sparse": "RuntimeError"}


def test_query_cutoff_and_rank_blending():
    model = Mock()
    hits = [hit("a"), hit("b")]
    model.scores.return_value = [0.01, 0.02]
    assert not rerank("test", hits, model, 0.15)
    assert [h.id for h in rerank("test", hits, model, 0, weight=0.4)] == ["a", "b"]
    assert [h.id for h in rerank("test", hits, model, 0, weight=1)] == ["b", "a"]
    model.scores.return_value = [0.4, float("nan")]
    with pytest.raises(ValueError):
        rerank("test", hits, model, 0, weight=0.4)


def test_frozen_rerank_audit():
    from jobagent_eval.rag_audit import audit

    report = audit()
    original = report["original_all"]
    assert original["remote_old"]["empty"] == 17
    assert original["remote_sort"]["empty"] == 0
    assert original["remote"]["recall@5"] == original["guard"]["recall@5"]
    assert report["reviewed_public_test"]["remote"]["ndcg@5"] == 0.8219
