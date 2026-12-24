"""Merge public actions and citations across completed stages."""

from typing import Any


_TASK_KIND_TO_ALLOWED_ACTIONS: dict[str, set[str]] = {
    "job_match": {"match_jobs"},
    "resume_optimize": {"generate_resume"},
    "interview_start": {"start_interview"},
}

_HANDOFF_ACTION_PREFIX = "handoff_"

_ALWAYS_ALLOWED_ACTIONS: frozenset[str] = frozenset()


def _action_type(action: Any) -> str:
    return str(
        getattr(action, "action_type", None)
        or getattr(action, "actionType", None)
        or ""
    )


def _filter_actions_for_plan(actions: list[Any], planned_kinds: set[str]) -> list[Any]:
    allowed: set[str] = set(_ALWAYS_ALLOWED_ACTIONS)
    for kind in planned_kinds:
        allowed.update(_TASK_KIND_TO_ALLOWED_ACTIONS.get(kind, set()))
    return [
        a for a in actions
        if _action_type(a) in allowed
        or _action_type(a).startswith(_HANDOFF_ACTION_PREFIX)
        or (_action_type(a).startswith("confirm_tool:") and getattr(a, "confirmation_id", None))
    ]


def _merge_actions(*action_lists: list[Any] | None) -> list[Any]:
    merged: list[Any] = []
    seen: set[tuple[str, str]] = set()
    for actions in action_lists:
        if not actions:
            continue
        for action in actions:
            action_type = _action_type(action)
            description = str(getattr(action, "description", "") or "")
            key = (action_type, description)
            if key in seen:
                continue
            seen.add(key)
            merged.append(action)
    return merged


def _merge_sources(*source_lists: list[dict] | None) -> list[dict] | None:
    """Merge and deduplicate sources from multiple lists.

    Deduplication rules:
    - URL-based sources are keyed by URL alone (same URL = same source).
    - Knowledge sources are keyed by (kind, collection, documentId, chunkId, title, section).

    Limits:
    - web/webpage sources: max 5
    - knowledge/interview_* sources: max 5
    - total sources: max 8
    """
    candidates: list[dict] = []
    seen: set[tuple] = set()
    for src_list in source_lists:
        if not src_list:
            continue
        for src in src_list:
            if not isinstance(src, dict):
                continue
            kind = str(src.get("kind", "") or "")
            url = str(src.get("url", "") or "")
            if url:
                key = ("url", url)
            else:
                coll = str(src.get("collection", "") or "")
                doc_id = str(src.get("documentId", "") or "")
                chunk = str(src.get("chunkId", "") or "")
                title = str(src.get("title", "") or "")[:80]
                section = str(src.get("section", "") or "")
                key = (kind, coll, doc_id, chunk, title, section)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(dict(src))

    # Apply caps: web/webpage ≤5, knowledge ≤5, total ≤8
    web_count = 0
    knowledge_count = 0
    merged: list[dict] = []
    for src in candidates:
        kind = str(src.get("kind") or "").strip()
        is_web = kind in {"web", "webpage"}
        if is_web and web_count >= 5:
            continue
        if not is_web and knowledge_count >= 5:
            continue
        if len(merged) >= 8:
            break
        if is_web:
            web_count += 1
        else:
            knowledge_count += 1
        src["id"] = len(merged) + 1
        merged.append(src)

    return merged if merged else None
