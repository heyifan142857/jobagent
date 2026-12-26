from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import event

from app.backend_store import get_backend_store
from app.db import get_engine, request_user_id_var
from app.main import app

EXPECTED_SESSION_KEYS = {
    "id",
    "candidateId",
    "title",
    "summary",
    "archivedAt",
    "pinnedAt",
    "stage",
    "tags",
    "createdAt",
    "updatedAt",
    "displayProfile",
    "portrait",
    "agentPreferences",
}


def test_session_list_shape_order_filters_and_portrait_sources():
    store = get_backend_store()
    token = request_user_id_var.set("default-user")
    try:
        normal_id = store.create_conversation(
            {
                "conversation_messages": [{"role": "user", "content": "聊聊后端岗位"}],
                "memory_sharing_enabled": True,
                "candidate": {"name": "张三", "skills": ["Python"], "targetRole": "后端工程师"},
            },
            title="普通对话",
            user_id="default-user",
        )
        store.update_portrait(
            session_id=normal_id,
            summary="存储层画像摘要",
            skills=["Python", "Django"],
            target_roles=["后端工程师"],
            user_id="default-user",
        )
        pinned_id = store.create_conversation(
            {
                "conversation_messages": [{"role": "user", "content": "置顶会话"}],
                "memory_sharing_enabled": False,
                "candidate": {"name": "李四", "skills": ["Go"], "targetRole": "Go 工程师"},
            },
            title="置顶会话",
            user_id="default-user",
        )
        store.update_conversation_metadata(pinned_id, pinned=True, user_id="default-user")
        store.create_conversation(
            {"conversation_messages": [], "candidate": {"name": "空会话"}},
            title="空对话不应展示",
            user_id="default-user",
        )
        archived_id = store.create_conversation(
            {
                "conversation_messages": [{"role": "user", "content": "已归档消息"}],
                "memory_sharing_enabled": True,
            },
            title="已归档会话",
            user_id="default-user",
        )
        store.archive_conversation(archived_id, archived=True, user_id="default-user")
    finally:
        request_user_id_var.reset(token)

    client = TestClient(app)
    resp = client.get("/api/chat/sessions", params={"limit": 20})
    assert resp.status_code == 200, resp.text
    rows = resp.json()
    ids = [row["id"] for row in rows]
    assert ids[0] == pinned_id
    assert normal_id in ids
    assert archived_id not in ids
    assert all(row["title"] != "空对话不应展示" for row in rows)
    assert all(set(row.keys()) == EXPECTED_SESSION_KEYS for row in rows)

    normal_row = next(row for row in rows if row["id"] == normal_id)
    assert normal_row["portrait"]["skills"] == ["Python", "Django"]
    assert normal_row["portrait"]["summary"] == "存储层画像摘要"
    pinned_row = next(row for row in rows if row["id"] == pinned_id)
    assert pinned_row["portrait"]["skills"] == []

    archived_resp = client.get("/api/chat/sessions", params={"includeArchived": True, "limit": 20})
    assert archived_resp.status_code == 200
    assert archived_id in [row["id"] for row in archived_resp.json()]


def test_session_list_sql_count_constant_and_isolated_under_real_auth():
    from app.auth.deps import get_current_user

    saved = app.dependency_overrides.pop(get_current_user, None)
    try:
        with TestClient(app) as base:
            users = []
            for _ in range(2):
                r = base.post(
                    "/api/auth/register",
                    json={"username": f"listq_{uuid.uuid4().hex[:8]}", "password": "Passw0rd!234"},
                )
                assert r.status_code == 201, r.text
                u = r.json()["user"]
                users.append((u["id"], _access_token_for(u)))
        uid_a, token_a = users[0]
        uid_b, token_b = users[1]
        store = get_backend_store()
        for i in range(20):
            store.create_conversation(
                {
                    "conversation_messages": [{"role": "user", "content": f"用户A的消息 {i}"}],
                    "memory_sharing_enabled": True,
                    "candidate": {"name": "候选人A", "skills": ["Java"], "targetRole": "后端"},
                },
                title=f"账号A会话 {i}",
                user_id=uid_a,
            )
        for i in range(5):
            store.create_conversation(
                {"conversation_messages": [{"role": "user", "content": f"用户B的消息 {i}"}]},
                title=f"账号B会话 {i}",
                user_id=uid_b,
            )

        engine = get_engine(store.database_url)
        counts = {"selects": 0, "total_sql": 0}

        def count_stmt(conn, cursor, statement, parameters, context, executemany):
            counts["total_sql"] += 1
            s = statement.lstrip().lower()
            if s.startswith("select") and "set_config" not in s:
                counts["selects"] += 1

        event.listen(engine, "before_cursor_execute", count_stmt)
        try:
            with TestClient(app) as client:
                for limit in (10, 20):
                    counts["selects"] = 0
                    counts["total_sql"] = 0
                    r = client.get(
                        "/api/chat/sessions",
                        params={"limit": limit},
                        headers={"Authorization": f"Bearer {token_a}"},
                    )
                    assert r.status_code == 200, r.text
                    body = r.json()
                    assert len(body) == limit
                    assert all(row["title"].startswith("账号A会话") for row in body)
                    assert counts["selects"] <= 4, f"limit={limit} selects={counts['selects']}"
                    assert counts["total_sql"] <= 8, f"limit={limit} total_sql={counts['total_sql']}"

                r_b = client.get("/api/chat/sessions", headers={"Authorization": f"Bearer {token_b}"})
                assert r_b.status_code == 200
                assert len(r_b.json()) == 5
                assert all(row["title"].startswith("账号B会话") for row in r_b.json())
        finally:
            event.remove(engine, "before_cursor_execute", count_stmt)
    finally:
        if saved is not None:
            app.dependency_overrides[get_current_user] = saved


def _access_token_for(user: dict) -> str:
    from app.auth.security import CurrentUser, create_access_token

    return create_access_token(
        CurrentUser(
            id=user["id"],
            username=user["username"],
            display_name=user["displayName"],
            role=user["role"],
            token_version=1,
        )
    )


def test_cross_session_history_chunks_use_batch_conversation_lookup():
    from app.agent.cross_session_retrieval import load_history_chunks

    store = get_backend_store()
    token = request_user_id_var.set("default-user")
    try:
        for i in range(10):
            store.create_conversation(
                {
                    "session_summary": f"第 {i} 次讨论 Java 面试准备",
                    "memory_sharing_enabled": True,
                    "profile_user_id": "default-user",
                    "conversation_messages": [{"role": "user", "content": f"面试准备 {i}"}],
                },
                title=f"历史会话 {i}",
                user_id="default-user",
            )
        engine = get_engine(store.database_url)
        conv_selects = {"count": 0}

        def on_stmt(conn, cursor, statement, parameters, context, executemany):
            s = statement.lstrip().lower()
            if s.startswith("select") and "conversation_session" in s and "count(" not in s:
                conv_selects["count"] += 1

        event.listen(engine, "before_cursor_execute", on_stmt)
        try:
            chunks = load_history_chunks(
                store, profile_user_id="default-user", limit=10
            )
        finally:
            event.remove(engine, "before_cursor_execute", on_stmt)
    finally:
        request_user_id_var.reset(token)
    assert chunks
    assert conv_selects["count"] <= 3, f"conversation SELECTs={conv_selects['count']}"
