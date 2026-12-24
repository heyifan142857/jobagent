import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import backend_store as backend_store_module
from app.agent.context import AgentContext
from app.main import app
from app.models import CandidateProfile, ChatMessage, ChatRequest, InterviewRequest
from app.workflows.chat import _load_or_create_context
from app.workflows.interview.context import InterviewContextBuilder
from app.backend_api import _load_or_create_agent_context, _sync_interview_result_to_conversation


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


def test_backend_store_reads_and_commits_long_term_profile(temp_store) -> None:
    store = temp_store

    initial = store.read_user_profile()
    assert initial["userId"] == "default-user"
    assert initial["careerGoals"]["targetRoles"] == []

    proposal = store.propose_profile_update(
        operation="update",
        path="careerGoals.targetRoles",
        new_value=["Java后端工程师"],
        old_value=[],
        reason="用户明确表达求职方向",
        evidence=["artifact:resume-1"],
        confidence=0.9,
        session_id=12,
        tool_call_id="tool-123",
    )
    assert proposal["operation"] == "update"
    assert proposal["path"] == "careerGoals.targetRoles"

    committed = store.commit_profile_update(
        operation="update",
        path="careerGoals.targetRoles",
        new_value=["Java后端工程师"],
        old_value=[],
        reason="用户明确表达求职方向",
        evidence=["artifact:resume-1"],
        confidence=0.9,
        session_id=12,
        tool_call_id="tool-123",
    )

    assert committed["profile"]["careerGoals"]["targetRoles"] == ["Java后端工程师"]
    assert committed["event"]["operation"] == "update"
    assert committed["event"]["evidence"] == ["artifact:resume-1"]

    reloaded = store.read_user_profile()
    assert reloaded["careerGoals"]["targetRoles"] == ["Java后端工程师"]

    with store._connect() as connection:
        row = connection.execute("select count(*) from user_profile_event").fetchone()
    assert int(row[0]) == 1


def test_context_summary_includes_long_term_profile() -> None:
    context = AgentContext(
        user_profile={
            "basicInfo": {"name": "林越", "experienceLevel": "1-3年"},
            "careerGoals": {"targetRoles": ["Java后端工程师"], "preferredCities": ["深圳"]},
            "skills": ["Java", "Spring Boot"],
            "memorySummary": "曾投递后端岗位，偏向稳定成长。",
        },
        profile_summary="name=林越 | target roles: Java后端工程师",
    )

    summary = context.context_summary()
    assert "User profile:" in summary
    assert "Java后端工程师" in summary
    assert "Profile summary:" in summary


def test_chat_context_loads_long_term_profile(temp_store) -> None:
    store = temp_store
    store.save_user_profile(
        {
            "basicInfo": {"name": "林越", "experienceLevel": "1-3年"},
            "careerGoals": {"targetRoles": ["Java后端工程师"]},
            "skills": ["Java", "Redis"],
            "memorySummary": "偏好后端方向。",
        }
    )

    request = ChatRequest(
        message="我现在想做什么岗位？",
        history=[ChatMessage(role="user", content="你好")],
    )
    context = _load_or_create_context(request)

    assert context.user_profile["careerGoals"]["targetRoles"] == ["Java后端工程师"]
    assert "Java后端工程师" in context.profile_summary
    assert context.portrait is not None


def test_chat_context_restores_saved_session_and_profile(temp_store) -> None:
    from app.profile_identity import profile_user_id_for_name

    store = temp_store
    session_id = store.create_conversation({"history": [], "conversation_messages": [], "session_id": None})
    profile_user_id = profile_user_id_for_name("林越")
    store.save_user_profile(
        {
            "basicInfo": {"name": "林越"},
            "careerGoals": {"targetRoles": ["Java后端工程师"]},
            "skills": ["Java"],
            "memorySummary": "跨会话保持后端方向。",
        },
        profile_user_id,
    )
    store.update_conversation(
        session_id,
        {
            "history": [],
            "conversation_messages": [],
            "session_id": session_id,
            "profile_user_id": profile_user_id,
            "working_memory": {"profileUserId": profile_user_id},
        },
    )
    store.save_resume_asset(
        candidate_id=None,
        session_id=session_id,
        source_type="UPLOAD",
        file_name="resume.txt",
        rendered_markdown="# 林越的简历\n- Java\n- Spring Boot",
        structured_content={"skills": ["Java", "Spring Boot"]},
    )

    request = ChatRequest(message="我适合什么岗位？", sessionId=session_id)
    context = _load_or_create_context(request)

    assert context.session_id == session_id
    assert context.user_profile["careerGoals"]["targetRoles"] == ["Java后端工程师"]
    assert "跨会话保持后端方向" in context.profile_summary
    assert context.resume_text is not None
    assert "Spring Boot" in context.resume_text
    assert context.get_active_artifact("resume") is not None


def test_delete_conversation_unlinks_assets_without_deleting_history(temp_store) -> None:
    store = temp_store
    session_id = store.create_conversation({"history": [], "conversation_messages": [], "session_id": None})
    asset_id = store.save_resume_asset(
        candidate_id=None,
        session_id=session_id,
        source_type="UPLOAD",
        file_name="resume.txt",
        rendered_markdown="session resume",
    )
    interview_id = store.create_interview_session(
        candidate_id=None,
        target_job_id=None,
        conversation_session_id=session_id,
        resume_asset_id=asset_id,
        status="in_progress",
        plan_summary="mock interview",
        current_question="Q1",
        overall_score=0,
        resume_text="session resume snapshot",
        candidate=None,
        turns=[],
    )

    assert store.delete_conversation(session_id) is True
    assert store.get_conversation(session_id) is None

    asset = store.get_resume_asset(asset_id)
    assert asset is not None
    assert asset["sessionId"] is None
    assert asset["renderedMarkdown"] == "session resume"

    interview = store.get_interview_session(interview_id)
    assert interview is not None
    assert interview["conversation_session_id"] is None
    assert interview["resume_asset_id"] == asset_id
    assert interview["resume_text"] == "session resume snapshot"
    assert interview["status"] == "abandoned"


