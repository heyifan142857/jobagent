from __future__ import annotations

import logging
import uuid

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.auth.deps import get_current_user
from app.auth.security import CurrentUser, create_access_token, create_user
from app.config import get_settings
from app.main import app


@pytest.fixture
def real_auth():
    saved = app.dependency_overrides.pop(get_current_user, None)
    yield
    if saved is not None:
        app.dependency_overrides[get_current_user] = saved


def _register(client: TestClient, username: str | None = None) -> tuple[str, str, dict]:
    uname = username or f"user_{uuid.uuid4().hex[:10]}"
    resp = client.post("/api/auth/register", json={"username": uname, "password": "Passw0rd!234", "displayName": uname})
    assert resp.status_code == 201, resp.text
    data = resp.json()["user"]
    token = create_access_token(
        CurrentUser(
            id=data["id"],
            username=data["username"],
            display_name=data["displayName"],
            role=data["role"],
            token_version=1,
        )
    )
    return data["id"], token, data


def _auth_client(token: str) -> TestClient:
    client = TestClient(app)
    client.headers["Authorization"] = f"Bearer {token}"
    return client


def test_auth_register_login_cookie_and_revocation(real_auth):
    with TestClient(app) as client:
        uid, _, user = _register(client, "alice_auth")
        assert user["username"] == "alice_auth"
        assert client.get("/api/auth/me").json()["user"]["id"] == uid

        assert client.post("/api/auth/register", json={"username": "ALICE_auth", "password": "Passw0rd!234"}).status_code == 409
        assert client.post("/api/auth/register", json={"username": "a", "password": "Passw0rd!234"}).status_code == 400
        assert client.post("/api/auth/register", json={"username": "shortpw1", "password": "123"}).status_code == 400
        assert client.post("/api/auth/login", json={"username": "alice_auth", "password": "wrong-pass"}).status_code == 401

        with TestClient(app) as bearer_client:
            r = client.post("/api/auth/login", json={"username": "alice_auth", "password": "Passw0rd!234"})
            assert r.status_code == 200
        assert bearer_client.get("/api/auth/me").status_code == 401

        # Password change bumps token_version and invalidates previously issued Bearer tokens.
        assert client.post("/api/auth/password", json={"oldPassword": "Passw0rd!234", "newPassword": "NewPassw0rd!99"}).status_code == 200
        stale_token = create_access_token(CurrentUser(id=uid, username="alice_auth", display_name="alice_auth", role="user", token_version=1))
        with _auth_client(stale_token) as stale:
            assert stale.get("/api/auth/me").status_code == 401
        assert client.get("/api/auth/me").status_code == 200


def test_unauthenticated_and_legacy_routes_blocked(real_auth):
    with TestClient(app) as anon:
        assert anon.get("/api/chat/sessions").status_code == 401
        assert anon.get("/api/resumes").status_code == 401
        assert anon.get("/api/interviews").status_code == 401
        assert anon.get("/api/memory/profile").status_code == 401
        assert anon.get("/api/rag/collections").status_code == 401
        assert anon.post("/api/chat", json={"message": "hi"}).status_code == 401
        assert anon.post("/agent/chat", json={"message": "hi"}).status_code == 401
        assert anon.get("/health").status_code == 200
        assert anon.get("/api/auth/me").status_code == 401


