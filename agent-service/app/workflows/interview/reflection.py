from __future__ import annotations

from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from ...llm import NarrativeEngine, render_result
from ...models import InterviewResponse, InterviewTurn, Reflection, TraceStep
from .interview_prompting import InterviewPromptComposer
from .interview_plan import build_default_plan_spec
from .scoring import score_answer_with_llm
from .state import InterviewSessionState


class ReflexionState(TypedDict, total=False):
    history: list[InterviewTurn]
    reflection: Reflection
    trace: list[TraceStep]
    target_role: str
    resume_text: str | None
    use_llm: bool


def review_answers_heuristic(history: list[InterviewTurn]) -> Reflection:
    weak_points: list[str] = []
    scores = [turn.score for turn in history if turn.speaker == "agent" and turn.score is not None]
    contents = " ".join(turn.content for turn in history if turn.speaker == "candidate")
    if scores and sum(scores) / len(scores) < 75:
        weak_points.append("回答结构不够稳定，亮点表达偏弱。")
    if "%" not in contents and "提升" not in contents and "优化" not in contents:
        weak_points.append("缺少量化成果或业务结果，难以形成说服力。")
    if "项目" not in contents and "系统" not in contents:
        weak_points.append("项目案例引用不足，回答容易显得空泛。")
    if weak_points:
        suggestions = "针对上述薄弱点，建议采用 STAR 结构，优先准备 2 个与你目标岗位最相关的项目案例。"
        next_focus = "围绕项目目标、个人职责、关键决策和量化结果进行复盘练习。"
    else:
        suggestions = "整体回答基础较好，可进一步压缩开头并强化结论。"
        next_focus = "保持当前质量，继续准备更高难度追问。"
    return Reflection(
        weak_points=weak_points,
        suggestions=suggestions,
        next_focus=next_focus,
    )


def review_answers_with_llm(
    engine: NarrativeEngine,
    history: list[InterviewTurn],
    target_role: str,
    resume_text: str | None,
) -> tuple[Reflection, list[str]]:
    pairs: list[dict[str, Any]] = []
    last_question: str | None = None
    for turn in history:
        if turn.speaker == "agent" and turn.score is None:
            content = (turn.content or "").strip()
            if content:
                last_question = content
        elif turn.speaker == "candidate":
            pairs.append({"question": last_question or "（面试问题未记录）", "answer": turn.content or "", "score": None})
        elif turn.speaker == "agent" and turn.score is not None and pairs and pairs[-1]["score"] is None:
            pairs[-1]["score"] = int(turn.score)

    qa_blocks = []
    for pair in pairs:
        block = f"问：{pair['question']}\n答：{pair['answer']}"
        if pair["score"] is not None:
            block += f"\n该题得分：{pair['score']}分"
        qa_blocks.append(block)
    qa_text = "\n\n".join(qa_blocks)
    resume_hint = ""
    if resume_text:
        resume_hint = f"\n\n求职者简历要点：{resume_text[:500]}"

    dummy_state = InterviewSessionState(
        phase="reflection",
        plan_spec=build_default_plan_spec("simple", target_role, 7),
    )

    rr = render_result(engine,
        system_message=InterviewPromptComposer.compose_reflection_system(dummy_state),
        human_message=InterviewPromptComposer.compose_reflection_human(
            target_role=target_role,
            qa_text=qa_text,
            resume_hint=resume_hint,
        ),
        fallback=lambda: format_reflection_heuristic(review_answers_heuristic(history)),
    )

    return parse_llm_reflection(rr.text), rr.warnings


def format_reflection_heuristic(reflection: Reflection) -> str:
    if reflection.weak_points:
        weak_block = "\n".join(f"- {item}" for item in reflection.weak_points)
    else:
        weak_block = "（无）"
    return f"弱点：\n{weak_block}\n建议：{reflection.suggestions}\n下一步：{reflection.next_focus}"


