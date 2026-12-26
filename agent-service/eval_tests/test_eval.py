import json
from argparse import Namespace
from collections import Counter

import httpx
import pytest

from jobagent_eval import report
from jobagent_eval.__main__ import redact, settings
from jobagent_eval.metrics import ranking, score, summary
from jobagent_eval.runner import trial
from jobagent_eval.schema import load
from jobagent_eval.transport import meter

cases = {c.id: c for c in load()}


def test_manifest():
    assert Counter(c.suite for c in cases.values()) == {
        "intent": 40,
        "tool": 40,
        "planning": 25,
        "memory": 35,
        "retrieval": 30,
        "generation": 30,
        "e2e": 20,
    }


@pytest.mark.parametrize("bad", ["duplicate", "split", "doc", "assertion"])
def test_dataset_rejected(tmp_path, bad):
    a = cases["retrieval-001"].model_dump()
    b = cases["retrieval-002"].model_dump()
    if bad == "duplicate":
        b["id"] = a["id"]
    if bad == "split":
        b["split"] = "dev" if a["split"] != "dev" else "test"
    if bad == "doc":
        b["expect"]["docs"] = ["missing"]
    if bad == "assertion":
        b["expect"]["typo"] = True
    p = tmp_path / "cases"
    p.write_text(json.dumps(a) + "\n" + json.dumps(b))
    with pytest.raises(ValueError):
        load(p)


@pytest.mark.parametrize("stream", [False, True])
def test_profile_isolated_and_negative_control(stream):
    c = cases["memory-001"]
    obs = trial(c, stream=stream)
    assert score(c, obs)["status"] == "pass", obs
    assert len(obs["calls"]) == 1
    obs["turns"][0]["roles"] = ["前端"]
    assert score(c, obs)["fail"] == ["roles@1"]
    obs["calls"][0]["args"] = {}
    assert "required_tools" in score(c, obs)["fail"]


def test_disable_and_new_session():
    for name in ["tool-036", "memory-021"]:
        c = cases[name]
        o = trial(c)
        assert score(c, o)["status"] == "pass", o


def test_ranking():
    assert ranking([], []) == {"abstain": 1}
    m = ranking(["x", "a"], ["a", "b"])
    assert m["mrr"] == m["recall@5"] == 0.5
    assert m["ndcg@5"] == pytest.approx(0.3868528)
    c = cases["retrieval-001"]
    assert score(c, trial(c))["status"] == "pass"


def test_judge_missing_and_contradiction():
    c = cases["generation-001"]
    o = {"turns": [{"text": "项目已上线"}], "usage": {"errors": 0, "blocked": False}}
    assert score(c, o)["status"] == "unscored"
    o["judge"] = {"rating": 5, "claims": [{"label": "contradicted"}]}
    assert score(c, o)["status"] == "fail"


def test_budget(monkeypatch):
    def send(self, request, **kwargs):
        assert json.loads(request.content)["max_tokens"] == 300
        return httpx.Response(
            200, json={"usage": {"prompt_tokens": 12, "completion_tokens": 5}}
        )

    monkeypatch.setattr(httpx.Client, "send", send)
    with meter(
        {"calls": 1, "tokens": 5000, "output_limit": 300}, "https://local.invalid"
    ) as u:
        httpx.post("https://local.invalid/chat/completions", json={})
        with pytest.raises(RuntimeError):
            httpx.post("https://local.invalid/chat/completions", json={})
        assert u["blocked"] and u["input"] == 12 and u["output"] == 5


def test_privacy():
    assert "13800000000" not in redact("姓名：李明，电话：13800000000")
    with pytest.raises(ValueError):
        settings(Namespace(private=True, mode="standard"))


def test_report(tmp_path):
    rows = [
        {
            "id": "e",
            "suite": "e2e",
            "family": "test",
            "repeat": i,
            "obs": {"text": "<script>bad()"},
            "metrics": {},
            "status": "pass",
            "fail": [],
        }
        for i in range(3)
    ]
    rows[-1]["status"] = "fail"
    assert summary(rows)["metrics"]["pass^3"]["value"] == 0
    manifest = {"mode": "offline", "candidate": True, "dataset": "a"}
    report.write(tmp_path, manifest, rows)
    assert "<script>" not in (tmp_path / "report.html").read_text()
    a = report.read(tmp_path)
    assert report.compare(a, a, [])["delta"] == 0
    with pytest.raises(ValueError):
        report.compare(a, dict(a, manifest=dict(manifest, dataset="b")), [])


