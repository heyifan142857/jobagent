"""自在招聘 API 适配单元测试（网络请求通过 mock，不调用真实 zizai.work）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

import pytest

from app.config import Settings
from app.zizai_jobs import fetch_zizai_work_list, normalize_zizai_list_row


def make_settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def test_normalize_zizai_list_row_builds_job_posting_shape():
    s = make_settings()
    raw = {
        "pin": "wp-1",
        "name": "后端开发",
        "entityName": "测试科技",
        "entityShortname": "测试",
        "responsibility": "负责 API",
        "requirement": "Go、MySQL",
        "benefit": "五险",
        "minSalary": 1500000,
        "maxSalary": 2500000,
    }
    row = normalize_zizai_list_row(raw, settings=s)
    assert row["id"] == "wp-1"
    assert row["title"] == "后端开发"
    assert row["company"] == "测试科技"
    assert "Go" in row["skills"]
    assert row["url"].endswith("/zaier/work/wp-1")


@pytest.fixture(autouse=True)
def _clear_zai_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ZAI_API_KEY", raising=False)
    from app.config import get_settings
    from app.job_search_cache import clear_search_cache

    get_settings.cache_clear()
    clear_search_cache()


def test_fetch_zizai_work_list_parses_errno_data(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.zizai_jobs as zj

    seen_client_kwargs: list[dict] = []

    class FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {
                "errno": 0,
                "data": [
                    {
                        "pin": "x1",
                        "name": "Java",
                        "entityName": "Acme",
                        "entityShortname": "",
                        "responsibility": "",
                        "requirement": "Spring",
                        "benefit": "",
                        "minSalary": 0,
                        "maxSalary": 0,
                    }
                ],
            }

    class FakeClient:
        def __init__(self, timeout: float = 15.0, **kwargs: object) -> None:
            seen_client_kwargs.append({"timeout": timeout, **kwargs})

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def post(self, url: str, headers: dict, content: bytes) -> FakeResp:
            assert "/work/list" in url or "work/list" in url
            body = json.loads(content.decode("utf-8"))
            assert "keyword" in body and "recruitType" in body
            assert headers.get("zai-api-key") == "secret"
            return FakeResp()

    monkeypatch.setattr(zj.httpx, "Client", FakeClient)

    s = make_settings(
        zai_api_key="secret",
        zizai_api_base_url="https://zizai.work/api/v3",
        zizai_work_list_path="/work/list",
        zizai_search_fallback_enabled=False,
    )
    rows, warnings = fetch_zizai_work_list(s, keyword="Java", limit=3)
    assert not warnings
    assert len(rows) == 1
    assert rows[0]["id"] == "x1"
    assert seen_client_kwargs[0]["trust_env"] is False


def test_fetch_zizai_can_opt_into_system_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.zizai_jobs as zj

    seen_client_kwargs: list[dict] = []

    class FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"errno": 0, "data": []}

    class FakeClient:
        def __init__(self, timeout: float = 15.0, **kwargs: object) -> None:
            seen_client_kwargs.append({"timeout": timeout, **kwargs})

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def post(self, url: str, headers: dict, content: bytes) -> FakeResp:
            return FakeResp()

    monkeypatch.setattr(zj.httpx, "Client", FakeClient)
    s = make_settings(
        zai_api_key="secret",
        zizai_api_base_url="https://zizai.work/api/v3",
        zizai_search_fallback_enabled=False,
        zizai_trust_env=True,
    )

    rows, warnings = fetch_zizai_work_list(s, keyword="Java", limit=3)

    assert rows == []
    assert warnings == []
    assert seen_client_kwargs[0]["trust_env"] is True


def test_fetch_zizai_requires_key():
    s = make_settings(zai_api_key=None)
    rows, w = fetch_zizai_work_list(s, keyword="x", limit=5)
    assert rows == []
    assert any("ZAI_API_KEY" in x for x in w)


def test_fetch_zizai_accepts_errno_string_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.zizai_jobs as zj

    class FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"errno": "0", "data": [{"pin": "p9", "name": "岗", "entityName": "司"}]}

    class FakeClient:
        def __init__(self, timeout: float = 15.0, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def post(self, url: str, headers: dict, content: bytes) -> FakeResp:
            return FakeResp()

    monkeypatch.setattr(zj.httpx, "Client", FakeClient)
    s = make_settings(zai_api_key="k", zizai_api_base_url="https://zizai.work/api/v3")
    rows, w = fetch_zizai_work_list(s, keyword="x", limit=3)
    assert not w
    assert rows and rows[0]["id"] == "p9"


def test_fetch_zizai_empty_data_returns_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.zizai_jobs as zj

    class FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"errno": 0, "data": []}

    class FakeClient:
        def __init__(self, timeout: float = 15.0, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def post(self, url: str, headers: dict, content: bytes) -> FakeResp:
            return FakeResp()

    monkeypatch.setattr(zj.httpx, "Client", FakeClient)
    s = make_settings(
        zai_api_key="k",
        zizai_api_base_url="https://zizai.work/api/v3",
        zizai_search_fallback_enabled=False,
    )
    rows, w = fetch_zizai_work_list(s, keyword="不存在的关键词xyz", limit=3)
    assert rows == []
    assert not w
