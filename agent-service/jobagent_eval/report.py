import html
import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean

from .metrics import summary


def write(folder, manifest, rows):
    folder.mkdir(parents=True, exist_ok=True)
    stats = summary(rows)
    by_suite = {
        s: summary([r for r in rows if r["suite"] == s])
        for s in sorted({r["suite"] for r in rows})
    }
    report = {"manifest": manifest, "summary": stats, "suites": by_suite, "rows": rows}
    (folder / "results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    title = (
        "JobAgent · "
        + manifest["mode"]
        + " · "
        + ("候选集试跑" if manifest["candidate"] else "已审核用例")
    )
    intro = f"总计 {len(rows)} 次 | 有效 {stats['valid']} 次 | 覆盖率 {stats['coverage']:.1%} | 已确认成功占比 {stats['lower_bound']:.1%}"
    lines = [
        "# " + title,
        intro,
        "仅比较同环境、同分区和同评分版本。模型裁判结果需另行校准。",
        "## 分项结果",
    ]
    for k, v in by_suite.items():
        lines.extend(
            [f"### {k} · {v['status']}", "| 指标 | 数值 | 样本量 |", "|---|---:|---:|"]
        )
        lines.extend(
            f"| {key} | {item['value']:.4f} | {item['n']} |"
            for key, item in v["metrics"].items()
        )
    lines += [
        "## 延迟与用量",
        str(stats["latency_ms"]),
        str(stats["usage"]),
        "## 逐条结果",
    ]
    details = []
    esc = html.escape
    for r in rows:
        info = f"{r['id']} #{r['repeat']} · {r['status']} · {','.join(r['fail'])}"
        lines.append("- " + info)
        details.append(f"""<details data-status="{esc(r["status"])}"><summary>{esc(info)}</summary>
        <pre>{esc(json.dumps(r, ensure_ascii=False, indent=2))}</pre></details>""")
    (folder / "report.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    page = """<!doctype html><html lang="zh"><meta charset="utf-8"><title>JobAgent 评测</title>
    <style>body{max-width:1060px;margin:4% auto;background:#f4f7fa;color:#172945;font:16px/1.65 system-ui}
    details,section{background:white;border:1px solid #dbe4ed;padding:12px;margin:6px;border-radius:8px}
    h1{border-left:6px solid #008873;padding-left:16px}summary{cursor:pointer}pre{white-space:pre-wrap;overflow-wrap:anywhere}
    [data-status=fail]{border-left:5px solid #bc4734}input{padding:10px;width:60%}</style>"""
    page += f"<h1>{esc(title)}</h1><section>{esc(intro)}</section>"
    page += """<style>table{width:100%;border-collapse:collapse}td,th{padding:7px;border-bottom:1px solid #e2e8ef;text-align:right;font-variant-numeric:tabular-nums}td:first-child,th:first-child{text-align:left}progress{accent-color:#008873;width:120px}small{color:#475569}</style>
    <section><h2>分项结果</h2><small>进度条表示通过数占计划数的比例。未评分项不计入有效样本。</small>
    <table><tr><th>维度</th><th>计划</th><th>通过</th><th>失败</th><th>其他</th><th>已确认成功</th></tr>"""
    for name, v in by_suite.items():
        counts = v["status"]
        page += f"""<tr><td>{esc(name)}</td><td>{v["total"]}</td><td>{counts.get("pass", 0)}</td>
        <td>{counts.get("fail", 0)}</td><td>{v["total"] - v["valid"]}</td>
        <td><progress value="{v["lower_bound"]}"></progress> {v["lower_bound"]:.1%}</td></tr>"""
    page += "</table></section>"
    for name, v in by_suite.items():
        page += f"<details><summary>{esc(name)} · 指标与分母</summary><table>"
        for key, item in v["metrics"].items():
            page += f"<tr><td>{esc(key)}</td><td>{item['value']:.4f}</td><td>n = {item['n']}</td></tr>"
        page += "</table></details>"
    page += (
        "<details><summary>版本、用量与延迟</summary><pre>"
        + esc(
            json.dumps(
                [manifest, stats["usage"], stats["latency_ms"]],
                ensure_ascii=False,
                indent=2,
            )
        )
        + "</pre></details><h2>逐条证据</h2>"
    )
    page += "<input placeholder=\"筛选用例编号、状态或失败项\" oninput=\"document.querySelectorAll('details').forEach(d=>d.hidden=!d.querySelector('summary').textContent.includes(this.value))\">"
    (folder / "report.html").write_text(
        page + "".join(details) + "</html>", encoding="utf8"
    )
    return stats


def read(folder):
    return json.loads((Path(folder) / "results.json").read_text(encoding="utf8"))


def compare(a, b, variables):
    if not set(variables) <= {"model", "code", "prompt"}:
        raise ValueError("invalid variable")
    for k, v in a["manifest"].items():
        if k not in {"date", "sync", *variables} and b["manifest"].get(k) != v:
            raise ValueError("incompatible: " + k)
    if a["manifest"]["mode"] == "online":
        raise ValueError("online runs are diagnostic")

    def indexed(report):
        return {(r["id"], r["repeat"]): r for r in report["rows"]}

    left, right = indexed(a), indexed(b)
    if left.keys() != right.keys():
        raise ValueError("different samples")
    families = defaultdict(list)
    for k, x in left.items():
        y = right[k]
        if {x["status"], y["status"]} <= {"pass", "fail"}:
            families[x["family"]].append(
                int(y["status"] == "pass") - int(x["status"] == "pass")
            )
    groups = list(families.values())
    if not groups:
        raise ValueError("no valid pairs")

    def avg(gs):
        return mean(v for group in gs for v in group)

    rng = random.Random(42)
    boot = sorted(avg(rng.choices(groups, k=len(groups))) for _ in range(1000))
    return {
        "pairs": sum(map(len, groups)),
        "families": len(groups),
        "delta": avg(groups),
        "ci95": [boot[24], boot[974]] if len(groups) > 1 else None,
    }


def calibrate(data, path):
    rows = {
        f"{r['id']}:{r['repeat']}": r for r in data["rows"] if r["obs"].get("judge")
    }
    if not rows:
        raise ValueError("no judge scores")
    if not path.exists():
        with path.open("x", encoding="utf8") as f:
            for k, r in rows.items():
                f.write(
                    json.dumps(
                        {
                            "id": k,
                            "input": r["input"],
                            "reply": r["obs"]["turns"][-1]["text"],
                            "rating": None,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        return {"blind_review": len(rows)}
    labels = [json.loads(x) for x in path.read_text(encoding="utf8").splitlines()]
    if not labels or len({x["id"] for x in labels}) != len(labels):
        raise ValueError("missing or duplicate labels")
    diffs = []
    for x in labels:
        r = rows[x["id"]]
        if (
            type(x["rating"]) != int
            or not 1 <= x["rating"] <= 5
            or x["reply"] != r["obs"]["turns"][-1]["text"]
        ):
            raise ValueError("invalid review")
        diffs.append(abs(x["rating"] - r["obs"]["judge"]["rating"]))
    return {"n": len(diffs), "exact": diffs.count(0) / len(diffs), "mae": mean(diffs)}


def sync(rows, run_id):
    from langfuse import Langfuse

    client = Langfuse()
    if not client.auth_check():
        raise RuntimeError("Langfuse authentication")
    for r in rows:
        with client.start_as_current_observation(
            name=r["suite"],
            metadata={"run": run_id, "case": r["id"], "status": r["status"]},
        ) as span:
            for k, v in r["metrics"].items():
                client.create_score(name=k, value=float(v), trace_id=span.trace_id)
    client.flush()
