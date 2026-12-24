from __future__ import annotations

from ...workflows.resume import iter_resume_events
from ._workflow_helpers import run_workflow_to_dict


def iter_resume_events_as_dict(request_like) -> dict:
    return run_workflow_to_dict(iter_resume_events(request_like), "Resume workflow")
