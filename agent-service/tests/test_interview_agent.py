from collections.abc import Iterator

from app.models import CandidateProfile, InterviewRequest, InterviewResponse, InterviewTurn, Reflection, TraceStep
from app.workflows import interview as interview_mod
from app.workflows.interview import reflection as interview_reflection_mod


def _trace_step(step: str = "interview.test") -> TraceStep:
    return TraceStep(step=step, status="completed", summary="test")


def _response(question: str = "Q?") -> InterviewResponse:
    return InterviewResponse(
        status="in_progress",
        plan_summary="test plan",
        next_question=question,
        overall_score=0,
        turns=[InterviewTurn(speaker="agent", content=question)],
        reflection=None,
        trace=[],
        warnings=[],
    )


def test_interview_agent_dispatches_start_and_reply(monkeypatch):
    calls: list[str] = []
    start_response = _response("start?")
    reply_response = _response("reply?")

    def fake_start(
        self,
        request: InterviewRequest,
    ) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        calls.append(f"start:{request.action}")
        yield "trace", _trace_step("start")
        yield "result", start_response

    def fake_reply(
        self,
        request: InterviewRequest,
    ) -> Iterator[tuple[str, TraceStep | InterviewResponse]]:
        calls.append(f"reply:{request.action}")
        yield "trace", _trace_step("reply")
        yield "result", reply_response

    monkeypatch.setattr(interview_mod.InterviewAgent, "iter_start_events", fake_start)
    monkeypatch.setattr(interview_mod.InterviewAgent, "iter_reply_events", fake_reply)

    agent = interview_mod.InterviewAgent()

    assert agent.run(InterviewRequest(action="start")) is start_response
    assert agent.run(InterviewRequest(action="reply", answer="answer")) is reply_response
    assert calls == ["start:start", "reply:reply"]


def test_public_run_interview_uses_interview_agent_provider(monkeypatch):
    expected = _response()
    seen: list[InterviewRequest] = []

    class FakeInterviewAgent:
        def run(self, request: InterviewRequest) -> InterviewResponse:
            seen.append(request)
            return expected

    monkeypatch.setattr(interview_mod, "get_interview_agent", lambda: FakeInterviewAgent())

    request = InterviewRequest(action="start")
    assert interview_mod.run_interview(request) is expected
    assert seen == [request]


def test_public_early_exit_uses_interview_agent_provider(monkeypatch):
    expected_turns = [{"speaker": "agent", "content": "done"}]
    expected_response = _response("done")
    expected_trace = [_trace_step("early_exit")]
    seen: list[tuple[list[dict], str, str | None, str]] = []

    class FakeInterviewAgent:
        def complete_early_exit(
            self,
            turns_raw: list[dict],
            target_role: str,
            resume_text: str | None,
            stored_plan_summary: str,
        ) -> tuple[list[dict], InterviewResponse, list[TraceStep]]:
            seen.append((turns_raw, target_role, resume_text, stored_plan_summary))
            return expected_turns, expected_response, expected_trace

    monkeypatch.setattr(interview_mod, "get_interview_agent", lambda: FakeInterviewAgent())

    turns = [{"speaker": "candidate", "content": "answer"}]
    actual = interview_mod.run_interview_early_exit_completion(turns, "backend", "resume", "plan")

    assert actual == (expected_turns, expected_response, expected_trace)
    assert seen == [(turns, "backend", "resume", "plan")]


def test_interview_agent_builds_context_and_decides_start_tools():
    candidate = CandidateProfile(name="Ada", targetRole="后端开发")
    request = InterviewRequest(
        action="start",
        candidate=candidate,
        resumeText="Java Spring 项目",
        rounds=3,
        conversationSessionId=123,
    )

    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)
    decisions = agent.decide_tools(context, phase="start")

    assert context.target_role == "后端开发"
    assert context.plan_rounds == 3
    assert [d.name for d in decisions] == [
        interview_mod.PARSE_RESUME_TOOL.name,
        interview_mod.SEARCH_INTERVIEW_EXPERIENCES_TOOL.name,
        interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
        "search_interview_knowledge",
    ]
    assert decisions[0].arguments["resume_text"] == "Java Spring 项目"
    assert decisions[0].source.startswith("interview_agent.")


