from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app import backend_store as backend_store_module
from app.agent.context import AgentContext
from app.backend_api import (
    get_interview,
    interview_early_exit,
    reply_interview,
    reply_interview_stream,
    start_interview,
)
from app.models import (
    CandidateProfile,
    ChatRequest,
    InterviewEarlyExitApiPayload,
    InterviewReplyApiPayload,
    InterviewStartApiPayload,
    InterviewTurn,
)
from app.workflows.chat import run_chat
from app.workflows.interview import agent as interview_agent_mod
from app.workflows.interview import reflection as reflection_mod
from app.workflows.interview.history import get_interview_type_from_session, persist_interview_type_to_session
from app.workflows.interview.interview_store import ConversationInterviewStateStore, InterviewStateRef
from app.workflows.interview.state import InterviewSessionState


@pytest.fixture
def temp_store(tmp_path, monkeypatch):
    from app.config import get_settings

    get_settings.cache_clear()
    monkeypatch.setenv("LLM_BASE_URL", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("LLM_MODEL", "")
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "")
    settings = get_settings()
    monkeypatch.setattr(settings, "log_dir", str(tmp_path / "logs"), raising=False)
    settings.llm_base_url = ""
    settings.llm_api_key = ""
    settings.llm_model = ""

    store = backend_store_module.BackendStore()
    monkeypatch.setattr(backend_store_module, "_store", store)

    orig_invoke = interview_agent_mod.invoke_tool_logged

    def fake_invoke(tool, arguments, **kwargs):
        name = getattr(tool, "name", "") or ""
        if name == interview_agent_mod.SEARCH_INTERVIEW_KNOWLEDGE_TOOL_NAME:
            return {"results": [], "digest": "", "count": 0}
        return orig_invoke(tool, arguments, **kwargs)

    monkeypatch.setattr("app.workflows.interview.agent_support.invoke_tool_logged", fake_invoke)
    monkeypatch.setattr(interview_agent_mod.InterviewAgent, "_interview_knowledge_decisions", lambda *a, **k: [])
    from app.rag.retriever import KnowledgeRetriever

    monkeypatch.setattr(KnowledgeRetriever, "search_many", lambda *a, **k: [])
    yield store
    get_settings.cache_clear()


def _scope(port: int = 10001) -> Request:
    return Request(
        {
            "type": "http",
            "headers": [],
            "method": "POST",
            "path": "/",
            "client": ("127.0.0.1", port),
            "server": ("testserver", 80),
        }
    )


def _active_interview_id(store, session_id: int) -> int | None:
    saved = store.get_conversation(session_id)
    return AgentContext.from_dict(saved["context"]).active_interview_session_id if saved else None


def test_context_roundtrip_preserves_interview_state_fields(temp_store) -> None:
    ctx = AgentContext(interview_plan_type="behavioral", interview_state={"answered_rounds": 2})
    restored = AgentContext.from_dict(ctx.to_dict())
    assert restored.interview_plan_type == "behavioral"
    assert restored.interview_state == {"answered_rounds": 2}

    sid = temp_store.create_conversation(ctx.to_dict())
    persist_interview_type_to_session(sid, "system_design")
    assert get_interview_type_from_session(sid) == "system_design"

    class _State:
        plan_spec = None
        competency_states = []
        current_competency_id = "c1"
        asked_questions = ["q"]
        answered_rounds = 1
        execution_plan = None

    ConversationInterviewStateStore().save(InterviewStateRef("conversation", sid), _State())
    temp_store.update_conversation(sid, AgentContext.from_dict(temp_store.get_conversation(sid)["context"]).to_dict())
    assert ConversationInterviewStateStore().load(InterviewStateRef("conversation", sid))["current_competency_id"] == "c1"


