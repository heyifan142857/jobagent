"""Run from agent-service with python -m jobagent_eval."""

import argparse
import hashlib
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import report
from .judge import evaluate
from .metrics import score
from .runner import trial
from .schema import DATA, ROOT, SUITES, load

PRIVATE = ROOT / "eval/private"
os.environ.update(DEEPEVAL_TELEMETRY_OPT_OUT="YES", DEEPEVAL_DISABLE_DOTENV="1")


def digest(*paths):
    h = hashlib.sha256()
    for path in sorted(paths):
        h.update(path.name.encode())
        h.update(path.read_bytes())
    return h.hexdigest()


def redact(s):
    return re.sub(
        r'[\w.+-]+@[\w.-]+|(?<!\d)1\d{10}(?!\d)|\d{17}[\dXx]|sk-[\w-]+|(?:姓名|电话|住址|身份证)[:：][^，。\\"]+',
        "[已隐藏]",
        s,
    )


def private_import(a):
    data = "".join(redact(c.model_dump_json()) + "\n" for c in load(a.file))
    if not a.confirm:
        print(data)
        return
    PRIVATE.mkdir(mode=0o700, exist_ok=True, parents=True)
    with (PRIVATE / "cases.jsonl").open("x", encoding="utf8") as f:
        f.write(data)


def project_deepseek(path, judge):
    """Explicit opt-in, restricted to the project's DeepSeek host and synthetic inputs."""
    from dotenv import dotenv_values

    env = dotenv_values(path, interpolate=False)
    url = (env.get("LLM_BASE_URL") or "").rstrip("/")
    if url not in {
        "https://api.deepseek.com",
        "https://api.deepseek.com/v1",
    } or not env.get("LLM_API_KEY"):
        raise ValueError("expected DeepSeek endpoint and project key")
    for kind, model in [("AGENT", "deepseek-flash"), ("JUDGE", "deepseek-v4-pro")]:
        if kind == "JUDGE" and not judge:
            continue
        prefix = "EVAL_" + kind + "_"
        os.environ[prefix + "BASE_URL"] = url
        os.environ[prefix + "API_KEY"] = env["LLM_API_KEY"]
        os.environ[prefix + "MODEL"] = model


def settings(a):
    if a.private and (a.mode != "offline" or a.langfuse or a.judge):
        raise ValueError("private data is offline only")
    if a.mode == "offline" and a.judge:
        raise ValueError("offline judge disabled")
    if getattr(a, "project_deepseek", False):
        if a.mode != "standard":
            raise ValueError("project DeepSeek configuration requires standard mode")
        project_deepseek(ROOT / "agent-service/.env", a.judge)
    if a.mode != "offline":
        for prefix in ["EVAL_AGENT_"] + (["EVAL_JUDGE_"] if a.judge else []):
            for key in ("BASE_URL", "API_KEY", "MODEL"):
                if not os.getenv(prefix + key):
                    raise ValueError("missing " + prefix + key)
            u = urlsplit(os.environ[prefix + "BASE_URL"])
            if (
                u.query
                or u.fragment
                or u.username
                or not u.hostname
                or (
                    u.scheme != "https" and u.hostname not in ("localhost", "127.0.0.1")
                )
            ):
                raise ValueError("use HTTPS or loopback")
        if a.mode == "online" and not os.getenv("EVAL_JOBS_URL"):
            raise ValueError("missing EVAL_JOBS_URL")
        if not a.calls or not a.tokens:
            raise ValueError("set --calls and --tokens explicitly")
        if a.usd is not None and not a.max_rate:
            raise ValueError("set --max-rate USD per million tokens")
    if a.langfuse and not os.getenv("LANGFUSE_BASE_URL"):
        raise ValueError("set explicit LANGFUSE_BASE_URL")
    for val in (a.calls, a.tokens, a.max_rate, a.usd, a.limit):
        if (
            val is not None
            and not (a.mode == "offline" and val == 0)
            and not 0 < val < float("inf")
        ):
            raise ValueError("limits must be positive")


def manifest(a, path, cases):
    src = Path(__file__).parent
    app = src.parent / "app"
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        commit = "unknown"
    return {
        "date": datetime.now(timezone.utc).isoformat(),
        "mode": a.mode,
        "split": a.split,
        "official": a.official,
        "candidate": any(c.review != "approved" for c in cases),
        "private": a.private,
        "dataset": digest(path, DATA / "corpus.json", *(ROOT / "data").glob("*.json")),
        "code": [commit, digest(*app.rglob("*.py"))],
        "prompt": digest(*app.rglob("*prompt*.py")),
        "evaluator": digest(*src.glob("*.py"), src.parent / "requirements-eval.lock"),
        "model": [
            os.getenv("EVAL_AGENT_MODEL"),
            urlsplit(os.getenv("EVAL_AGENT_BASE_URL", "")).hostname,
        ]
        if a.mode != "offline"
        else "heuristic",
        "judge": os.getenv("EVAL_JUDGE_MODEL") if a.judge else None,
        "stream": a.stream,
        "repeat": a.repeat,
        "embedding": "fixed-character-v1",
        "budget": {
            "calls": a.calls,
            "tokens": a.tokens,
            "usd": a.usd,
            "max_rate": a.max_rate,
        },
    }


