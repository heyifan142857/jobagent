from collections.abc import Iterator

from ...models import ResumeRequest, ResumeResponse, TraceStep
from .draft import _iter_draft_events
from .finalize import _iter_finalize_events


def iter_resume_events(
    request: ResumeRequest,
) -> Iterator[tuple[str, TraceStep | ResumeResponse]]:
    """Resume optimization workflow with two-phase support.

    phase="draft" (default):
        Return needs_input after the base preview if evidence is missing.
        Otherwise prepare a review session or complete the delivery checks.

    phase="finalize":
        Loads draft state by reviewSessionId, applies user review decisions,
        rebuilds optimized resume, re-runs fact/typo checks, and returns
        status="completed" with the final optimizedResume.
    """
    if request.phase == "finalize":
        yield from _iter_finalize_events(request)
    else:
        yield from _iter_draft_events(request)


def run_resume(request: ResumeRequest) -> ResumeResponse:
    final_result: ResumeResponse | None = None
    for event, payload in iter_resume_events(request):
        if event == "result":
            final_result = payload

    if final_result is None:
        raise ValueError("Resume workflow did not produce a result")

    return final_result
