from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from ...models import InterviewRequest, InterviewResponse, TraceStep


DEFAULT_INTERVIEW_ROUNDS = 7


def interview_target_rounds_from_plan_summary(plan_summary: str | None, default: int = DEFAULT_INTERVIEW_ROUNDS) -> int:
    if not plan_summary:
        return default
    match = re.search(r"共\s*(\d+)\s*轮", plan_summary)
    if not match:
        return default
    try:
        return max(1, min(20, int(match.group(1))))
    except ValueError:
        return default


def reply_target_rounds(request: InterviewRequest) -> int:
    if request.rounds is not None and request.rounds > 0:
        return max(1, min(20, request.rounds))
    base = (request.base_plan_summary or "").strip()
    if base:
        return interview_target_rounds_from_plan_summary(base)
    return DEFAULT_INTERVIEW_ROUNDS


def iter_interview_start_events_with_agent(
    request: InterviewRequest,
    agent: Any,
) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
    yield from agent.iter_start_events(request)


def iter_interview_reply_events_with_agent(
    request: InterviewRequest,
    agent: Any,
) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
    yield from agent.iter_reply_events(request)

