"""Session-level memory compression (P1): session_summary + sliding-window helpers."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from .working_memory import working_memory_summary

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .context import AgentContext


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dialogue_message_count(context: AgentContext) -> int:
    source = context.conversation_messages or context.history
    return sum(
        1
        for item in source
        if item.get("role") in {"user", "assistant"}
        and item.get("content")
        and not str(item.get("content")).startswith("[Observation]")
    )


def estimate_context_json_chars(context: AgentContext) -> int:
    """Approximate serialized context size without running full to_dict()."""
    try:
        payload = {
            "conversation_messages": context.conversation_messages,
            "tool_calls": context.tool_calls,
            "observations": context.observations,
            "artifacts": [{k: v for k, v in a.items() if k != "content"} for a in context.artifacts],
            "session_summary": context.session_summary,
            "working_memory": context.working_memory,
        }
        return len(json.dumps(payload, ensure_ascii=False, default=str))
    except TypeError:
        return 0


def _filtered_dialogue(context: AgentContext) -> list[dict]:
    source = context.conversation_messages or context.history
    return [
        {"role": item.get("role"), "content": str(item.get("content") or "")}
        for item in source
        if item.get("role") in {"user", "assistant"}
        and item.get("content")
        and not str(item.get("content")).startswith("[Observation]")
    ]


def archived_dialogue_snippets(context: AgentContext, *, recent_turns: int, max_snippets: int = 6) -> list[str]:
    """Messages outside the recent sliding window, for session_summary."""
    messages = _filtered_dialogue(context)
    keep = max(1, recent_turns) * 2
    if len(messages) <= keep:
        return []
    archived = messages[:-keep]
    snippets: list[str] = []
    for msg in archived[-max_snippets:]:
        role = "用户" if msg.get("role") == "user" else "助手"
        content = _truncate(str(msg.get("content") or ""), 100)
        if content:
            snippets.append(f"{role}：{content}")
    return snippets


def build_session_summary(context: AgentContext, *, max_chars: int, recent_turns: int) -> str:
    """Deterministic session summary from state + tool summaries + archived dialogue."""
    parts: list[str] = []

    wm = working_memory_summary(context)
    if wm and wm != "No active working memory yet.":
        parts.append(f"当前任务：{wm}")

    if context.memory_summary:
        parts.append(f"会话记忆：{_truncate(context.memory_summary, 200)}")

    if context.completed_workflows:
        parts.append("已完成工作流：" + "、".join(context.completed_workflows))

    resume = context.get_active_artifact("resume")
    if resume:
        name = resume.get("fileName") or resume.get("title") or "resume"
        parts.append(f"活跃简历：{name} (id={resume.get('id')})")

    job_ref = (context.working_memory or {}).get("activeJobRef")
    if isinstance(job_ref, dict) and job_ref.get("title"):
        company = job_ref.get("company") or ""
        parts.append(f"关注岗位：{job_ref['title']}" + (f" @ {company}" if company else ""))

    last_match = (context.working_memory or {}).get("lastMatchReport")
    if isinstance(last_match, dict) and last_match.get("matches"):
        tops = []
        for m in last_match["matches"][:5]:
            if not isinstance(m, dict):
                continue
            label = m.get("title") or m.get("jobId") or "岗位"
            tops.append(f"{label}({m.get('score', 0)}分)")
        if tops:
            parts.append(f"最近匹配：共{last_match.get('matchCount', len(last_match['matches']))}个；" + "、".join(tops))

    if context.plan:
        pending = [s.tool_name for s in context.get_pending_steps()]
        if pending:
            parts.append("待执行：" + " → ".join(pending[:4]))

    tool_bits: list[str] = []
    for item in context.tool_calls[-8:]:
        summary = str(item.get("summary") or "").strip()
        if summary:
            tool_bits.append(f"{item.get('tool')}: {_truncate(summary, 80)}")
    if tool_bits:
        parts.append("工具执行：" + " | ".join(tool_bits))

    archived = archived_dialogue_snippets(context, recent_turns=recent_turns)
    if archived:
        parts.append("较早对话：" + " / ".join(archived))

    text = "\n".join(parts)
    return _truncate(text, max_chars) if text else ""


def build_session_summary_semantic(
    context: AgentContext,
    *,
    max_chars: int,
    recent_turns: int,
) -> str:
    """LLM semantic compression of archived dialogue + structured session state."""
    from ..config import get_settings
    from ..llm import NarrativeEngine

    deterministic = build_session_summary(context, max_chars=max_chars, recent_turns=recent_turns)
    settings = get_settings()
    if not getattr(settings, "agent_context_session_summary_use_llm", True):
        return deterministic

    archived = archived_dialogue_snippets(context, recent_turns=recent_turns, max_snippets=8)
    if not archived and not context.tool_calls:
        return deterministic

    engine = NarrativeEngine()
    if engine.mode != "llm":
        return deterministic

    prompt = (
        "你是会话记忆压缩器。将下列「结构化状态」与「较早对话片段」合并为一段简洁中文摘要。\n"
        "要求：\n"
        "1. 用自然语言归纳用户目标、已完成的工具结果（尤其岗位匹配 Top 岗位与分数）、简历/面试状态。\n"
        "2. 不要罗列原始 JSON；不要重复最近几轮已保留在滑动窗口里的内容。\n"
        "3. 保留可检索的事实（岗位名、公司、匹配分、目标岗位方向）。\n"
        "4. 控制在 400 字以内，分 2-4 句或短列表。\n\n"
        f"结构化状态：\n{deterministic or '（无）'}\n\n"
        f"较早对话片段：\n" + "\n".join(f"- {s}" for s in archived) if archived else "（无）"
    )
    try:
        raw = engine.render(
            system_message="你只输出会话摘要正文，不要加标题或解释。",
            human_message=prompt,
            fallback=lambda: deterministic,
        )
        summary = (raw or "").strip()
        if summary and len(summary) >= 40:
            return _truncate(summary, max_chars)
    except Exception:
        logger.exception("session_summary.llm_failed")
    return deterministic


def maybe_update_session_summary(
    context: AgentContext,
    *,
    compress_every_turns: int,
    json_threshold_chars: int,
    session_summary_chars: int,
    recent_turns: int,
    use_llm: bool = True,
) -> bool:
    """Refresh session_summary when turn count or context size crosses threshold."""
    msg_count = dialogue_message_count(context)
    json_size = estimate_context_json_chars(context)

    turn_threshold = max(2, compress_every_turns)
    needs_update = (
        msg_count >= turn_threshold
        and msg_count > context.summary_message_count
    ) or json_size >= json_threshold_chars

    if not needs_update and context.session_summary:
        return False

    if use_llm:
        summary = build_session_summary_semantic(
            context,
            max_chars=session_summary_chars,
            recent_turns=recent_turns,
        )
    else:
        summary = build_session_summary(
            context,
            max_chars=session_summary_chars,
            recent_turns=recent_turns,
        )
    if not summary and msg_count < turn_threshold:
        return False

    context.session_summary = summary
    context.summary_updated_at = _now()
    context.summary_message_count = msg_count
    return True


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
