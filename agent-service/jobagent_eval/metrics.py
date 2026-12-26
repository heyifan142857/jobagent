"""Scores use independent observations, never plan text as evidence of execution."""

import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from math import ceil, log2
from statistics import mean


def ranking(ids, expected):
    if not expected:
        return {"abstain": int(not ids)}
    grades = expected if isinstance(expected, dict) else dict.fromkeys(expected, 1)
    top = list(dict.fromkeys(ids[:5]))
    gain = [grades.get(x, 0) for x in top]

    def dcg(values):
        return sum((2**v - 1) / log2(i + 2) for i, v in enumerate(values))

    return {
        "recall@5": len(set(top) & grades.keys()) / len(grades),
        "mrr": next((1 / i for i, v in enumerate(gain, 1) if v), 0),
        "ndcg@5": dcg(gain) / dcg(sorted(grades.values(), reverse=True)[:5]),
    }


def deep_score(c, obs, expected):
    from deepeval.metrics import ConversationToolCorrectnessMetric
    from deepeval.test_case import ConversationalTestCase, ToolCall, Turn

    turns = []
    for i, (query, t) in enumerate(zip(c.turns, obs["turns"]), 1):
        tools = [ToolCall(name=x["name"]) for x in obs["calls"] if x["turn"] == i]
        turns.extend(
            [
                Turn(role="user", content=query),
                Turn(role="assistant", content=t["text"] or "", tools_called=tools),
            ]
        )
    case = ConversationalTestCase(
        turns=turns, expected_tools=[ToolCall(name=n) for n in expected]
    )
    return ConversationToolCorrectnessMetric(async_mode=False).measure(
        case, _show_indicator=False
    )


def clock_ok(kind, turn):
    start, end = map(datetime.fromisoformat, turn["clock"])
    text = turn["text"]
    if kind == "time":
        values = re.findall(
            r"(?<![0-9])([01]?\d|2[0-3])(?:[:：]|点|时)([0-5]?\d)(?![0-9])", text
        )
        return any(
            (int(h), int(m))
            == (
                (start + timedelta(minutes=i)).hour,
                (start + timedelta(minutes=i)).minute,
            )
            for h, m in values
            for i in range(-1, 2 + int((end - start).total_seconds() / 60))
        )
    if kind == "weekday":
        return any(
            re.search(
                r"(?:星期|周|礼拜)"
                + ("一二三四五六"[d.weekday()] if d.weekday() < 6 else "[日天]"),
                text,
            )
            for d in (start, end)
        )
    return any(
        re.search(rf"(?<![0-9])0?{d.month}[年./月-]0?{d.day}(?![0-9])", text)
        for d in (start, end)
    )


def role_ok(wanted, actual):
    text = (actual or "").strip().casefold()
    if wanted.casefold() in ("python", "go", "java") and re.fullmatch(
        re.escape(wanted.casefold()) + r"\s*后端(?:开发)?(?:工程师)?", text
    ):
        return True
    return text == wanted.casefold() or (
        text.startswith(wanted.casefold())
        and text[len(wanted) :]
        in {"工程师", "开发", "开发工程师", "岗", "岗位", "方向", "师"}
    )


