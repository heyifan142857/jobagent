from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .interview_prompting import InterviewPromptComposer as _Composer

from ...agent.control import parse_json_object
from ...llm import NarrativeEngine, render_result
from .interview_prompting import InterviewPromptComposer
from .types import InterviewAnswerEvaluation


def _get_type_scoring_focus(state) -> list[str]:
    from .execution_plan import current_plan_step

    step = current_plan_step(state) if state is not None else None
    if step and step.metadata.get("scoringFocus"):
        return step.metadata["scoringFocus"]
    from .interview_plan import get_strategy

    return get_strategy(state.plan_spec.interview_type if state else "simple").scoring_focus


def _get_type_covered_criteria(state) -> str:
    from .execution_plan import current_plan_step

    step = current_plan_step(state) if state is not None else None
    if step and step.metadata.get("coveredCriteria"):
        return step.metadata["coveredCriteria"]
    from .interview_plan import get_strategy

    return get_strategy(state.plan_spec.interview_type if state else "simple").covered_criteria


def _get_heuristic_keywords(state) -> list[str]:
    from .execution_plan import current_plan_step

    step = current_plan_step(state) if state is not None else None
    interview_type = step.metadata.get("interviewType") if (step and step.metadata) else None
    if not interview_type and state is not None:
        interview_type = state.plan_spec.interview_type
    from .interview_plan import get_strategy

    return get_strategy(interview_type or "simple").heuristic_score_keywords


def score_answer_heuristic(answer: str, state=None) -> tuple[int, str]:
    lowered = answer.lower()
    score = 55
    feedback = []
    if len(answer) > 80:
        score += 10
        feedback.append("回答展开度较好")
    else:
        feedback.append("建议再展开背景、动作和结果")
    type_keywords = _get_heuristic_keywords(state)
    has_type_kw = any(token in lowered for token in type_keywords) if type_keywords else False
    if has_type_kw:
        score += 10
        feedback.append("有结合类型要求作答")
    else:
        feedback.append("建议补充与岗位要求更相关的内容")
    if any(token in lowered for token in ["优化", "提升", "提高", "%", "ms", "用户"]):
        score += 8
        feedback.append("具备结果导向表达")
    else:
        feedback.append("建议加入量化成果")
    if any(token in lowered for token in ["因为", "所以", "因此", "首先"]):
        score += 6
        feedback.append("逻辑结构较清晰")
    else:
        feedback.append("建议使用先结论后细节的表达方式")
    return min(score, 95), "；".join(feedback)


def _heuristic_missing_points(answer: str, state=None) -> list[str]:
    lowered = answer.lower()
    type_keywords = _get_heuristic_keywords(state)
    missing: list[str] = []
    if len(answer) <= 80:
        missing.append("背景、动作和结果展开不足")
    if type_keywords and not any(token in lowered for token in type_keywords):
        missing.append("缺少与面试类型相关的具体内容")
    if not any(token in lowered for token in ["优化", "提升", "提高", "%", "ms", "用户"]):
        missing.append("缺少量化结果或影响")
    if not any(token in lowered for token in ["因为", "所以", "因此", "首先"]):
        missing.append("逻辑链路不够清晰")
    return missing


def _coerce_str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text:
            out.append(text[:80])
    return out[:5]


def _parse_structured_evaluation(raw: str, warnings: list[str], answer: str, state=None) -> InterviewAnswerEvaluation | None:
    parsed = parse_json_object(raw)
    if not isinstance(parsed, dict):
        return None
    try:
        score = min(max(int(parsed.get("score")), 0), 100)
    except (TypeError, ValueError):
        return None
    _, fallback_feedback = score_answer_heuristic(answer, state=state)
    feedback = str(parsed.get("feedback") or fallback_feedback).strip()
    covered_raw = parsed.get("covered")
    covered = covered_raw if isinstance(covered_raw, bool) else None
    missing_points = _coerce_str_list(parsed.get("missing_points") or parsed.get("missingPoints") or parsed.get("missing"))
    evidence_summary = str(parsed.get("evidence_summary") or parsed.get("evidence") or "").strip() or None
    next_probe = str(parsed.get("next_probe") or parsed.get("nextProbe") or "").strip() or None
    return InterviewAnswerEvaluation(
        score=score,
        feedback=feedback,
        warnings=warnings,
        covered=covered,
        missing_points=missing_points,
        evidence_summary=evidence_summary,
        next_probe=next_probe[:120] if next_probe else None,
    )


