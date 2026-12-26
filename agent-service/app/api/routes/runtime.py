from fastapi import APIRouter

from ...services import knowledge_api, memory_service, runtime_api

router = APIRouter()

router.get("/runtime")(runtime_api.runtime_status)
router.get("/tools/agent")(runtime_api.list_agent_tools)
router.patch("/tools/agent/{tool_name}")(runtime_api.update_agent_tool)
router.get("/memory/config")(runtime_api.get_memory_config)
router.patch("/memory/config")(runtime_api.update_memory_config)
router.get("/rag/collections")(knowledge_api.list_rag_collections)
router.patch("/rag/collections/{collection_name}")(knowledge_api.update_rag_collection)
router.delete("/rag/collections/{collection_name}")(knowledge_api.delete_rag_collection_route)
router.get("/rag/imports")(knowledge_api.list_rag_imports)
router.get("/rag/imports/{task_id}")(knowledge_api.get_rag_import)
router.post("/rag/imports", status_code=202)(knowledge_api.create_rag_import)
router.get("/memory/pending")(memory_service.list_pending_memory_updates)
router.post("/memory/pending/accept-all")(memory_service.accept_all_pending_memory_updates)
router.post("/memory/pending/{update_id}/accept")(memory_service.accept_pending_memory_update)
router.post("/memory/pending/{update_id}/reject")(memory_service.reject_pending_memory_update)
router.get("/memory/pending/{update_id}")(memory_service.get_pending_memory_update)
router.get("/memory/profile")(memory_service.get_memory_profile)
router.patch("/memory/profile")(memory_service.update_memory_profile)
router.get("/memory/events")(memory_service.list_memory_events)

router.post("/memory/notes")(memory_service.change_memory_note)
router.post("/memory/clear")(memory_service.clear_memory)