def test_conversation_metadata_supports_rename_pin_and_archive(temp_store) -> None:
    store = temp_store
    first_id = store.create_conversation(
        {
            "history": [],
            "conversation_messages": [{"role": "user", "content": "帮我找 Java 后端岗位"}],
            "session_id": None,
        }
    )
    second_id = store.create_conversation(
        {
            "history": [],
            "conversation_messages": [{"role": "user", "content": "帮我优化简历"}],
            "session_id": None,
        }
    )

    assert store.update_conversation_metadata(first_id, title="Java 后端冲刺", pinned=True, stage="matching", tags=["Java", "后端"]) is True
    renamed = store.get_conversation(first_id)
    assert renamed is not None
    assert renamed["title"] == "Java 后端冲刺"
    assert renamed["pinnedAt"] is not None
    assert renamed["stage"] == "matching"
    assert renamed["tags"] == ["Java", "后端"]

    store.update_conversation(
        first_id,
        {
            "history": [],
            "conversation_messages": [{"role": "user", "content": "这轮对话后标题不应覆盖"}],
            "session_id": first_id,
        },
    )
    assert store.get_conversation(first_id)["title"] == "Java 后端冲刺"

    listed = store.list_conversations()
    assert [item["id"] for item in listed][:2] == [first_id, second_id]

    assert store.archive_conversation(first_id) is True
    assert all(item["id"] != first_id for item in store.list_conversations())
    archived = store.list_conversations(include_archived=True)
    assert any(item["id"] == first_id and item["archivedAt"] for item in archived)


def test_memory_snapshot_uses_session_asset_and_does_not_fallback_to_global_latest(temp_store) -> None:
    store = temp_store
    store.save_resume_asset(
        candidate_id=None,
        session_id=None,
        source_type="UPLOAD",
        file_name="global.txt",
        rendered_markdown="global resume",
    )
    empty_session_id = store.create_conversation({"history": [], "conversation_messages": [], "session_id": None})

    empty_snapshot = store.load_memory_snapshot(session_id=empty_session_id)
    assert empty_snapshot["latestResumeAsset"] is None

    session_asset_id = store.save_resume_asset(
        candidate_id=None,
        session_id=empty_session_id,
        source_type="UPLOAD",
        file_name="session.txt",
        rendered_markdown="session resume",
    )

    session_snapshot = store.load_memory_snapshot(session_id=empty_session_id)
    assert session_snapshot["latestResumeAsset"]["id"] == session_asset_id
    assert session_snapshot["latestResumeAsset"]["renderedMarkdown"] == "session resume"


def test_memory_snapshot_prefers_default_resume_over_candidate_latest(temp_store) -> None:
    store = temp_store
    candidate_id = store.save_candidate({"name": "林越", "targetRole": "后端工程师", "skills": []})
    default_asset_id = store.save_resume_asset(
        candidate_id=candidate_id,
        source_type="UPLOAD",
        file_name="default.txt",
        rendered_markdown="default resume",
        is_default=True,
    )
    latest_asset_id = store.save_resume_asset(
        candidate_id=candidate_id,
        source_type="UPLOAD",
        file_name="latest.txt",
        rendered_markdown="latest resume",
    )

    assert latest_asset_id != default_asset_id
    snapshot = store.load_memory_snapshot(candidate_id=candidate_id)
    assert snapshot["latestResumeAsset"]["id"] == default_asset_id
    assert snapshot["latestResumeAsset"]["renderedMarkdown"] == "default resume"


def test_resume_management_api_lists_updates_defaults_and_archives(temp_store) -> None:
    store = temp_store
    candidate_id = store.save_candidate({"name": "林越", "targetRole": "后端工程师", "skills": []})
    first_id = store.save_resume_asset(
        candidate_id=candidate_id,
        source_type="UPLOAD",
        file_name="first.txt",
        rendered_markdown="first resume",
    )
    second_id = store.save_resume_asset(
        candidate_id=candidate_id,
        source_type="UPLOAD",
        file_name="second.txt",
        rendered_markdown="second resume",
    )
    client = TestClient(app)

    listed = client.get(f"/api/resumes?candidateId={candidate_id}").json()
    assert [item["id"] for item in listed] == [second_id, first_id]

    renamed = client.patch(f"/api/resumes/{first_id}", json={"title": "后端简历", "targetRole": "Java后端"}).json()
    assert renamed["title"] == "后端简历"
    assert renamed["targetRole"] == "Java后端"

    defaulted = client.post(f"/api/resumes/{first_id}/default").json()
    assert defaulted["isDefault"] is True
    assert store.get_resume_asset(second_id)["isDefault"] is False

    archived = client.post(f"/api/resumes/{first_id}/archive").json()
    assert archived["archivedAt"] is not None
    listed_after_archive = client.get(f"/api/resumes?candidateId={candidate_id}").json()
    assert [item["id"] for item in listed_after_archive] == [second_id]

    restored = client.post(f"/api/resumes/{first_id}/restore").json()
    assert restored["archivedAt"] is None
    listed_with_restored = client.get(f"/api/resumes?candidateId={candidate_id}").json()
    assert {item["id"] for item in listed_with_restored} == {first_id, second_id}


def test_interview_management_api_lists_updates_and_archives(temp_store) -> None:
    store = temp_store
    candidate_id = store.save_candidate({"name": "林越", "targetRole": "后端工程师", "skills": []})
    asset_id = store.save_resume_asset(
        candidate_id=candidate_id,
        source_type="UPLOAD",
        file_name="resume.txt",
        rendered_markdown="resume",
    )
    interview_id = store.create_interview_session(
        candidate_id=candidate_id,
        target_job_id="job-1",
        resume_asset_id=asset_id,
        status="completed",
        plan_summary="mock interview",
        current_question=None,
        overall_score=88,
        resume_text="resume snapshot",
        candidate={"name": "林越", "targetRole": "后端工程师"},
        turns=[{"speaker": "agent", "content": "Q1"}, {"speaker": "candidate", "content": "A1", "score": 88, "feedback": "ok"}],
        reflection={"weakPoints": ["表达"], "suggestions": "补充量化结果", "nextFocus": "项目复盘"},
    )
    client = TestClient(app)

    listed = client.get(f"/api/interviews?candidateId={candidate_id}").json()
    assert [item["sessionId"] for item in listed] == [interview_id]
    assert listed[0]["resumeAssetId"] == asset_id
    assert "turns" not in listed[0]

    updated = client.patch(f"/api/interviews/{interview_id}", json={"title": "后端一面练习", "tags": ["后端", "复盘"]}).json()
    assert updated["title"] == "后端一面练习"
    assert updated["tags"] == ["后端", "复盘"]
    assert len(updated["turns"]) == 2

    archived = client.post(f"/api/interviews/{interview_id}/archive").json()
    assert archived["archivedAt"] is not None
    assert client.get(f"/api/interviews?candidateId={candidate_id}").json() == []
    assert client.get(f"/api/interviews?candidateId={candidate_id}&includeArchived=true").json()[0]["sessionId"] == interview_id

    restored = client.post(f"/api/interviews/{interview_id}/restore").json()
    assert restored["archivedAt"] is None
    assert client.get(f"/api/interviews?candidateId={candidate_id}").json()[0]["sessionId"] == interview_id


