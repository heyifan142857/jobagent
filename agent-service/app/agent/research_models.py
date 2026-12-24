"""Research data models -- shared dataclasses for research results."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ResearchEvidence:
    kind: str
    title: str
    summary: str
    source: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResearchResult:
    goal: str
    summary: str = ""
    evidence: list[ResearchEvidence] = field(default_factory=list)
    selected_job: dict[str, Any] | None = None
    selected_jd: dict[str, Any] | None = None
    sources: list[dict[str, Any]] = field(default_factory=list)
