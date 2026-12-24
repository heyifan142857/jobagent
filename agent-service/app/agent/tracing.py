from __future__ import annotations

from app.models import TraceStep


def running_step(step: str, summary: str, *, tool_calls: list[str] | None = None, metadata: dict | None = None) -> TraceStep:
    return TraceStep(
        step=step,
        status="running",
        summary=summary,
        toolCalls=tool_calls or [],
        warnings=[],
        metadata=metadata or {},
    )


def completed_step(step: str, summary: str, *, tool_calls: list[str] | None = None, warnings: list[str] | None = None, metadata: dict | None = None) -> TraceStep:
    return TraceStep(
        step=step,
        status="completed",
        summary=summary,
        toolCalls=tool_calls or [],
        warnings=warnings or [],
        metadata=metadata or {},
    )


def fallback_step(step: str, summary: str, *, tool_calls: list[str] | None = None, warnings: list[str] | None = None, metadata: dict | None = None) -> TraceStep:
    return TraceStep(
        step=step,
        status="fallback",
        summary=summary,
        toolCalls=tool_calls or [],
        warnings=warnings or [],
        metadata=metadata or {},
    )
