"""Offline acceptance scenarios for the local two-account demo."""
import json
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import create_engine, text

from app.auth.security import create_user
from app.backend_store import get_backend_store
from app.db import ContextThreadPoolExecutor, get_admin_engine, get_engine, request_user_id_var, session_scope
from app.llm import NarrativeEngine
from app.quota import LlmQuotaExceeded, reserve_llm_call


def test_transactions_reject_missing_and_mismatched_owners():
    store = get_backend_store()
    a, b = str(uuid4()), str(uuid4())
    for factory in (store._tx, session_scope):
        with pytest.raises(PermissionError), factory():
            pytest.fail("missing owner")
    with store._tx(a), pytest.raises(PermissionError), store._tx(b):
        pytest.fail("nested scope changed owner")
    store.create_conversation({}, user_id=a)
    pool = create_engine(get_engine().url, pool_size=1, max_overflow=0)
    try:
        for uid, count in ((a, 1), (b, 0)):
            with session_scope(uid, engine=pool) as conn:
                conn.execute(text("select set_config('app.bypass_rls','true',true)"))
                assert conn.scalar(text("select count(*) from conversation_session")) == count
        with pool.connect() as conn:
            assert conn.scalar(text("select count(*) from conversation_session")) == 0
    finally:
        pool.dispose()


def test_agent_worker_context_and_private_retrieval(monkeypatch):
    from app.rag import management, retriever
    from app.rag.types import KnowledgeHit

    store = get_backend_store()
    a, b = str(uuid4()), str(uuid4())
    settings = retriever.get_settings()
    monkeypatch.setattr(settings, "rag_enabled", True)
    monkeypatch.setattr(settings, "siliconflow_api_key", "mock")
    docs = {}
    for uid, role in ((a, "Java-A"), (b, "Python-B")):
        store.save_user_profile({"skills": [role]}, user_id=uid)
        store.change_memory_note(uid, None, role, None)
        docs[management.physical_collection_name("private", uid)] = role

    def search(self, query, *, collections, top_k):
        return [KnowledgeHit(k, k, "CV", "", docs[k], "", 1.0, k) for k in collections]

    monkeypatch.setattr(retriever.KnowledgeRetriever, "__init__", lambda self, settings: None)
    monkeypatch.setattr(retriever.KnowledgeRetriever, "search_many", search)
    monkeypatch.setattr(management.ChromaKnowledgeStore, "__init__", lambda self, settings: None)
    monkeypatch.setattr(management.ChromaKnowledgeStore, "list_collections", lambda self: [
        {"name": k, "metadata": {"description": v}} for k, v in docs.items()
    ])

    assert management.list_managed_rag_collections() == []
    with pytest.raises(PermissionError):
        management.physical_collection_name(next(iter(docs)))

    def context():
        snapshot = store.load_memory_snapshot()
        return (snapshot["userProfile"]["skills"], store.memory_notes(snapshot["userId"]),
                management.enabled_rag_catalog_text(), retriever.search_knowledge("CV")["results"])

    with ContextThreadPoolExecutor(max_workers=1) as executor:
        for uid, other, own, foreign in ((a, b, "Java-A", "Python-B"), (b, a, "Python-B", "Java-A")):
            token = request_user_id_var.set(uid)
            try:
                with pytest.raises(PermissionError):
                    store.read_user_profile(other)
                with pytest.raises(PermissionError):
                    management.physical_collection_name("private", other)
                with pytest.raises(PermissionError), session_scope(admin=True):
                    pytest.fail("admin scope opened from a request")
                for part in executor.submit(context).result(timeout=10):
                    assert own in str(part) and foreign not in str(part)
            finally:
                request_user_id_var.reset(token)


@pytest.fixture
def limited_user():
    uid = create_user("demo_" + uuid4().hex[:10], "Test-only-1234").id
    with get_admin_engine().begin() as conn:
        conn.execute(text("update users set daily_llm_call_quota=1 where id=cast(:id as uuid)"), {"id": uid})
    token = request_user_id_var.set(uid)
    try:
        yield uid
    finally:
        request_user_id_var.reset(token)


def usage(uid):
    with session_scope(uid) as conn:
        return tuple(conn.execute(text(
            "select llm_calls,prompt_tokens,completion_tokens from user_llm_usage where usage_date=current_date"
        )).one())


def test_last_call_reserved_before_provider_returns(limited_user):
    engine = NarrativeEngine()
    engine.mode = "llm"
    engine._llm = Mock()
    started, release = Event(), Event()

    def invoke(messages):
        started.set()
        assert release.wait(10)
        return AIMessage(content="ok", usage_metadata={"input_tokens": 3, "output_tokens": 2, "total_tokens": 5})

    engine._llm.invoke.side_effect = invoke
    with ContextThreadPoolExecutor(max_workers=5) as pool:
        first = pool.submit(engine.render, "s", "q", str)
        try:
            assert started.wait(5)
            others = [pool.submit(engine.render, "s", "q", str) for _ in range(4)]
            for attempt in others:
                with pytest.raises(LlmQuotaExceeded):
                    attempt.result(timeout=5)
        finally:
            release.set()
        assert first.result() == "ok"
    assert engine._llm.invoke.call_count == 1
    assert usage(limited_user) == (1, 3, 2)


def test_failure_refund_and_partial_stream_close(limited_user):
    engine = NarrativeEngine()
    engine.mode = "llm"
    engine._llm = Mock()
    engine._llm.invoke.side_effect = RuntimeError("provider unavailable")
    assert engine.render("s", "q", lambda: "fallback") == "fallback"
    assert usage(limited_user) == (0, 0, 0)
    engine._llm.stream.return_value = iter([AIMessage(content="part")])
    stream = engine.render_stream("s", "q", str)
    assert next(stream) == "part"
    stream.close()
    assert usage(limited_user) == (1, 1, 1)


def test_settlement_is_idempotent(limited_user):
    reservation = reserve_llm_call()
    reservation.finish((4, 7))
    reservation.finish((4, 7))
    reservation.finish()
    assert usage(limited_user) == (1, 4, 7)


def test_execution_log_excludes_private_content(tmp_path, caplog):
    from app.agent.execution_logger import AgentExecutionLogger

    caplog.set_level("DEBUG", logger="app.agent.execution_logger")
    logger = AgentExecutionLogger(log_dir=str(tmp_path))
    secret = "synthetic-private-CV 13812345678"
    logger.log_task_start(secret, secret)
    logger.log_tool_call("search", {"query": secret})
    logger.log_task_end(secret, 1)
    raw = (tmp_path / "agent-execution.jsonl").read_text()
    assert json.loads(raw.splitlines()[1])["data"]["tool"] == "search"
    for value in ("synthetic-private-CV", "13812345678"):
        assert value not in raw + caplog.text


def test_import_rejects_another_accounts_physical_collection():
    from app.rag.imports import run_rag_import_task
    from app.rag.management import physical_collection_name

    a, b = str(uuid4()), str(uuid4())
    with pytest.raises(PermissionError):
        run_rag_import_task(
            task_id="foreign", user_id=a, source_type="upload",
            logical_collection_name="private", collection_name=physical_collection_name("private", b),
        )


def test_token_threshold_blocks_next_call(limited_user):
    with get_admin_engine().begin() as conn:
        conn.execute(text(
            "update users set daily_llm_call_quota=-1, daily_token_quota=10 where id=cast(:id as uuid)"
        ), {"id": limited_user})
    reserve_llm_call().finish((4, 6))
    with pytest.raises(LlmQuotaExceeded, match="Token"):
        reserve_llm_call()
    assert usage(limited_user) == (1, 4, 6)