def test_chat_quick_interview_keeps_type_focus_and_hides_scores_during_replies(temp_store) -> None:
    ctx = AgentContext(candidate={"name": "张三", "targetRole": "后端工程师"}, resume_text="Java Redis 高并发")
    sid = temp_store.create_conversation(ctx.to_dict())

    started = run_chat(
        ChatRequest(
            message="开始模拟面试",
            sessionId=sid,
            confirmedAction={
                "actionType": "start_interview",
                "deliveryMode": "chat_quick",
                "interviewConfig": {
                    "interviewType": "behavioral",
                    "rounds": 15,
                    "focusInstructions": ["跨团队沟通"],
                    "useInterviewMemory": False,
                },
            },
        )
    )
    iid = _active_interview_id(temp_store, sid)
    assert iid is not None
    assert started.interview is None
    assert temp_store.get_interview_session(iid)["candidate_json"] is not None

    for i in range(1, 4):
        out = run_chat(ChatRequest(message=f"第{i}次跨团队协调回答，推动缓存优化使延迟降低40%，项目系统更稳定。", sessionId=sid))
        assert out.interview is None
        assert out.actions == []

    row = temp_store.get_interview_session(iid)
    assert row["status"] == "in_progress"
    assert row["overall_score"] is None
    assert all(t["score"] is None for t in temp_store.get_interview_turns(iid))
    meta = json.loads(row["metadata_json"])
    plan_spec = meta["interview_state"]["plan_spec"]
    assert plan_spec["interview_type"] == "behavioral"
    assert plan_spec["target_rounds"] == 15
    assert "跨团队沟通" in plan_spec["prompt_profile"]["focus_instructions"]


def test_chat_completion_syncs_profile_weak_points_and_survives_context_save(temp_store, monkeypatch) -> None:
    from app.models import Reflection
    from app.workflows.interview.types import InterviewAnswerEvaluation

    def _fake_65(*a, **k):
        return InterviewAnswerEvaluation(
            score=65,
            feedback="缺少具体指标。",
            warnings=[],
            covered=False,
            missing_points=["量化指标"],
            evidence_summary="回答笼统",
        )

    monkeypatch.setattr("app.workflows.interview.answering.score_answer_evaluation_with_llm", _fake_65)
    monkeypatch.setattr("app.services.interview_turn_scoring.score_answer_evaluation_with_llm", _fake_65)
    monkeypatch.setattr(
        reflection_mod,
        "review_answers_with_llm",
        lambda *a, **k: (
            Reflection(weakPoints=["回答缺少量化结果"], suggestions="补充指标。", nextFocus="项目复盘"),
            [],
        ),
    )
    ctx = AgentContext(candidate={"name": "张三", "targetRole": "后端工程师"}, resume_text="Java")
    sid = temp_store.create_conversation(ctx.to_dict())
    run_chat(
        ChatRequest(
            message="开始模拟面试",
            sessionId=sid,
            confirmedAction={
                "actionType": "start_interview",
                "deliveryMode": "chat_quick",
                "interviewConfig": {"interviewType": "simple", "rounds": 3, "useInterviewMemory": False},
            },
        )
    )
    iid = _active_interview_id(temp_store, sid)
    assert iid is not None
    run_chat(ChatRequest(message="我做了一点优化，效果还行。", sessionId=sid))
    exited = run_chat(ChatRequest(message="结束面试", sessionId=sid))

    assert exited.interview is None
    assert any(a.action_type == "view_interview_report" and a.interview_config.get("interviewSessionId") == iid for a in exited.actions)
    row = temp_store.get_interview_session(iid)
    assert row["status"] == "completed"
    assert row["overall_score"] == 65

    saved_conv = AgentContext.from_dict(temp_store.get_conversation(sid)["context"])
    assert saved_conv.active_interview_session_id is None
    assert any(a.get("metadata", {}).get("marker") == f"interview_result:{iid}" for a in saved_conv.artifacts)
    uid = temp_store.load_memory_snapshot(session_id=sid)["userId"]
    profile = temp_store.read_user_profile(uid)
    assert profile.get("interviewWeakPointItems") or profile.get("interviewWeakPoints")


def test_budget_finishes_when_target_reached(temp_store) -> None:
    from app.workflows.interview.execution_plan import build_execution_plan
    from app.workflows.interview.interview_plan import build_default_plan_spec

    agent = interview_agent_mod.InterviewAgent()
    spec = build_default_plan_spec("simple", "后端工程师", 3)
    plan = build_execution_plan(spec)
    plan.steps[0].attempts = 1
    plan.steps[0].status = "retrying"
    state = InterviewSessionState(
        phase="scoring",
        plan_spec=spec,
        execution_plan=plan,
        answered_rounds=3,
        target_rounds=3,
        current_competency_id=spec.competencies[0].id,
    )
    ctx = agent.build_context(
        interview_agent_mod.InterviewRequest(
            action="reply", candidate=CandidateProfile(name="A", targetRole="后端"), rounds=3, answer="a"
        )
    )
    decision = agent.decide_next_step(ctx, state=state)
    assert decision.action == "finish"