def test_cross_user_isolation_matrix(real_auth):
    store = __import__("app.backend_store", fromlist=["get_backend_store"]).get_backend_store()
    settings = get_settings()

    a_id, a_token, _ = _register(TestClient(app), "iso_alice")
    b_id, b_token, _ = _register(TestClient(app), "iso_bob")

    # Seed user A's resources directly with explicit owner id.
    a_sid = store.create_conversation(
        {"conversation_messages": [{"role": "user", "content": "A的秘密会话内容"}]}, user_id=a_id
    )
    b_sid = store.create_conversation({"conversation_messages": [{"role": "user", "content": "B的会话"}]}, user_id=b_id)
    a_asset = store.save_resume_asset(
        candidate_id=None, source_type="UPLOAD", session_id=a_sid, title="A简历", rendered_markdown="张三 Java 技能", user_id=a_id
    )
    b_asset = store.save_resume_asset(
        candidate_id=None, source_type="UPLOAD", title="B简历", rendered_markdown="李四 Go 技能", user_id=b_id
    )
    a_iv = store.create_interview_session(
        candidate_id=None, target_job_id=None, status="in_progress", plan_summary="A面试",
        current_question="Q1", overall_score=None, resume_text="张三", candidate={"name": "张三"},
        turns=[{"speaker": "interviewer", "content": "Q1"}], user_id=a_id,
    )
    a_ppu = store.create_pending_profile_update(
        source_type="test", operation="update", path="skills", new_value=["Rust"], user_id=a_id, session_id=a_sid
    )
    store.save_user_profile({"skills": ["Java"], "basicInfo": {"name": "张三"}}, user_id=a_id)
    store.save_user_profile({"skills": ["Go"], "basicInfo": {"name": "李四"}}, user_id=b_id)
    a_task = store.create_rag_import_task(task_id="rag_task_a_iso", collection_name="private_a", source_type="url", total_items=1, user_id=a_id)

    with _auth_client(b_token) as b_client, _auth_client(a_token) as a_client:
        # Sessions list/get/patch/delete/bulk-delete isolation
        b_list = b_client.get("/api/chat/sessions").json()
        assert [s["id"] for s in b_list] == [b_sid]
        assert b_client.get(f"/api/chat/sessions/{a_sid}").status_code == 404
        assert b_client.patch(f"/api/chat/sessions/{a_sid}", json={"title": "被篡改"}).status_code == 404
        assert b_client.post(f"/api/chat/sessions/{a_sid}/archive").status_code == 404
        assert b_client.delete(f"/api/chat/sessions/{a_sid}").status_code == 404
        assert store.get_conversation(a_sid, user_id=a_id) is not None

        b_client.delete("/api/chat/sessions")
        assert store.get_conversation(a_sid, user_id=a_id) is not None
        assert store.get_conversation(b_sid, user_id=b_id) is None

        # Resumes isolation
        b_resumes = b_client.get("/api/resumes").json()
        items = b_resumes if isinstance(b_resumes, list) else b_resumes.get("resumes") or b_resumes.get("items") or []
        assert all(r.get("id") != a_asset for r in items)
        assert b_client.get(f"/api/resumes/{a_asset}").status_code == 404
        assert b_client.patch(f"/api/resumes/{a_asset}", json={"title": "hack"}).status_code == 404
        assert b_client.post(f"/api/resumes/{a_asset}/default").status_code == 404
        assert b_client.post(f"/api/resumes/{a_asset}/archive").status_code == 404
        b_client.delete("/api/resumes")
        assert store.get_resume_asset(a_asset, user_id=a_id) is not None
        assert store.get_resume_asset(b_asset, user_id=b_id) is None

        # Interviews isolation
        assert all(x["sessionId"] != a_iv for x in b_client.get("/api/interviews").json())
        assert b_client.get(f"/api/interviews/{a_iv}").status_code == 404
        assert b_client.patch(f"/api/interviews/{a_iv}", json={"title": "hack"}).status_code in (404, 400, 405)
        assert b_client.post(f"/api/interviews/{a_iv}/archive").status_code == 404

        # Memory endpoints must not be reachable via another sessionId
        assert b_client.get(f"/api/memory/pending?sessionId={a_sid}").status_code == 404
        assert b_client.get(f"/api/memory/events?sessionId={a_sid}").status_code == 404
        assert b_client.post(f"/api/memory/pending/{a_ppu['id']}/accept").status_code == 404
        assert b_client.post(f"/api/memory/pending/{a_ppu['id']}/reject").status_code == 404
        b_profile = b_client.get("/api/memory/profile").json()
        profile_obj = b_profile.get("profile") or b_profile
        assert profile_obj.get("userId") == b_id or b_profile.get("userId") == b_id or "Go" in str(b_profile)

        # A's data still intact after all attempts
        a_pending = a_client.get("/api/memory/pending").json()["items"]
        assert any(item["id"] == a_ppu["id"] for item in a_pending)
        assert store.get_rag_import_task("rag_task_a_iso", user_id=a_id) is not None

        # RAG imports and public collection permissions
        assert all(t["taskId"] != a_task["taskId"] for t in b_client.get("/api/rag/imports").json()["tasks"])
        assert b_client.get(f"/api/rag/imports/{a_task['taskId']}").status_code == 404
        pub = settings.rag_default_collection
        assert b_client.delete(f"/api/rag/collections/{pub}").status_code == 403
        assert b_client.patch(f"/api/rag/collections/{pub}", json={"description": "hack"}).status_code == 403

        # Upload task ownership
        from app.upload_tasks import _tasks, register_upload_task

        register_upload_task("upl_task_a_iso", session_id=a_sid, owner_id=a_id)
        assert b_client.get("/api/resumes/upload-status/upl_task_a_iso").status_code == 404
        assert a_client.get("/api/resumes/upload-status/upl_task_a_iso").status_code == 200
        _tasks.pop("upl_task_a_iso", None)


