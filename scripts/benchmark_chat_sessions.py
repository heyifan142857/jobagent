"""Benchmark GET /api/chat/sessions query counts and latency in a disposable database.

Usage:
    agent-service/.venv/bin/python scripts/benchmark_chat_sessions.py --label before
    agent-service/.venv/bin/python scripts/benchmark_chat_sessions.py --label after
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from sqlalchemy import event

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "agent-service"
HOST_PORT = "127.0.0.1:15432"
APP_PW = "jobagent_app_pw"
OWNER_DSN = f"postgresql://jobagent_owner:jobagent_owner_pw@{HOST_PORT}/postgres"


def percentile(sorted_values: list[float], q: float) -> float:
    return sorted_values[max(0, math.ceil(q * len(sorted_values)) - 1)]


def summarize_latencies(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "mean_ms": round(statistics.mean(values), 3),
        "p50_ms": round(percentile(ordered, 0.50), 3),
        "p95_ms": round(percentile(ordered, 0.95), 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--warmup", type=int, default=15)
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--port", type=int, default=18091)
    args = parser.parse_args()

    db_name = f"jobagent_demo_{uuid4().hex}"
    admin_url = f"postgresql+psycopg://jobagent_owner:jobagent_owner_pw@{HOST_PORT}/{db_name}"
    app_url = f"postgresql+psycopg://jobagent_app:{APP_PW}@{HOST_PORT}/{db_name}"

    os.environ["DATABASE_URL"] = app_url
    os.environ["DATABASE_ADMIN_URL"] = admin_url
    os.environ["LLM_API_KEY"] = ""
    os.environ["SILICONFLOW_API_KEY"] = ""
    sys.path.insert(0, str(SERVICE))

    import uvicorn
    import httpx
    from app.auth.security import create_access_token, create_user
    from app.backend_store import get_backend_store
    from app.db import close_engines, request_user_id_var
    from app.db_migrate import ensure_pg_ready
    from app.main import app

    result_path = ROOT / "eval" / "runs" / f"chat_sessions_bench_{args.label}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        ensure_pg_ready(admin_url, APP_PW)

        import random

        rng = random.Random(42)
        user = create_user(f"bench_{uuid4().hex[:10]}", "Passw0rd!234", "基准用户")
        token = create_access_token(user)
        uid_token = request_user_id_var.set(user.id)
        store = get_backend_store()
        session_ids: list[int] = []
        try:
            sample_snippets = [
                "我在做一个订单系统，用 Spring Boot 提供下单接口，想突出我负责的链路设计和稳定性工作。",
                "这个项目的瓶颈主要在库存扣减和重复提交上，当时我们用 Redis 分布式锁加唯一索引解决幂等。",
                "请帮我对比一下这两个岗位的要求，看看我的技能标签和项目描述还缺哪些关键词。",
                "面试官如果追问 QPS 怎么压测出来的，我应该怎么说明数据口径和测试环境呢？",
            ]
            for i in range(145):
                is_empty = 21 <= i <= 25 or 55 <= i <= 58
                messages = []
                if not is_empty:
                    for m in range(20):
                        role = "user" if m % 2 == 0 else "assistant"
                        text = sample_snippets[(i + m) % len(sample_snippets)]
                        messages.append({"role": role, "content": f"[{i}-{m}] {text}"})
                ctx: dict = {
                    "conversation_messages": messages,
                    "memory_sharing_enabled": True,
                    "candidate": {"name": "林同学", "targetRole": "Java 后端工程师", "skills": ["Java", "Spring Boot"]},
                }
                if i % 2 == 0 and not is_empty:
                    ctx["portrait"] = {
                        "summary": f"会话 {i} 的记忆摘要",
                        "skills": ["Java", "Redis"],
                        "targetRoles": ["后端工程师"],
                    }
                sid = store.create_conversation(ctx, title=f"求职练习会话 {i}")
                session_ids.append(sid)
                if i % 3 == 0:
                    store.update_portrait(
                        session_id=sid,
                        summary=f"画像摘要 {i}",
                        skills=["Java", "Spring Boot", "MySQL"][: 1 + (i % 3)],
                        target_roles=["Java 后端工程师"],
                    )
        finally:
            request_user_id_var.reset(uid_token)

        from sqlalchemy import text

        with store._engine.begin() as conn:
            for rank, sid in enumerate(session_ids):
                conn.execute(
                    text(
                        "update conversation_session "
                        "set updated_at = now() - make_interval(secs => :off), "
                        "pinned_at = case when :ispinned then now() - make_interval(secs => :poff) else null end "
                        "where id = :id"
                    ),
                    {
                        "off": rank * 10 + 60,
                        "ispinned": rank < 3,
                        "poff": rank * 10 + 5,
                        "id": sid,
                    },
                )

        from app.main import app as fastapi_app

        engine = store._engine
        counters = {"total_sql": 0, "select_sql": 0, "set_config": 0, "tx_begin": 0, "tx_commit": 0}

        def on_statement(conn, cursor, statement, parameters, context, executemany):
            s = statement.lstrip().lower()
            counters["total_sql"] += 1
            if s.startswith("select") and "set_config" not in s:
                counters["select_sql"] += 1
            if "set_config" in s:
                counters["set_config"] += 1

        def on_begin(conn):
            counters["tx_begin"] += 1

        def on_commit(conn):
            counters["tx_commit"] += 1

        event.listen(engine, "before_cursor_execute", on_statement)
        event.listen(engine, "begin", on_begin)
        event.listen(engine, "commit", on_commit)

        config = uvicorn.Config(fastapi_app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)
        server = uvicorn.Server(config)
        server_thread = threading.Thread(target=server.run, daemon=True)
        server_thread.start()
        deadline = time.time() + 20
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        if not server.started:
            raise RuntimeError("Benchmark uvicorn server failed to start")

        measurements: dict[str, dict] = {}
        response_sample = None
        response_sha256 = None

        try:
            with httpx.Client(timeout=30.0) as client:
                base_url = f"http://127.0.0.1:{args.port}/api/chat/sessions"
                headers = {"Authorization": f"Bearer {token}"}
                for limit in (20, 50):
                    for _ in range(args.warmup):
                        r = client.get(base_url, params={"limit": limit}, headers=headers)
                        r.raise_for_status()

                    latencies: list[float] = []
                    per_req_sql: list[float] = []
                    per_req_select: list[float] = []
                    per_req_setcfg: list[float] = []
                    per_req_tx: list[float] = []

                    for idx in range(args.requests):
                        for k in counters:
                            counters[k] = 0
                        start = time.perf_counter()
                        r = client.get(base_url, params={"limit": limit}, headers=headers)
                        elapsed_ms = (time.perf_counter() - start) * 1000
                        r.raise_for_status()
                        if idx == 0 and limit == 20:
                            response_sample = r.json()
                            stable = [
                                {k: v for k, v in row.items() if k not in ("createdAt", "updatedAt", "pinnedAt")}
                                for row in response_sample
                            ]
                            canonical = json.dumps(stable, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
                            response_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
                        latencies.append(elapsed_ms)
                        per_req_sql.append(counters["total_sql"])
                        per_req_select.append(counters["select_sql"])
                        per_req_setcfg.append(counters["set_config"])
                        per_req_tx.append(counters["tx_commit"])

                    measurements[f"limit_{limit}"] = {
                        "returned_sessions": len(response_sample) if limit == 20 else len(r.json()),
                        "latency": summarize_latencies(latencies),
                        "avg_total_sql_per_request": round(statistics.mean(per_req_sql), 2),
                        "avg_select_sql_per_request": round(statistics.mean(per_req_select), 2),
                        "avg_set_config_per_request": round(statistics.mean(per_req_setcfg), 2),
                        "avg_transactions_committed_per_request": round(statistics.mean(per_req_tx), 2),
                        "min_total_sql": min(per_req_sql),
                        "max_total_sql": max(per_req_sql),
                    }
        finally:
            server.should_exit = True
            server_thread.join(timeout=10)
            event.remove(engine, "before_cursor_execute", on_statement)
            event.remove(engine, "begin", on_begin)
            event.remove(engine, "commit", on_commit)
            close_engines()

        payload = {
            "label": args.label,
            "db_name": db_name,
            "seed_sessions_total": len(session_ids),
            "requests_per_limit": args.requests,
            "warmup_per_limit": args.warmup,
            "response_sha256_limit20": response_sha256,
            "response_sample_limit20": response_sample,
            "measurements": measurements,
        }
        result_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(json.dumps({k: v for k, v in payload.items() if k != "response_sample_limit20"}, ensure_ascii=False, indent=2))
        print(f"Saved to {result_path}")
        return 0
    finally:
        close_engines()
        with psycopg.connect(OWNER_DSN, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db_name)))
        print(f"Dropped temporary database {db_name}")


if __name__ == "__main__":
    sys.exit(main())
