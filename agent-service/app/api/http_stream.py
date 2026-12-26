import logging
from typing import Any, Callable, Iterator

from fastapi.responses import StreamingResponse

from ..logging_config import public_error_message
from ..streaming import delta_event, error_event, result_event, trace_event

logger = logging.getLogger(__name__)


def single_result_stream(payload: dict[str, Any]) -> StreamingResponse:
    def generate():
        yield result_event(payload)

    return StreamingResponse(generate(), media_type="application/x-ndjson")


def stream(iterator: Iterator[tuple[str, Any]], mapper: Callable[[Any], Any]) -> StreamingResponse:
    def generate():
        try:
            for event, payload in iterator:
                if event == "trace":
                    yield trace_event(payload)
                elif event == "delta":
                    yield delta_event(str(payload))
                elif event == "result":
                    yield result_event(mapper(payload))
        except Exception as exc:  # pragma: no cover - defensive API boundary
            logger.exception("api.stream.error message=%s", exc)
            yield error_event(public_error_message(exc))

    return StreamingResponse(generate(), media_type="application/x-ndjson")
