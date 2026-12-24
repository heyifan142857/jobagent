"""Shared helper for extracting the final result from a workflow event iterator."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


def run_workflow_to_dict(
    event_iterator: Iterator[tuple[str, Any]],
    error_label: str = "Workflow",
) -> dict:
    """Consume *event_iterator*, return the final 'result' payload as a dict.

    Raises :class:`ValueError` if no ``"result"`` event is produced.
    """
    final_result = None
    for event, payload in event_iterator:
        if event == "result":
            final_result = payload
    if final_result is None:
        raise ValueError(f"{error_label} did not produce a result")
    return final_result.model_dump(by_alias=True)