def test_review_answers_pairs_each_answer_with_its_own_question(monkeypatch) -> None:
    captured = {}

    def fake_render(engine, system_message, human_message, fallback):
        captured["human"] = human_message
        return SimpleNamespace(text="弱点：表达不具体\n建议：多举数据\n下一步：复盘项目", warnings=[])

    monkeypatch.setattr(reflection_mod, "render_result", fake_render)
    history = [
        InterviewTurn(speaker="agent", content="Q1 请介绍项目"),
        InterviewTurn(speaker="candidate", content="A1 回答项目"),
        InterviewTurn(speaker="agent", content="F1 对A1的点评", score=80),
        InterviewTurn(speaker="agent", content="Q2 请介绍并发"),
        InterviewTurn(speaker="candidate", content="A2 回答并发"),
    ]
    reflection_mod.review_answers_with_llm(object(), history, "后端", None)
    text = captured["human"]
    assert "问：Q1 请介绍项目\n答：A1 回答项目" in text
    assert "问：Q2 请介绍并发\n答：A2 回答并发" in text
    assert "问：F1" not in text


def test_review_heuristic_uses_agent_feedback_scores() -> None:
    high = [
        InterviewTurn(speaker="agent", content="Q1"),
        InterviewTurn(speaker="candidate", content="项目 系统 优化 提升 30% 因为...所以..."),
        InterviewTurn(speaker="agent", content="很好", score=95),
    ]
    low = [InterviewTurn(speaker="candidate", content="不知道"), InterviewTurn(speaker="agent", content="偏弱", score=40)]
    assert "回答结构不够稳定，亮点表达偏弱。" not in reflection_mod.review_answers_heuristic(high).weak_points
    assert "回答结构不够稳定，亮点表达偏弱。" in reflection_mod.review_answers_heuristic(low).weak_points


def test_background_scoring_is_nonblocking_and_final_report_has_stats(temp_store, monkeypatch) -> None:
    from app.workflows.interview.types import InterviewAnswerEvaluation

    score_map = {"第一次作答": 60, "第二次作答": 90, "第三次作答": 80}

    def fake_score(engine, answer, *a, **k):
        time.sleep(0.4)
        s = score_map.get(answer, 75)
        return InterviewAnswerEvaluation(
            score=s,
            feedback=f"第{s}分点评",
            warnings=[],
            covered=s >= 70,
            missing_points=[] if s >= 70 else ["缺少细节"],
            evidence_summary=f"证据{s}",
            next_probe=None,
        )

    monkeypatch.setattr("app.workflows.interview.answering.score_answer_evaluation_with_llm", fake_score)
    monkeypatch.setattr("app.services.interview_turn_scoring.score_answer_evaluation_with_llm", fake_score)

    started = start_interview(
        _scope(),
        InterviewStartApiPayload(
            candidate={"name": "李四", "targetRole": "后端工程师"},
            resumeText="Java",
            rounds=3,
            interviewType="simple",
        ),
    )
    iid = started["sessionId"]
    assert started["overallScore"] is None
    assert started["report"] is None

    with pytest.raises(HTTPException) as blank_err:
        reply_interview(_scope(10002), iid, InterviewReplyApiPayload(answer="   "))
    assert blank_err.value.status_code == 400

    t0 = time.monotonic()
    r1 = reply_interview(_scope(10003), iid, InterviewReplyApiPayload(answer="第一次作答", answerDurationMs=15000))
    dt1 = time.monotonic() - t0
    r2 = reply_interview(_scope(10004), iid, InterviewReplyApiPayload(answer="第二次作答", answerDurationMs=20000))
    r3 = reply_interview(_scope(10005), iid, InterviewReplyApiPayload(answer="第三次作答", answerDurationMs=10000))

    assert dt1 < 0.3, f"reply blocked on scoring: {dt1:.3f}s"
    assert r1["status"] == "in_progress" and r1["overallScore"] is None
    assert all(t["score"] is None for t in r1["turns"])
    assert r2["status"] == "in_progress" and r2["overallScore"] is None
    assert r3["status"] == "completed"
    assert r3["overallScore"] == round((60 + 90 + 80) / 3)

    report = r3["report"]
    assert report is not None
    assert report["overallScore"] == 77
    assert report["answeredCount"] == 3
    assert report["avgAnswerDurationMs"] == 15000
    assert len(report["scoreTrend"]) == 3 and len(report["dimensions"]) >= 1
    assert report["items"][0]["durationMs"] == 15000
    assert report["items"][0]["score"] == 60

    assert temp_store.get_interview_session(iid)["status"] == "completed"
    assert temp_store.get_interview_session(iid)["plan_summary"].startswith("本轮共 3 轮")

    for caller in (
        lambda: reply_interview(_scope(10006), iid, InterviewReplyApiPayload(answer="已完成后再答")),
        lambda: reply_interview_stream(_scope(10007), iid, InterviewReplyApiPayload(answer="流式再答")),
        lambda: interview_early_exit(iid, InterviewEarlyExitApiPayload(conversationSessionId=None)),
    ):
        with pytest.raises(HTTPException) as err:
            caller()
        assert err.value.status_code == 400

    detail = get_interview(iid)
    scored = [t for t in detail["turns"] if t["score"] is not None]
    assert len(scored) == 3
    assert {t["evaluation"]["evidenceSummary"] for t in scored} == {"证据60", "证据90", "证据80"}
    assert detail["report"]["avgAnswerDurationMs"] == 15000


