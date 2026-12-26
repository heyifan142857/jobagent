import re
from typing import Any

from fastapi import BackgroundTasks, Body, Depends, HTTPException, Request

from ..auth.deps import get_current_user
from ..auth.security import CurrentUser
from ..backend_store import get_backend_store
from ..config import get_settings
from .api_common import _truthy


def list_rag_collections() -> dict[str, Any]:
    from ..rag.management import list_managed_rag_collections

    return {"collections": list_managed_rag_collections()}


def update_rag_collection(
    collection_name: str,
    payload: dict[str, Any] = Body(...),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    from ..rag.management import (
        is_public_collection,
        set_rag_collection_enabled,
        update_rag_collection_metadata,
    )

    if not any(key in payload for key in ("enabled", "description", "topics")):
        raise HTTPException(status_code=400, detail="enabled, description, or topics is required")
    role = user.role if isinstance(user, CurrentUser) else "user"
    uid = user.id if isinstance(user, CurrentUser) else None
    settings = get_settings()
    try:
        collection = None
        if "description" in payload or "topics" in payload:
            if is_public_collection(collection_name, settings) and role != "admin":
                raise HTTPException(status_code=403, detail="公共知识库元数据仅管理员可修改")
            collection = update_rag_collection_metadata(
                collection_name,
                description=payload.get("description") if "description" in payload else None,
                topics=payload.get("topics") if "topics" in payload else None,
                user_id=uid,
            )
        if "enabled" in payload:
            collection = set_rag_collection_enabled(collection_name, bool(payload["enabled"]), user_id=uid)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown RAG collection: {collection_name}") from None
    if collection is None:
        raise HTTPException(status_code=400, detail="No collection update was applied")
    return {"collection": collection}


def delete_rag_collection_route(
    collection_name: str,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    from ..rag.management import delete_rag_collection, is_public_collection

    role = user.role if isinstance(user, CurrentUser) else "user"
    uid = user.id if isinstance(user, CurrentUser) else None
    if is_public_collection(collection_name, get_settings()) and role != "admin":
        raise HTTPException(status_code=403, detail="公共知识库仅管理员可删除")
    try:
        result = delete_rag_collection(collection_name, user_id=uid)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"Unknown RAG collection: {collection_name}") from None
    return {"collection": result}


def list_rag_imports(limit: int = 10) -> dict[str, Any]:
    return {"tasks": get_backend_store().list_rag_import_tasks(limit=limit)}


def get_rag_import(task_id: str) -> dict[str, Any]:
    task = get_backend_store().get_rag_import_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"Unknown RAG import task: {task_id}")
    return {"task": task}


async def create_rag_import(
    request: Request,
    background_tasks: BackgroundTasks,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    from ..rag.imports import (
        MAX_IMPORT_FILE_BYTES,
        ImportFile,
        create_rag_import_task,
        normalize_topics,
        run_rag_import_task,
        validate_collection_name,
    )

    content_type = request.headers.get("content-type", "").lower()
    description = ""
    rebuild = False
    topics: list[str] = []
    files: list[ImportFile] = []
    urls: list[str] = []

    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        try:
            collection_name = validate_collection_name(
                str(form.get("collectionName") or form.get("collection_name") or "")
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        description = str(form.get("description") or "")
        topics = normalize_topics(form.get("topics"))
        rebuild = _truthy(form.get("rebuild"))
        raw_files = [*form.getlist("files"), *form.getlist("file"), *form.getlist("documents")]
        for raw_file in raw_files:
            if not hasattr(raw_file, "read"):
                continue
            data = await raw_file.read()
            filename = str(getattr(raw_file, "filename", "") or "document")
            if len(data) > MAX_IMPORT_FILE_BYTES:
                raise HTTPException(status_code=400, detail=f"{filename} exceeds the 20MB file size limit.")
            files.append(
                ImportFile(
                    filename=filename,
                    content_type=str(getattr(raw_file, "content_type", "") or ""),
                    data=data,
                )
            )
        if not files:
            raise HTTPException(status_code=400, detail="At least one PDF, DOCX, or MD file is required.")
        source_type = "upload"
        total_items = len(files)
    else:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="JSON body is required.")
        try:
            collection_name = validate_collection_name(
                str(payload.get("collectionName") or payload.get("collection_name") or "")
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        description = str(payload.get("description") or "")
        topics = normalize_topics(payload.get("topics"))
        rebuild = _truthy(payload.get("rebuild"))
        raw_urls = payload.get("urls") or payload.get("url") or []
        if isinstance(raw_urls, str):
            urls = [item.strip() for item in re.split(r"[\n,，]+", raw_urls) if item.strip()]
        elif isinstance(raw_urls, list):
            urls = [str(item).strip() for item in raw_urls if str(item).strip()]
        if not urls:
            raise HTTPException(status_code=400, detail="At least one URL is required.")
        source_type = "url"
        total_items = len(urls)

    from ..rag.management import is_public_collection, physical_collection_name

    role = user.role if isinstance(user, CurrentUser) else "user"
    uid = user.id if isinstance(user, CurrentUser) else None
    settings = get_settings()
    if is_public_collection(collection_name, settings) and role != "admin":
        raise HTTPException(status_code=403, detail="公共知识库仅管理员可导入或重建")

    physical_name = physical_collection_name(collection_name, user_id=uid, settings=settings)
    try:
        task = create_rag_import_task(
            collection_name=collection_name,
            source_type=source_type,
            total_items=total_items,
            user_id=uid,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    background_tasks.add_task(
        run_rag_import_task,
        task_id=task["taskId"],
        collection_name=physical_name,
        source_type=source_type,
        files=files,
        urls=urls,
        description=description,
        topics=topics,
        rebuild=rebuild,
        user_id=uid,
        logical_collection_name=collection_name,
    )
    return {"task": task}
