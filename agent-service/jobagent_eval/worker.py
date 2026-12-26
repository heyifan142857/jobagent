"""One disposable process per trial. No user configuration or cached app state."""

import json
import os
import socket
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from .schema import DATA, ROOT


def isolate(mode):
    from app.config import Settings, get_settings

    Settings.model_config["env_file"] = None
    os.environ.setdefault(
        "DATABASE_URL",
        "postgresql+psycopg://jobagent_app:jobagent_app_pw@127.0.0.1:15432/jobagent_eval",
    )
    os.environ.setdefault(
        "DATABASE_ADMIN_URL",
        "postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent_eval",
    )
    from sqlalchemy.engine import make_url

    for key in ("DATABASE_URL", "DATABASE_ADMIN_URL"):
        if make_url(os.environ[key]).database != "jobagent_eval":
            raise RuntimeError("unexpected evaluation database")
    get_settings.cache_clear()
    os.environ.update(
        JOBAGENT_AGENT_LOG_DIR=str(Path.cwd() / "logs"),
        JOBAGENT_DATA_DIR=str(ROOT / "data"),
        RAG_CHROMA_DIR=str(Path.cwd() / "index"),
        AGENT_EXECUTION_LOG_ENABLED="false",
        ANONYMIZED_TELEMETRY="False",
    )
    hosts = set()
    if mode != "offline":
        hosts.add(urlsplit(os.environ["LLM_BASE_URL"]).hostname)
    if mode == "online":
        hosts.add(urlsplit(os.environ["EXTERNAL_JOBS_SEARCH_URL"]).hostname)
    local_names = {"localhost", "127.0.0.1", "::1"}
    local_ips = {"127.0.0.1", "::1"}
    allowed = {r[4][0] for h in hosts if h for r in socket.getaddrinfo(h, None)} | local_ips

    def guard(event, args):
        if (
            event == "socket.connect"
            and isinstance(args[1], tuple)
            and args[1][0] not in allowed
        ):
            raise PermissionError("network blocked")
        if event == "socket.getaddrinfo" and args[0] not in hosts | allowed | local_names:
            raise PermissionError("DNS blocked")

    sys.addaudithook(guard)


def _cleanup_trial_rows(user_id: str) -> None:
    from sqlalchemy import text

    from app.db import get_admin_engine

    tables = (
        "interview_turn", "interview_session", "match_report", "resume_asset",
        "conversation_session", "candidate_profile", "user_portrait",
        "memory_history_boundary", "memory_note", "user_profile",
        "user_profile_event", "tool_call_log", "agent_tool_config",
        "user_memory_config", "pending_profile_update", "rag_collection_config",
        "rag_import_task", "user_llm_usage",
    )
    try:
        engine = get_admin_engine(os.environ["DATABASE_ADMIN_URL"])
        with engine.begin() as conn:
            for table in tables:
                conn.execute(text(f"DELETE FROM {table} WHERE user_id = :uid"), {"uid": user_id})
    except Exception:
        import logging

        logging.getLogger(__name__).warning("eval trial cleanup failed for %s", user_id)


def retrieve(query):
    # Frozen lexical embedding baseline, actual Chroma upsert and JobAgent retrieval.
    from app.rag.retriever import KnowledgeRetriever
    from app.rag.types import TextChunk

    corpus = json.loads((DATA / "corpus.json").read_text())
    vocab = sorted(set("".join(corpus.values()).lower()))

    class Fixed:
        def embed_query(self, text):
            return [float(x in text.lower()) for x in vocab] + [0.01]

    provider = Fixed()
    from app.config import get_settings

    baseline = get_settings().model_copy(update={"rag_strategy": "dense"})
    retriever = KnowledgeRetriever(settings=baseline, embedding_provider=provider)
    chunks = [
        TextChunk(k, k, v, k, "", "", "", 1, 1, {"doc_id": k, "title": k})
        for k, v in corpus.items()
    ]
    retriever.store.upsert_chunks(
        "benchmark", chunks, [provider.embed_query(c.text) for c in chunks]
    )
    return [h.id for h in retriever.search(query, collection="benchmark", top_k=5)]


def visible_resume(payload):
    """Capture the user-visible clarification card, never the internal prompt or trace."""
    resume = payload.get("resume") or {}
    if resume.get("status") == "needs_input":
        return [
            {
                k: v
                for k, v in q.items()
                if k
                in {
                    "question",
                    "message",
                    "hint",
                    "answerOptions",
                    "projectName",
                    "anchorText",
                }
                and v
            }
            for q in resume.get("needsUserInput", [])
        ]
    for key in ("optimizedResume", "targetedResume", "reviewPreviewResume"):
        if (resume.get(key) or {}).get("markdown"):
            return resume[key]["markdown"]
    return None


