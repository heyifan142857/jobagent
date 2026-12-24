"""Session-level resume binding modes and context helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ...agent.context import AgentContext

RESUME_BINDING_KEY = "resumeBindingMode"
RESUME_BINDING_MODES = frozenset({"auto", "manual", "none"})


def get_resume_binding_mode(context: dict[str, Any] | None) -> str:
    if not isinstance(context, dict):
        return "auto"
    wm = context.get("working_memory")
    raw = wm.get(RESUME_BINDING_KEY) if isinstance(wm, dict) else None
    if raw in RESUME_BINDING_MODES:
        return str(raw)
    artifacts = context.get("artifacts")
    has_resume_artifact = isinstance(artifacts, list) and any(
        isinstance(item, dict) and item.get("kind") == "resume" for item in artifacts
    )
    if context.get("active_resume_asset_id") is not None or str(context.get("resume_text") or "").strip() or has_resume_artifact:
        return "manual"
    return "auto"


def clear_context_resume(context: AgentContext) -> None:
    context.resume_text = None
    context.active_resume_asset_id = None
    context.artifacts = [
        artifact for artifact in (context.artifacts or []) if not (isinstance(artifact, dict) and artifact.get("kind") == "resume")
    ]
    context.active_artifacts.pop("resume", None)
    wm = context.working_memory or {}
    wm.pop("activeResumeAssetId", None)
    wm.pop("activeResumeFileName", None)
    if wm.get("currentTask") == "resume_ready":
        wm.pop("currentTask", None)
    context.working_memory = wm


def apply_asset_to_context(context: AgentContext, asset_row: dict[str, Any], *, mode: str) -> None:
    from .snapshot import ActiveResumeSnapshot, apply_active_resume_to_context

    snapshot = ActiveResumeSnapshot.from_asset_row(asset_row)
    if snapshot is None:
        raise ValueError("该简历内容为空或不可用")
    clear_context_resume(context)
    apply_active_resume_to_context(context, snapshot)
    title = asset_row.get("title") or snapshot.file_name
    if title and context.artifacts:
        for artifact in reversed(context.artifacts):
            if artifact.get("kind") == "resume":
                artifact["title"] = title
                metadata = dict(artifact.get("metadata") or {})
                metadata["resumeAssetId"] = snapshot.asset_id
                artifact["metadata"] = metadata
                break
    context.working_memory[RESUME_BINDING_KEY] = mode
