"""Shared result contract between stage executors and the chat orchestrator."""

from dataclasses import dataclass, field
from typing import Any, Literal

from ..models import ChatResponse


@dataclass
class StageResult:
    status: Literal["success", "failed", "waiting_confirmation", "skipped"]
    response: ChatResponse | None = None
    calls: list[dict[str, Any]] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)

    @property
    def stops_plan(self) -> bool:
        return self.status in {"failed", "waiting_confirmation"}

    @classmethod
    def workflow(cls, tool: str, response: ChatResponse | None, calls: list[dict]) -> "StageResult":
        if response and any(
            a.action_type.startswith("confirm_tool:")
            or (tool == "start_interview" and a.action_type == "start_interview")
            for a in response.actions
        ):
            return cls("waiting_confirmation", response, calls)
        artifact = {"match_jobs": "match", "generate_resume": "resume", "start_interview": "interview"}.get(tool)
        if artifact and response and getattr(response, artifact) is not None:
            return cls("success", response, calls)
        return cls("failed", response, calls)

    @classmethod
    def tools(cls, calls: list[dict], sources: list[dict] | None = None) -> "StageResult":
        if not calls and not sources:
            return cls("skipped")
        success = sources or any(c.get("success") for c in calls)
        return cls("success" if success else "failed", calls=calls, sources=sources or [])
