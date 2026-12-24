from app.agent.context import AgentContext
from app.agent.context_adapter import ChatContextAdapter, InterviewContext, InterviewContextAdapter
from app.agent.registry import ToolRegistry


def test_chat_context_adapter_resolves_candidate_resume_session_and_limit():
    context = AgentContext(
        candidate={"name": "A", "targetRole": "Backend", "skills": ["Python"], "projects": []},
        resume_text="resume",
        session_id=12,
    )
    adapter = ChatContextAdapter()

    args = adapter.resolve_tool_arguments(
        "search_jobs",
        {"query": "backend", "session_id": "fake", "limit": 1},
        context,
    )

    assert args["candidate"]["targetRole"] == "Backend"
    assert args["resume_text"] == "resume"
    assert args["session_id"] == 12
    assert args["limit"] >= 15


def test_chat_context_adapter_builds_candidate_from_profile_and_portrait():
    context = AgentContext(
        portrait={"skills": ["React"], "targetRoles": ["Frontend"], "summary": "frontend"},
        user_profile={
            "basicInfo": {"name": "Lin", "experienceLevel": "junior"},
            "careerGoals": {"targetRoles": ["Fullstack"], "preferredCities": ["Shanghai"]},
            "skills": ["TypeScript"],
            "memorySummary": "profile",
        },
    )

    candidate = ChatContextAdapter().candidate(context)

    assert candidate["name"] == "Lin"
    assert candidate["targetRole"] == "Fullstack"
    assert candidate["preferredCity"] == "Shanghai"
    assert "React" in candidate["skills"]


def test_chat_context_adapter_default_arguments_use_registry_required_fields():
    registry = ToolRegistry()
    registry.register(
        "fetch_webpage",
        "Fetch page.",
        {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]},
        lambda url: url,
    )

    args = ChatContextAdapter().default_tool_arguments(
        "fetch_webpage",
        AgentContext(session_id=3),
        message="see https://example.com",
        registry=registry,
        extract_url=lambda message: "https://example.com" if "example" in message else "",
    )

    assert args["session_id"] == 3
    assert args["url"] == "https://example.com"


def test_interview_context_adapter_resolves_interview_question_query():
    context = InterviewContext(
        candidate={"name": "A", "targetRole": "Backend"},
        resume_text="resume",
        session_id=5,
        topic="Spring",
    )

    args = InterviewContextAdapter().resolve_tool_arguments(
        "search_interview_questions",
        {},
        context,
    )

    assert args["candidate"]["targetRole"] == "Backend"
    assert args["resume_text"] == "resume"
    assert args["session_id"] == 5
    assert args["query"] == "Backend Spring"
    assert args["limit"] == 10

