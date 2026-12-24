from __future__ import annotations

from ...workflows.interview import iter_interview_start_events
from ._workflow_helpers import run_workflow_to_dict


def iter_interview_start_events_as_dict(request_like) -> dict:
    return run_workflow_to_dict(iter_interview_start_events(request_like), "Interview start")
