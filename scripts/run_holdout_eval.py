"""Run the independent holdout set with real models, repeated trials and Pass^3 CIs.

Uses jobagent_eval's Case, trial, score, evaluate and report without modifying them.
Extra negative constraints (forbidden stage kinds, forbidden action types, working-memory
target fragments) live in a sidecar JSON file and are merged into row failures.

Usage (from repo root):
    python scripts/run_holdout_eval.py \
        --cases eval/holdout/cases.jsonl \
        --extra eval/holdout/extra_checks.json \
        --repeats 3 --out eval/runs/holdout-v1
"""

from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing
import os
import random
import sys
from argparse import Namespace
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "agent-service"
sys.path.insert(0, str(AGENT_DIR))

from dotenv import dotenv_values
from jobagent_eval import report
from jobagent_eval.__main__ import manifest as build_manifest
from jobagent_eval.__main__ import redact
from jobagent_eval.judge import evaluate
from jobagent_eval.metrics import score
from jobagent_eval.runner import trial
from jobagent_eval.schema import Case, load

CONFIG: dict = {}


def run_trial_task(args: tuple[Case, int]) -> dict:
    c, repeat = args
    o = trial(
        c,
        "standard",
        calls=int(CONFIG.get("calls", 36)),
        tokens=400000,
        output_limit=2048,
        timeout=240,
    )
    if "usage" in o:
        o["degraded"] = any(
            "启发式" in w or ("降级" in w and "本地 jobs.json" not in w)
            for t in o.get("turns", [])
            for w in t["warnings"]
        )
        if c.rubric and o.get("turns"):
            jq = CONFIG["extra"].get(c.id, {}).get("judge_query")
            judge_case = c.model_copy(update={"turns": [jq]}) if jq else c
            evaluate(judge_case, o, {"calls": 2, "tokens": 60000, "output_limit": 2048})
    s = score(c, o)
    custom_fail = check_sidecar(c, o, CONFIG["extra"].get(c.id, {}))
    fail = list(dict.fromkeys([*s["fail"], *custom_fail]))
    status = s["status"]
    if status == "pass" and fail:
        status = "fail"
    row = {
        "id": c.id,
        "suite": c.suite,
        "category": CONFIG["categories"].get(c.id, ""),
        "family": c.family,
        "repeat": repeat,
        "label": c.expect.get("intent"),
        "obs": o,
        "input": {"turns": c.turns, "resume": c.resume},
        "expect": c.expect,
        "status": status,
        "fail": fail,
        "native_status": s["status"],
        "custom_fail": custom_fail,
        "metrics": s["metrics"],
    }
    return json.loads(redact(json.dumps(row, ensure_ascii=False)))


def check_sidecar(c: Case, o: dict, sc: dict) -> list[str]:
    if "turns" not in o or not o["turns"]:
        return []
    fails = []
    turns = o["turns"]
    last_types = turns[-1].get("action_types", [])
    all_types = [a for t in turns for a in t.get("action_types", [])]
    if sc.get("forbid_actions"):
        forbidden = set(sc["forbid_actions"])
        scope = all_types if sc.get("action_scope", "all") == "all" else last_types
        if any(a in forbidden for a in scope):
            fails.append("forbid_actions")
    if sc.get("forbid_stages"):
        kinds = {s.get("kind") for s in o.get("stages", [])}
        if kinds & set(sc["forbid_stages"]):
            fails.append("forbid_stages")
    if sc.get("all_targets_not_contains"):
        targets = [(t.get("target") or "").lower() for t in turns]
        if any(
            sub.lower() in tgt
            for tgt in targets
            for sub in sc["all_targets_not_contains"]
        ):
            fails.append("target_fragment")
    if sc.get("first_target_contains") and (
        sc["first_target_contains"].lower()
        not in (turns[0].get("target") or "").lower()
    ):
        fails.append("first_target")
    if sc.get("last_target_contains") and (
        sc["last_target_contains"].lower()
        not in (turns[-1].get("target") or "").lower()
    ):
        fails.append("last_target")
    return fails