def parse_reflection_heuristic(text: str) -> Reflection:
    return review_answers_heuristic([])


_EMPTY_WEAK_POINT_MARKERS = {"无", "（无）", "暂无", "暂无明显薄弱点", "没有明显薄弱点", ""}


def _parse_weak_points_line(content: str) -> list[str]:
    content = content.strip()
    if not content or content in _EMPTY_WEAK_POINT_MARKERS:
        return []
    return [_clean_weak_point_item(content)] if _clean_weak_point_item(content) else []


def _clean_weak_point_item(content: str) -> str:
    text = str(content or "").strip()
    if not text or text in _EMPTY_WEAK_POINT_MARKERS:
        return ""
    for prefix in ("-", "•", "*", "1.", "2.", "3.", "1、", "2、", "3、"):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    if "：" in text:
        text = text.split("：", 1)[0].strip()
    elif ":" in text:
        text = text.split(":", 1)[0].strip()
    text = text.strip(" -—–：:，,。；;")
    return text


def parse_llm_reflection(raw: str) -> Reflection:
    weak_points: list[str] = []
    suggestions = ""
    next_focus = ""
    current_section = ""

    lines = raw.strip().split("\n")
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("弱点") or line.startswith("薄弱点"):
            content = line.split("：", 1)[-1].strip() if "：" in line else ""
            current_section = "weak"
            if content:
                weak_points.extend(_parse_weak_points_line(content))
        elif line.startswith("建议"):
            content = line.split("：", 1)[-1].strip() if "：" in line else ""
            current_section = "suggestions"
            if content:
                suggestions = content
        elif line.startswith("下一步"):
            content = line.split("：", 1)[-1].strip() if "：" in line else ""
            current_section = "next"
            if content:
                next_focus = content
        elif current_section == "weak" and line.startswith(("-", "•", "*")):
            item = _clean_weak_point_item(line)
            if item:
                weak_points.append(item)

    deduped: list[str] = []
    seen: set[str] = set()
    for item in weak_points:
        cleaned = _clean_weak_point_item(item)
        if not cleaned or cleaned in seen:
            continue
        seen.add(cleaned)
        deduped.append(cleaned)

    return Reflection(weak_points=deduped[:3], suggestions=suggestions, next_focus=next_focus)


def review_answers(state: ReflexionState) -> ReflexionState:
    history = state.get("history", [])
    trace = list(state.get("trace", []))
    if state.get("use_llm"):
        from ...config import get_settings

        settings = get_settings()
        interview_timeout = min(settings.llm_timeout_seconds, 10.0)
        engine = NarrativeEngine(timeout_override=interview_timeout, retries_override=0)
        target_role = state.get("target_role") or "目标岗位"
        resume_text = state.get("resume_text")
        state["reflection"], eval_warnings = review_answers_with_llm(engine, history, target_role, resume_text)
        trace.append(
            TraceStep(
                step="reflexion.review",
                status="fallback" if eval_warnings else "completed",
                summary="复盘本轮回答质量，识别薄弱点并生成下一轮改进方向。",
                toolCalls=[],
                warnings=eval_warnings,
            )
        )
    else:
        state["reflection"] = review_answers_heuristic(history)
        trace.append(
            TraceStep(
                step="reflexion.review",
                status="completed",
                summary="复盘本轮回答质量，识别薄弱点并生成下一轮改进方向。",
                toolCalls=[],
                warnings=[],
            )
        )
    state["trace"] = trace
    return state


def end_reflection(state: ReflexionState) -> str:
    return END


def build_reflexion_graph():
    graph = StateGraph(ReflexionState)
    graph.add_node("review", review_answers)
    graph.add_edge(START, "review")
    graph.add_conditional_edges("review", end_reflection)
    return graph.compile()


def strip_scored_feedback_agent_rows(turns: list[InterviewTurn]) -> list[InterviewTurn]:
    return [turn for turn in turns if not (turn.speaker == "agent" and turn.score is not None)]


