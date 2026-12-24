from types import SimpleNamespace

from app.backend_store import BackendStore
from app.config import Settings
from app.rag.imports import ImportFile, create_rag_import_task, run_rag_import_task, validate_collection_name


def make_settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_validate_collection_name_rejects_invalid_values() -> None:
    assert validate_collection_name("career_docs-1") == "career_docs-1"

    try:
        validate_collection_name("bad name")
    except ValueError as exc:
        assert "collectionName" in str(exc)
    else:
        raise AssertionError("invalid collectionName should fail")


def test_document_import_chunks_upserts_metadata_and_enables_collection(tmp_path, monkeypatch) -> None:
    backend = _temp_store(tmp_path, monkeypatch)
    task = create_rag_import_task(
        collection_name="career_docs",
        source_type="upload",
        total_items=1,
        backend_store=backend,
    )
    rag_store = _FakeRagStore()

    result = run_rag_import_task(
        task_id=task["taskId"],
        collection_name="career_docs",
        source_type="upload",
        files=[
            ImportFile(
                filename="notes.md",
                content_type="text/markdown",
                data=b"# Career Notes\nPrepare resumes and interview stories.\nUse measurable impact.",
            )
        ],
        description="Career notes",
        topics=["jobs", "resume"],
        rebuild=True,
        settings=make_settings(SILICONFLOW_API_KEY="sk-test", RAG_CHUNK_CHARS=220, RAG_CHUNK_OVERLAP=20),
        backend_store=backend,
        rag_store=rag_store,
        embedding_provider=_FakeEmbeddingProvider(),
    )

    assert result is not None
    assert result["status"] == "succeeded"
    assert result["processedItems"] == 1
    assert result["documentCount"] == 1
    assert result["chunkCount"] == len(rag_store.chunks)
    assert rag_store.reset_names == ["career_docs"]
    assert rag_store.metadata["career_docs"]["description"] == "Career notes"
    assert rag_store.metadata["career_docs"]["topics"] == "jobs, resume"
    assert rag_store.chunks[0].metadata["file_name"] == "notes.md"
    assert backend.get_rag_collection_config()["career_docs"] is True


def test_url_import_uses_fetcher_and_source_metadata(tmp_path, monkeypatch) -> None:
    backend = _temp_store(tmp_path, monkeypatch)
    task = create_rag_import_task(
        collection_name="web_docs",
        source_type="url",
        total_items=1,
        backend_store=backend,
    )
    rag_store = _FakeRagStore()

    def fetcher(url: str, **_kwargs):
        assert url == "https://example.com/page"
        return {
            "url": url,
            "title": "Example Page",
            "text": "Example page text for importing into a RAG database.",
            "status_code": 200,
            "render_method": "static",
        }

    result = run_rag_import_task(
        task_id=task["taskId"],
        collection_name="web_docs",
        source_type="url",
        urls=["https://example.com/page"],
        settings=make_settings(SILICONFLOW_API_KEY="sk-test", RAG_CHUNK_CHARS=220, RAG_CHUNK_OVERLAP=20),
        backend_store=backend,
        rag_store=rag_store,
        embedding_provider=_FakeEmbeddingProvider(),
        webpage_fetcher=fetcher,
    )

    assert result is not None
    assert result["status"] == "succeeded"
    assert rag_store.chunks[0].metadata["url"] == "https://example.com/page"
    assert rag_store.chunks[0].metadata["title"] == "Example Page"


def test_import_without_siliconflow_key_fails_before_touching_chroma(tmp_path, monkeypatch) -> None:
    backend = _temp_store(tmp_path, monkeypatch)
    task = create_rag_import_task(
        collection_name="career_docs",
        source_type="upload",
        total_items=1,
        backend_store=backend,
    )
    rag_store = _FakeRagStore()

    result = run_rag_import_task(
        task_id=task["taskId"],
        collection_name="career_docs",
        source_type="upload",
        files=[ImportFile(filename="notes.md", content_type="text/markdown", data=b"hello")],
        settings=make_settings(SILICONFLOW_API_KEY=""),
        backend_store=backend,
        rag_store=rag_store,
        embedding_provider=_FakeEmbeddingProvider(),
    )

    assert result is not None
    assert result["status"] == "failed"
    assert "SILICONFLOW_API_KEY" in (result["error"] or "")
    assert rag_store.reset_names == []
    assert rag_store.chunks == []
    assert backend.get_rag_collection_config() == {}


class _FakeEmbeddingProvider:
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[0.1, 0.2, 0.3] for _ in texts]


class _FakeRagStore:
    def __init__(self) -> None:
        self.reset_names: list[str] = []
        self.chunks = []
        self.metadata = {}

    def reset_collection(self, name: str) -> None:
        self.reset_names.append(name)

    def upsert_chunks(self, collection, chunks, embeddings, *, batch_size=128):
        assert len(chunks) == len(embeddings)
        self.chunks.extend(chunks)
        return len(chunks)

    def set_collection_metadata(self, name: str, metadata: dict) -> None:
        self.metadata[name] = metadata


def _temp_store(tmp_path, monkeypatch):
    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr("app.backend_store.get_settings", lambda: settings)
    return BackendStore()
