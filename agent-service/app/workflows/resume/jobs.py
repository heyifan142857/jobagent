from typing import Any

from ...data_store import get_data_store
from ...models import ResumeRequest, StructuredResume
from ...tools import search_external_jobs
from .parser import _unique
from .patterns import logger


def _target_job_context(target_job_id: str | None) -> dict | None:
    if not target_job_id:
        return None
    if str(target_job_id).startswith("sha256:"):
        from ...tools import get_job_detail

        try:
            detail = get_job_detail(canonical_job_id=str(target_job_id))
            return {k: v for k, v in detail.items() if k != "jobRef"}
        except ValueError:
            return None
    for job in get_data_store().load_jobs():
        if job.id == target_job_id:
            return job.model_dump(by_alias=True)
    return None


def _effective_job_context_for_resume(
    job_context: dict | None,
    job_snapshot: dict[str, Any] | None,
    target_role: str,
) -> dict | None:
    """Merge JobSnapshot JD text / skills into posting dict for JD parsing."""
    base: dict[str, Any]
    if job_context:
        base = dict(job_context)
    else:
        base = {
            "title": target_role,
            "company": "",
            "city": "",
            "jobType": "",
            "skills": [],
            "educationRequirement": "",
            "description": "",
            "tags": [],
            "id": "",
        }
    if not job_snapshot:
        return base if job_context or base.get("description") else None

    jd_text = str(job_snapshot.get("summaryOrJD") or "").strip()
    if jd_text:
        prev = str(base.get("description") or "").strip()
        base["description"] = (jd_text + "\n\n" + prev).strip() if prev else jd_text
    snap_skills = job_snapshot.get("skills") or []
    if snap_skills:
        base["skills"] = _unique([*(base.get("skills") or []), *[str(s) for s in snap_skills]])
    ref = job_snapshot.get("jobRef") or {}
    if ref.get("title"):
        base["title"] = str(ref["title"])
    if ref.get("company"):
        base["company"] = str(ref["company"])
    return base


def _job_snapshot_from_external_job(job: dict[str, Any]) -> dict[str, Any]:
    ref = job.get("jobRef") or {}
    return {
        "title": job.get("title") or (ref.get("title") if isinstance(ref, dict) else "") or "",
        "company": job.get("company") or (ref.get("company") if isinstance(ref, dict) else "") or "",
        "summaryOrJD": job.get("description") or job.get("summary") or "",
        "skills": job.get("skills") or [],
        "jobRef": ref if isinstance(ref, dict) else {},
        "source": "external_auto",
    }


def _auto_external_job_snapshot(
    structured: StructuredResume, request: ResumeRequest
) -> tuple[dict[str, Any] | None, list[str]]:
    """Fetch the top external JD when resume optimization has no explicit job context."""
    if request.job_snapshot or request.target_job_id:
        return None, []
    target_company = (request.target_company or "").strip()
    target_role = (request.candidate.target_role or structured.headline or "").strip()
    query = target_company or target_role
    if not query:
        return None, []
    preferred_skills = _unique([*request.candidate.skills, *structured.skills])[:8]
    try:
        result = search_external_jobs(
            query=query,
            preferred_skills=preferred_skills,
            limit=8 if target_company else 1,
        )
    except Exception as exc:
        logger.warning("workflow.resume.external_jd.failed query=%s err=%s", query, exc)
        return None, [f"外部岗位 JD 自动检索失败：{exc!s}"]
    warnings = [str(item) for item in result.get("warnings") or [] if str(item).strip()]
    jobs = result.get("jobs") or []
    if not jobs:
        return None, warnings or ["未检索到可用于简历优化的外部岗位 JD。"]
    selected_job = _select_external_job_for_resume(
        jobs, target_company=target_company, target_role=target_role
    )
    snapshot = _job_snapshot_from_external_job(selected_job)
    logger.info(
        "workflow.resume.external_jd.selected title=%s company=%s provider=%s",
        snapshot.get("title"),
        snapshot.get("company"),
        (snapshot.get("jobRef") or {}).get("provider"),
    )
    return snapshot, warnings


def _select_external_job_for_resume(
    jobs: list[dict[str, Any]],
    *,
    target_company: str,
    target_role: str,
) -> dict[str, Any]:
    company_key = target_company.strip().lower()
    role_key = target_role.strip().lower()

    def score(job: dict[str, Any]) -> int:
        title = str(job.get("title") or "").lower()
        company = str(job.get("company") or "").lower()
        value = 0
        if company_key and (company_key in company or company in company_key):
            value += 80
        if role_key and (role_key in title or title in role_key):
            value += 40
        return value

    return max(jobs, key=score)