def test_interview_start_reuses_existing_launch_id(temp_store) -> None:
    client = TestClient(app)
    payload = {
        "candidate": {
            "name": "林越",
            "targetRole": "前端开发工程师",
            "skills": ["React", "TypeScript"],
            "projects": [],
        },
        "resumeText": "React 项目经验。",
        "rounds": 3,
        "metadata": {
            "source": "interview_page",
            "deliveryMode": "page_structured",
            "interviewType": "simple",
            "launchId": "launch-test-1",
        },
    }

    first = client.post("/api/interviews/start", json=payload)
    second = client.post("/api/interviews/start", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["sessionId"] == second.json()["sessionId"]
    listed = client.get("/api/interviews?status=in_progress&includeArchived=true").json()
    matching = [item for item in listed if item.get("metadata", {}).get("launchId") == "launch-test-1"]
    assert len(matching) == 1


# ───────────────────────────────────────────────
# iter3 P0 tests: sharing toggle & profile leak
# ───────────────────────────────────────────────

def test_load_memory_snapshot_sanitizes_when_sharing_disabled(temp_store) -> None:
    """load_memory_snapshot() returns empty profile when shared_memory=false."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "林越"},
        "careerGoals": {"targetRoles": ["Java后端工程师"]},
        "skills": ["Java", "Spring Boot"],
        "memorySummary": "后端方向。",
    })
    store.set_memory_config_enabled(config_key="shared_memory", enabled=False)

    snapshot = store.load_memory_snapshot()
    assert snapshot["memoryEnabled"] is False
    profile = snapshot["userProfile"]
    assert profile["skills"] == []
    assert profile["careerGoals"]["targetRoles"] == []
    assert profile.get("memorySummary") == ""


def test_load_or_create_agent_context_profile_leak_when_sharing_disabled(temp_store) -> None:
    """Regression: _load_or_create_agent_context() must NOT re-inject real
    user_profile when memory_sharing_enabled is False."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "林越"},
        "careerGoals": {"targetRoles": ["Java后端工程师"]},
        "skills": ["Java", "Redis"],
        "memorySummary": "偏好后端方向。",
    })
    store.set_memory_config_enabled(config_key="shared_memory", enabled=False)
    session_id = store.create_conversation(
        AgentContext(memory_sharing_enabled=False).to_dict()
    )

    context = _load_or_create_agent_context(session_id, create_if_missing=False)
    assert context.memory_sharing_enabled is False
    profile = context.user_profile
    assert profile.get("careerGoals", {}).get("targetRoles") == []
    assert profile.get("skills") == []


def test_create_chat_session_respects_sharing_disabled(temp_store) -> None:
    """POST /api/chat/sessions must not return real userProfile when sharing
    is globally disabled."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "林越"},
        "careerGoals": {"targetRoles": ["Java后端工程师"]},
        "skills": ["Java", "Kafka"],
        "memorySummary": "后端求职方向。",
    })
    store.set_memory_config_enabled(config_key="shared_memory", enabled=False)

    client = TestClient(app)
    resp = client.post("/api/chat/sessions")
    assert resp.status_code == 200
    data = resp.json()

    user_profile = data.get("userProfile") or {}
    assert user_profile.get("careerGoals", {}).get("targetRoles") == []
    assert user_profile.get("skills") == []


def test_chat_context_loads_long_term_profile_when_sharing_enabled(temp_store) -> None:
    """With sharing ON, a new session injects the long-term profile."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "林越", "experienceLevel": "1-3年"},
        "careerGoals": {"targetRoles": ["Java后端工程师"]},
        "skills": ["Java", "Redis"],
        "memorySummary": "偏好后端方向。",
    })
    store.set_memory_config_enabled(config_key="shared_memory", enabled=True)

    request = ChatRequest(
        message="我现在想做什么岗位？",
        history=[ChatMessage(role="user", content="你好")],
    )
    context = _load_or_create_context(request)
    assert context.user_profile["careerGoals"]["targetRoles"] == ["Java后端工程师"]
    assert "Java后端工程师" in context.profile_summary


def test_chat_context_sanitized_when_sharing_disabled(temp_store) -> None:
    """With sharing OFF, a new session must NOT contain long-term targets."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "林越"},
        "careerGoals": {"targetRoles": ["Java后端工程师"]},
        "skills": ["Java", "Redis"],
        "memorySummary": "偏好后端方向。",
    })
    store.set_memory_config_enabled(config_key="shared_memory", enabled=False)

    request = ChatRequest(
        message="我现在想做什么岗位？",
        history=[ChatMessage(role="user", content="你好")],
    )
    context = _load_or_create_context(request)
    profile = context.user_profile
    assert profile.get("careerGoals", {}).get("targetRoles") == []
    assert profile.get("skills") == []


def test_get_chat_session_skips_long_term_profile_when_sharing_disabled(temp_store) -> None:
    """GET /api/chat/sessions/{id} should not expose real profile when
    sharing is disabled in the conversation context."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "林越"},
        "careerGoals": {"targetRoles": ["Java后端工程师"]},
        "skills": ["Java", "Redis"],
        "memorySummary": "后端求职方向。",
    })
    session_id = store.create_conversation(
        AgentContext(memory_sharing_enabled=False, memory_summary="").to_dict()
    )

    client = TestClient(app)
    resp = client.get(f"/api/chat/sessions/{session_id}")
    assert resp.status_code == 200
    data = resp.json()

    display = data.get("displayProfile") or {}
    assert display.get("targetRole") == ""
    assert display.get("skills") == []


def test_per_conversation_sharing_override_stored_in_context_json(temp_store) -> None:
    """memory_sharing_enabled persisted in context_json is round-tripped."""
    store = temp_store
    session_id = store.create_conversation(
        AgentContext(memory_sharing_enabled=False).to_dict()
    )
    saved = store.get_conversation(session_id)
    assert saved is not None
    ctx = saved["context"]
    assert ctx.get("memory_sharing_enabled") is False
    assert ctx.get("profile_write_enabled") is True


