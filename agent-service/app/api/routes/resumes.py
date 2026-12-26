from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from ...services import resume_service
from ...auth.deps import get_current_user
from ...auth.security import CurrentUser

router = APIRouter()

router.post("/resumes/parse-upload")(resume_service.parse_upload)
router.post("/resumes/extract-upload-preview")(resume_service.extract_upload_preview)
router.post("/resumes/generate")(resume_service.generate_resume)
router.post("/resumes/generate/stream")(resume_service.generate_resume_stream)
router.post("/resumes/review-item/rewrite")(resume_service.rewrite_review_item)
router.post("/resumes/export")(resume_service.export_resume)
router.get("/resumes")(resume_service.list_resumes)
router.delete("/resumes")(resume_service.delete_all_resumes)
router.get("/resumes/{asset_id}")(resume_service.get_resume)
router.patch("/resumes/{asset_id}")(resume_service.update_resume)
router.post("/resumes/{asset_id}/default")(resume_service.set_default_resume)
router.post("/resumes/{asset_id}/archive")(resume_service.archive_resume)
router.post("/resumes/{asset_id}/restore")(resume_service.restore_resume)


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
