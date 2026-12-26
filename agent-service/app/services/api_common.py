import logging
from typing import Any

from fastapi.responses import StreamingResponse

from ..backend_store import get_backend_store
from ..models import CandidateProfile
from ..rate_limit import create_limiter
from ..streaming import delta_event, error_event, result_event, trace_event

logger = logging.getLogger(__name__)


def _build_profile_summary(profile: dict | None) -> str:
    if not profile:
        return "name=同学"
    parts: list[str] = []
    basic_info = profile.get("basicInfo") or {}
    career_goals = profile.get("careerGoals") or {}
    if basic_info.get("name"):
        parts.append(f"name={basic_info['name']}")
    if career_goals.get("targetRoles"):
        parts.append("target roles: " + ", ".join(map(str, career_goals.get("targetRoles", [])[:5])))
    if profile.get("skills"):
        parts.append("skills: " + ", ".join(map(str, profile.get("skills", [])[:8])))
    if profile.get("memorySummary"):
        parts.append(str(profile.get("memorySummary"))[:240])
    return " | ".join(parts) if parts else "name=同学"


def _profile_memory_trace(
    stage: str, summary: str, payload: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    return [
        {
            "step": stage,
            "status": "completed",
            "summary": summary,
            "toolCalls": [],
            "warnings": [],
            **({"payload": payload} if payload is not None else {}),
        }
    ]


_api_limiter = create_limiter()


def __getattr__(name: str):
    # Compatibility for existing imports. Route modules import the handlers here.
    if name == "router":
        from ..api.router import router

        return router
    raise AttributeError(name)


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "y", "on"}


def _dump(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(by_alias=True)
    return value


def _trace_list(trace: list[Any]) -> list[dict[str, Any]]:
    return [_dump(item) for item in trace or []]


def _optional_int(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _candidate_from_payload(payload: dict[str, Any]) -> CandidateProfile:
    from ..target_role_normalize import normalize_target_role

    data = dict(payload)
    tr = data.get("targetRole") if "targetRole" in data else data.get("target_role")
    if isinstance(tr, str):
        data["targetRole"] = normalize_target_role(tr)
    return CandidateProfile.model_validate(data)


def _stream(iterator, mapper):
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
            yield error_event(str(exc))

    return StreamingResponse(generate(), media_type="application/x-ndjson")


def _profile_trace(
    store, stage: str, summary: str, payload: dict[str, Any] | None = None
) -> list[dict[str, Any]]:
    return store.profile_memory_trace(stage, summary, payload)


def _load_or_create_agent_context(session_id: int | None, *, create_if_missing: bool = True):
    from ..services.context_factory import ContextFactory

    return ContextFactory(get_backend_store()).load_or_create(session_id, create_if_missing=create_if_missing)
