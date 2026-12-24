import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app.job_identity import (
    PROVIDER_LOCAL,
    build_job_snapshot,
    compute_canonical_job_id,
    job_ref_from_external_row,
    job_ref_from_legacy_job_id,
    job_ref_from_local_job,
)


def test_compute_canonical_job_id_stable():
    cid = compute_canonical_job_id(
        provider="local",
        url="https://example.com/j/1",
        title="Backend Engineer",
        company="Acme",
    )
    assert cid.startswith("sha256:")
    assert len(cid) == len("sha256:") + 64
    again = compute_canonical_job_id(
        provider="LOCAL ",
        url="https://example.com/j/1",
        title=" Backend Engineer ",
        company="Acme",
    )
    assert cid == again


def test_job_ref_from_local_job():
    ref = job_ref_from_local_job(
        {"job_id": "job-001", "title": "Dev", "company": "Co", "url": ""}
    )
    assert ref["provider"] == PROVIDER_LOCAL
    assert ref["providerJobId"] == "job-001"
    assert ref["canonicalJobId"].startswith("sha256:")
    assert ref["title"] == "Dev"


def test_legacy_job_id_only():
    ref = job_ref_from_legacy_job_id("job-999")
    assert ref["providerJobId"] == "job-999"
    assert ref["provider"] == PROVIDER_LOCAL


def test_job_ref_from_external_row():
    ref = job_ref_from_external_row(
        {"id": "ext-001", "provider": "mock-external", "title": "T", "company": "C", "url": "https://x/1"}
    )
    assert ref["providerJobId"] == "ext-001"
    assert ref["canonicalJobId"].startswith("sha256:")


def test_build_job_snapshot_local():
    snap = build_job_snapshot(
        {"id": "job-001", "title": "Dev", "company": "Co", "description": "JD", "skills": ["Go"]}
    )
    assert snap["jobRef"]["providerJobId"] == "job-001"
    assert "Go" in snap["skills"]
    assert snap["summaryOrJD"] == "JD"