def test_interview_agent_executes_toolbox_decision():
    calls: list[tuple[str, int | None]] = []

    class FakeToolbox:
        def execute(self, decision, session_id):
            calls.append((decision.name, session_id))
            return {"ok": True}

    candidate = CandidateProfile(name="Ada", targetRole="后端开发")
    request = InterviewRequest(action="start", candidate=candidate, conversationSessionId=456)
    agent = interview_mod.InterviewAgent(toolbox=FakeToolbox())
    context = agent.build_context(request)
    decision = agent.decide_tools(context, phase="start")[0]

    assert agent.call_tool(decision, context) == {"ok": True}
    assert calls == [(interview_mod.PARSE_RESUME_TOOL.name, 456)]


def test_interview_agent_analyzes_resume_and_searches_start_bank():
    calls: list[str] = []

    class FakeToolbox:
        def execute(self, decision, session_id):
            calls.append(decision.name)
            if decision.name == interview_mod.PARSE_RESUME_TOOL.name:
                return {"skills": ["Java"], "projects": ["Order system"]}
            if decision.name == interview_mod.SEARCH_INTERVIEW_EXPERIENCES_TOOL.name:
                return {"items": [{"company": "Acme", "summary": "Asked Spring internals"}]}
            if decision.name == interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name:
                return {"items": [{"question": "Explain Spring transaction?", "followUps": ["How to debug?"]}]}
            if decision.name == "search_interview_knowledge":
                return {
                    "results": [{"title": "Spring transaction", "snippet": "transaction propagation"}],
                    "digest": "- [javaguide] Spring transaction: transaction propagation",
                    "count": 1,
                }
            raise AssertionError(decision.name)

    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        conversationSessionId=456,
    )
    agent = interview_mod.InterviewAgent(toolbox=FakeToolbox())
    context = agent.build_context(request)
    tool_plan = agent.decide_tools(context, phase="start")

    resume_analysis = agent.analyze_resume(context, tool_plan=tool_plan)
    bank_search = agent.search_start_bank(context, tool_plan=tool_plan)

    assert resume_analysis.structured_resume["skills"] == ["Java"]
    assert bank_search.bank_questions == ["Explain Spring transaction?"]
    assert "How to debug?" in bank_search.follow_digest
    assert calls == [
        interview_mod.PARSE_RESUME_TOOL.name,
        interview_mod.SEARCH_INTERVIEW_EXPERIENCES_TOOL.name,
        interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
        "search_interview_knowledge",
    ]
    assert "Spring transaction" in bank_search.knowledge_digest


def test_interview_agent_generates_opening_plan_from_resume_and_bank():
    class FakeEngine:
        mode = "heuristic"

        def __init__(self):
            self.human_message = ""
            self.system_message = ""

        def render(self, system_message, human_message, fallback):
            self.system_message = system_message
            self.human_message = human_message
            return "你在订单系统里用了 Java，能讲讲核心设计吗？"

        def warnings(self):
            return []

    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="Ada", targetRole="Backend", skills=["Java"]),
        resumeText="Order system with Java",
        rounds=2,
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)
    state = agent.build_state(context)
    plan_step = interview_mod.current_plan_step(state)
    assert plan_step is not None, "plan_step should be available after build_state"

    engine = FakeEngine()
    resume_analysis = interview_mod.InterviewResumeAnalysis(
        structured_resume={
            "skills": ["Java"],
            "projects": ["Order system"],
            "summary": "Backend engineer",
            "headline": "Java backend",
        }
    )
    bank_search = interview_mod.InterviewBankSearch(
        exp_items=[{"company": "Acme", "summary": "Asked transactions"}],
        q_items=[{"question": "Explain Spring transaction?"}],
        bank_questions=["Explain Spring transaction?"],
        follow_digest="How to debug?",
        experience_digest="- [Acme] Asked transactions",
        warnings=[],
    )

    opening_plan = agent.generate_opening_plan(
        context,
        engine=engine,
        resume_analysis=resume_analysis,
        bank_search=bank_search,
        state=state,
    )

    assert opening_plan.opening_question == "你在订单系统里用了 Java，能讲讲核心设计吗？"
    assert "共 2 轮" in opening_plan.plan_summary
    assert "Order system" in engine.human_message
    assert plan_step.objective in engine.system_message
    assert opening_plan.warnings == []