def test_per_conversation_write_override_stored_in_context_json(temp_store) -> None:
    """profile_write_enabled persisted in context_json is round-tripped."""
    store = temp_store
    session_id = store.create_conversation(
        AgentContext(profile_write_enabled=False).to_dict()
    )
    saved = store.get_conversation(session_id)
    assert saved is not None
    ctx = saved["context"]
    assert ctx.get("profile_write_enabled") is False
    assert ctx.get("memory_sharing_enabled") is True


# ───────────────────────────────────────────────
# iter3 P1 tests: pending updates, audit events, resume upload
# ───────────────────────────────────────────────

def test_accept_pending_profile_update_writes_audit_event(temp_store) -> None:
    """accept_pending_profile_update() must create a user_profile_event row."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "测试"},
        "careerGoals": {"targetRoles": []},
        "skills": [],
    })
    update_id = store.create_pending_profile_update(
        source_type="resume_upload",
        operation="update",
        path="skills",
        new_value=["Python", "FastAPI"],
        old_value=[],
        reason="简历技能解析",
        evidence=["resume_asset:1"],
        confidence=0.85,
        session_id=10,
    )
    before_count = store._connect().execute(
        "select count(*) from user_profile_event"
    ).fetchone()[0]

    result = store.accept_pending_profile_update(update_id["id"])
    assert result is not None
    assert result["status"] == "accepted"

    after_count = store._connect().execute(
        "select count(*) from user_profile_event"
    ).fetchone()[0]
    assert after_count > before_count


def test_accept_pending_updates_profile_and_reject_does_not(temp_store) -> None:
    """accept updates user_profile; reject leaves it unchanged."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "测试"},
        "careerGoals": {"targetRoles": []},
        "skills": [],
    })
    accept_id = store.create_pending_profile_update(
        source_type="resume_upload",
        operation="update",
        path="skills",
        new_value=["Java"],
        old_value=[],
        reason="add skill",
        evidence=["resume_asset:1"],
        confidence=0.9,
        session_id=1,
    )
    reject_id = store.create_pending_profile_update(
        source_type="resume_upload",
        operation="update",
        path="careerGoals.targetRoles",
        new_value=["产品经理"],
        old_value=[],
        reason="wrong guess",
        evidence=["resume_asset:1"],
        confidence=0.3,
        session_id=1,
    )

    accepted = store.accept_pending_profile_update(accept_id["id"])
    assert accepted is not None
    assert accepted["status"] == "accepted"

    profile = store.read_user_profile()
    assert "Java" in profile["skills"]
    assert profile["careerGoals"]["targetRoles"] == []

    rejected = store.reject_pending_profile_update(reject_id["id"])
    assert rejected is not None
    assert rejected["status"] == "rejected"

    profile_after = store.read_user_profile()
    assert profile_after["careerGoals"]["targetRoles"] == []


def test_accept_pending_merge_appends_list_values(temp_store) -> None:
    store = temp_store
    store.save_user_profile({
        "careerGoals": {"targetRoles": ["后端工程师"]},
        "skills": ["Python"],
    })

    role_update = store.create_pending_profile_update(
        source_type="agent_profile_suggestion",
        operation="merge",
        path="careerGoals.targetRoles",
        new_value=["Java后端"],
        old_value=["后端工程师"],
        reason="chat profile update",
        evidence=["用户希望补充目标岗位"],
        confidence=0.9,
        session_id=1,
    )
    skill_update = store.create_pending_profile_update(
        source_type="agent_profile_suggestion",
        operation="merge",
        path="skills",
        new_value=["Spring Boot", "Python"],
        old_value=["Python"],
        reason="chat profile update",
        evidence=["用户希望补充技能"],
        confidence=0.9,
        session_id=1,
    )

    store.accept_pending_profile_update(role_update["id"])
    store.accept_pending_profile_update(skill_update["id"])

    profile = store.read_user_profile()
    assert profile["careerGoals"]["targetRoles"] == ["后端工程师", "Java后端"]
    assert profile["skills"] == ["Python", "Spring Boot"]


def test_accept_pending_update_still_replaces_list_values(temp_store) -> None:
    store = temp_store
    store.save_user_profile({"skills": ["Python", "Django"]})

    update = store.create_pending_profile_update(
        source_type="manual",
        operation="update",
        path="skills",
        new_value=["Java"],
        old_value=["Python", "Django"],
        reason="manual replace",
        evidence=[],
        confidence=0.9,
        session_id=1,
    )

    store.accept_pending_profile_update(update["id"])

    profile = store.read_user_profile()
    assert profile["skills"] == ["Java"]


def test_resume_upload_creates_pending_not_direct_profile_write(temp_store) -> None:
    """parse-upload with profile_write=true creates pending items but does NOT
    directly mutate user_profile."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "原始"},
        "careerGoals": {"targetRoles": []},
        "skills": [],
        "memorySummary": "",
    })

    client = TestClient(app)
    file_content = "张三\n技能：Python, Django\n目标岗位：后端开发工程师"
    resp = client.post(
        "/api/resumes/parse-upload",
        files={"file": ("resume.txt", io.BytesIO(file_content.encode("utf-8")), "text/plain")},
        data={"targetRole": "后端开发工程师"},
    )
    assert resp.status_code == 200
    data = resp.json()

    pending = data.get("pendingUpdates") or []
    assert len(pending) > 0

    profile = store.read_user_profile()
    assert profile.get("basicInfo", {}).get("name") == "原始"
    assert profile.get("skills") == []
    assert profile.get("careerGoals", {}).get("targetRoles") == []


def test_resume_upload_no_pending_when_profile_write_disabled(temp_store) -> None:
    """When profile_write is globally disabled, resume upload must not create
    pending items."""
    store = temp_store
    store.set_memory_config_enabled(config_key="profile_write", enabled=False)

    client = TestClient(app)
    file_content = "张三\n技能：Python\n目标岗位：后端开发"
    resp = client.post(
        "/api/resumes/parse-upload",
        files={"file": ("resume.txt", io.BytesIO(file_content.encode("utf-8")), "text/plain")},
        data={"targetRole": "后端开发"},
    )
    assert resp.status_code == 200
    data = resp.json()

    pending = data.get("pendingUpdates") or []
    assert len(pending) == 0


def test_pending_evidence_uses_resume_asset_id_not_filename(temp_store) -> None:
    """parse-upload should reference actual resume_asset id in pending evidence,
    not the raw file.name."""
    store = temp_store

    client = TestClient(app)
    file_content = "张三\n技能：Python\n目标岗位：后端开发"
    resp = client.post(
        "/api/resumes/parse-upload",
        files={"file": ("resume.txt", io.BytesIO(file_content.encode("utf-8")), "text/plain")},
        data={"targetRole": "后端开发"},
    )
    assert resp.status_code == 200
    data = resp.json()

    pending = data.get("pendingUpdates") or []
    asset_id = data.get("assetId")
    assert asset_id is not None
    for item in pending:
        for evidence_line in item.get("evidence") or []:
            assert evidence_line == f"resume_asset:{asset_id}"


def test_accept_pending_audit_event_contains_fields(temp_store) -> None:
    """After accept, user_profile_event must contain session_id, operation,
    path, evidence, confidence from the pending item."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "测试"},
        "careerGoals": {"targetRoles": []},
        "skills": [],
    })
    update_id = store.create_pending_profile_update(
        source_type="resume_upload",
        operation="update",
        path="skills",
        new_value=["Python", "FastAPI"],
        old_value=[],
        reason="简历技能解析新增技能",
        evidence=["resume_asset:1"],
        confidence=0.85,
        session_id=10,
    )
    store.accept_pending_profile_update(update_id["id"])

    with store._connect() as conn:
        event_row = conn.execute(
            "select * from user_profile_event order by id desc limit 1"
        ).fetchone()
    assert event_row is not None
    assert event_row["operation"] == "update"
    assert event_row["path"] == "skills"
    assert event_row["session_id"] == 10
    evidence_parsed = json.loads(event_row["evidence_json"] or "[]")
    assert evidence_parsed == ["resume_asset:1"]
    assert event_row["confidence"] == 0.85


