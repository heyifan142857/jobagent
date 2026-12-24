from __future__ import annotations

from ...models import InterviewResponse


def format_interview_for_chat_display(resp: InterviewResponse) -> str:
    """Render interview workflow output for chat bubbles."""
    agent_turns = [turn for turn in resp.turns if turn.speaker == "agent"]
    if resp.status == "completed":
        lines = [(turn.content or "").strip() for turn in agent_turns if (turn.content or "").strip()]
        base = "\n\n".join(lines) if lines else "面试已结束。"
        reflection = resp.reflection
        if reflection is None:
            return base
        chunks: list[str] = [base, "——", "【复盘小结】"]
        if reflection.weak_points:
            chunks.append("薄弱点：" + "、".join(str(item) for item in reflection.weak_points[:5] if str(item).strip()))
        if (reflection.suggestions or "").strip():
            chunks.append("建议：" + reflection.suggestions.strip())
        if (reflection.next_focus or "").strip():
            chunks.append("下一步：" + reflection.next_focus.strip())
        return "\n".join(chunks)

    next_question = (resp.next_question or "").strip()
    if not next_question:
        lines = [(turn.content or "").strip() for turn in agent_turns if (turn.content or "").strip()]
        base = "\n\n".join(lines) if lines else "请听题后作答。"
        return f"{base}\n\n——\n请在下框继续作答。"

    brief = ""
    if len(agent_turns) >= 2:
        brief = (agent_turns[0].content or "").strip()
    elif len(agent_turns) == 1:
        solo = (agent_turns[0].content or "").strip()
        if solo != next_question:
            brief = solo

    parts: list[str] = [next_question]
    if brief:
        one = brief.replace("\n", " ").strip()
        if len(one) > 140:
            one = one[:137] + "..."
        parts.append(f"（{one}）")
    parts.append("——")
    parts.append("请直接在下框回答。")
    return "\n".join(parts)