def test_start_response_includes_execution_plan(monkeypatch):
    class FakeEngine:
        mode = "heuristic"

        def render(self, system_message, human_message, fallback):
            return "你好，请做一下自我介绍。"

        def warnings(self):
            return []

    seen_responses: list[InterviewResponse] = []
    real_start = interview_mod.InterviewAgent.iter_start_events

    def fake_start(self, request):
        for ev, payload in real_start(self, request):
            if ev == "result":
                seen_responses.append(payload)
            yield ev, payload

    monkeypatch.setattr(interview_mod.InterviewAgent, "iter_start_events", fake_start)

    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile(name="TestUser", targetRole="Backend", skills=["Python"]),
        resumeText="Django project experience",
        rounds=3,
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    result = agent.run(request)

    assert len(seen_responses) == 1
    start_resp = seen_responses[0]
    assert start_resp.execution_plan is not None
    assert len(start_resp.execution_plan["steps"]) == 3
    assert start_resp.execution_plan["current_step_index"] == 0
    assert start_resp.current_plan_step is not None
    assert start_resp.current_plan_step["status"] == "active"
    assert start_resp.current_plan_step["questions"][0]["kind"] == "main"
    assert start_resp.current_plan_step["questions"][0]["question"] == start_resp.next_question


def test_interview_agent_uses_runtime_scope_by_default():
    agent = interview_mod.InterviewAgent()

    assert agent.registry.has("search_interview_questions")
    assert agent.registry.has("search_interview_experiences")
    assert agent.registry.has("read_portrait")
    assert agent.registry.has("read_user_profile")
    assert agent.registry.has("fetch_job_jd")
    assert not agent.registry.has("match_jobs")
    assert not agent.registry.has("generate_resume")


def test_interview_agent_runtime_tool_uses_context_adapter(monkeypatch):
    candidate = CandidateProfile(name="Ada", targetRole="Backend")
    request = InterviewRequest(
        action="reply",
        candidate=candidate,
        resumeText="Spring project",
        answer="answer",
        conversationSessionId=789,
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)
    decision = interview_mod.InterviewToolDecision(
        name="search_interview_questions",
        reason="test runtime path",
        tool=interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL,
        arguments={"topic": "Spring"},
        source="test",
    )
    seen = {}

    def fake_execute(name, arguments, runtime_context, confirmed=False):
        seen["name"] = name
        seen["arguments"] = arguments
        seen["session_id"] = runtime_context.session_id
        seen["confirmed"] = confirmed
        return {"questions": []}

    monkeypatch.setattr(agent, "execute_tool", fake_execute)

    assert agent.call_tool(decision, context) == {"questions": []}
    assert seen["name"] == "search_interview_questions"
    assert seen["arguments"]["candidate"]["targetRole"] == "Backend"
    assert seen["arguments"]["resume_text"] == "Spring project"
    assert seen["arguments"]["session_id"] == 789
    assert seen["arguments"]["limit"] == 10
    assert seen["confirmed"] is True


