"""Resume upload should replace stale profile skills, not accumulate junk."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import backend_store as backend_store_module
from app.agent.context_adapter import ChatContextAdapter
from app.agent.context import AgentContext
from app.backend_store import BackendStore
from app.domain_tools.resume import clean_skill_list


@pytest.fixture
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr(backend_store_module, "get_settings", lambda: settings)
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    backend_store_module._store = None
    store = backend_store_module.BackendStore()
    yield store
    backend_store_module._store = None


def test_profile_to_candidate_uses_latest_resume_skills(temp_store):
    store: BackendStore = temp_store
    profile = store.read_user_profile()
    profile["skills"] = ["18", "3", "API", "React"]
    profile["careerGoals"] = {"targetRoles": ["前端开发工程师"]}
    latest_asset = {
        "renderedMarkdown": "技能：TypeScript、Vue.js",
        "structuredContent": {"skills": ["TypeScript", "Vue.js", "Vite"], "projects": []},
    }
    candidate = store.profile_to_candidate(profile, latest_asset=latest_asset)
    assert candidate is not None
    assert "18" not in candidate["skills"]
    assert any("typescript" in s.lower() for s in candidate["skills"])


def test_clean_skill_list_replaces_junk_on_upload_pattern():
    new_skills = clean_skill_list(["TypeScript", "Vue.js", "Vite"])
    assert "18" not in new_skills
    assert any("typescript" in s.lower() for s in new_skills)


def test_context_adapter_prefers_session_candidate_skills_over_profile():
    ctx = AgentContext(
        candidate={"name": "同学", "targetRole": "前端开发工程师", "skills": ["TypeScript", "Vue.js"], "projects": []},
        user_profile={"basicInfo": {"name": "同学"}, "careerGoals": {"targetRoles": ["前端开发工程师"]}, "skills": ["18", "3", "React"]},
    )
    merged = ChatContextAdapter().candidate(ctx)
    assert merged is not None
    assert "18" not in merged["skills"]
    assert any("typescript" in s.lower() for s in merged["skills"])