def drop_trailing_agent_question(turns: list[InterviewTurn]) -> list[InterviewTurn]:
    out = list(turns)
    while len(out) >= 1 and out[-1].speaker == "agent":
        out.pop()
    return out


def last_scored_overall(turns: list[dict[str, Any]]) -> int:
    for row in reversed(turns):
        if row.get("speaker") == "agent" and row.get("score") is not None:
            try:
                return int(row["score"])
            except (TypeError, ValueError):
                return 0
    return 0


def count_substantive_candidate_answers(turns_raw: list[dict[str, Any]]) -> int:
    count = 0
    for row in turns_raw:
        if row.get("speaker") != "candidate":
            continue
        if (row.get("content") or "").strip():
            count += 1
    return count


def run_interview_early_exit_completion_impl(
    turns_raw: list[dict[str, Any]],
    target_role: str,
    resume_text: str | None,
    stored_plan_summary: str,
) -> tuple[list[dict[str, Any]], InterviewResponse, list[TraceStep]]:
    """Complete missing per-answer feedback and final reflection for early exit."""
    from ...config import get_settings

    settings = get_settings()
    interview_timeout = min(settings.llm_timeout_seconds, 10.0)
    engine = NarrativeEngine(timeout_override=interview_timeout, retries_override=0)

    merged: list[dict[str, Any]] = []
    eval_trace: list[TraceStep] = []
    index = 0
    while index < len(turns_raw):
        row = dict(turns_raw[index])
        if row.get("speaker") != "candidate":
            merged.append(row)
            index += 1
            continue
        merged.append(row)
        next_row = turns_raw[index + 1] if index + 1 < len(turns_raw) else None
        has_feedback = (
            next_row is not None
            and next_row.get("speaker") == "agent"
            and next_row.get("score") is not None
        )
        if has_feedback:
            merged.append(dict(next_row))
            index += 2
            continue
        answer = (row.get("content") or "").strip()
        score, feedback, eval_warnings = score_answer_with_llm(engine, answer, target_role, resume_text)
        merged.append({"speaker": "agent", "content": feedback, "score": score, "feedback": None})
        eval_trace.append(
            TraceStep(
                step="interview.evaluate_answer",
                status="fallback" if eval_warnings else "completed",
                summary="对用户本轮回答进行评分并生成改进反馈。",
                toolCalls=[],
                warnings=eval_warnings,
            )
        )
        index += 1

    ref_models = [InterviewTurn.model_validate(turn) for turn in merged]
    while ref_models and ref_models[-1].speaker == "agent" and ref_models[-1].score is None:
        ref_models.pop()
    graph = build_reflexion_graph()
    rg_state = graph.invoke({
        "history": ref_models,
        "trace": [],
        "target_role": target_role,
        "resume_text": resume_text,
        "use_llm": True,
    })
    reflection = rg_state["reflection"]
    graph_trace = rg_state.get("trace") or []
    reflection_step = graph_trace[-1] if graph_trace else TraceStep(
        step="reflexion.review",
        status="completed",
        summary="复盘本轮回答质量，识别薄弱点并生成改进方向。",
        toolCalls=[],
        warnings=[],
    )

    plan_out = (stored_plan_summary or "").strip()
    if plan_out:
        plan_out = f"{plan_out} · 提前结束"
    else:
        plan_out = "面试结束（提前退出）"

    scored_values = [int(row["score"]) for row in merged if row.get("speaker") == "agent" and row.get("score") is not None]
    overall = round(sum(scored_values) / len(scored_values)) if scored_values else last_scored_overall(merged)
    all_trace = [*eval_trace, reflection_step]
    response = InterviewResponse(
        status="completed",
        planSummary=plan_out,
        nextQuestion=None,
        overallScore=overall,
        turns=[InterviewTurn.model_validate(turn) for turn in merged],
        reflection=reflection,
        trace=all_trace,
        warnings=[],
    )
    return merged, response, all_trace