def score_answer_with_llm(
    engine: NarrativeEngine,
    answer: str,
    target_role: str,
    resume_text: str | None,
    state=None,
) -> tuple[int, str, list[str]]:
    evaluation = score_answer_evaluation_with_llm(engine, answer, target_role, resume_text, state=state)
    return evaluation.score, evaluation.feedback, evaluation.warnings


def score_answer_evaluation_with_llm(
    engine: NarrativeEngine,
    answer: str,
    target_role: str,
    resume_text: str | None,
    state=None,
) -> InterviewAnswerEvaluation:
    resume_hint = ""
    if resume_text:
        resume_hint = f"\n\n求职者简历要点：{resume_text[:400]}"

    system_msg = _DEFAULT_SCORING_SYSTEM
    if state is not None:
        system_msg = InterviewPromptComposer.compose_scoring_system(state)
    human_msg = InterviewPromptComposer.compose_scoring_human(
        target_role=target_role,
        answer=answer,
        resume_hint=resume_hint,
        state=state,
    )

    rr = render_result(engine,
        system_message=system_msg,
        human_message=human_msg,
        fallback=lambda: f"{score_answer_heuristic(answer, state=state)[0]}\n{score_answer_heuristic(answer, state=state)[1]}",
    )

    structured = _parse_structured_evaluation(rr.text, rr.warnings, answer, state=state)
    if structured is not None:
        return structured

    lines = rr.text.strip().split("\n", 1)
    try:
        score = min(max(int(lines[0].strip()), 0), 100)
    except ValueError:
        score, feedback = score_answer_heuristic(answer, state=state)
        missing = _heuristic_missing_points(answer, state=state)
        return InterviewAnswerEvaluation(
            score=score,
            feedback=feedback,
            warnings=rr.warnings,
            covered=score >= 70 and not missing,
            missing_points=missing,
            evidence_summary=answer[:120],
            next_probe=missing[0] if missing else None,
        )

    feedback = lines[1].strip() if len(lines) > 1 else score_answer_heuristic(answer, state=state)[1]
    missing = _heuristic_missing_points(answer, state=state)
    return InterviewAnswerEvaluation(
        score=score,
        feedback=feedback,
        warnings=rr.warnings,
        covered=score >= 70 and not missing,
        missing_points=missing,
        evidence_summary=answer[:120],
        next_probe=missing[0] if missing else None,
    )


_DEFAULT_SCORING_SYSTEM = (
    "你是一名资深中文现场面试官，刚听完候选人回答，要做简短口头点评（不是写报告）。\n"
    "输出格式要求：\n"
    "第一行：分数（0-100 的整数）\n"
    "第二行：点评文字，**只用第二人称「你」**，2-3 个短句，用中文分号分隔。\n"
    "禁止：第三人称「您」「求职者」「候选人」；禁止「在模拟面试中」「刚才你介绍了」等整场复述或旁白；\n"
    "禁止复述简历或回答全文，只点评亮点与可改进点。\n"
    "进行中面试**禁止**：岗位匹配、推荐课程、学习路线、换技术栈、RAG/向量检索/大模型工程化等**知识辅导**；\n"
    "禁止复述或引用求职助手对话里与**本题回答无关**的背景做长篇引申；\n"
    "禁止「是否准备好下一题」「请回答下一题」等**流程元话语**（下一题由系统单独展示）。\n"
    "评分侧重：\n - 关注回答完整性、量化表达和技术深度\n"
    "除上述两行外不要输出任何内容。"
)

