from __future__ import annotations

from typing import Any

from ..backend_store import get_backend_store
from ..config import Settings, get_settings
from .store import ChromaKnowledgeStore


DEFAULT_USER_ID = "default-user"


def list_managed_rag_collections(
    user_id: str = DEFAULT_USER_ID,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> list[dict[str, Any]]:
    settings = settings or get_settings()
    config = get_backend_store().get_rag_collection_config(user_id=user_id)
    knowledge_store = store or ChromaKnowledgeStore(settings)
    collections = knowledge_store.list_collections()
    return [_collection_info(item, config, settings) for item in collections]


def list_enabled_rag_collections(
    user_id: str = DEFAULT_USER_ID,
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
    user_id: str = DEFAULT_USER_ID,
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
    user_id: str = DEFAULT_USER_ID,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> dict[str, Any]:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        raise KeyError(collection_name)

    collections = list_managed_rag_collections(user_id=user_id, settings=settings, store=store)
    known = {item["name"] for item in collections}
    if collection_name not in known:
        raise KeyError(collection_name)

    get_backend_store().set_rag_collection_enabled(
        user_id=user_id,
        collection_name=collection_name,
        enabled=enabled,
    )
    return next(
        item
        for item in list_managed_rag_collections(user_id=user_id, settings=settings, store=store)
        if item["name"] == collection_name
    )


def update_rag_collection_metadata(
    collection_name: str,
    *,
    description: Any = None,
    topics: Any = None,
    user_id: str = DEFAULT_USER_ID,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> dict[str, Any]:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        raise KeyError(collection_name)

    settings = settings or get_settings()
    knowledge_store = store or ChromaKnowledgeStore(settings)
    collections = list_managed_rag_collections(user_id=user_id, settings=settings, store=knowledge_store)
    current = next((item for item in collections if item["name"] == collection_name), None)
    if current is None:
        raise KeyError(collection_name)

    metadata = dict(current.get("metadata") or {})
    if description is not None:
        metadata["description"] = str(description or "").strip()
    if topics is not None:
        metadata["topics"] = ", ".join(_coerce_topics(topics))
    metadata["kind"] = str(metadata.get("kind") or "jobagent_rag")
    knowledge_store.set_collection_metadata(collection_name, metadata)
    return next(
        item
        for item in list_managed_rag_collections(user_id=user_id, settings=settings, store=knowledge_store)
        if item["name"] == collection_name
    )


def delete_rag_collection(
    collection_name: str,
    user_id: str = DEFAULT_USER_ID,
    *,
    settings: Settings | None = None,
    store: ChromaKnowledgeStore | None = None,
) -> dict[str, Any]:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        raise KeyError(collection_name)

    knowledge_store = store or ChromaKnowledgeStore(settings or get_settings())
    collections = list_managed_rag_collections(user_id=user_id, settings=settings, store=knowledge_store)
    known = {item["name"] for item in collections}
    if collection_name not in known:
        raise KeyError(collection_name)

    knowledge_store.reset_collection(collection_name)
    get_backend_store().delete_rag_collection_config(
        user_id=user_id,
        collection_name=collection_name,
    )
    return {"name": collection_name, "deleted": True}


def is_rag_collection_enabled(collection_name: str, user_id: str = DEFAULT_USER_ID) -> bool:
    collection_name = str(collection_name or "").strip()
    if not collection_name:
        return True
    config = get_backend_store().get_rag_collection_config(user_id=user_id)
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