def test_http_chat_quick_start_without_session_id_binds_reply(temp_store) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    r = client.post(
        "/api/chat",
        json={
            "message": "开始对话内面试",
            "candidate": {"name": "无会话测试", "targetRole": "Java后端工程师"},
            "confirmedAction": {
                "actionType": "start_interview",
                "deliveryMode": "chat_quick",
                "interviewConfig": {"interviewType": "behavioral", "rounds": 5, "useInterviewMemory": False},
            },
        },
    )
    assert r.status_code == 200, r.text
    data = r.json()
    sid = data["sessionId"]
    iid = _active_interview_id(temp_store, sid)
    assert sid is not None and iid is not None
    assert temp_store.get_interview_session(iid)["conversation_session_id"] == sid
    assert data["interview"] is None

    r2 = client.post("/api/chat", json={"message": "上次和同事因为排期有过分歧，后来我主动对齐优先级解决了。", "sessionId": sid})
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert d2["interview"] is None
    assert d2["actions"] == []
    assert _active_interview_id(temp_store, sid) == iid
    assert all(t["score"] is None for t in temp_store.get_interview_turns(iid))
    meta = json.loads(temp_store.get_interview_session(iid)["metadata_json"])
    assert meta["interview_state"]["plan_spec"]["interview_type"] == "behavioral"


def test_chat_display_feedback_before_question_and_early_exit_summary() -> None:
    from app.models import InterviewResponse, Reflection
    from app.workflows.interview.display import format_interview_for_chat_display

    running = InterviewResponse(
        status="in_progress",
        planSummary="本轮共 5 轮",
        nextQuestion="下一道问题？",
        overallScore=82,
        turns=[
            InterviewTurn(speaker="agent", content="本题点评内容", score=82),
            InterviewTurn(speaker="agent", content="下一道问题？"),
        ],
        trace=[],
    )
    text = format_interview_for_chat_display(running)
    assert text.index("本题点评内容") < text.index("下一道问题？")
    assert "82" in text

    early_exit = InterviewResponse(
        status="completed",
        planSummary="本轮共 5 轮",
        nextQuestion=None,
        overallScore=75,
        turns=[
            InterviewTurn(speaker="agent", content="开场旧问题Q1"),
            InterviewTurn(speaker="candidate", content="旧答案A1"),
            InterviewTurn(speaker="agent", content="旧点评F1", score=70),
            InterviewTurn(speaker="agent", content="最后一题点评F_last", score=75),
        ],
        reflection=Reflection(weakPoints=["细节不足"], suggestions="补充指标", nextFocus="复盘"),
        trace=[],
    )
    done_text = format_interview_for_chat_display(early_exit)
    assert "F_last" in done_text and "旧问题Q1" not in done_text and "旧点评F1" not in done_text
    assert "75" in done_text


