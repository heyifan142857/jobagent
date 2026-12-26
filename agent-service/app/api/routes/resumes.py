from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from ... import backend_api as handlers
from ...auth.deps import get_current_user
from ...auth.security import CurrentUser

router = APIRouter()

router.post("/resumes/parse-upload")(handlers.parse_upload)
router.post("/resumes/extract-upload-preview")(handlers.extract_upload_preview)
router.post("/resumes/generate")(handlers.generate_resume)
router.post("/resumes/generate/stream")(handlers.generate_resume_stream)
router.post("/resumes/review-item/rewrite")(handlers.rewrite_review_item)
router.post("/resumes/export")(handlers.export_resume)
router.get("/resumes")(handlers.list_resumes)
router.delete("/resumes")(handlers.delete_all_resumes)
router.get("/resumes/{asset_id}")(handlers.get_resume)
router.patch("/resumes/{asset_id}")(handlers.update_resume)
router.post("/resumes/{asset_id}/default")(handlers.set_default_resume)
router.post("/resumes/{asset_id}/archive")(handlers.archive_resume)
router.post("/resumes/{asset_id}/restore")(handlers.restore_resume)


@router.get("/resumes/upload-status/{upload_task_id}")
def upload_status(
    upload_task_id: str,
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    from ...upload_tasks import get_upload_task

    uid = user.id if isinstance(user, CurrentUser) else None
    row = get_upload_task(upload_task_id, user_id=uid)
    if not row:
        raise HTTPException(status_code=404, detail="Upload task not found")
    return row
