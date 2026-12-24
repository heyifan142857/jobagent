from fastapi import APIRouter

from ... import backend_api as handlers

router = APIRouter()

router.get("/runtime")(handlers.runtime_status)
router.get("/tools/agent")(handlers.list_agent_tools)
router.patch("/tools/agent/{tool_name}")(handlers.update_agent_tool)
router.get("/memory/config")(handlers.get_memory_config)
router.patch("/memory/config")(handlers.update_memory_config)
router.get("/rag/collections")(handlers.list_rag_collections)
router.patch("/rag/collections/{collection_name}")(handlers.update_rag_collection)
router.delete("/rag/collections/{collection_name}")(handlers.delete_rag_collection_route)
router.get("/rag/imports")(handlers.list_rag_imports)
router.get("/rag/imports/{task_id}")(handlers.get_rag_import)
router.post("/rag/imports", status_code=202)(handlers.create_rag_import)
router.get("/memory/pending")(handlers.list_pending_memory_updates)
router.post("/memory/pending/accept-all")(handlers.accept_all_pending_memory_updates)
router.post("/memory/pending/{update_id}/accept")(handlers.accept_pending_memory_update)
router.post("/memory/pending/{update_id}/reject")(handlers.reject_pending_memory_update)
router.get("/memory/pending/{update_id}")(handlers.get_pending_memory_update)
router.get("/memory/profile")(handlers.get_memory_profile)
router.patch("/memory/profile")(handlers.update_memory_profile)
router.get("/memory/events")(handlers.list_memory_events)

router.post("/memory/notes")(handlers.change_memory_note)
router.post("/memory/clear")(handlers.clear_memory)
