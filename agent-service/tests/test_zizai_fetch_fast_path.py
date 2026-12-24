"""Zizai fetch: primary fast path should stop early when limit satisfied."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

import pytest

from app.config import Settings
from app.zizai_jobs import fetch_zizai_work_list


def make_settings(**kwargs) -> Settings:
    return Settings(_env_file=None, **kwargs)


def _pin_row(i: int) -> dict:
    return {
        "pin": f"p{i}",
        "name": f"前端岗位{i}",
        "entityName": "Co",
        "entityShortname": "SH",
        "responsibility": "React",
        "requirement": "前端",
        "benefit": "",
        "minSalary": 0,
        "maxSalary": 0,
    }


def test_zizai_primary_fast_path_single_request_when_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.zizai_jobs as zj

    calls: list[str] = []

    class FakeResp:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"errno": 0, "data": [_pin_row(i) for i in range(20)]}

    class FakeClient:
        def __init__(self, timeout: float = 6.0, **kwargs: object) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def post(self, url: str, headers: dict, content: bytes) -> FakeResp:
            body = json.loads(content.decode("utf-8"))
            calls.append(str(body.get("keyword")))
            return FakeResp()

    monkeypatch.setattr(zj.httpx, "Client", FakeClient)

    s = make_settings(
        zai_api_key="secret",
        zizai_api_base_url="https://zizai.work/api/v3",
        zizai_search_fallback_enabled=True,
    )
    rows, warnings = fetch_zizai_work_list(s, keyword="前端工程师", limit=15)
    assert len(rows) == 15
    assert len(calls) == 1
    assert calls[0] == "前端工程师"
    assert not warnings
