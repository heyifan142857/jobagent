from __future__ import annotations

import argparse
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.rag.types import SourceDocument
from app.rag_ingest import common
from app.rag_ingest.common import IngestSpec, PreparedSource, extract_archive, run_ingest
from app.rag_ingest.github_sources import download_github_archive
from app.rag_ingest.huggingface_sources import load_interview_question_documents
from app.rag_ingest.markdown_loader import MarkdownSourceConfig, load_markdown_documents


def test_markdown_loader_filters_cleans_and_sets_github_metadata(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "docs" / "java").mkdir(parents=True)
    (root / "docs" / "about-the-author").mkdir(parents=True)
    (root / "docs" / "java" / "jvm.md").write_text(
        "---\ntitle: ignored\n---\n# JVM\n<!-- hidden -->\n![diagram](x.png)\nJava memory model.",
        encoding="utf-8",
    )
    (root / "docs" / "about-the-author" / "life.md").write_text("# Life\nskip", encoding="utf-8")

    docs = load_markdown_documents(
        root,
        config=MarkdownSourceConfig(
            collection="javaguide",
            source="Snailclimb/JavaGuide",
            source_url="https://github.com/Snailclimb/JavaGuide",
            include=("docs/java/",),
        ),
        source_version="main",
    )

    assert len(docs) == 1
    assert docs[0].title == "JVM"
    assert "hidden" not in docs[0].text
    assert "diagram" not in docs[0].text
    assert docs[0].url == "https://github.com/Snailclimb/JavaGuide/blob/main/docs/java/jvm.md"
    assert docs[0].metadata["collection"] == "javaguide"


def test_huggingface_interview_questions_loader_parses_rows(tmp_path: Path) -> None:
    csv_path = tmp_path / "interview_questions.csv"
    csv_path.write_text(
        "qid,language,level,question,answer\n"
        "1,Java,Easy,What is Java?,A programming language.\n"
        "2,Python,Medium,Missing answer,\n",
        encoding="utf-8",
    )

    docs = load_interview_question_documents(csv_path, source_version="main")

    assert len(docs) == 1
    assert docs[0].title == "[Java] [Easy] What is Java?"
    assert "Question: What is Java?" in docs[0].text
    assert docs[0].metadata["qid"] == "1"
    assert docs[0].metadata["source_type"] == "huggingface_dataset"


def test_download_github_archive_uses_token_and_api(tmp_path: Path) -> None:
    captured = {}

    class FakeResponse:
        content = b"zip bytes"

        def raise_for_status(self) -> None:
            return None

    class FakeClient:
        def __init__(self, **kwargs) -> None:
            captured["client_kwargs"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, url, headers):
            captured["url"] = url
            captured["headers"] = headers
            return FakeResponse()

    path = download_github_archive(
        "owner/repo",
        "main",
        tmp_path,
        settings=SimpleNamespace(github_token="ghp_secret", gh_token=""),
        client_factory=FakeClient,
    )

    assert path.read_bytes() == b"zip bytes"
    assert captured["url"] == "https://api.github.com/repos/owner/repo/zipball/main"
    assert captured["headers"]["Authorization"] == "Bearer ghp_secret"


def test_download_github_archive_falls_back_without_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    class FakeResponse:
        text = "rate limit"

        def raise_for_status(self) -> None:
            raise RuntimeError("rate limit")

    class FakeClient:
        def __init__(self, **_kwargs) -> None:
            return None

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def get(self, url, headers):
            captured["api_url"] = url
            captured["headers"] = headers
            return FakeResponse()

    def fake_download_url(url: str, target: Path) -> Path:
        captured["fallback_url"] = url
        target.write_bytes(b"fallback")
        return target

    monkeypatch.setattr("app.rag_ingest.github_sources.download_url", fake_download_url)

    path = download_github_archive(
        "owner/repo",
        "main",
        tmp_path,
        settings=SimpleNamespace(github_token="", gh_token=""),
        client_factory=FakeClient,
    )

    assert path.read_bytes() == b"fallback"
    assert "Authorization" not in captured["headers"]
    assert captured["fallback_url"] == "https://github.com/owner/repo/archive/main.zip"


def test_extract_archive_returns_single_root_and_blocks_traversal(tmp_path: Path) -> None:
    archive = tmp_path / "repo.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("repo-main/README.md", "# Readme")

    root = extract_archive(archive, tmp_path / "out")

    assert root.name == "repo-main"
    assert (root / "README.md").exists()

    bad_archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_archive, "w") as zf:
        zf.writestr("../escape.md", "bad")

    with pytest.raises(SystemExit):
        extract_archive(bad_archive, tmp_path / "bad-out")


def test_run_ingest_dry_run_skips_embedding_and_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _simple_spec(tmp_path)
    monkeypatch.setattr(common, "get_settings", lambda: _settings(SILICONFLOW_API_KEY=""))
    monkeypatch.setattr(common, "ChromaKnowledgeStore", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("store should not be used")))
    monkeypatch.setattr(common, "SiliconFlowEmbeddingProvider", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("embedding should not be used")))

    run_ingest(spec, ["--dry-run"])


