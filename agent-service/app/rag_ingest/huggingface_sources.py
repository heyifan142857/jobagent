from __future__ import annotations

import argparse
import csv
import hashlib
import re
from pathlib import Path

from ..config import Settings
from ..rag.types import SourceDocument
from .github_sources import download_url


DATASET_URL = "https://huggingface.co/datasets/juasdexter/interview_questions/resolve/main/interview_questions.csv"


def prepare_interview_questions_source(args: argparse.Namespace, tmp_dir: Path, _settings: Settings) -> Path:
    if args.input:
        path = Path(str(args.input)).expanduser().resolve()
        if not path.exists():
            raise SystemExit(f"Input path not found: {path}")
        return path
    url = str(args.archive_url or DATASET_URL)
    return download_url(url, tmp_dir / "interview_questions.csv")


def load_interview_question_documents(path: Path, source_version: str = "") -> list[SourceDocument]:
    source = Path(path).resolve()
    if source.is_dir():
        source = source / "interview_questions.csv"
    if not source.exists():
        raise SystemExit(f"Dataset file not found: {source}")

    documents: list[SourceDocument] = []
    with source.open("r", encoding="utf-8", errors="ignore", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            question = str(row.get("question") or "").strip()
            answer = str(row.get("answer") or "").strip()
            if not question or not answer:
                continue
            qid = str(row.get("qid") or "").strip()
            language = str(row.get("language") or "").strip()
            level = str(row.get("level") or "").strip()
            title = " ".join(part for part in (f"[{language}]" if language else "", f"[{level}]" if level else "", question) if part)
            url = f"https://huggingface.co/datasets/juasdexter/interview_questions/viewer/default/train?row={qid}" if qid else DATASET_URL
            text = "\n".join(
                part
                for part in (
                    f"Language: {language}" if language else "",
                    f"Level: {level}" if level else "",
                    f"Question: {question}",
                    f"Answer: {answer}",
                )
                if part
            )
            documents.append(
                SourceDocument(
                    id=_stable_doc_id(qid or question, text),
                    title=title[:200],
                    text=text,
                    url=url,
                    path=f"interview_questions.csv#{qid}" if qid else "interview_questions.csv",
                    metadata={
                        "collection": "interview_questions",
                        "source": "juasdexter/interview_questions",
                        "source_type": "huggingface_dataset",
                        "source_version": source_version,
                        "qid": qid,
                        "language": language,
                        "level": level,
                        "url": url,
                    },
                )
            )
    return documents


def _stable_doc_id(key: str, text: str) -> str:
    digest = hashlib.sha256(f"{key}\n{text}".encode("utf-8")).hexdigest()[:16]
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(key or "row")).strip("_")[:80]
    return f"interview_questions:{slug}:{digest}"