def test_same_name_resume_memory_isolated_by_account(real_auth):
    store = __import__("app.backend_store", fromlist=["get_backend_store"]).get_backend_store()
    uid_a = str(uuid.uuid4())
    uid_b = str(uuid.uuid4())
    sid_a = store.create_conversation({"candidate": {"name": "张三"}}, user_id=uid_a)
    sid_b = store.create_conversation({"candidate": {"name": "张三"}}, user_id=uid_b)
    store.save_user_profile({"basicInfo": {"name": "张三"}, "skills": ["Java"]}, user_id=uid_a)
    store.save_user_profile({"basicInfo": {"name": "张三"}, "skills": ["Rust"]}, user_id=uid_b)

    snap_a = store.load_memory_snapshot(session_id=sid_a, account_user_id=uid_a)
    snap_b = store.load_memory_snapshot(session_id=sid_b, account_user_id=uid_b)
    assert snap_a["userId"] == uid_a and snap_b["userId"] == uid_b
    assert "Java" in snap_a["userProfile"]["skills"]
    assert "Rust" not in snap_a["userProfile"]["skills"]
    assert "Rust" in snap_b["userProfile"]["skills"]
    assert "Java" not in snap_b["userProfile"]["skills"]


def test_rls_blocks_cross_user_and_unset_context():
    from app.db import get_admin_engine
    from sqlalchemy import text

    uid_a, uid_b = str(uuid.uuid4()), str(uuid.uuid4())
    with get_admin_engine().begin() as admin:
        admin.execute(
            text("insert into conversation_session(user_id, context_json) values (:u, '{}'::jsonb)"),
            {"u": uid_a},
        )
        admin.execute(
            text("insert into conversation_session(user_id, context_json) values (:u, '{}'::jsonb)"),
            {"u": uid_b},
        )

    from app.db import get_engine

    with get_engine().connect() as pooled:
        conn = pooled.connection.driver_connection
        with conn.transaction():
            # No app.user_id set -> strict 0 rows under RLS
            assert conn.execute("select count(*) from conversation_session").fetchone()[0] == 0
        with conn.transaction():
            conn.execute("select set_config('app.user_id', %s, true)", (uid_a,))
            assert conn.execute("select count(*) from conversation_session").fetchone()[0] == 1
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(
                    "insert into conversation_session(user_id, context_json) values (%s, '{}'::jsonb)",
                    (uid_b,),
                )