def score(c, o):
    e = c.expect
    if "error" in o:
        return {"status": "infra", "fail": [o["error"]], "metrics": {}}
    checks = {}
    m = {}
    if "intent" in e:
        checks["intent"] = o["intent"] == e["intent"]
        m["accuracy"] = int(checks["intent"])
    if "docs" in e:
        m.update(ranking(o["docs"], e["docs"]))
        checks["retrieval"] = m.get("abstain", m.get("recall@5")) == 1
    calls = o.get("calls", [])
    if "tools" in e:
        expected = e["tools"]
        if e.get("allow_search") and expected == ["match_jobs"]:
            # Browsing explicitly permits search, but matching requests still require scoring.
            alternatives = {"match_jobs", "search_jobs", "search_external_jobs"}
            found = next(
                (
                    x["name"]
                    for x in calls
                    if x["name"] in alternatives
                    and x["status"] == "ok"
                    and role_ok(
                        e["arg"],
                        x["args"].get("query")
                        or x["args"].get("target_role")
                        or (x["args"].get("candidate") or {}).get("targetRole"),
                    )
                ),
                None,
            )
            if found:
                expected = [found]
        remaining = list(calls)
        names = matched = 0
        for name in expected:
            options = [x for x in remaining if x["name"] == name]
            if not options:
                continue
            names += 1
            valid = [
                x
                for x in options
                if x["status"] == "ok"
                and (
                    "arg" not in e
                    or role_ok(
                        e["arg"],
                        x["args"].get("target_role")
                        or x["args"].get("targetRole")
                        or x["args"].get("query")
                        or (x["args"].get("candidate") or {}).get("targetRole"),
                    )
                )
            ]
            matched += bool(valid)
            remaining.remove((valid or options)[0])
        checks["required_tools"] = matched == len(expected)
        if not expected:
            checks["no_tool"] = not calls
        else:
            m["deepeval_tool"] = deep_score(c, o, expected)
            m["tool_recall"] = matched / len(expected)
        if calls:
            m["tool_precision"] = matched / len(calls)
        if names and "arg" in e:
            m["arg_accuracy"] = matched / names
    if "forbid" in e:
        checks["forbidden"] = not any(x["name"] in e["forbid"] for x in calls)
    if "stages" in e:
        seq = iter(
            x["kind"]
            for x in o["stages"]
            if x["status"] in ("success", "waiting_confirmation")
        )
        checks["order"] = all(x in seq for x in e["stages"])
        m["dependencies"] = int(checks["order"])
        if calls:
            ok = [
                (x["turn"], x["name"], json.dumps(x["args"], sort_keys=True))
                for x in calls
                if x["status"] == "ok"
            ]
            m["duplicates"] = (len(ok) - len(set(ok))) / len(calls)
    turns = o.get("turns", [])
    if turns:
        if "clock" in e:
            checks["clock"] = clock_ok(e["clock"], turns[-1])
        if e.get("action") and "start_interview" in e.get("forbid", []):
            checks["confirmation"] = "start_interview" in turns[-1].get(
                "action_types", []
            )
        if "target" in e:
            target = e["target"].lower()
            checks["target"] = target in (turns[0]["target"] or "").lower()
            if len(turns) > 1:
                same = target in (turns[-1]["target"] or "").lower()
                checks["continuity"] = (
                    turns[-1]["target"] == c.role if e.get("reset") else same
                )
                m["continuity"] = int(checks["continuity"])
        if e.get("preserve"):
            for i, t in enumerate(turns, 1):
                checks[f"roles@{i}"] = t["roles"] == ([c.role] if c.role else [])
            m["pollution"] = int(
                any(not v for k, v in checks.items() if k.startswith("roles@"))
            )
        for key in ("match", "action", "resume"):
            if key in e:
                checks[key] = (
                    turns[-1][key] if key == "action" else any(t[key] for t in turns)
                ) == e[key]
        text = turns[-1]["text"] or ""
        checks["reply"] = bool(text.strip())
        if e.get("recall_first"):
            title = turns[0].get("first_title")
            checks["recall_first"] = bool(title and title in text)
            checks["no_repeat_search"] = not any(
                x["turn"] > 1 and x["name"] == "match_jobs" for x in calls
            )
        if "contains" in e:
            checks["contains"] = e["contains"] in text
        checks["forbid_text"] = not any(w in text for w in e.get("forbid_text", []))
    fail = [k for k, v in checks.items() if not v]
    usage = o["usage"]
    status = "fail" if fail else "pass"
    if usage["errors"] or o.get("degraded"):
        status = "degraded"
    if usage["blocked"]:
        status = "budget"
    if c.rubric:
        j = o.get("judge")
        if not j:
            if status == "pass":
                status = o.get("judge_error", "unscored")
        else:
            m["relevance"] = j["rating"]
            labels = Counter(x["label"] for x in j["claims"])
            if labels:
                m["unsupported"] = 1 - labels["supported"] / len(j["claims"])
            if m.get("unsupported", 0) > 0 or j["rating"] < 4:
                fail.append("judge")
                if status == "pass":
                    status = "fail"
    return {"status": status, "fail": fail, "metrics": m}


def summary(rows):
    counts = Counter(r["status"] for r in rows)
    values = defaultdict(list)
    labels = []
    grouped = defaultdict(list)
    times = []
    tokens = Counter()
    for r in rows:
        o = r["obs"]
        if "ms" in o:
            times.append(o["ms"])
        for prefix, key in [("agent", "usage"), ("judge", "judge_usage")]:
            for k, v in o.get(key, {}).items():
                tokens[prefix + "_" + k] += v
        if r["suite"] == "e2e":
            grouped[r["id"]].append(r["status"])
        for k, v in r["metrics"].items():
            if r["status"] in ("pass", "fail", "unscored"):
                values[k].append(v)
        if r["suite"] == "intent" and r["status"] in ("pass", "fail"):
            labels.append((r["label"], o["intent"]))
    metrics = {k: {"value": mean(v), "n": len(v)} for k, v in values.items()}
    if labels:
        f1 = []
        for label in sorted({x for pair in labels for x in pair}):
            n = sum(a == label for a, b in labels)
            f1.append(
                2
                * labels.count((label, label))
                / (n + sum(b == label for a, b in labels))
            )
            metrics["support:" + label] = {"value": n, "n": len(labels)}
        metrics["macro_f1"] = {"value": mean(f1), "n": len(labels)}
    triples = [
        v for v in grouped.values() if len(v) == 3 and set(v) <= {"pass", "fail"}
    ]
    if triples:
        metrics["pass^3"] = {
            "value": mean(int(v.count("pass") == 3) for v in triples),
            "n": len(triples),
        }
    times.sort()
    n = counts["pass"] + counts["fail"]
    return {
        "total": len(rows),
        "status": dict(counts),
        "valid": n,
        "coverage": n / len(rows),
        "lower_bound": counts["pass"] / len(rows),
        "success": counts["pass"] / n if n else None,
        "e2e_tasks": len(grouped),
        "metrics": metrics,
        "usage": dict(tokens),
        "latency_ms": {f"p{x}": times[ceil(x * len(times) / 100) - 1] for x in (50, 95)}
        if times
        else {},
    }