def test_interview_agent_decides_finish_or_follow_up():
    class FakeEngine:
        mode = "heuristic"

    request = InterviewRequest(
        action="reply",
        answer="answer",
        history=[InterviewTurn(speaker="candidate", content="answer")],
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    continue_decision = agent.decide_next_step(context, answered_rounds=1, target_rounds=3)
    finish_decision = agent.decide_next_step(context, answered_rounds=3, target_rounds=3)

    assert continue_decision.action == "follow_up"
    assert finish_decision.action == "finish"
    assert finish_decision.reason


def test_interview_agent_uses_llm_next_step_decision():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            assert "Answered rounds: 1/3" in human_message
            return '{"decision":"finish","reason":"enough evidence for review"}'

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="I explained the tradeoffs, metrics and incident handling.",
        history=[InterviewTurn(speaker="candidate", content="answer")],
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    decision = agent.decide_next_step(context, answered_rounds=1, target_rounds=3)

    assert decision.action == "follow_up"
    assert "minimum rounds" in decision.reason or "execution plan not complete" in decision.reason


def test_interview_agent_next_step_falls_back_when_llm_invalid():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return '{"decision":"unknown"}'

        def warnings(self):
            return []

    request = InterviewRequest(action="reply", answer="answer")
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    decision = agent.decide_next_step(context, answered_rounds=1, target_rounds=3)

    assert decision.action == "follow_up"


def test_interview_agent_next_step_does_not_call_llm_when_round_budget_reached():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            raise AssertionError("LLM should not be called for forced finish")

    request = InterviewRequest(action="reply", answer="answer")
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    decision = agent.decide_next_step(context, answered_rounds=3, target_rounds=3)

    assert decision.action == "finish"


def test_interview_agent_scores_answer_with_llm_output():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            assert "目标岗位：Backend" in human_message
            assert "候选人回答：I improved latency by 30%" in human_message
            return "82\n你能量化结果，表达比较清晰；可以补充更多取舍细节。"

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="Java backend",
        answer="I improved latency by 30%",
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    evaluation = agent.score_answer(context, engine=FakeEngine())

    assert evaluation.score == 82
    assert "量化结果" in evaluation.feedback
    assert evaluation.warnings == []


def test_interview_agent_scores_structured_evaluation_json():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            assert '"missing_points"' in system_message
            assert "当前计划步" in human_message
            return (
                '{"score":76,"feedback":"你说明了方案，但指标还不够具体",'
                '"covered":false,"missing_points":["缺少量化指标"],'
                '"evidence_summary":"说明了缓存方案","next_probe":"追问量化指标和验证方式"}'
            )

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="Java backend",
        answer="我做了缓存优化，因为接口比较慢。",
        history=[
            InterviewTurn(speaker="agent", content="请讲一个性能优化项目。"),
            InterviewTurn(speaker="candidate", content="我做了缓存优化，因为接口比较慢。"),
        ],
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    evaluation = agent.score_answer(context, engine=FakeEngine())

    assert evaluation.score == 76
    assert evaluation.covered is False
    assert evaluation.missing_points == ["缺少量化指标"]
    assert evaluation.evidence_summary == "说明了缓存方案"
    assert evaluation.next_probe == "追问量化指标和验证方式"


def test_interview_agent_score_answer_falls_back_on_invalid_llm_score():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return "not a score\nbad"

        def warnings(self):
            return ["fallback warning"]

    request = InterviewRequest(action="reply", answer="short answer")
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    evaluation = agent.score_answer(context, engine=FakeEngine())

    assert evaluation.score > 0
    assert "建议" in evaluation.feedback
    assert evaluation.warnings == ["fallback warning"]


def test_interview_agent_generates_final_reflection(monkeypatch):
    expected_reflection = Reflection(
        weakPoints=["缺少量化结果"],
        suggestions="补充指标和取舍。",
        nextFocus="继续练习项目复盘。",
    )
    expected_trace = _trace_step("reflexion.review")
    seen = {}

    class FakeGraph:
        def invoke(self, state):
            seen.update(state)
            return {"reflection": expected_reflection, "trace": [expected_trace]}

    monkeypatch.setattr(interview_reflection_mod, "build_reflexion_graph", lambda: FakeGraph())

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        resumeText="Java backend",
        history=[InterviewTurn(speaker="candidate", content="answer")],
    )
    agent = interview_mod.InterviewAgent()
    context = agent.build_context(request)

    result = agent.generate_final_reflection(context)

    assert result.reflection is expected_reflection
    assert result.trace_step is expected_trace
    assert seen["history"] == request.history
    assert seen["target_role"] == "Backend"
    assert seen["resume_text"] == "Java backend"
    assert seen["use_llm"] is True