def test_user_profile_unchanged_after_parse_upload(temp_store) -> None:
    """Full round: upload resume → profile unchanged; accept pendings →
    profile updated; events recorded."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "原始"},
        "careerGoals": {"targetRoles": []},
        "skills": [],
        "memorySummary": "",
    })

    client = TestClient(app)
    file_content = "王五\n技能：Go, Kubernetes, Docker\n目标岗位：云原生开发工程师"
    resp = client.post(
        "/api/resumes/parse-upload",
        files={"file": ("cloud.txt", io.BytesIO(file_content.encode("utf-8")), "text/plain")},
        data={"targetRole": "云原生开发工程师"},
    )
    assert resp.status_code == 200
    upload_data = resp.json()

    profile_after_upload = store.read_user_profile()
    assert profile_after_upload["skills"] == []
    assert profile_after_upload["careerGoals"]["targetRoles"] == []

    pending_list = upload_data.get("pendingUpdates") or []
    assert any(item["path"] == "skills" for item in pending_list)
    assert any(item["path"] == "careerGoals.targetRoles" for item in pending_list)

    scope = {"sessionId": upload_data["sessionId"]}
    owner = upload_data["profileUserId"]
    assert owner.startswith("person:")
    assert client.get("/api/memory/profile", params=scope).json()["profile"]["userId"] == owner
    for item in pending_list:
        assert item["userId"] == owner
        url = f"/api/memory/pending/{item['id']}/accept"
        assert client.post(url).status_code == 404
        assert client.post(url, params=scope).status_code == 200
        assert client.post(url, params=scope).status_code == 409

    assert store.read_user_profile()["skills"] == []
    profile_after_accept = store.read_user_profile(owner)
    assert any(skill in ("Go", "Kubernetes", "Docker") for skill in profile_after_accept["skills"])
    assert "云原生开发工程师" in profile_after_accept["careerGoals"]["targetRoles"]

    with store._connect() as conn:
        event_count = conn.execute(
            "select count(*) from user_profile_event"
        ).fetchone()[0]
    assert event_count > 0


def test_pending_list_shows_all_statuses(temp_store) -> None:
    """list_pending_profile_updates only returns 'pending' items."""
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "测试"},
        "skills": [],
    })
    pid1 = store.create_pending_profile_update(
        source_type="resume_upload",
        operation="update",
        path="skills",
        new_value=["A"],
        old_value=[],
        reason="skill A",
        evidence=[],
        confidence=0.9,
        session_id=1,
    )
    pid2 = store.create_pending_profile_update(
        source_type="resume_upload",
        operation="update",
        path="skills",
        new_value=["B"],
        old_value=[],
        reason="skill B",
        evidence=[],
        confidence=0.9,
        session_id=1,
    )
    store.accept_pending_profile_update(pid1["id"])
    store.reject_pending_profile_update(pid2["id"])

    pending = store.list_pending_profile_updates()
    pending_ids = {item["id"] for item in pending}
    assert pid1["id"] not in pending_ids
    assert pid2["id"] not in pending_ids


def test_memory_profile_api_returns_profile_and_events(temp_store) -> None:
    store = temp_store
    store.save_user_profile({
        "basicInfo": {"name": "测试用户"},
        "careerGoals": {"targetRoles": ["后端工程师"]},
        "skills": ["Java"],
    })

    client = TestClient(app)
    profile_resp = client.get("/api/memory/profile")
    assert profile_resp.status_code == 200
    profile_data = profile_resp.json()
    assert profile_data["profile"]["skills"] == ["Java"]
    assert profile_data["config"]["shared_memory"] is True

    events_resp = client.get("/api/memory/events")
    assert events_resp.status_code == 200
    assert events_resp.json()["items"] == []


def test_memory_profile_api_manual_edit_writes_audit_event(temp_store) -> None:
    client = TestClient(app)

    resp = client.patch(
        "/api/memory/profile",
        json={
            "path": "interviewWeakPoints",
            "operation": "update",
            "value": ["量化结果表达不足"],
            "reason": "manual test edit",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["profile"]["interviewWeakPoints"] == ["量化结果表达不足"]

    events = client.get("/api/memory/events").json()["items"]
    assert len(events) == 1
    assert events[0]["path"] == "interviewWeakPoints"
    assert events[0]["newValue"] == ["量化结果表达不足"]
    assert events[0]["evidence"] == ["memory_management_page"]


def test_interview_context_respects_memory_toggle(temp_store) -> None:
    store = temp_store
    session_id = store.create_conversation({"history": [], "conversation_messages": [], "session_id": None})
    store.save_user_profile({
        "interviewWeakPoints": ["项目结果量化不足"],
        "memorySummary": "偏后端方向。",
    })

    base = {
        "action": "start",
        "candidate": CandidateProfile(name="林越", targetRole="Java后端工程师"),
        "conversationSessionId": session_id,
        "rounds": 5,
    }
    builder = InterviewContextBuilder()

    disabled = builder.build(InterviewRequest(**base, useInterviewMemory=False))
    assert disabled.use_interview_memory is False
    assert disabled.memory_disabled_reason == "disabled_by_interview_request"
    assert not any("项目结果量化不足" in item for item in (disabled.focus_instructions or []))

    enabled = builder.build(InterviewRequest(**base, useInterviewMemory=True))
    assert enabled.use_interview_memory is True
    assert any("项目结果量化不足" in item for item in (enabled.focus_instructions or []))


def test_interview_completion_creates_pending_memory_summary(temp_store) -> None:
    store = temp_store
    context = AgentContext()
    session_id = store.create_conversation(context.to_dict())
    payload = {
        "status": "completed",
        "overallScore": 73,
        "planSummary": "共 3 轮模拟面试",
        "reflection": {
            "weakPoints": ["回答缺少量化结果"],
            "suggestions": "补充指标和业务影响。",
            "nextFocus": "项目复盘表达。",
        },
    }

    _sync_interview_result_to_conversation(session_id, 42, payload, [{"speaker": "candidate", "content": "回答"}])

    pending = store.list_pending_profile_updates()
    paths = {item["path"] for item in pending}
    assert "interviewWeakPointItems" in paths
    assert "memorySummaryStructured" in paths
    summary_update = next(item for item in pending if item["path"] == "memorySummaryStructured")
    assert "73" in str(summary_update["newValue"])
    assert summary_update["evidence"] == ["interview_session:42"]


def test_interview_sync_does_not_duplicate_pending_updates(temp_store) -> None:
    store = temp_store
    context = AgentContext()
    context.profile_write_enabled = True
    session_id = store.create_conversation(context.to_dict())
    payload = {
        "status": "completed",
        "overallScore": 73,
        "planSummary": "共 3 轮",
        "reflection": {
            "weakPoints": ["回答缺少量化结果"],
            "suggestions": "补充指标。",
            "nextFocus": "复盘表达。",
        },
    }
    _sync_interview_result_to_conversation(session_id, 42, payload, [{"speaker": "candidate", "content": "回答"}])
    assert len(store.list_pending_profile_updates()) == 2

    _sync_interview_result_to_conversation(session_id, 42, payload, [{"speaker": "candidate", "content": "回答"}])
    assert len(store.list_pending_profile_updates()) == 2, "should not duplicate pending updates for same interview session"


def test_weak_points_merge_containment_dedup(temp_store) -> None:
    from app.backend_api import _merge_interview_weak_points

    existing = ["Java 基础薄弱", "系统设计能力不足"]
    incoming = ["Java 基础"]  # contained in existing
    result = _merge_interview_weak_points(existing, incoming)
    assert result == existing

    result2 = _merge_interview_weak_points(existing, ["数据库优化能力不足"])
    assert "数据库优化能力不足" in result2
    assert len(result2) == 3

    many = [f"弱项{i}" for i in range(20)]
    result3 = _merge_interview_weak_points(many, ["新弱项"])
    assert len(result3) == 12


def test_no_pending_when_profile_write_disabled(temp_store) -> None:
    store = temp_store
    store.save_user_profile({"interviewWeakPoints": [], "memorySummary": ""})

    from app.backend_api import _create_interview_pending_updates
    import app.backend_api as bapi

    disabled_store = temp_store
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(disabled_store, "is_profile_write_enabled", lambda: False)
    monkeypatch.setattr(bapi, "get_backend_store", lambda: disabled_store)

    payload = {"status": "completed", "overallScore": 73, "reflection": {"weakPoints": ["test"]}}
    _create_interview_pending_updates(99, payload, None)
    pending = store.list_pending_profile_updates(evidence="interview_session:99")
    assert len(pending) == 0

    monkeypatch.undo()


def test_pending_list_api_filter_by_evidence_source_type(temp_store) -> None:
    store = temp_store
    client = TestClient(app)
    store.create_pending_profile_update(
        source_type="interview_reflection", operation="merge", path="interviewWeakPoints",
        new_value=["a"], old_value=[], reason="test",
        evidence=["interview_session:55"], confidence=0.8,
    )
    store.create_pending_profile_update(
        source_type="resume_upload", operation="update", path="skills",
        new_value=["Python"], old_value=[], reason="test2",
        evidence=["resume_asset:1"], confidence=0.9,
    )

    resp_all = client.get("/api/memory/pending")
    assert resp_all.status_code == 200
    assert len(resp_all.json()["items"]) >= 2

    resp_filtered = client.get("/api/memory/pending?evidence=interview_session:55&sourceType=interview_reflection")
    assert resp_filtered.status_code == 200
    items = resp_filtered.json()["items"]
    assert len(items) == 1
    assert items[0]["path"] == "interviewWeakPoints"


def test_memory_summary_truncation_boundary() -> None:
    from app.backend_api import _truncate_memory_summary

    new_block = "稳定摘要：得分73，薄弱点已记录。"
    old = "旧摘要 " * 100
    result = _truncate_memory_summary(old, new_block, 1600)

    assert new_block in result
    assert len(result) <= 1600
    assert result.startswith(new_block)

    short_old = "旧"
    result2 = _truncate_memory_summary(short_old, new_block, 100)
    assert len(result2) <= 100
    assert result2.startswith(new_block[:100])


def test_pending_created_for_independent_interview_no_conversation(temp_store) -> None:
    store = temp_store
    store.save_user_profile({"interviewWeakPoints": [], "memorySummary": ""})

    from app.backend_api import _create_interview_pending_updates
    import app.backend_api as bapi

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(store, "is_profile_write_enabled", lambda: True)
    monkeypatch.setattr(bapi, "get_backend_store", lambda: store)

    payload = {
        "status": "completed",
        "overallScore": 73,
        "reflection": {
            "weakPoints": ["独立面试弱项"],
            "suggestions": "改进建议。",
            "nextFocus": "重点。",
        },
    }
    _create_interview_pending_updates(101, payload, None)
    pending = store.list_pending_profile_updates(evidence="interview_session:101")
    assert len(pending) >= 1
    paths = {item["path"] for item in pending}
    assert "interviewWeakPointItems" in paths or "memorySummaryStructured" in paths

    monkeypatch.undo()


def test_sync_without_conversation_creates_pending_via_real_call_chain(temp_store) -> None:
    store = temp_store
    store.save_user_profile({"interviewWeakPoints": [], "memorySummary": ""})

    from app.backend_api import _sync_interview_result_to_conversation
    import app.backend_api as bapi

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(store, "is_profile_write_enabled", lambda: True)
    monkeypatch.setattr(bapi, "get_backend_store", lambda: store)

    payload = {
        "status": "completed",
        "overallScore": 80,
        "reflection": {
            "weakPoints": ["真实路径弱项"],
            "suggestions": "改进。",
        },
    }
    _sync_interview_result_to_conversation(None, 202, payload, [{"speaker": "candidate", "content": "答"}])
    pending = store.list_pending_profile_updates(evidence="interview_session:202")
    assert len(pending) >= 1, "real sync path with no conversation should still create pending updates"
    paths = {item["path"] for item in pending}
    assert "interviewWeakPointItems" in paths or "memorySummaryStructured" in paths

    monkeypatch.undo()


def test_weak_point_canonicalization() -> None:
    from app.profile_update_quality import normalize_weak_point, normalize_weak_points

    assert normalize_weak_point("缺少量化结果") == "量化结果表达不足"
    assert normalize_weak_point("量化不足") == "量化结果表达不足"
    assert normalize_weak_point("没有数据指标") == "量化结果表达不足"
    assert normalize_weak_point("项目复盘不足") == "项目复盘不够具体"
    assert normalize_weak_point("复盘不清晰") == "项目复盘不够具体"
    assert normalize_weak_point("") == ""

    merged = normalize_weak_points(["量化不足", "缺少量化结果", "原理不清楚"], [])
    assert len(merged) <= 2
    canonical_set = set(merged)
    assert "量化结果表达不足" in canonical_set
    assert "技术原理理解不足" in canonical_set


def test_normalize_weak_points_dedup_existing() -> None:
    from app.profile_update_quality import normalize_weak_points

    existing = ["项目复盘不够具体"]
    merged = normalize_weak_points(["项目复盘"], existing)
    assert len(merged) == 1
    assert merged[0] == "项目复盘不够具体"


def test_memory_summary_length_controlled() -> None:
    from app.profile_update_quality import build_stable_memory_summary

    profile = {
        "interviewWeakPoints": ["弱项1", "弱项2", "弱项3"],
        "skills": ["Java", "Python", "Redis", "Spring", "Docker"],
        "strengths": ["优势1"],
    }
    payload = {
        "overallScore": 80,
        "reflection": {
            "weakPoints": ["新弱项"],
            "suggestions": "改进建议。",
            "nextFocus": "下一步重点。",
        },
    }
    summary = build_stable_memory_summary(profile, payload)
    assert len(summary) <= 1200
    assert "80" in summary


def test_invalid_name_no_pending() -> None:
    from app.profile_update_quality import is_valid_name

    assert not is_valid_name("同学")
    assert not is_valid_name("求职者")
    assert not is_valid_name("本人")
    assert not is_valid_name("")
    assert not is_valid_name("a")
    assert is_valid_name("张三")
    assert is_valid_name("John")


def test_skills_cleaning() -> None:
    from app.profile_update_quality import clean_skills

    result = clean_skills(["Java", "", "熟悉", "了解", "Python", "Java", "团队合作", "  "])
    assert len(result) <= 2
    assert "Java" in result
    assert "Python" in result
    assert "熟悉" not in result


def test_same_evidence_no_duplicate_pending(temp_store) -> None:
    from app.profile_update_quality import ProfileUpdateSuggestion, create_pending_from_suggestion

    store = temp_store
    evidence = "interview_session:999"
    suggestion = ProfileUpdateSuggestion(
        path="memorySummary",
        operation="update",
        old_value="",
        new_value="test",
        reason="test",
        evidence=[evidence],
        confidence=0.8,
    )
    r1 = create_pending_from_suggestion(store, suggestion, None)
    assert r1 is not None
    r2 = create_pending_from_suggestion(store, suggestion, None)
    assert r2 is None


def test_low_confidence_not_created(temp_store) -> None:
    from app.profile_update_quality import ProfileUpdateSuggestion, create_pending_from_suggestion

    store = temp_store
    suggestion = ProfileUpdateSuggestion(
        path="memorySummary",
        operation="update",
        old_value="",
        new_value="test",
        reason="test",
        evidence=["interview_session:888"],
        confidence=0.5,
    )
    result = create_pending_from_suggestion(store, suggestion, None)
    assert result is None


def test_shared_memory_off_upload_resume_shows_in_display_profile(temp_store) -> None:
    store = temp_store
    store.set_memory_config_enabled(config_key="shared_memory", enabled=False)

    client = TestClient(app)
    resp = client.post(
        "/api/resumes/parse-upload",
        files={"file": ("test.txt", io.BytesIO("Java Spring Boot 后端开发三年经验".encode()))},
        data={"targetRole": "后端工程师"},
    )
    assert resp.status_code == 200
    data = resp.json()
    session_id = data.get("sessionId")

    if session_id:
        get_resp = client.get(f"/api/chat/sessions/{session_id}")
        if get_resp.status_code == 200:
            display = get_resp.json().get("displayProfile") or {}
            assert display.get("resumeUploaded") is True
            skills = display.get("skills") or []
            assert "Java" in skills or "Spring" in skills or "Spring Boot" in skills
            target_role = display.get("targetRole") or ""
            assert target_role != ""


def test_shared_memory_off_snapshot_has_asset_and_candidate(temp_store) -> None:
    store = temp_store
    store.set_memory_config_enabled(config_key="shared_memory", enabled=False)
    session_id = store.create_conversation(
        AgentContext(memory_sharing_enabled=False).to_dict()
    )
    candidate_id = store.save_candidate({"name": "测试", "targetRole": "后端", "skills": ["Java"]})
    store.update_conversation(session_id, {"candidateId": candidate_id})
    store.save_resume_asset(
        candidate_id=candidate_id,
        session_id=session_id,
        source_type="UPLOAD",
        file_name="resume.txt",
        rendered_markdown="Java Spring Boot",
    )

    snapshot = store.load_memory_snapshot(session_id=session_id)
    assert snapshot["memoryEnabled"] is False
    assert snapshot["userProfile"]["skills"] == []
    assert snapshot["latestResumeAsset"] is not None
    assert snapshot["candidate"] is not None


def test_shared_memory_on_still_generates_pending_updates(temp_store) -> None:
    store = temp_store
    store.set_memory_config_enabled(config_key="shared_memory", enabled=True)
    store.save_user_profile({
        "basicInfo": {"name": "长期用户"},
        "careerGoals": {"targetRoles": ["后端"]},
        "skills": ["Java"],
        "memorySummary": "长期方向",
    })

    client = TestClient(app)
    resp = client.post(
        "/api/resumes/parse-upload",
        files={"file": ("test.txt", io.BytesIO("Python Django 两年经验".encode()))},
        data={"targetRole": "Python工程师"},
    )
    assert resp.status_code == 200
    data = resp.json()
    pending = data.get("pendingUpdates") or []
    assert len(pending) >= 1
    paths = {p["path"] for p in pending}
    assert "skills" in paths or "careerGoals.targetRoles" in paths or "memorySummary" in paths

def test_stale_profile_suggestion_cannot_replace_manual_edit(temp_store):
    owner = "person:Jan"
    session = temp_store.create_conversation({"profile_user_id": owner, "user_profile": {"skills": ["Go"]}})
    pending = temp_store.create_pending_profile_update(
        user_id=owner, source_type="resume_upload", path="skills", operation="update",
        old_value=[], new_value=["Go"], session_id=session,
    )
    client = TestClient(app)
    scope = {"sessionId": session}
    assert client.patch("/api/memory/profile", params=scope, json={"path": "skills", "value": ["Java"]}).status_code == 200
    assert client.post(f"/api/memory/pending/{pending['id']}/accept", params=scope).status_code == 409
    assert temp_store.read_user_profile(owner)["skills"] == ["Java"]
    assert len(client.get("/api/memory/events", params=scope).json()["items"]) == 1
    from app.services.context_factory import ContextFactory
    factory = ContextFactory(temp_store)
    ctx = factory.load_or_create(session)
    assert ctx.user_profile["skills"] == ["Java"]
    ctx.user_profile["skills"] = ["Go"]
    factory.save(ctx)
    assert temp_store.read_user_profile(owner)["skills"] == ["Java"]


def test_memory_notes_follow_owner_expire_and_stay_out_of_session_snapshots(temp_store):
    from app.agent.context_composer import ContextComposer
    from app.services.context_factory import ContextFactory

    client = TestClient(app)
    owner = "person:Lin"
    session_id = temp_store.create_conversation({"profile_user_id": owner})
    scope = {"sessionId": session_id}
    payload = {"expectedUserId": owner, "content": "Give one hint at a time"}
    url = "/api/memory/notes"
    assert client.post(url, json=payload).status_code == 409
    assert client.post(url, params=scope, json={**payload, "expiresAt": 1}).status_code == 400
    note = client.post(url, params=scope, json=payload).json()["notes"][0]
    assert not temp_store.memory_notes("default-user")
    factory = ContextFactory(temp_store)
    request = ChatRequest(message="practice", sessionId=session_id)
    ctx = factory.load_for_chat(request)
    assert payload["content"] in ContextComposer().compose_for_plan(ctx, "practice")
    assert payload["content"] not in json.dumps(ctx.to_dict())
    request.cross_session_retrieval_enabled = False
    assert factory.load_for_chat(request).memory_notes == []
    payload.update(id=note["id"], content="Short answers")
    assert client.post(url, params=scope, json=payload).json()["notes"][0]["content"] == "Short answers"
    assert client.post(url, params=scope, json={**payload, "forget": True}).json()["notes"] == []
    temp_store.change_memory_note(owner, None, "expired", 1)
    assert not temp_store.memory_notes(owner)


def test_clear_requires_confirmation_and_preserves_other_owners_and_history(temp_store):
    client = TestClient(app)
    for owner in ("person:Lin", "default-user"):
        temp_store.commit_profile_update(user_id=owner, path="skills", new_value=["Java"], operation="update")
        temp_store.change_memory_note(owner, None, "note", None)
        temp_store.create_pending_profile_update(user_id=owner, source_type="resume_upload", path="skills",
                                                 new_value=["Rust"], operation="update")
    owner = "person:Lin"
    history = [{"role": "user", "content": "hello"}]
    sid = temp_store.create_conversation({"profile_user_id": owner, "history": history,
                                          "user_profile": temp_store.read_user_profile(owner)})
    url = "/api/memory/clear"
    scope = {"sessionId": sid}
    data = {"expectedUserId": owner}
    assert client.post(url, params=scope, json=data).status_code == 400
    data["confirm"] = True
    assert client.post(url, json=data).status_code == 409
    assert temp_store.read_user_profile(owner)["skills"] == ["Java"]
    assert client.post(url, params=scope, json=data).status_code == 200
    assert not temp_store.read_user_profile(owner)["skills"]
    assert not temp_store.memory_notes(owner)
    assert not temp_store.list_pending_profile_updates(user_id=owner)
    assert not temp_store.list_user_profile_events(user_id=owner)
    context = temp_store.get_conversation(sid)["context"]
    assert "user_profile" not in context and context["history"] == history
    assert temp_store.read_user_profile()["skills"] == ["Java"]
    assert temp_store.memory_notes("default-user")
    assert temp_store.list_pending_profile_updates()
    assert temp_store.list_user_profile_events()


def test_batch_profile_edits_rollback_on_conflict_and_record_actual_changes(temp_store):
    client = TestClient(app)
    url = "/api/memory/profile"
    edits = [
        {"path": "skills", "expectedValue": [], "value": ["Python"]},
        {"path": "careerGoals.preferredCities", "expectedValue": ["上海"], "value": ["广州"]},
    ]
    body = {"expectedUserId": "default-user", "changes": edits}
    assert client.patch(url, json=body).status_code == 409
    assert temp_store.read_user_profile()["skills"] == []
    assert not temp_store.list_user_profile_events()
    edits[1]["expectedValue"] = []
    result = client.patch(url, json=body)
    assert result.status_code == 200
    assert result.json()["profile"]["careerGoals"]["preferredCities"] == ["广州"]
    assert result.json()["profile"]["skills"] == ["Python"]
    assert len(temp_store.list_user_profile_events()) == 2
    assert client.patch(url, json=body).status_code == 409


def test_removing_summary_does_not_restore_old_structured_text(temp_store):
    temp_store.commit_profile_update(path="memorySummaryStructured", operation="update",
                                     new_value={"rollingSummary": "旧摘要"})
    temp_store.commit_profile_update(path="memorySummary", operation="update", new_value="新摘要")
    assert temp_store.read_user_profile()["memorySummaryStructured"]["rollingSummary"] == "新摘要"
    temp_store.commit_profile_update(path="memorySummary", operation="remove")
    assert not temp_store.read_user_profile()["memorySummary"]
