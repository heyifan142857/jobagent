import json

from app.agent.context import AgentContext
from app.agent.context_composer import ContextComposer
from app.agent.session_memory import build_session_summary, maybe_update_session_summary
from app.agent.tool_result_refs import build_tool_call_refs, format_tool_call_for_prompt


def _long_match_result():
    matches = [
        {
            "jobId": f"job_{i}",
            "score": 90 - i,
            "summary": f"Java 后端工程师 #{i} — 示例公司",
            "strengths": ["Spring"],
            "gapAnalysis": ["缺 Kafka"],
        }
        for i in range(20)
    ]
    return {"matches": matches, "trace": [], "warnings": []}


def test_tool_call_stores_refs_not_in_prompt():
    ctx = AgentContext()
    result = _long_match_result()
    ctx.add_tool_call("match_jobs", {}, result, success=True, summary="找到 20 个岗位")

    call = ctx.tool_calls[0]
    assert call["artifactRef"]["kind"] == "match_report"
    assert call["artifactRef"]["matchCount"] == 20
    assert call["rawResultRef"].startswith("tool_call:")

    prompt_line = format_tool_call_for_prompt(call, max_summary_chars=200)
    assert "summary:" in prompt_line
    assert "artifactRef:" in prompt_line
    assert '"matches"' not in prompt_line


def test_composer_excludes_raw_tool_results():
    ctx = AgentContext()
    ctx.add_tool_call(
        "fetch_webpage",
        {"url": "https://example.com"},
        {"url": "https://example.com", "content": "x" * 10000},
        success=True,
        summary="抓取成功",
    )

    text = ContextComposer().compose_for_plan(ctx, "继续")

    assert "Recent tool summaries (refs only, no raw payloads):" in text
    assert "x" * 100 not in text


def test_composer_sliding_window_caps_dialogue():
    ctx = AgentContext()
    for i in range(30):
        ctx.add_user_message(f"user message {i}")
        ctx.add_assistant_message(f"assistant reply {i}")

    composer = ContextComposer()
    composer.recent_turns = 5
    text = composer.format_dialogue(ctx, limit=20)

    assert "user message 29" in text
    assert "user message 0" not in text
    assert "summarized in session summary" in text


def test_session_summary_updates_after_threshold():
    ctx = AgentContext(candidate={"targetRole": "Java 后端"})
    for i in range(12):
        ctx.add_user_message(f"问题 {i}")
        ctx.add_assistant_message(f"回答 {i}")

    updated = maybe_update_session_summary(
        ctx,
        compress_every_turns=10,
        json_threshold_chars=999999,
        session_summary_chars=1200,
        recent_turns=10,
        use_llm=False,
    )

    assert updated is True
    assert ctx.session_summary
    assert "Java 后端" in ctx.session_summary
    assert ctx.summary_message_count == 24


def test_session_summary_persisted():
    ctx = AgentContext(candidate={"targetRole": "Backend"})
    for i in range(11):
        ctx.add_user_message(f"q{i}")
    ctx.maybe_update_session_summary()

    restored = AgentContext.from_dict(ctx.to_dict())
    assert restored.session_summary == ctx.session_summary
    assert restored.summary_message_count == ctx.summary_message_count


def test_build_session_summary_includes_archived_dialogue():
    ctx = AgentContext()
    for i in range(25):
        ctx.add_user_message(f"turn-{i}")

    summary = build_session_summary(ctx, max_chars=2000, recent_turns=5)

    assert "turn-0" in summary or "较早对话" in summary


def test_composer_includes_session_summary_when_present():
    ctx = AgentContext(session_summary="本会话已完成岗位匹配，准备模拟面试。")
    text = ContextComposer().compose_for_plan(ctx, "我们现在准备什么？")

    assert "Session summary (compressed earlier context):" in text
    assert "岗位匹配" in text


def test_profile_block_respects_char_budget():
    ctx = AgentContext(
        user_profile={
            "basicInfo": {"name": "Test User", "experienceLevel": "junior"},
            "careerGoals": {"targetRoles": ["Role"] * 20},
            "skills": [f"skill-{i}" for i in range(50)],
        }
    )
    composer = ContextComposer()
    composer.profile_chars = 200
    block = composer._profile_block(ctx)

    assert len(block) <= 250