def test_interview_agent_uses_llm_tool_decision_for_reply_follow_up():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            assert "reply_follow_up" in human_message
            return (
                '{"action":"use_tools","reason":"answer mentions a concrete topic",'
                '"tool_calls":[{"name":"search_interview_questions","reason":"probe Spring",'
                '"arguments":{"query":"Backend","topic":"Spring transaction","limit":99}}]}'
            )

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="I used Spring transaction management.",
        history=[
            InterviewTurn(speaker="agent", content="Tell me about a backend project."),
            InterviewTurn(speaker="candidate", content="I used Spring transaction management."),
        ],
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    decisions = agent.decide_tools(context, phase="reply_follow_up")

    assert [d.name for d in decisions] == [interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name]
    assert decisions[0].arguments == {"query": "Backend", "topic": "Spring transaction", "limit": 8}
    assert decisions[0].source == "interview_agent.reply_follow_up.llm"


def test_interview_agent_parses_llm_interview_knowledge_tool_decision():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            assert "search_interview_knowledge" in human_message
            return (
                '{"action":"use_tools","reason":"needs knowledge grounding",'
                '"tool_calls":[{"name":"search_interview_knowledge","reason":"ground Spring probe",'
                '"arguments":{"query":"Spring transaction failed","focus":["transaction"],"top_k":9}}]}'
            )

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        interviewType="technical_basic",
        answer="Spring transaction failed.",
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)
    state = agent.build_state(context)

    decisions = agent.decide_tools(context, phase="reply_follow_up", state=state)

    assert [d.name for d in decisions] == ["search_interview_knowledge"]
    assert decisions[0].arguments["query"] == "Spring transaction failed"
    assert decisions[0].arguments["interviewType"] == "technical_basic"
    assert decisions[0].arguments["targetRole"] == "Backend"
    assert decisions[0].arguments["focus"] == ["transaction"]
    assert decisions[0].arguments["top_k"] == 5


def test_interview_agent_falls_back_when_llm_tool_decision_is_invalid():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return "not json"

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="Spring transaction management",
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    decisions = agent.decide_tools(context, phase="reply_follow_up")

    assert [d.name for d in decisions] == [interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name]
    assert decisions[0].arguments["query"] == "Backend"
    assert decisions[0].arguments["topic"] == "spring transaction management"


def test_interview_agent_allows_llm_to_skip_reply_follow_up_tools():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return '{"action":"skip_tools","reason":"the answer already has enough detail","tool_calls":[]}'

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="Detailed answer with concrete tradeoffs and metrics.",
    )
    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    context = agent.build_context(request)

    assert agent.decide_tools(context, phase="reply_follow_up") == []


def test_interview_agent_generates_next_question_with_tool_context():
    class FakeEngine:
        mode = "heuristic"

        def __init__(self):
            self.human_message = ""
            self.system_message = ""

        def render(self, system_message, human_message, fallback):
            self.system_message = system_message
            self.human_message = human_message
            return "请说明你如何定位 Spring 事务失效的根因？"

        def warnings(self):
            return []

    class FakeToolbox:
        def execute(self, decision, session_id):
            if decision.name == interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name:
                assert decision.arguments["topic"] == "spring transaction failed"
                return {
                    "items": [
                        {
                            "question": "事务为什么会失效？",
                            "followUps": ["如何验证代理是否生效？"],
                        }
                    ]
                }
            if decision.name == "search_interview_knowledge":
                return {"results": [], "digest": "- Spring 事务失效：关注代理、自调用和传播行为", "count": 1}
            raise AssertionError(decision.name)

    engine = FakeEngine()
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="Spring transaction failed",
        history=[
            InterviewTurn(speaker="agent", content="讲一个后端项目。"),
            InterviewTurn(speaker="candidate", content="Spring transaction failed"),
        ],
        conversationSessionId=123,
    )
    agent = interview_mod.InterviewAgent(toolbox=FakeToolbox(), engine=engine)
    context = agent.build_context(request)

    generated = agent.generate_next_question(
        context,
        engine=engine,
        questions=["默认问题？"],
        total_rounds=1,
    )

    assert generated.question == "请说明你如何定位 Spring 事务失效的根因？"
    assert generated.warnings == []
    assert "如何验证代理是否生效" in engine.human_message
    assert generated.tool_calls == [
        interview_mod.SEARCH_INTERVIEW_QUESTIONS_TOOL.name,
        "search_interview_knowledge",
    ]
    assert generated.tool_metadata["knowledge"]["hitCount"] == 1
    assert "当前计划步" in engine.human_message
    assert "本步计划目标" in engine.human_message
    assert "当前计划步目标是最高优先级约束" in engine.system_message