def test_blind_review(tmp_path):
    rows = [
        {
            "id": "x",
            "repeat": 1,
            "input": {},
            "obs": {"turns": [{"text": "回答"}], "judge": {"rating": 4}},
        }
    ]
    path = tmp_path / "label.jsonl"
    report.calibrate({"rows": rows}, path)
    label = json.loads(path.read_text())
    assert label["rating"] is None
    path.write_text(json.dumps(dict(label, rating=4)))
    assert report.calibrate({"rows": rows}, path)["exact"] == 1


def test_judge_adapter(monkeypatch):
    from jobagent_eval.judge import evaluate

    for key, value in [
        ("MODEL", "judge"),
        ("BASE_URL", "https://invalid.local/v1"),
        ("API_KEY", "fake"),
    ]:
        monkeypatch.setenv("EVAL_JUDGE_" + key, value)

    def send(self, request, **kwargs):
        assert json.loads(request.content)["model"] == "judge"
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"rating": 4, "reason": "符合请求", "claims": []}
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(httpx.Client, "send", send)
    obs = {"turns": [{"text": "建议补充项目细节"}]}
    evaluate(
        cases["generation-001"],
        obs,
        {"calls": 1, "tokens": 50000, "output_limit": 2048},
    )
    assert obs["judge"]["rating"] == 4
    assert obs["judge_usage"]["unknown"] == 1


def test_no_paid_calls_without_budget(monkeypatch):
    import sys

    from jobagent_eval.__main__ import main

    for key, value in [
        ("MODEL", "agent"),
        ("BASE_URL", "https://invalid.local/v1"),
        ("API_KEY", "fake"),
    ]:
        monkeypatch.setenv("EVAL_AGENT_" + key, value)
    monkeypatch.setattr(sys, "argv", ["eval", "run", "--mode", "standard"])
    with pytest.raises(ValueError, match="--calls"):
        main()


def test_hard_failure_without_judge():
    o = {"turns": [{"text": "已有百万用户"}], "usage": {"errors": 0, "blocked": False}}
    assert score(cases["generation-001"], o)["fail"] == ["forbid_text"]


def test_clock_answers_are_validated_without_forcing_tool():
    from jobagent_eval.metrics import clock_ok

    t = {
        "clock": ["2026-12-26T14:45:12+08:00", "2026-12-26T14:45:16+08:00"],
        "text": "2026年12月26日（星期六，北京时间）",
    }
    assert clock_ok("date", t) and clock_ok("weekday", t)
    assert not clock_ok("time", t)
    assert clock_ok("time", dict(t, text="北京时间14:45"))
    assert not clock_ok("time", dict(t, text="18:00"))
    assert not clock_ok("weekday", dict(t, text="周日"))


def test_tool_role_rejects_partial_matches():
    from jobagent_eval.metrics import role_ok

    assert not role_ok("数据分析", "一份数据分析")
    assert not role_ok("测试", "适合我的测试")
    assert not role_ok("Java", "JavaScript")
    assert role_ok("前端", "前端开发工程师")


def test_confirmation_requires_specific_action():
    o = {
        "usage": {"errors": 0, "blocked": False},
        "turns": [{"action": True, "action_types": ["handoff_resume"], "text": "选择"}],
        "calls": [],
    }
    assert score(cases["tool-026"], o)["fail"] == ["confirmation"]
    o["turns"][0]["action_types"] = ["start_interview"]
    assert score(cases["tool-026"], o)["status"] == "pass"


def test_search_is_equivalent_only_for_browsing():
    c = cases["memory-001"]
    o = {
        "usage": {"errors": 0, "blocked": False},
        "turns": [{"target": "前端", "roles": [c.role], "text": "推荐岗位"}],
        "calls": [
            {
                "name": "search_external_jobs",
                "turn": 1,
                "args": {"query": "前端工程师"},
                "status": "ok",
            }
        ],
    }
    assert score(c, o)["status"] == "pass"
    assert score(cases["tool-001"], o)["status"] == "fail"
    o["calls"][0]["args"]["query"] = "后端"
    assert score(c, o)["status"] == "fail"


def test_visible_card_omits_internal_data():
    from jobagent_eval.worker import visible_resume

    payload = {
        "resume": {
            "status": "needs_input",
            "needsUserInput": [{"question": "项目目标？", "id": "private"}],
            "trace": ["private"],
        }
    }
    assert visible_resume(payload) == [{"question": "项目目标？"}]


def test_project_credentials_cannot_be_redirected(tmp_path):
    from jobagent_eval.__main__ import project_deepseek

    path = tmp_path / "config"
    path.write_text("LLM_BASE_URL=https://api.deepseek.com.invalid\nLLM_API_KEY=fake\n")
    with pytest.raises(ValueError):
        project_deepseek(path, True)
