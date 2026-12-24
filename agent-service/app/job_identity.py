"""
Canonical job identity helpers for multi-provider job listings.

Specification: docs/conventions-external-jobs-profile-hints.md
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

# Local static data in data/jobs.json — internal ids are only unique within this provider.
PROVIDER_LOCAL = "local"
# Mock external listings (data/external_jobs_mock.json) until real APIs exist.
PROVIDER_MOCK_EXTERNAL = "mock-external"
# 自在招聘开放平台 API（与 JobPosting.provider / ZIZAI_PROVIDER_SLUG 一致，可改 env）
PROVIDER_ZIZAIWORK = "zizaiwork"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def compute_canonical_job_id(
    *,
    provider: str,
    title: str,
    company: str,
    url: str = "",
) -> str:
    """
    Stable cross-provider id: sha256 over normalized provider, url, title, company.

    Format: "sha256:" + 64 hex chars (lowercase).
    """
    p = (provider or "").strip().lower()
    u = (url or "").strip()
    t = (title or "").strip()
    c = (company or "").strip()
    payload = "\x1e".join((p, u, t, c))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def job_ref_from_local_job(job: dict[str, Any]) -> dict[str, Any]:
    """
    Build a JobRef dict from a jobs.json row (expects job_id, title, company, etc.).
    """
    job_id = str(job.get("job_id") or job.get("id") or "").strip()
    title = str(job.get("title") or "").strip() or "未知岗位"
    company = str(job.get("company") or "").strip() or "未知"
    url = str(job.get("url") or "").strip()
    cid = compute_canonical_job_id(provider=PROVIDER_LOCAL, title=title, company=company, url=url)
    return {
        "provider": PROVIDER_LOCAL,
        "providerJobId": job_id,
        "canonicalJobId": cid,
        "url": url,
        "title": title,
        "company": company,
    }


def job_ref_from_external_row(job: dict[str, Any]) -> dict[str, Any]:
    """Build JobRef from external/mock job row (expects id, title, company, optional url, provider)."""
    provider = str(job.get("provider") or PROVIDER_MOCK_EXTERNAL).strip().lower()
    job_id = str(job.get("job_id") or job.get("id") or "").strip()
    title = str(job.get("title") or "").strip() or "未知岗位"
    company = str(job.get("company") or "").strip() or "未知"
    url = str(job.get("url") or "").strip()
    cid = compute_canonical_job_id(provider=provider, title=title, company=company, url=url)
    return {
        "provider": provider,
        "providerJobId": job_id,
        "canonicalJobId": cid,
        "url": url,
        "title": title,
        "company": company,
    }


def build_job_snapshot(job: dict[str, Any], *, fetched_at: str | None = None) -> dict[str, Any]:
    """
    Full JobSnapshot dict for persistence / APIs.
    `job` should be a posting dict (camelCase from JobPosting.model_dump) optionally with jobRef.
    """
    ref = job.get("jobRef")
    if not ref:
        prov = str(job.get("provider") or "").strip().lower()
        if prov and prov != PROVIDER_LOCAL:
            ref = job_ref_from_external_row(job)
        else:
            ref = job_ref_from_local_job(job)
    desc = str(job.get("description") or "")
    return {
        "jobRef": ref,
        "title": job.get("title") or ref.get("title"),
        "company": job.get("company") or ref.get("company"),
        "summaryOrJD": desc,
        "skills": list(job.get("skills") or []),
        "source": ref["provider"],
        "fetchedAt": fetched_at or utc_now_iso(),
    }


def job_ref_from_legacy_job_id(job_id: str, job: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Back-compat: only a bare job_id string — treat as local provider when job row missing.
    """
    jid = str(job_id or "").strip()
    if job:
        ref = job_ref_from_local_job({**job, "job_id": jid})
        return ref
    cid = compute_canonical_job_id(provider=PROVIDER_LOCAL, title=jid, company="", url="")
    return {
        "provider": PROVIDER_LOCAL,
        "providerJobId": jid,
        "canonicalJobId": cid,
        "url": "",
        "title": jid,
        "company": "未知",
    }
