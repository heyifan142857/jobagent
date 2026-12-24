from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


Metadata = dict[str, str | int | float | bool]


@dataclass(frozen=True)
class SourceDocument:
    id: str
    title: str
    text: str
    url: str = ""
    path: str = ""
    metadata: Metadata = field(default_factory=dict)


@dataclass(frozen=True)
class TextChunk:
    id: str
    document_id: str
    text: str
    title: str
    section: str
    url: str
    path: str
    line_start: int
    line_end: int
    metadata: Metadata = field(default_factory=dict)


@dataclass(frozen=True)
class KnowledgeHit:
    id: str
    document_id: str
    title: str
    section: str
    text: str
    url: str
    score: float
    collection: str = ""
    metadata: Metadata = field(default_factory=dict)


class EmbeddingProvider(Protocol):
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        ...

    def embed_query(self, text: str) -> list[float]:
        ...
