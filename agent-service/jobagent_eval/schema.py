"""Versioned, declarative cases. Assertions never enter the chat request."""

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "eval/public"
SUITES = ["intent", "tool", "planning", "memory", "retrieval", "generation", "e2e"]


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    version: int = Field(ge=1)
    family: str = Field(min_length=1)
    source: str
    split: Literal["dev", "calibration", "test"]
    review: Literal["candidate", "ai_reviewed", "approved"]
    suite: str
    turns: list[str] = Field(min_length=1)
    role: str = ""
    resume: str = ""
    expect: dict
    rubric: str = ""
    disabled: list[str] = Field(default_factory=list)
    fresh_last: bool = False

    @model_validator(mode="after")
    def check(self):
        keys = {
            "allow_search",
            "clock",
            "intent",
            "tools",
            "arg",
            "forbid",
            "stages",
            "target",
            "preserve",
            "docs",
            "recall_first",
            "contains",
            "action",
            "match",
            "resume",
            "reset",
            "forbid_text",
        }
        if self.suite not in SUITES or not self.expect or self.expect.keys() - keys:
            raise ValueError(f"{self.id}: invalid suite/assertion")
        required = {
            "intent": "intent",
            "retrieval": "docs",
            "tool": "tools",
            "planning": "stages",
            "memory": "preserve",
        }
        if (
            self.suite in required
            and required[self.suite] not in self.expect
            and not (
                self.suite == "tool"
                and ("clock" in self.expect or "forbid" in self.expect)
            )
        ):
            raise ValueError(self.id)
        if self.suite == "generation" and not self.rubric:
            raise ValueError("missing rubric")
        for k, v in self.expect.items():
            if k in ("tools", "forbid", "stages", "forbid_text", "docs"):
                if not isinstance(v, list) or not all(
                    isinstance(x, str) and x for x in v
                ):
                    raise ValueError("expected a list of names")
            elif k in (
                "allow_search",
                "recall_first",
                "action",
                "match",
                "resume",
                "reset",
                "preserve",
            ):
                if type(v) != bool:
                    raise ValueError("expected boolean")
            elif not isinstance(v, str) or not v:
                raise ValueError("expected nonempty text")
        if "clock" in self.expect and self.expect["clock"] not in (
            "date",
            "weekday",
            "time",
        ):
            raise ValueError("unknown clock assertion")
        if self.fresh_last and len(self.turns) < 2:
            raise ValueError("missing prior turn")
        if any(not t for t in self.turns):
            raise ValueError("empty turn")
        return self


def load(path=DATA / "cases.jsonl"):
    cases = [
        Case.model_validate_json(line)
        for line in path.read_text(encoding="utf8").splitlines()
        if line.strip()
    ]
    seen, families, questions = set(), {}, set()
    docs = json.loads((DATA / "corpus.json").read_text(encoding="utf8"))
    for c in cases:
        key = (tuple(c.turns), c.role, c.resume)
        if (
            c.id in seen
            or key in questions
            or families.setdefault(c.family, c.split) != c.split
            or set(c.expect.get("docs", [])) - docs.keys()
        ):
            raise ValueError(f"duplicate, split leak or missing document: {c.id}")
        seen.add(c.id)
        questions.add(key)
    return cases
