from __future__ import annotations

from ...models import InterviewResponse


def format_interview_for_chat_display(resp: InterviewResponse) -> str:
    """Render interview workflow output for chat bubbles."""
    feedback_turns = [turn for turn in resp.turns if turn.speaker == "agent" and turn.score is not None]
    last_feedback = (feedback_turns[-1].content or "").strip() if feedback_turns else ""

    if resp.status == "completed":
        chunks: list[str] = []
        if last_feedback:
            score = feedback_turns[-1].score
            chunks.append(f"最后一答点评（{score} 分）：\n{last_feedback}")
        reflection = resp.reflection
        summary_title = f"【复盘小结】本次综合得分：{resp.overall_score} 分"
        if reflection is None:
            chunks.extend(["——", f"面试已结束。本次综合得分：{resp.overall_score} 分。"])
            return "\n\n".join(chunks)
        if last_feedback:
            chunks.append("——")
        chunks.append(summary_title)
        if reflection.weak_points:
            chunks.append("薄弱点：" + "、".join(str(item) for item in reflection.weak_points[:5] if str(item).strip()))
        if (reflection.suggestions or "").strip():
            chunks.append("建议：" + reflection.suggestions.strip())
        if (reflection.next_focus or "").strip():
            chunks.append("下一步：" + reflection.next_focus.strip())
        return "\n".join(chunks)

    next_question = (resp.next_question or "").strip()
    agent_turns = [turn for turn in resp.turns if turn.speaker == "agent"]
    if not next_question:
        lines = [(turn.content or "").strip() for turn in agent_turns if (turn.content or "").strip()]
        base = "\n\n".join(lines) if lines else "请听题后作答。"
        return f"{base}\n\n——\n请在下框继续作答。"

    brief = ""
    if last_feedback:
        brief = last_feedback.replace("\n", " ").strip()
    elif len(agent_turns) == 1:
        solo = (agent_turns[0].content or "").strip()
        if solo != next_question:
            brief = solo

    parts: list[str] = []
    if brief:
        score_tag = f"（{feedback_turns[-1].score} 分）" if last_feedback and feedback_turns[-1].score is not None else ""
        label = "上一题点评" if last_feedback else "面试官点评"
        parts.append(f"{label}{score_tag}：{brief}")
        parts.append("")
    parts.append(f"下一题：\n{next_question}")
    parts.append("——")
    parts.append("请直接在下框作答。")
    return "\n".join(parts)