def test_run_ingest_upserts_chunks_and_collection_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _simple_spec(tmp_path)
    fake_store = _FakeRagStore()
    monkeypatch.setattr(common, "get_settings", lambda: _settings(SILICONFLOW_API_KEY="sk-test"))
    monkeypatch.setattr(common, "ChromaKnowledgeStore", lambda *_args, **_kwargs: fake_store)
    monkeypatch.setattr(common, "SiliconFlowEmbeddingProvider", lambda *_args, **_kwargs: _FakeEmbeddingProvider())

    run_ingest(spec, ["--collection", "custom_docs", "--rebuild", "--batch-size", "1"])

    assert fake_store.reset_names == ["custom_docs"]
    assert fake_store.metadata["custom_docs"]["kind"] == "jobagent_rag"
    assert fake_store.metadata["custom_docs"]["source"] == "fixture/source"
    assert fake_store.upserts[0][0] == "custom_docs"
    assert fake_store.upserts[0][1][0].metadata["collection"] == "fixture_docs"


def test_run_ingest_resume_skips_existing_chunks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _simple_spec(tmp_path)
    fake_store = _FakeRagStore()
    fake_provider = _FakeEmbeddingProvider()
    monkeypatch.setattr(common, "get_settings", lambda: _settings(SILICONFLOW_API_KEY="sk-test"))
    monkeypatch.setattr(common, "ChromaKnowledgeStore", lambda *_args, **_kwargs: fake_store)
    monkeypatch.setattr(common, "SiliconFlowEmbeddingProvider", lambda *_args, **_kwargs: fake_provider)

    run_ingest(spec, ["--collection", "custom_docs", "--resume", "--batch-size", "1"])

    existing_ids = {chunk.id for _collection, chunks, _embeddings in fake_store.upserts for chunk in chunks}
    fake_store.upserts.clear()
    fake_store.existing_ids = existing_ids
    fake_provider.calls.clear()

    run_ingest(spec, ["--collection", "custom_docs", "--resume", "--batch-size", "1"])

    assert fake_store.upserts == []
    assert fake_provider.calls == []


def test_run_ingest_progress_outputs_terminal_bar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    spec = _simple_spec(tmp_path)
    fake_store = _FakeRagStore()
    monkeypatch.setattr(common, "get_settings", lambda: _settings(SILICONFLOW_API_KEY="sk-test"))
    monkeypatch.setattr(common, "ChromaKnowledgeStore", lambda *_args, **_kwargs: fake_store)
    monkeypatch.setattr(common, "SiliconFlowEmbeddingProvider", lambda *_args, **_kwargs: _FakeEmbeddingProvider())

    run_ingest(spec, ["--collection", "custom_docs", "--batch-size", "1", "--progress"])

    stderr = capsys.readouterr().err
    assert "fixture/source -> custom_docs" in stderr
    assert "100.00%" in stderr
    assert "embedded=" in stderr
    assert "skipped=0" in stderr


def test_creference_source_spec_exports_main_and_api_url() -> None:
    from app.rag_ingest.creference import CREFERENCE, DEFAULT_RELEASE_API, main

    assert callable(main)
    assert CREFERENCE.collection == "creference"
    assert DEFAULT_RELEASE_API.endswith("/PeterFeicht/cppreference-doc/releases/latest")


def _simple_spec(tmp_path: Path) -> IngestSpec:
    root = tmp_path / "source"
    root.mkdir()

    def prepare(_args: argparse.Namespace, _tmp_dir: Path, _settings_obj) -> PreparedSource:
        return PreparedSource(root=root, source_version="fixture")

    def load(_root: Path, source_version: str) -> list[SourceDocument]:
        return [
            SourceDocument(
                id="doc1",
                title="Fixture",
                text="Fixture title\n" + "content " * 80,
                url="https://example.com/doc",
                path="doc.md",
                metadata={"collection": "fixture_docs", "source_version": source_version},
            )
        ]

    return IngestSpec(
        collection="fixture_docs",
        description="Fixture docs",
        topics=("fixture", "test"),
        source="fixture/source",
        source_type="test",
        source_url="https://example.com/source",
        default_ref="main",
        prepare_source=prepare,
        load_documents=load,
    )


def _settings(**kwargs):
    values = {
        "rag_chunk_chars": 220,
        "rag_chunk_overlap": 20,
        "siliconflow_api_key": "",
        "github_token": "",
        "gh_token": "",
    }
    values.update({key.lower(): value for key, value in kwargs.items()})
    return SimpleNamespace(**values)


class _FakeEmbeddingProvider:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(texts)
        return [[0.1, 0.2, 0.3] for _ in texts]


class _FakeRagStore:
    def __init__(self) -> None:
        self.reset_names: list[str] = []
        self.metadata: dict[str, dict] = {}
        self.upserts: list[tuple[str, list, list]] = []
        self.existing_ids: set[str] = set()

    def reset_collection(self, name: str) -> None:
        self.reset_names.append(name)

    def set_collection_metadata(self, name: str, metadata: dict) -> None:
        self.metadata[name] = metadata

    def existing_chunk_ids(self, collection, ids):
        return {chunk_id for chunk_id in ids if chunk_id in self.existing_ids}

    def upsert_chunks(self, collection, chunks, embeddings, *, batch_size=128):
        self.upserts.append((collection, chunks, embeddings))
        return len(chunks)