def run(a, cases, path):
    settings(a)
    cases = [
        c
        for c in cases
        if (not a.suite or c.suite == a.suite)
        and (not a.id or c.id in a.id)
        and (not a.split or c.split == a.split)
    ][: a.limit]
    if (
        not cases
        or (a.id and set(a.id) != {c.id for c in cases})
        or (
            a.official
            and (
                a.split != "test"
                or a.id
                or a.limit
                or any(c.review != "approved" for c in cases)
            )
        )
    ):
        raise ValueError(
            "no selected cases or official run requires complete approved test split"
        )
    meta = manifest(a, path, cases)
    root = PRIVATE if a.private else ROOT / "eval"
    folder = root / "runs" / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True, mode=0o700)
    print(folder, flush=True)
    limits = {"calls": a.calls, "tokens": a.tokens, "output_limit": 2048}
    if a.usd:
        limits["tokens"] = min(a.tokens, int(a.usd * 1e6 / a.max_rate))

    def charge(u):
        limits["calls"] -= u["requests"]
        limits["tokens"] -= u["reserved"]
        if a.max_rate and not u["unknown"] and not u["errors"]:
            u["estimated_usd"] = (u["input"] + u["output"]) * a.max_rate / 1e6

    rows = []
    if a.mode == "offline":
        with ThreadPoolExecutor(max_workers=a.workers) as pool:
            observations = pool.map(
                lambda c: trial(c, stream=a.stream),
                [c for c in cases for _ in range(a.repeat)],
            )
    for c in cases:
        for repeat in range(1, a.repeat + 1):
            if a.mode != "offline" and min(limits["calls"], limits["tokens"]) <= 0:
                o = {"error": "budget"}
            else:
                o = (
                    next(observations)
                    if a.mode == "offline"
                    else trial(c, a.mode, a.stream, **limits)
                )
            if "error" in o and a.mode != "offline":
                limits["calls"] = 0
            if "usage" in o:
                charge(o["usage"])
                if a.mode != "offline":
                    o["degraded"] = any(
                        "启发式" in w or ("降级" in w and "本地 jobs.json" not in w)
                        for t in o.get("turns", [])
                        for w in t["warnings"]
                    )
                if a.judge and c.rubric and o.get("turns"):
                    evaluate(c, o, limits)
                    charge(o["judge_usage"])
            s = score(c, o)
            if o.get("error") == "budget":
                s["status"] = "budget"
            row = dict(
                id=c.id,
                suite=c.suite,
                family=c.family,
                repeat=repeat,
                label=c.expect.get("intent"),
                obs=o,
                input={"turns": c.turns, "resume": c.resume},
                expect=c.expect,
                **s,
            )
            if a.private:
                row["input"] = {}
                row["expect"] = {}
                row["obs"] = {
                    k: v for k, v in o.items() if k in ("usage", "ms", "intent")
                }
            else:
                row = json.loads(redact(json.dumps(row, ensure_ascii=False)))
            rows.append(row)
            with (folder / "records.jsonl").open("a", encoding="utf8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(c.id, s["status"], s["fail"], flush=True)
    stats = report.write(folder, meta, rows)
    if a.langfuse:
        try:
            report.sync(rows, folder.name)
        except Exception as exc:  # noqa: BLE001 - optional SDK must not invalidate local results
            print("Langfuse sync failed:", type(exc).__name__)
    print(json.dumps(stats, ensure_ascii=False))
    if a.strict and stats["status"].get("pass", 0) != len(rows):
        raise SystemExit(1)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    imp = sub.add_parser("import-private")
    imp.add_argument("file", type=Path)
    imp.add_argument("--confirm", action="store_true")
    runp = sub.add_parser("run")
    runp.add_argument(
        "--mode", choices=["offline", "standard", "online"], default="offline"
    )
    runp.add_argument("--workers", type=int, choices=range(1, 9), default=2)
    runp.add_argument(
        "--project-deepseek",
        action="store_true",
        help="Use project DeepSeek credentials for standard mode only",
    )
    runp.add_argument("--suite", choices=SUITES)
    runp.add_argument("--split", choices=["dev", "calibration", "test"])
    runp.add_argument("--id", action="append")
    runp.add_argument("--repeat", type=int, choices=[1, 3], default=1)
    for key in ("stream", "langfuse", "judge", "private", "strict", "official"):
        runp.add_argument("--" + key, action="store_true")
    for key in ("calls", "tokens", "limit"):
        runp.add_argument("--" + key, type=int)
    runp.set_defaults(calls=0, tokens=0)
    for key in ("usd", "max-rate"):
        runp.add_argument("--" + key, type=float)
    cmp = sub.add_parser("compare")
    for flag in ("base", "target"):
        cmp.add_argument("--" + flag, required=True)
    cmp.add_argument("--vary", action="append", default=[])
    cal = sub.add_parser("calibrate")
    cal.add_argument("folder")
    cal.add_argument("file", type=Path)
    a = p.parse_args()
    if a.cmd == "compare":
        print(report.compare(report.read(a.base), report.read(a.target), a.vary))
    elif a.cmd == "calibrate":
        print(report.calibrate(report.read(a.folder), a.file))
    elif a.cmd == "import-private":
        private_import(a)
    else:
        path = (PRIVATE if getattr(a, "private", False) else DATA) / "cases.jsonl"
        cases = load(path)
        if a.cmd == "validate":
            print(
                len(cases),
                "cases, AI reviewed:",
                sum(c.review == "ai_reviewed" for c in cases),
                "human approved:",
                sum(c.review == "approved" for c in cases),
            )
        else:
            run(a, cases, path)


if __name__ == "__main__":
    main()
