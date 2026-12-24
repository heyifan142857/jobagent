from types import SimpleNamespace

from app.agent import tool_management
from app.agent.tool_scopes import CHAT_AGENT_TOOL_NAMES
from app.backend_store import BackendStore
from app.rag import management as rag_management


def test_managed_agent_tools_default_enabled(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(tool_management, "get_backend_store", lambda: store)

    tools = tool_management.list_managed_agent_tools()

    assert tools
    assert all(tool["enabled"] is True for tool in tools)
    assert {tool["name"] for tool in tools} == CHAT_AGENT_TOOL_NAMES | {"commit_profile_update"}


def test_set_agent_tool_enabled_persists(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(tool_management, "get_backend_store", lambda: store)

    updated = tool_management.set_agent_tool_enabled("web_search", False)

    assert updated["name"] == "web_search"
    assert updated["enabled"] is False
    assert "web_search" not in tool_management.enabled_agent_tool_names()


def test_set_agent_tool_enabled_rejects_unknown_tool(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(tool_management, "get_backend_store", lambda: store)

    try:
        tool_management.set_agent_tool_enabled("not_a_tool", False)
    except KeyError as exc:
        assert exc.args == ("not_a_tool",)
    else:
        raise AssertionError("unknown tool should raise KeyError")


def test_disabled_external_job_tool_returns_no_external_results(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(tool_management, "get_backend_store", lambda: store)
    tool_management.set_agent_tool_enabled("search_external_jobs", False)

    from app.domain_tools.job import search_external_jobs

    result = search_external_jobs("后端工程师", ["Python"], limit=5)

    assert result["jobs"] == []
    assert result["count"] == 0
    assert result["source"] == "disabled"
    assert "关闭" in result["warnings"][0]


def test_managed_rag_collections_default_enabled(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(rag_management, "get_backend_store", lambda: store)

    collections = rag_management.list_managed_rag_collections(
        settings=SimpleNamespace(rag_default_collection="creference"),
        store=_FakeRagStore(),
    )

    assert collections == [
        {
            "name": "creference",
            "enabled": True,
            "isDefault": True,
            "documentCount": 12,
            "description": "C reference docs",
            "topics": ["C", "stdlib", "malloc"],
            "source": "cppreference",
            "kind": "jobagent_rag",
            "metadata": {
                "kind": "jobagent_rag",
                "description": "C reference docs",
                "topics": "C, stdlib, malloc",
                "source": "cppreference",
            },
        },
        {
            "name": "python_docs",
            "enabled": True,
            "isDefault": False,
            "documentCount": 7,
            "description": "",
            "topics": [],
            "source": "",
            "kind": "",
            "metadata": {},
        },
    ]


def test_set_rag_collection_enabled_persists(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(rag_management, "get_backend_store", lambda: store)

    updated = rag_management.set_rag_collection_enabled(
        "creference",
        False,
        settings=SimpleNamespace(rag_default_collection="creference"),
        store=_FakeRagStore(),
    )

    assert updated["name"] == "creference"
    assert updated["enabled"] is False
    assert rag_management.is_rag_collection_enabled("creference") is False


def test_set_rag_collection_enabled_rejects_unknown_collection(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(rag_management, "get_backend_store", lambda: store)

    try:
        rag_management.set_rag_collection_enabled(
            "missing",
            False,
            settings=SimpleNamespace(rag_default_collection="creference"),
            store=_FakeRagStore(),
        )
    except KeyError as exc:
        assert exc.args == ("missing",)
    else:
        raise AssertionError("unknown RAG collection should raise KeyError")


def test_update_rag_collection_metadata(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(rag_management, "get_backend_store", lambda: store)
    rag_store = _FakeRagStore()

    updated = rag_management.update_rag_collection_metadata(
        "creference",
        description="Updated docs",
        topics=["C", "memory"],
        settings=SimpleNamespace(rag_default_collection="creference"),
        store=rag_store,
    )

    assert updated["description"] == "Updated docs"
    assert updated["topics"] == ["C", "memory"]
    assert rag_store.metadata_updates["creference"]["description"] == "Updated docs"
    assert rag_store.metadata_updates["creference"]["topics"] == "C, memory"


def test_delete_rag_collection_removes_store_and_config(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(rag_management, "get_backend_store", lambda: store)
    store.set_rag_collection_enabled(collection_name="creference", enabled=False)
    rag_store = _FakeRagStore()

    result = rag_management.delete_rag_collection(
        "creference",
        settings=SimpleNamespace(rag_default_collection="creference"),
        store=rag_store,
    )

    assert result == {"name": "creference", "deleted": True}
    assert rag_store.deleted == ["creference"]
    assert store.get_rag_collection_config() == {}


def test_disabled_rag_collection_short_circuits_search(tmp_path, monkeypatch):
    store = _temp_store(tmp_path, monkeypatch)
    monkeypatch.setattr(rag_management, "get_backend_store", lambda: store)
    store.set_rag_collection_enabled(collection_name="creference", enabled=False)

    from app.config import Settings
    from app.rag import retriever

    settings = Settings(_env_file=None, RAG_ENABLED=True, RAG_DEFAULT_COLLECTION="creference", SILICONFLOW_API_KEY="sk-test")
    monkeypatch.setattr(retriever, "get_settings", lambda: settings)
    monkeypatch.setattr(
        retriever,
        "KnowledgeRetriever",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("retriever should not be constructed")),
    )

    result = retriever.search_knowledge("malloc", collection="creference")

    assert result["results"] == []
    assert result["count"] == 0
    assert result["collection"] == "creference"
    assert "关闭" in result["error"]


class _FakeRagStore:
    def __init__(self):
        self.deleted = []
        self.metadata_updates = {}
        self.collections = [
            {
                "name": "creference",
                "documentCount": 12,
                "metadata": {
                    "kind": "jobagent_rag",
                    "description": "C reference docs",
                    "topics": "C, stdlib, malloc",
                    "source": "cppreference",
                },
            },
            {"name": "python_docs", "documentCount": 7, "metadata": {}},
        ]

    def list_collections(self):
        return self.collections

    def reset_collection(self, name):
        self.deleted.append(name)

    def set_collection_metadata(self, name, metadata):
        self.metadata_updates[name] = metadata
        self.collections = [
            {**item, "metadata": metadata} if item["name"] == name else item
            for item in self.collections
        ]


def _temp_store(tmp_path, monkeypatch):
    settings = SimpleNamespace(log_dir=str(tmp_path / "logs"))
    monkeypatch.setattr("app.backend_store.get_settings", lambda: settings)
    return BackendStore()
