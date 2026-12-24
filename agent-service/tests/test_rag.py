from __future__ import annotations

import pytest

from app.agent.context import AgentContext
from app.agent.research_agent import extract_research_result_from_context
from app.config import Settings
from app.rag.chunking import chunk_document
from app.rag.embeddings import SiliconFlowEmbeddingProvider
from app.rag.loaders import load_creference_documents
from app.rag.retriever import KnowledgeRetriever, _hit_to_dict
from app.rag.types import KnowledgeHit, SourceDocument


def make_settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_chunk_document_preserves_source_metadata() -> None:
    doc = SourceDocument(
        id="doc1",
        title="malloc",
        text="malloc\nParameters\nsize bytes\nReturn value\npointer or null",
        url="https://en.cppreference.com/w/c/memory/malloc",
        path="w/c/memory/malloc.html",
        metadata={"collection": "creference", "source": "cppreference"},
    )

    chunks = chunk_document(doc, chunk_chars=40, overlap=5)

    assert chunks
    assert chunks[0].document_id == "doc1"
    assert chunks[0].metadata["collection"] == "creference"
    assert chunks[0].metadata["url"] == "https://en.cppreference.com/w/c/memory/malloc"
    assert chunks[0].line_start == 1


def test_load_creference_documents_filters_c_pages(tmp_path) -> None:
    c_page = tmp_path / "reference" / "en" / "c" / "memory"
    cpp_page = tmp_path / "w" / "cpp" / "memory"
    c_page.mkdir(parents=True)
    cpp_page.mkdir(parents=True)
    (c_page / "malloc.html").write_text(
        "<html><title>malloc</title><body><h1>malloc</h1><p>Allocates memory.</p></body></html>",
        encoding="utf-8",
    )
    (cpp_page / "vector.html").write_text(
        "<html><title>vector</title><body><h1>vector</h1></body></html>",
        encoding="utf-8",
    )

    docs = load_creference_documents(tmp_path, source_version="fixture")

    assert len(docs) == 1
    assert docs[0].title == "malloc"
    assert docs[0].url == "https://en.cppreference.com/w/c/memory/malloc"
    assert docs[0].metadata["source_version"] == "fixture"