def compute_aggregate(
    all_rows: list[dict],
    cases: list[Case],
    category_by_id: dict[str, str],
    repeats: int,
    meta: dict,
    out: Path,
) -> dict:
    by_case: dict[str, list[dict]] = defaultdict(list)
    for r in all_rows:
        by_case[r["id"]].append(r)
    for value in by_case.values():
        value.sort(key=lambda r: r["repeat"])

    cat_rows: dict[str, list[dict]] = defaultdict(list)
    for r in all_rows:
        cat_rows[category_by_id[r["id"]]].append(r)

    cats_summary = {}
    for cat in sorted(cat_rows):
        rows = cat_rows[cat]
        ids = sorted({r["id"] for r in rows})
        p3_all = sum(all(r["status"] == "pass" for r in by_case[i]) for i in ids) / len(
            ids
        )
        per_rep = [
            sum(r["status"] == "pass" for r in rows if r["repeat"] == rep)
            for rep in range(1, repeats + 1)
        ]
        cats_summary[cat] = {
            "cases": len(ids),
            "trials": len(rows),
            "pass": sum(r["status"] == "pass" for r in rows),
            "pass_rate": sum(r["status"] == "pass" for r in rows) / len(rows),
            "per_repeat_pass": per_rep,
            "pass3_all": p3_all,
        }

    pass_values = {
        cid: [1 if r["status"] == "pass" else 0 for r in rows]
        for cid, rows in by_case.items()
    }
    p3_values = {
        cid: [sum(vals)] for cid, vals in pass_values.items() if len(vals) == repeats
    }
    n_cases = len(cases)
    n_complete_p3 = sum(v[0] == repeats for v in p3_values.values()) / n_cases
    mean_trial_pass = sum(v for vals in pass_values.values() for v in vals) / sum(
        len(v) for v in pass_values.values()
    )
    p3_boot = [0.0] * 2000
    pass_boot = [0.0] * 2000
    rng = random.Random(42)
    keys = sorted(pass_values)
    pass_lists = list(pass_values.values())
    p3_flags = [1 if all(v == 1 for v in pass_values[k]) else 0 for k in keys]
    for b in range(2000):
        idxs = [rng.randrange(len(keys)) for _ in range(len(keys))]
        pass_boot[b] = sum(
            pass_lists[i][j] for i in idxs for j in range(len(pass_lists[i]))
        ) / sum(len(pass_lists[i]) for i in idxs)
        p3_boot[b] = sum(p3_flags[i] for i in idxs) / len(idxs)
    pass_boot.sort()
    p3_boot.sort()

    labels = Counter()
    ratings = []
    for r in all_rows:
        j = r["obs"].get("judge") or {}
        if "rating" in j:
            ratings.append(j["rating"])
        for cl in j.get("claims", []):
            labels[cl["label"]] += 1

    usage = Counter()
    for r in all_rows:
        for pref, key in (("", "usage"), ("judge_", "judge_usage")):
            u = r["obs"].get(key) or {}
            for k in ("requests", "input", "output", "errors"):
                usage[pref + k] += u.get(k, 0)

    overall = {
        "planned_cases": n_cases,
        "repeats": repeats,
        "planned_trials": n_cases * repeats,
        "recorded_trials": len(all_rows),
        "status_counts": dict(Counter(r["status"] for r in all_rows)),
        "pass": sum(r["status"] == "pass" for r in all_rows),
        "trial_pass_rate": mean_trial_pass,
        "trial_pass_rate_ci95_case_cluster": [
            pass_boot[int(0.025 * 2000)],
            pass_boot[int(0.975 * 2000)],
        ],
        "pass3_all_cases": n_complete_p3,
        "pass3_ci95_case_bootstrap": [
            p3_boot[int(0.025 * 2000)],
            p3_boot[int(0.975 * 2000)],
        ],
        "pass3_among_complete_cases": sum(p3_flags)
        / sum(1 for k in keys if len(pass_values[k]) == repeats)
        if any(len(pass_values[k]) == repeats for k in keys)
        else None,
        "claim_labels": dict(labels),
        "mean_judge_rating": sum(ratings) / len(ratings) if ratings else None,
        "usage": dict(usage),
    }
    out_json = {
        "meta": meta,
        "overall": overall,
        "categories": cats_summary,
        "computed_at": datetime.now(timezone.utc).isoformat(),
    }
    (out / "holdout-summary.json").write_text(
        json.dumps(out_json, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# Independent Holdout Summary",
        f"- cases: {n_cases}, repeats: {repeats}, recorded trials: {len(all_rows)}/{n_cases * repeats}",
        f"- status: {overall['status_counts']}",
        f"- trial pass rate: {mean_trial_pass:.4f}, 95% CI (case cluster bootstrap): {[round(x, 4) for x in overall['trial_pass_rate_ci95_case_cluster']]}",
        f"- Pass^3 (all {n_cases} cases denominator): {n_complete_p3:.4f}, 95% CI: {[round(x, 4) for x in overall['pass3_ci95_case_bootstrap']]}",
        f"- claim labels (judged turns): {dict(labels)}, mean rating: {overall['mean_judge_rating']}",
        "",
        "| category | cases | pass/trials | per-repeat pass | pass^3 |",
        "|---|---:|---:|---|---:|",
    ]
    for cat, info in cats_summary.items():
        lines.append(
            f"| {cat} | {info['cases']} | {info['pass']}/{info['trials']} | {info['per_repeat_pass']} | {info['pass3_all']:.3f} |"
        )
    (out / "holdout-summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_json


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=ROOT / "eval/holdout/cases.jsonl")
    parser.add_argument(
        "--extra", type=Path, default=ROOT / "eval/holdout/extra_checks.json"
    )
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--calls", type=int, default=36)
    args = parser.parse_args()

    cases_path = args.cases.resolve()
    extra_path = args.extra.resolve()
    m_path = cases_path.parent / "manifest.json"
    if m_path.exists():
        frozen = json.loads(m_path.read_text(encoding="utf-8"))
        actual_c = hashlib.sha256(cases_path.read_bytes()).hexdigest()
        actual_e = hashlib.sha256(extra_path.read_bytes()).hexdigest()
        if actual_c != frozen["cases_sha256"] or actual_e != frozen["extra_sha256"]:
            raise SystemExit("frozen holdout files hash mismatch; refusing to run")

    cases = load(cases_path)
    extra = json.loads(extra_path.read_text(encoding="utf-8"))
    # Map family -> human category name from manifest category counts or family prefix
    fam_to_cat = {}
    for cid, sc in extra.items():
        if sc.get("category"):
            fam_to_cat[cid] = sc["category"]
    env = dotenv_values(AGENT_DIR / ".env", interpolate=False)
    url = (env.get("LLM_BASE_URL") or "").rstrip("/")
    if urlsplit(url).hostname != "api.deepseek.com" or not env.get("LLM_API_KEY"):
        raise ValueError("expected DeepSeek endpoint and key in agent-service/.env")
    for prefix, model in (("AGENT", "deepseek-flash"), ("JUDGE", "deepseek-v4-pro")):
        os.environ[f"EVAL_{prefix}_BASE_URL"] = url
        os.environ[f"EVAL_{prefix}_API_KEY"] = env["LLM_API_KEY"]
        os.environ[f"EVAL_{prefix}_MODEL"] = model

    category_by_id = {c.id: fam_to_cat.get(c.id, "") for c in cases}
    CONFIG.update(extra=extra, categories=category_by_id, calls=args.calls)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)

    a = Namespace(
        mode="standard",
        split="test",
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
    meta = build_manifest(a, cases_path, cases)
    meta["holdout_sha256"] = hashlib.sha256(cases_path.read_bytes()).hexdigest()
    meta["note"] = (
        "Independent holdout frozen before runs; not used for prompt/code tuning."
    )
    (out / "manifest.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    all_rows: list[dict] = []
    for rep in range(1, args.repeats + 1):
        rep_dir = out / f"repeat-{rep}"
        rep_dir.mkdir(parents=True, exist_ok=True)
        rec_path = rep_dir / "records.jsonl"
        done = set()
        rep_rows: list[dict] = []
        if rec_path.exists():
            for line in rec_path.read_text(encoding="utf-8").splitlines():
                r = json.loads(line)
                done.add(r["id"])
                rep_rows.append(r)
        todo = [c for c in cases if c.id not in done]
        print(f"repeat {rep}: done={len(done)} todo={len(todo)}", flush=True)
        with ProcessPoolExecutor(
            max_workers=args.workers, mp_context=multiprocessing.get_context("fork")
        ) as pool:
            futures = {pool.submit(run_trial_task, (c, rep)): c.id for c in todo}
            for f in as_completed(futures):
                cid = futures[f]
                try:
                    r = f.result()
                except Exception as exc:  # noqa: BLE001
                    r = {
                        "id": cid,
                        "suite": next(c.suite for c in cases if c.id == cid),
                        "family": "",
                        "repeat": rep,
                        "status": "infra",
                        "fail": [type(exc).__name__],
                        "metrics": {},
                        "obs": {"error": str(exc)[:120]},
                    }
                rep_rows.append(r)
                with rec_path.open("a", encoding="utf-8") as fp:
                    fp.write(json.dumps(r, ensure_ascii=False) + "\n")
                print(
                    f"[r{rep}] {len(rep_rows)}/150 {cid} {r['status']} {r['fail']}",
                    flush=True,
                )
        ordered = sorted(
            rep_rows,
            key=lambda r: next(i for i, c in enumerate(cases) if c.id == r["id"]),
        )
        report.write(rep_dir, meta, ordered)
        all_rows.extend(ordered)
        compute_aggregate(all_rows, cases, category_by_id, args.repeats, meta, out)
        print(f"completed repeat {rep}", flush=True)

    final = compute_aggregate(all_rows, cases, category_by_id, args.repeats, meta, out)
    print(json.dumps(final["overall"], ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
