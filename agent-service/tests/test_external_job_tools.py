import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

import pytest

from app.data_store import get_data_store
from app.job_identity import PROVIDER_LOCAL
from app.tools import fetch_job_jd, get_job_detail, search_external_jobs


@pytest.fixture(autouse=True)
def _clear_data_cache():
    get_data_store.cache_clear()
    yield
    get_data_store.cache_clear()


@pytest.fixture(autouse=True)
def _external_tools_no_live_zizai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认清空 ZAI_API_KEY，避免开发者 .env 中有密钥时单元测试误调真实自在招聘 API。"""
    monkeypatch.setenv("ZAI_API_KEY", "")
    monkeypatch.setattr("app.domain_tools.job._agent_tool_enabled", lambda _tool_name: True)
    from app.config import get_settings

    get_settings.cache_clear()


def test_search_external_jobs_returns_job_ref():
    out = search_external_jobs(query="Go", preferred_skills=[], limit=5)
    assert "jobs" in out
    assert out["count"] >= 1
    assert any("ZAI_API_KEY" in warning for warning in out["warnings"])
    first = out["jobs"][0]
    assert "jobRef" in first
    assert first["jobRef"]["canonicalJobId"].startswith("sha256:")


def test_get_job_detail_local_and_canonical():
    row = get_job_detail(job_id="job-001")
    assert row["id"] == "job-001"
    ref = row["jobRef"]
    cid = ref["canonicalJobId"]
    again = get_job_detail(canonical_job_id=cid)
    assert again["id"] == "job-001"
    assert again["jobRef"]["canonicalJobId"] == cid


def test_get_job_detail_provider_pair():
    out = search_external_jobs(query="大模型", preferred_skills=[], limit=2)
    ref = out["jobs"][0]["jobRef"]
    detail = get_job_detail(provider=ref["provider"], provider_job_id=ref["providerJobId"])
    assert detail["jobRef"]["canonicalJobId"] == ref["canonicalJobId"]


def test_fetch_job_jd_has_snapshot():
    detail = get_job_detail(job_id="job-002")
    cid = detail["jobRef"]["canonicalJobId"]
    bundle = fetch_job_jd(canonical_job_id=cid)
    assert bundle["jobRef"]["canonicalJobId"] == cid
    assert bundle["jobSnapshot"]["summaryOrJD"]
    assert bundle["jobSnapshot"]["jobRef"]["provider"] == PROVIDER_LOCAL