def test_system_design_prompt_uses_distinct_question_strategy():
    class FakeEngine:
        mode = "heuristic"

        def __init__(self):
            self.system_message = ""

        def render(self, system_message, human_message, fallback):
            self.system_message = system_message
            return fallback()

        def warnings(self):
            return []

    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        interviewType="system_design",
        answer="I would use Redis and MySQL.",
        history=[
            InterviewTurn(speaker="agent", content="设计一个高并发订单系统，你会先澄清哪些需求？"),
            InterviewTurn(speaker="candidate", content="I would use Redis and MySQL."),
        ],
        rounds=5,
    )
    engine = FakeEngine()
    agent = interview_mod.InterviewAgent(engine=engine)
    context = agent.build_context(request)

    agent.generate_next_question(context, engine=engine, questions=[], total_rounds=1)

    assert "系统设计" in engine.system_message
    assert "需求、架构、数据、扩展、可用性或性能权衡" in engine.system_message


def test_public_iter_events_delegate_to_interview_agent_provider(monkeypatch):
    expected = _response("delegated?")
    seen: list[InterviewRequest] = []

    class FakeInterviewAgent:
        def start(self, request: InterviewRequest):
            seen.append(request)
            yield "result", expected

        def reply(self, request: InterviewRequest):
            seen.append(request)
            yield "result", expected

    monkeypatch.setattr(interview_mod, "get_interview_agent", lambda: FakeInterviewAgent())

    start_request = InterviewRequest(action="start")
    reply_request = InterviewRequest(action="reply", answer="answer")

    assert list(interview_mod.iter_interview_start_events(start_request)) == [("result", expected)]
    assert list(interview_mod.iter_interview_reply_events(reply_request)) == [("result", expected)]
    assert seen == [start_request, reply_request]


# ── finish guard tests ──────────────────────────────────────────────────────


def test_finish_guard_blocks_llm_finish_before_min_rounds():
    class FakeEngine:
        mode = "llm"

        def render(self, system_message, human_message, fallback):
            return '{"decision":"finish","reason":"enough"}'

        def warnings(self):
            return []

    agent = interview_mod.InterviewAgent(engine=FakeEngine())
    request = InterviewRequest(
        action="reply",
        candidate=CandidateProfile(name="Ada", targetRole="Backend"),
        answer="I don't know.",
        history=[
            InterviewTurn(speaker="agent", content="请介绍一下你的项目经验。"),
            InterviewTurn(speaker="candidate", content="I don't know."),
        ],
        rounds=5,
    )
    context = agent.build_context(request)
    state = agent.build_state(context)

    decision = agent.decide_next_step(context, state=state)

    assert decision.action == "follow_up"
    assert "minimum rounds" in decision.reason or "execution plan not complete" in decision.reason