def test_user_llm_quota_blocks_and_counts(real_auth, monkeypatch):
    from app.quota import LlmQuotaExceeded
    from app.llm import NarrativeEngine
    from app.db import request_user_id_var
    from unittest.mock import MagicMock
    from langchain_core.messages import AIMessage

    user = create_user(f"quota_{uuid.uuid4().hex[:8]}", "Passw0rd!234")
    with get_admin_engine_for_test().begin() as conn:
        from sqlalchemy import text

        conn.execute(text("update users set daily_llm_call_quota = 2 where id = cast(:u as uuid)"), {"u": user.id})

    engine = NarrativeEngine.__new__(NarrativeEngine)
    engine.settings = get_settings()
    engine._warnings = []
    engine.mode = "llm"
    engine._consecutive_failures = 0
    fake_llm = MagicMock()
    fake_llm.invoke.return_value = AIMessage(
        content="你好", usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}
    )
    engine._llm = fake_llm

    token = request_user_id_var.set(user.id)
    try:
        assert engine.render("sys", "hi", lambda: "fallback") == "你好"
        assert engine.render("sys", "hi", lambda: "fallback") == "你好"
        with pytest.raises(LlmQuotaExceeded):
            engine.render("sys", "hi", lambda: "fallback")
        assert fake_llm.invoke.call_count == 2
    finally:
        request_user_id_var.reset(token)


def get_admin_engine_for_test():
    from app.db import get_admin_engine

    return get_admin_engine()


def test_log_redaction_masks_pii_and_tokens():
    from app.logging_config import RedactingFormatter

    fmt = RedactingFormatter("%(message)s")
    record = logging.LogRecord(
        name="test", level=logging.INFO, pathname=__file__, lineno=1,
        msg=(
            "phone=13812345678 email=zhangsan@example.com jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart "
            'data={"password":"topsecret99"} dsn=postgresql+psycopg://u:secretpw@localhost:5432/db '
            "Authorization: Bearer abc.def.ghi"
        ),
        args=None, exc_info=None,
    )
    out = fmt.format(record)
    for secret in ("13812345678", "zhangsan@example.com", "eyJhbGciOiJIUzI1NiJ9", "topsecret99", "secretpw", "abc.def.ghi"):
        assert secret not in out
    assert "138****5678" in out


def test_quota_returns_http_429(real_auth, monkeypatch):
    from app.quota import LlmQuotaExceeded
    from fastapi import FastAPI
    from app.main import llm_quota_exceeded_handler

    mini = FastAPI()
    mini.add_exception_handler(LlmQuotaExceeded, llm_quota_exceeded_handler)

    @mini.get("/quota-probe")
    def probe():
        raise LlmQuotaExceeded("今日模型调用次数已达上限（2 次），请明天再试")

    with TestClient(mini, raise_server_exceptions=False) as client:
        r = client.get("/quota-probe")
        assert r.status_code == 429
        assert "上限" in r.json()["detail"]


def test_resume_upload_binds_profile_to_authenticated_account_not_resume_name(real_auth):
    with TestClient(app) as base:
        a_id, a_token, _ = _register(base)
        b_id, b_token, _ = _register(base)

    resume_text = (
        "姓名：张三丰\n"
        "求职意向：Java 后端开发工程师\n"
        "技能：Java、Spring Boot、MySQL\n"
        "项目经历\n- 负责订单系统接口开发与性能优化\n"
    )
    with _auth_client(a_token) as a_client, _auth_client(b_token) as b_client:
        uploaded = a_client.post(
            "/api/resumes/parse-upload",
            files={"file": ("resume.md", resume_text.encode("utf-8"), "text/markdown")},
        )
        assert uploaded.status_code == 200, uploaded.text
        body = uploaded.json()
        assert body["persistStatus"] == "completed"
        assert body["assetId"]
        assert body["profileUserId"] == a_id

        profile_a = a_client.get("/api/memory/profile")
        assert profile_a.status_code == 200
        assert profile_a.json()["profile"]["userId"] == a_id
        assert "Spring Boot" in profile_a.json()["profile"]["skills"] or "java" in str(profile_a.json()["profile"]["skills"]).lower()

        profile_b = b_client.get("/api/memory/profile")
        assert profile_b.status_code == 200
        assert profile_b.json()["profile"]["userId"] == b_id
        assert profile_b.json()["profile"]["skills"] == []