def test_siliconflow_embedding_provider_request(monkeypatch) -> None:
    captured = {}

    class FakeResponse:
        @property
        def is_error(self) -> bool:
            return False

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}]}

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            captured["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def post(self, url, headers, json):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr("app.rag.embeddings.httpx.Client", FakeClient)
    provider = SiliconFlowEmbeddingProvider(
        make_settings(
            SILICONFLOW_API_KEY="sk-test",
            SILICONFLOW_BASE_URL="https://api.siliconflow.cn/v1",
            SILICONFLOW_EMBEDDING_DIMENSIONS=3,
            RAG_HTTP_MAX_RETRIES=0,
        )
    )

    assert provider.embed_texts(["malloc"]) == [[0.1, 0.2, 0.3]]
    assert captured["url"] == "https://api.siliconflow.cn/v1/embeddings"
    assert captured["headers"]["Authorization"] == "Bearer sk-test"
    assert captured["json"]["model"] == "BAAI/bge-m3"
    assert captured["json"]["input"] == ["malloc"]
    assert captured["json"]["encoding_format"] == "float"
    assert "dimensions" not in captured["json"]


def test_siliconflow_embedding_provider_sends_dimensions_for_qwen3(monkeypatch) -> None:
    captured = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        @property
        def is_error(self) -> bool:
            return False

        def json(self) -> dict:
            return {"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}]}

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def post(self, _url, headers, json):
            captured["json"] = json
            return FakeResponse()

    monkeypatch.setattr("app.rag.embeddings.httpx.Client", FakeClient)
    provider = SiliconFlowEmbeddingProvider(
        make_settings(
            SILICONFLOW_API_KEY="sk-test",
            SILICONFLOW_EMBEDDING_MODEL="Qwen/Qwen3-Embedding-0.6B",
            SILICONFLOW_EMBEDDING_DIMENSIONS=3,
            RAG_HTTP_MAX_RETRIES=0,
        )
    )

    assert provider.embed_texts(["malloc"]) == [[0.1, 0.2, 0.3]]
    assert captured["json"]["dimensions"] == 3


def test_hit_to_dict_uses_citation_fields() -> None:
    hit = KnowledgeHit(
        id="chunk1",
        document_id="doc1",
        title="malloc",
        section="Return value",
        text="On success returns a pointer.",
        url="https://en.cppreference.com/w/c/memory/malloc",
        score=0.9,
        metadata={"line_start": 10},
    )

    item = _hit_to_dict(hit, 1)

    assert item["rank"] == 1
    assert item["title"] == "malloc"
    assert item["section"] == "Return value"
    assert item["url"].endswith("/malloc")
    assert item["snippet"] == "On success returns a pointer."
    assert item["collection"] == ""


def test_retriever_search_many_reuses_embedding_and_merges_by_score() -> None:
    settings = make_settings(RAG_TOP_K=3, RAG_MIN_SCORE=0.0)

    class FakeEmbeddingProvider:
        calls = 0

        def embed_query(self, text: str) -> list[float]:
            self.calls += 1
            assert text == "memory allocation"
            return [0.1, 0.2]

        def embed_texts(self, texts: list[str]) -> list[list[float]]:
            return [[0.1, 0.2] for _ in texts]

    class FakeStore:
        seen_embeddings: list[list[float]] = []

        def query(self, collection, embedding, *, top_k, min_score, where=None):
            self.seen_embeddings.append(embedding)
            hits = {
                "creference": [
                    KnowledgeHit("c1", "d1", "malloc", "", "malloc text", "https://c.example/malloc", 0.7, collection="creference"),
                    KnowledgeHit("c2", "d2", "free", "", "free text", "https://c.example/free", 0.4, collection="creference"),
                ],
                "python_docs": [
                    KnowledgeHit("p1", "d3", "memoryview", "", "memoryview text", "https://py.example/memoryview", 0.9, collection="python_docs"),
                    KnowledgeHit("p2", "d4", "bytearray", "", "bytearray text", "https://py.example/bytearray", 0.6, collection="python_docs"),
                ],
            }
            return hits[collection]

    provider = FakeEmbeddingProvider()
    store = FakeStore()
    retriever = KnowledgeRetriever(settings, embedding_provider=provider, store=store)

    hits = retriever.search_many("memory allocation", collections=["creference", "python_docs"], top_k=3)

    assert provider.calls == 1
    assert store.seen_embeddings == [[0.1, 0.2], [0.1, 0.2]]
    assert [(hit.collection, hit.score) for hit in hits] == [
        ("python_docs", 0.9),
        ("creference", 0.7),
        ("python_docs", 0.6),
    ]


def test_search_knowledge_without_collection_searches_enabled_collections(monkeypatch) -> None:
    from app.rag import retriever

    settings = make_settings(RAG_ENABLED=True, SILICONFLOW_API_KEY="sk-test", RAG_TOP_K=5)
    captured = {}

    class FakeRetriever:
        def __init__(self, settings_arg) -> None:
            assert settings_arg is settings

        def search_many(self, query, *, collections, top_k):
            captured["query"] = query
            captured["collections"] = collections
            captured["top_k"] = top_k
            return [
                KnowledgeHit("p1", "doc", "Decorators", "", "decorator text", "https://py.example/decorators", 0.8, collection="python_docs"),
                KnowledgeHit("c1", "doc", "malloc", "", "malloc text", "https://c.example/malloc", 0.7, collection="creference"),
            ]

    monkeypatch.setattr(retriever, "get_settings", lambda: settings)
    monkeypatch.setattr(
        retriever,
        "list_enabled_rag_collections",
        lambda settings=None: [{"name": "python_docs"}, {"name": "creference"}],
    )
    monkeypatch.setattr(retriever, "KnowledgeRetriever", FakeRetriever)

    result = retriever.search_knowledge("解释 decorator", top_k=2)

    assert captured == {"query": "解释 decorator", "collections": ["python_docs", "creference"], "top_k": 2}
    assert result["collection"] == ""
    assert result["collectionsSearched"] == ["python_docs", "creference"]
    assert result["count"] == 2
    assert result["results"][0]["collection"] == "python_docs"


def test_search_knowledge_with_no_enabled_collections_skips_embedding(monkeypatch) -> None:
    from app.rag import retriever

    settings = make_settings(RAG_ENABLED=True, SILICONFLOW_API_KEY="sk-test", RAG_TOP_K=5)
    monkeypatch.setattr(retriever, "get_settings", lambda: settings)
    monkeypatch.setattr(retriever, "list_enabled_rag_collections", lambda settings=None: [])
    monkeypatch.setattr(
        retriever,
        "KnowledgeRetriever",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("retriever should not be constructed")),
    )

    result = retriever.search_knowledge("malloc")

    assert result["results"] == []
    assert result["count"] == 0
    assert result["collectionsSearched"] == []
    assert "没有启用" in result["error"]


def test_agent_extracts_rag_sources() -> None:
    context = AgentContext()
    context.add_tool_result(
        "search_knowledge",
        {
            "results": [
                {
                    "title": "malloc",
                    "section": "Return value",
                    "url": "https://en.cppreference.com/w/c/memory/malloc",
                    "snippet": "Returns a pointer or null.",
                }
            ]
        },
    )
    research = extract_research_result_from_context(context)
    assert research is not None
    assert research.sources == [
        {
            "id": 1,
            "title": "malloc",
            "kind": "knowledge",
            "section": "Return value",
            "url": "https://en.cppreference.com/w/c/memory/malloc",
            "snippet": "Returns a pointer or null.",
        }
    ]


def test_siliconflow_embedding_provider_requires_api_key() -> None:
    provider = SiliconFlowEmbeddingProvider(make_settings(SILICONFLOW_API_KEY="", SILICONFLOW_EMBEDDING_DIMENSIONS=3))

    with pytest.raises(RuntimeError, match="SILICONFLOW_API_KEY"):
        provider.embed_texts(["malloc"])