def test_scoring_prompt_specifies_0_to_100_scale(temp_store) -> None:
    agent = interview_agent_mod.InterviewAgent()
    from app.models import InterviewRequest

    ctx = agent.build_context(InterviewRequest(action="start", candidate=CandidateProfile(name="A", targetRole="后端"), rounds=3))
    state = agent.build_state(ctx)
    sys_msg = interview_agent_mod.InterviewPromptComposer.compose_scoring_system(state)
    assert "0-100" in sys_msg and "禁止用 0-10" in sys_msg


def test_adaptive_prompt_uses_latest_answer_and_keeps_bg_scores(temp_store, monkeypatch) -> None:
    from app.services import interview_session_service as svc
    from app.workflows.interview.types import InterviewAnswerEvaluation

    monkeypatch.setattr(
        "app.services.interview_turn_scoring.score_answer_evaluation_with_llm",
        lambda *a, **k: InterviewAnswerEvaluation(score=88, feedback="好", warnings=[], covered=True, missing_points=[]),
    )
    monkeypatch.setattr(svc, "_fetch_reference_concepts", lambda *a, **k: ["缓存一致性与过期策略的权衡"])
    monkeypatch.setattr("app.services.interview_questions._fetch_reference_concepts", lambda *a, **k: ["缓存一致性与过期策略的权衡"])

    captured = {}

    def fake_render(engine, system_message, human_message, fallback):
        captured["human"] = human_message
        row = temp_store.get_interview_session(captured["iid"])
        m = json.loads(row["metadata_json"])
        m["interview_state"]["turn_evaluations"]["1"] = {"score": 88, "feedback": "后台提前写好", "evaluation": {}}
        temp_store.update_interview_session_metadata(captured["iid"], m)
        return SimpleNamespace(text='{"question":"你刚说用 Lua 原子扣库存，那 Redis 宕机重启后库存数据怎么恢复？"}', warnings=[])

    monkeypatch.setattr("app.services.interview_questions.render_result", fake_render)

    s = start_interview(
        _scope(),
        InterviewStartApiPayload(
            candidate={"name": "追问测试", "targetRole": "Java后端工程师"},
            resumeText="电商秒杀项目使用 Redis 预扣库存",
            rounds=3,
            interviewType="project_deep_dive",
        ),
    )
    captured["iid"] = s["sessionId"]
    out = reply_interview(_scope(10011), captured["iid"], InterviewReplyApiPayload(answer="我在项目里用 Lua 脚本原子扣 Redis 库存防超卖"))
    assert out["nextQuestion"] == "你刚说用 Lua 原子扣库存，那 Redis 宕机重启后库存数据怎么恢复？"
    assert "Lua 脚本原子扣 Redis 库存" in captured["human"]
    assert "严禁照抄" in captured["human"]
    meta = json.loads(temp_store.get_interview_session(captured["iid"])["metadata_json"])
    assert meta["interview_state"]["turn_evaluations"]["1"]["score"] == 88


def test_personalized_fallback_question_when_llm_empty(temp_store, monkeypatch) -> None:
    from app.services import interview_session_service as svc

    monkeypatch.setattr("app.services.interview_questions.render_result", lambda *a, **k: SimpleNamespace(text="", warnings=[]))
    monkeypatch.setattr(svc, "_fetch_reference_concepts", lambda *a, **k: [])
    monkeypatch.setattr("app.services.interview_questions._fetch_reference_concepts", lambda *a, **k: [])

    s = start_interview(
        _scope(),
        InterviewStartApiPayload(
            candidate={"name": "兜底测试", "targetRole": "Java后端工程师"},
            resumeText="电商项目",
            rounds=3,
            interviewType="simple",
        ),
    )
    out = reply_interview(_scope(10012), s["sessionId"], InterviewReplyApiPayload(answer="我们用 Kafka 做了幂等消费和死信处理"))
    q = out["nextQuestion"]
    assert q and "Kafka" in q and q != s["nextQuestion"]
    assert out["overallScore"] is None