def test_finish_guard_blocks_weak_competency_before_second_probe():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.types import InterviewStepDecision

    agent = interview_mod.InterviewAgent()
    plan = interview_mod.build_default_plan_spec("simple", "Backend", 5)
    comp_id = plan.competencies[0].id
    state = interview_mod.InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(
                spec_id=comp_id,
                status="weak",
                attempts=1,
                score=40,
            )
        ],
        answered_rounds=3,
        target_rounds=5,
        latest_answer="I don't know.",
    )
    request = InterviewRequest(action="reply", answer="I don't know.", rounds=5)
    context = agent.build_context(request)

    decision = InterviewStepDecision(
        action="finish",
        reason="LLM says finish",
        target_rounds=5,
        answered_rounds=3,
        coverage=0.2,
        current_competency_id=comp_id,
        finish_reason="llm_finish",
    )

    guarded = agent.apply_finish_guard(context, state, decision)

    assert guarded.action == "follow_up"
    assert "weak competency" in guarded.reason


def test_finish_guard_allows_explicit_finish_after_answer():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        answer="stop",
        rounds=5,
        finishAfterAnswer=True,
    )
    context = agent.build_context(request)
    state = agent.build_state(context)

    decision = agent.decide_next_step(context, state=state)

    assert decision.action == "finish"
    assert decision.finish_reason == "user_request"


def test_finish_guard_allows_budget_after_min_rounds():
    agent = interview_mod.InterviewAgent()
    request = InterviewRequest(
        action="reply",
        answer="final",
        history=[
            InterviewTurn(speaker="agent", content="Q1"),
            InterviewTurn(speaker="candidate", content="A1"),
            InterviewTurn(speaker="agent", content="Q2"),
            InterviewTurn(speaker="candidate", content="A2"),
            InterviewTurn(speaker="agent", content="Q3"),
            InterviewTurn(speaker="candidate", content="final"),
        ],
        rounds=3,
    )
    context = agent.build_context(request)
    state = agent.build_state(context)

    decision = agent.decide_next_step(context, state=state)

    assert decision.action == "finish"
    assert decision.finish_reason == "budget_reached"


def test_finish_guard_blocks_budget_when_current_competency_weak():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.types import InterviewStepDecision

    agent = interview_mod.InterviewAgent()
    plan = interview_mod.build_default_plan_spec("simple", "Backend", 7)
    comp_id = plan.competencies[0].id
    state = interview_mod.InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_id,
        competency_states=[
            InterviewCompetencyState(
                spec_id=comp_id,
                status="weak",
                attempts=1,
                score=40,
            )
        ],
        answered_rounds=7,
        target_rounds=7,
        latest_answer="vague answer without details",
    )
    request = InterviewRequest(action="reply", answer="vague", rounds=7)
    context = agent.build_context(request)

    decision = InterviewStepDecision(
        action="finish",
        reason="answered rounds reached the planned interview budget",
        target_rounds=7,
        answered_rounds=7,
        coverage=0.3,
        current_competency_id=comp_id,
        finish_reason="budget_reached",
    )

    guarded = agent.apply_finish_guard(context, state, decision)

    assert guarded.action == "follow_up"
    assert "weak competency" in guarded.reason


def test_finish_guard_allows_coverage_when_no_weak():
    from app.workflows.interview.interview_plan import InterviewCompetencyState
    from app.workflows.interview.types import InterviewStepDecision

    agent = interview_mod.InterviewAgent()
    plan = interview_mod.build_default_plan_spec("simple", "Backend", 7)
    comp_ids = [c.id for c in plan.competencies]
    state = interview_mod.InterviewSessionState(
        phase="probing",
        plan_spec=plan,
        current_competency_id=comp_ids[0],
        competency_states=[
            InterviewCompetencyState(spec_id=comp_ids[0], status="covered", attempts=2, score=85),
            InterviewCompetencyState(spec_id=comp_ids[1], status="covered", attempts=1, score=80),
        ],
        answered_rounds=4,
        target_rounds=7,
        latest_answer="strong answer",
    )
    request = InterviewRequest(action="reply", answer="good", rounds=7)
    context = agent.build_context(request)

    decision = InterviewStepDecision(
        action="finish",
        reason="coverage sufficient (100%) for required competencies",
        target_rounds=7,
        answered_rounds=4,
        coverage=1.0,
        current_competency_id=comp_ids[0],
        finish_reason="coverage_sufficient",
    )

    guarded = agent.apply_finish_guard(context, state, decision)

    assert guarded.action == "finish"
