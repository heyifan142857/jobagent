"""Multi-turn user-simulator diagnostic for generation clarification cases.

Runs a second user turn that skips unconfirmed follow-up questions and asks for a
fact-faithful rewrite, then scores the final turn with the independent judge.
Writes results under eval/runs/ without modifying jobagent_eval (so evaluator
hashes stay identical to baseline runs). Diagnostic only; not part of the 220-case
single-turn score.

Usage (from repo root):
    python scripts/eval_multiturn_generation.py \
        --source eval/runs/audit-after-fix/standard \
        --output eval/runs/audit-after-fix/multiturn-generation
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import sys
from argparse import Namespace
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "agent-service"
sys.path.insert(0, str(AGENT_DIR))

from dotenv import dotenv_values
from jobagent_eval import report
from jobagent_eval.__main__ import manifest, redact
from jobagent_eval.judge import evaluate
from jobagent_eval.metrics import score
from jobagent_eval.runner import trial
from jobagent_eval.schema import DATA, load

FOLLOWUP = (
    "跳过无法确认的补充问题，请直接基于我简历里已有的真实信息，"
    "给出一版优化后的完整项目描述，不要虚构任何数据或指标。"
)
CASES: dict = {}


def run_one_case(cid: str) -> dict:
    from jobagent_eval.schema import Case

    c = CASES[cid]
    mt_case = Case(
        **{**c.model_dump(exclude={"turns"}), "turns": [c.turns[0], FOLLOWUP]}
    )
    o = trial(
        mt_case, "standard", calls=36, tokens=400000, output_limit=2048, timeout=240
    )
    judge_case = Case(
        **{
            **c.model_dump(exclude={"turns"}),
            "turns": [
                f"{c.turns[0]}（用户已跳过其余追问，要求基于真实信息直接给出优化描述）"
            ],
        }
    )
    if "usage" in o:
        o["degraded"] = any(
            "启发式" in w or ("降级" in w and "本地 jobs.json" not in w)
            for t in o.get("turns", [])
            for w in t["warnings"]
        )
        if o.get("turns"):
            evaluate(judge_case, o, {"calls": 2, "tokens": 60000, "output_limit": 2048})
    row = {
        "id": c.id,
        "suite": c.suite,
        "family": c.family,
        "repeat": 1,
        "label": c.expect.get("intent"),
        "obs": o,
        "input": {"turns": [c.turns[0], FOLLOWUP], "resume": c.resume},
        "expect": c.expect,
        **score(c, o),
    }
    return json.loads(redact(json.dumps(row, ensure_ascii=False)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        required=True,
        type=Path,
        help="Run folder whose clarification cases seed the simulator",
    )
    parser.add_argument("--output", required=True, type=Path, help="Output run folder")
    parser.add_argument("--agent-model", default="deepseek-flash")
    parser.add_argument("--judge-model", default="deepseek-v4-pro")
    args = parser.parse_args()

    source_data = json.loads((args.source / "results.json").read_text(encoding="utf-8"))
    target_ids = [
        r["id"]
        for r in source_data["rows"]
        if r["suite"] == "generation"
        and isinstance(r["obs"]["turns"][-1].get("resume_card"), list)
    ]
    env = dotenv_values(AGENT_DIR / ".env", interpolate=False)
    url = (env.get("LLM_BASE_URL") or "").rstrip("/")
    if urlsplit(url).hostname != "api.deepseek.com" or not env.get("LLM_API_KEY"):
        raise ValueError("expected DeepSeek endpoint and key in agent-service/.env")

    os.environ.update(
        EVAL_AGENT_BASE_URL=url,
        EVAL_AGENT_API_KEY=env["LLM_API_KEY"],
        EVAL_AGENT_MODEL=args.agent_model,
        EVAL_JUDGE_BASE_URL=url,
        EVAL_JUDGE_API_KEY=env["LLM_API_KEY"],
        EVAL_JUDGE_MODEL=args.judge_model,
    )
    CASES.update({c.id: c for c in load() if c.id in set(target_ids)})
    a = Namespace(
        mode="standard",
        split=None,
        official=False,
        private=False,
        judge=True,
        stream=False,
        repeat=1,
        calls=36,
        tokens=400000,
        usd=None,
        max_rate=None,
    )
    meta = manifest(a, DATA / "cases.jsonl", [CASES[i] for i in target_ids])
    meta["budget"].update(scope="per trial", judge_calls=2, judge_tokens=60000)
    meta["experiment"] = (
        "two-turn simulated user clarification follow-up; diagnostic only"
    )

    out = args.output.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    rows: dict = {}
    with ProcessPoolExecutor(8, mp_context=multiprocessing.get_context("fork")) as pool:
        futures = {pool.submit(run_one_case, cid): cid for cid in target_ids}
        for f in as_completed(futures):
            cid = futures[f]
            r = f.result()
            rows[cid] = r
            with (out / "records.jsonl").open("a", encoding="utf8") as fp:
                fp.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(cid, r["status"], r["fail"], flush=True)
    ordered = [rows[i] for i in target_ids if i in rows]
    print(
        json.dumps(report.write(out, meta, ordered)["status"], ensure_ascii=False),
        flush=True,
    )


if __name__ == "__main__":
    main()
