from __future__ import annotations

import re
from typing import Any

from ..backend_store import get_backend_store
from ..config import Settings, get_settings
from .store import ChromaKnowledgeStore


DEFAULT_USER_ID = "default-user"
_PRIVATE_PREFIX = re.compile(r"^u_[0-9a-f]{32}__")


def owner_scope(user_id: str | None = None) -> str:
    from ..db import request_user_id_var, require_owner

    owner = str(user_id) if user_id is not None else (request_user_id_var.get() or DEFAULT_USER_ID)
    require_owner(owner)
    return owner


def owner_token(owner: str) -> str:
    import hashlib
    import uuid

    try:
        u = uuid.UUID(str(owner))
        return u.hex
    except ValueError:
        return hashlib.sha256(str(owner).encode("utf-8")).hexdigest()[:32]


def is_public_collection(name: str, settings: Settings) -> bool:
    return str(name or "").strip() == settings.rag_default_collection


def physical_collection_name(logical_name: str, user_id: str | None = None, *, settings: Settings | None = None) -> str:
    settings = settings or get_settings()
    owner = owner_scope(user_id)
    logical_name = str(logical_name or "").strip()
    if owner == DEFAULT_USER_ID and _PRIVATE_PREFIX.match(logical_name):
        raise PermissionError("Reserved private collection namespace")
    if is_public_collection(logical_name, settings) or owner == DEFAULT_USER_ID:
        return logical_name
    return f"u_{owner_token(owner)}__{logical_name}"


def _visible_physical_names(owner: str, settings: Settings) -> tuple[str, str]:
    prefix = f"u_{owner_token(owner)}__" if owner != DEFAULT_USER_ID else ""
    return prefix, settings.rag_default_collection


def list_managed_rag_collections(
    user_id: str | None = None,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> list[dict[str, Any]]:
    settings = settings or get_settings()
    owner = owner_scope(user_id)
    config = get_backend_store().get_rag_collection_config(user_id=owner)
    knowledge_store = store or ChromaKnowledgeStore(settings)
    collections = knowledge_store.list_collections()
    if owner == DEFAULT_USER_ID:
        return [
            _collection_info(item, config, settings) for item in collections
            if not _PRIVATE_PREFIX.match(str(item.get("name") or ""))
        ]
    prefix = f"u_{owner_token(owner)}__"
    out: list[dict[str, Any]] = []
    for item in collections:
        physical = str(item.get("name") or "")
        if physical == settings.rag_default_collection:
            visible = dict(item)
        elif physical.startswith(prefix):
            visible = {**item, "name": physical[len(prefix):]}
        else:
            continue
        out.append(_collection_info(visible, config, settings))
    return sorted(out, key=lambda entry: str(entry["name"]))


def list_enabled_rag_collections(
    user_id: str | None = None,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> list[dict[str, Any]]:
    return [
        item
        for item in list_managed_rag_collections(user_id=user_id, settings=settings, store=store)
        if item.get("enabled") is True
    ]


def enabled_rag_catalog_text(
    user_id: str | None = None,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> str:
    """Return a compact prompt-ready catalog of enabled RAG collections."""
    try:
        collections = list_enabled_rag_collections(user_id=user_id, settings=settings, store=store)
    except Exception:
        return ""
    if not collections:
        return ""
    lines = ["当前启用知识库目录："]
    for item in collections:
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        details: list[str] = []
        description = str(item.get("description") or "").strip()
        if description:
            details.append(description)
        topics = item.get("topics")
        if isinstance(topics, list) and topics:
            details.append("主题：" + "、".join(str(topic) for topic in topics[:8] if str(topic).strip()))
        source = str(item.get("source") or "").strip()
        if source:
            details.append(f"来源：{source}")
        suffix = "；".join(part for part in details if part)
        lines.append(f"- {name}" + (f"：{suffix}" if suffix else ""))
    return "\n".join(lines)


def set_rag_collection_enabled(
    collection_name: str,
    enabled: bool,
    user_id: str | None = None,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> dict[str, Any]:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        raise KeyError(collection_name)
    owner = owner_scope(user_id)

    collections = list_managed_rag_collections(user_id=owner, settings=settings, store=store)
    known = {item["name"] for item in collections}
    if collection_name not in known:
        raise KeyError(collection_name)

    get_backend_store().set_rag_collection_enabled(
        user_id=owner,
        collection_name=collection_name,
        enabled=enabled,
    )
    return next(
        item
        for item in list_managed_rag_collections(user_id=owner, settings=settings, store=store)
        if item["name"] == collection_name
    )


def update_rag_collection_metadata(
    collection_name: str,
    *,
    description: Any = None,
    topics: Any = None,
    user_id: str | None = None,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> dict[str, Any]:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        raise KeyError(collection_name)
    owner = owner_scope(user_id)

    settings = settings or get_settings()
    knowledge_store = store or ChromaKnowledgeStore(settings)
    collections = list_managed_rag_collections(user_id=owner, settings=settings, store=knowledge_store)
    current = next((item for item in collections if item["name"] == collection_name), None)
    if current is None:
        raise KeyError(collection_name)

    metadata = dict(current.get("metadata") or {})
    if description is not None:
        metadata["description"] = str(description or "").strip()
    if topics is not None:
        metadata["topics"] = ", ".join(_coerce_topics(topics))
    metadata["kind"] = str(metadata.get("kind") or "jobagent_rag")
    physical = physical_collection_name(collection_name, user_id=owner, settings=settings)
    knowledge_store.set_collection_metadata(physical, metadata)
    return next(
        item
        for item in list_managed_rag_collections(user_id=user_id, settings=settings, store=knowledge_store)
        if item["name"] == collection_name
    )


def delete_rag_collection(
    collection_name: str,
    user_id: str | None = None,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> dict[str, Any]:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        raise KeyError(collection_name)
    owner = owner_scope(user_id)
    settings = settings or get_settings()

    knowledge_store = store or ChromaKnowledgeStore(settings)
    collections = list_managed_rag_collections(user_id=owner, settings=settings, store=knowledge_store)
    known = {item["name"] for item in collections}
    if collection_name not in known:
        raise KeyError(collection_name)

    physical = physical_collection_name(collection_name, user_id=owner, settings=settings)
    knowledge_store.reset_collection(physical)
    get_backend_store().delete_rag_collection_config(
        user_id=owner,
        collection_name=collection_name,
    )
    return {"name": collection_name, "deleted": True}


def is_rag_collection_enabled(collection_name: str, user_id: str | None = None) -> bool:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        return True
    owner = owner_scope(user_id)
    config = get_backend_store().get_rag_collection_config(user_id=owner)
    return config.get(collection_name, True)


def _collection_info(
    item: dict[str, Any],
    config: dict[str, bool],
    settings: Settings,
) -> dict[str, Any]:
    name = str(item.get("name") or "")
    metadata = dict(item.get("metadata") or {})
    description = str(metadata.get("description") or "").strip()
    source = str(metadata.get("source") or "").strip()
    kind = str(metadata.get("kind") or "").strip()
    topics = _coerce_topics(metadata.get("topics"))
    return {
        "name": name,
        "enabled": config.get(name, True),
        "isDefault": name == settings.rag_default_collection,
        "documentCount": int(item.get("documentCount") or 0),
        "description": description,
        "topics": topics,
        "source": source,
        "kind": kind,
        "metadata": metadata,
    }


def _coerce_topics(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if not text:
        return []
    separators = (",", "，", ";", "；", "|", "、")
    topics = [text]
    for sep in separators:
        if sep in text:
            topics = text.split(sep)
            break
    return [topic.strip() for topic in topics if topic.strip()]