async def chat(case, stream):
    import asyncio
    from uuid import uuid4

    import httpx

    from app.auth.deps import get_current_user, make_current_user_override
    from app.auth.security import CurrentUser
    from app.main import app

    # Bound ASGI loop wake-up latency on hosts without socketpair notifications.
    async def tick():
        while True:
            await asyncio.sleep(0.02)

    heartbeat = asyncio.create_task(tick())
    from app.agent.chat_tool_runtime import ChatToolRuntime
    from app.agent.multi_agent.orchestrator import MultiAgentOrchestrator
    from app.backend_store import get_backend_store

    run_user_id = str(uuid4())
    eval_user = CurrentUser(
        id=run_user_id,
        username="eval_runner",
        display_name="eval_runner",
        role="user",
        token_version=1,
        daily_llm_call_quota=-1,
        daily_token_quota=-1,
    )
    store = get_backend_store()
    from sqlalchemy.engine import make_url

    if make_url(store.database_url).database != "jobagent_eval":
        raise RuntimeError("unexpected evaluation database")
    app.dependency_overrides[get_current_user] = make_current_user_override(eval_user)
    roles = [case["role"]] if case["role"] else []
    for name in case.get("disabled", []):
        store.set_agent_tool_enabled(tool_name=name, enabled=False, user_id=run_user_id)
    store.save_user_profile({"careerGoals": {"targetRoles": roles}}, user_id=run_user_id)
    calls, stages, turns = [], [], []
    execute = ChatToolRuntime.execute_events
    collect = MultiAgentOrchestrator._collect_stage

    def capture(self, name, arguments, *args, **kwargs):
        start = time.monotonic()
        entry = {
            "id": len(calls) + 1,
            "name": name,
            "turn": len(turns) + 1,
            "args": json.loads(json.dumps(arguments, default=str)),
            "status": "error",
        }
        calls.append(entry)
        try:
            result = yield from execute(self, name, arguments, *args, **kwargs)
            entry["status"] = "ok" if self._tool_result_success(result) else "failed"
            entry["result"] = (
                sorted(result) if isinstance(result, dict) else type(result).__name__
            )
            return result
        finally:
            entry["ms"] = round(1000 * (time.monotonic() - start), 2)

    def stage(self, item, *args, **kwargs):
        entry = {
            "kind": item.task_kind,
            "depends": item.depends_on,
            "turn": len(turns) + 1,
            "status": "error",
        }
        stages.append(entry)
        result = yield from collect(self, item, *args, **kwargs)
        entry["status"] = result.status
        return result

    try:
        with (
            patch.object(ChatToolRuntime, "execute_events", capture),
            patch.object(MultiAgentOrchestrator, "_collect_stage", stage),
        ):
            async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
                ) as client:
                sid = None
                for i, message in enumerate(case["turns"]):
                    if case["fresh_last"] and i == len(case["turns"]) - 1:
                        sid = None
                    body = {
                        "message": message,
                        "sessionId": sid,
                        "resumeText": case["resume"] if i == 0 and case["resume"] else None,
                    }
                    zone = timezone(timedelta(hours=8))
                    clock_start = datetime.now(zone)
                    response = await client.post(
                        "/api/chat" + ("/stream" if stream else ""), json=body
                    )
                    response.raise_for_status()
                    if stream:
                        data = [json.loads(line) for line in response.text.splitlines()]
                        payload = data[-1]["result"]
                    else:
                        payload = response.json()
                    sid = payload["sessionId"]
                    ctx = store.get_conversation(sid, user_id=run_user_id)["context"]
                    matches = (payload.get("match") or {}).get("matches") or []
                    turns.append(
                        {
                            "clock": [
                                clock_start.isoformat(),
                                datetime.now(zone).isoformat(),
                            ],
                            "text": payload["message"],
                            "resume_card": visible_resume(payload)
                            if case["suite"] == "generation"
                            else None,
                            "action": bool(payload["actions"]),
                            "match": bool(matches),
                            "first_title": (matches[0].get("job") or {}).get("title")
                            if matches
                            else None,
                            "action_types": [
                                x.get("actionType") for x in payload["actions"]
                            ],
                            "resume": bool(payload["resume"]),
                            "target": ctx.get("working_memory", {}).get("targetRole", ""),
                            "roles": store.read_user_profile(user_id=run_user_id)["careerGoals"][
                                "targetRoles"
                            ],
                            "warnings": payload.get("warnings", []),
                        }
                    )
    finally:
        heartbeat.cancel()
        app.dependency_overrides.pop(get_current_user, None)
        _cleanup_trial_rows(run_user_id)
    return {"turns": turns, "calls": calls, "stages": stages}


def run(req):
    case = req["case"]
    isolate(req["mode"])
    from app.agent.tools import catalog

    from .transport import meter

    # External web calls have deterministic synthetic responses; jobs use
    # the application's public mock files unless explicitly run online.
    def search(query, **kwargs):
        return {
            "query": query,
            "count": 1,
            "results": [
                {
                    "title": "样例校招",
                    "url": "https://example.org/jobs",
                    "content": "秋季招聘包含开发、测试和产品岗位。",
                }
            ],
        }

    def fetch(url, **kwargs):
        return {
            "url": url,
            "title": "样例校招",
            "content": "开发岗位要求 Python 与 SQL。",
        }

    catalog._run_web_search = search
    catalog._run_fetch_webpage = fetch
    start = time.monotonic()
    with meter(req) as usage:
        if case["suite"] == "intent":
            from app.agent.intent_gate import classify_intent
            from app.llm import NarrativeEngine

            result = classify_intent(
                message=case["turns"][0],
                context_summary="",
                engine=NarrativeEngine(),
                max_plan_steps=6,
            )
            out = {
                "intent": result.intent,
                "source": result.source,
                "plan": result.plan,
            }
        elif case["suite"] == "retrieval":
            out = {"docs": retrieve(case["turns"][0])}
        else:
            import asyncio

            out = asyncio.run(chat(case, req["stream"]))
    return dict(**out, usage=usage, ms=round((time.monotonic() - start) * 1000, 2))


if __name__ == "__main__":
    req = json.load(sys.stdin)
    Path("result.json").write_text(
        json.dumps(run(req), ensure_ascii=False, default=str)
    )
