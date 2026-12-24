import json
from typing import Any


def _dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True)
    return value


def encode_stream_event(event: str, **payload: Any) -> str:
    normalized = {key: _dump(value) for key, value in payload.items()}
    return json.dumps({"event": event, **normalized}, ensure_ascii=False) + "\n"


def trace_event(trace_step: Any) -> str:
    return encode_stream_event("trace", traceStep=trace_step)


def result_event(result: Any) -> str:
    return encode_stream_event("result", result=result)


def delta_event(delta: str) -> str:
    return encode_stream_event("delta", delta=delta)


def error_event(message: str) -> str:
    return encode_stream_event("error", message=message)
