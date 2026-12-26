"""Cross-session history retrieval (iter3 P2).

Loads lightweight summaries from past conversations and completed interviews,
scores them against the current user message, and injects only relevant chunks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from ..backend_store import BackendStore
    from .context import AgentContext


CROSS_SESSION_TRIGGERS = (
    "上次",
    "之前",
    "以前",
    "那场",
    "那次",
    "历史",
    "薄弱",
    "复盘",
    "过往",
    "旧会话",
    "上一轮",
    "last time",
    "previous",
    "earlier",
)

# Soft triggers: review/history intent without explicit "上次/之前".
HISTORY_REVIEW_PHRASES = (
    "面试表现",
    "哪里不足",
    "哪里不好",
    "改进建议",
    "表现得怎么样",
    "表现如何",
    "复盘一下",
    "历史面试",
    "过往面试",
    "之前面试",
    "面试结果",
    "面试反馈",
    "我哪里薄弱",
    "薄弱点",
    "面试怎么样",
    "面试如何",
)

INTERVIEW_QUERY_HINTS = (
    "面试",
    "薄弱",
    "复盘",
    "得分",
    "weak",
    "interview",
)

# Follow-up phrases in the same session after an initial history/review question.
HISTORY_FOLLOW_UP_PHRASES = (
    "还有哪些",
    "还有哪",
    "具体",
    "详细",
    "补充",
    "再说",
    "其他",
    "然后",
    "接着",
    "展开",
    "多说",
    "举个例子",
)


@dataclass
class HistoryChunk:
    source_type: str
    source_id: int
    title: str
    text: str
    weak_points: list[str] = field(default_factory=list)
    conversation_session_id: int | None = None
    updated_at: str = ""
    score: float = 0.0

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "sourceType": self.source_type,
            "sourceId": self.source_id,
            "title": self.title,
            "text": self.text,
            "weakPoints": self.weak_points,
            "conversationSessionId": self.conversation_session_id,
            "score": round(self.score, 2),
        }


def should_retrieve_cross_session(message: str) -> bool:
    msg = (message or "").strip()
    if not msg:
        return False
    lower = msg.lower()
    if any(trigger in msg or trigger in lower for trigger in CROSS_SESSION_TRIGGERS):
        return True
    return any(phrase in msg for phrase in HISTORY_REVIEW_PHRASES)


def should_retrieve_cross_session_follow_up(message: str) -> bool:
    msg = (message or "").strip()
    if not msg:
        return False
    return any(phrase in msg for phrase in HISTORY_FOLLOW_UP_PHRASES)


def should_retrieve_for_message(context: AgentContext, message: str) -> bool:
    """Decide whether to query cross-session memory for this turn."""
    if should_retrieve_cross_session(message):
        return True
    wm = context.working_memory or {}
    if wm.get("crossSessionHistoryLatch") and should_retrieve_cross_session_follow_up(message):
        return True
    return False


def _effective_cross_session_query(context: AgentContext, message: str) -> str:
    """Expand short follow-up questions so retrieval scoring still matches prior interviews."""
    msg = (message or "").strip()
    wm = context.working_memory or {}
    if (
        wm.get("crossSessionHistoryLatch")
        and should_retrieve_cross_session_follow_up(msg)
        and not should_retrieve_cross_session(msg)
    ):
        return f"面试复盘 薄弱点 历史表现 改进建议 {msg}"
    return msg


def _query_terms(query: str) -> set[str]:
    q = query.strip()
    terms: set[str] = set()
    if 2 <= len(q) <= 24:
        terms.add(q)
    for part in re.split(r"[\s，。！？、；：\"'（）()\[\]{}]+", q):
        part = part.strip()
        if len(part) >= 2:
            terms.add(part)
    for i in range(len(q) - 1):
        bigram = q[i : i + 2].strip()
        if len(bigram) >= 2 and not bigram.isspace():
            terms.add(bigram)
    return {term for term in terms if len(term) >= 2}


def score_chunk(query: str, chunk: HistoryChunk) -> float:
    terms = _query_terms(query)
    if not terms:
        return 0.0
    text = chunk.text.lower()
    score = 0.0
    for term in terms:
        if term.lower() in text:
            score += 1.0
    if chunk.source_type == "interview":
        if any(hint in query for hint in INTERVIEW_QUERY_HINTS):
            score += 2.0
        if "薄弱" in query and chunk.weak_points:
            score += 3.0
    if chunk.weak_points and any(wp in query for wp in chunk.weak_points if len(str(wp)) >= 2):
        score += 2.5
    return score


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _conversation_chunk_text(conv: dict[str, Any], ctx: dict[str, Any]) -> str:
    parts: list[str] = []
    title = conv.get("title")
    if title:
        parts.append(str(title))
    session_summary = ctx.get("session_summary") or conv.get("summary") or ""
    if session_summary:
        parts.append(str(session_summary))
    memory_summary = ctx.get("memory_summary") or ""
    if memory_summary and memory_summary not in session_summary:
        parts.append(str(memory_summary))
    completed = ctx.get("completed_workflows") or []
    if completed:
        parts.append("已完成：" + "、".join(map(str, completed)))
    wm = ctx.get("working_memory") if isinstance(ctx.get("working_memory"), dict) else {}
    if wm.get("targetRole"):
        parts.append(f"目标岗位：{wm['targetRole']}")
    for artifact in ctx.get("artifacts") or []:
        if not isinstance(artifact, dict):
            continue
        if artifact.get("kind") != "interview_result":
            continue
        content = artifact.get("content") or ""
        if content:
            parts.append(_truncate(str(content), 400))
    return "\n".join(part for part in parts if part).strip()


def _interview_chunk_text(interview: dict[str, Any]) -> tuple[str, list[str]]:
    parts: list[str] = []
    title = interview.get("title") or f"模拟面试 #{interview.get('sessionId')}"
    parts.append(str(title))
    if interview.get("planSummary"):
        parts.append(str(interview["planSummary"]))
    if interview.get("overallScore") is not None:
        parts.append(f"得分：{interview['overallScore']}")
    reflection = interview.get("reflection") if isinstance(interview.get("reflection"), dict) else {}
    weak_points = reflection.get("weakPoints") or reflection.get("weak_points") or []
    weak_points = [str(item).strip() for item in weak_points if str(item).strip()]
    if weak_points:
        parts.append("薄弱点：" + "、".join(weak_points))
    if reflection.get("suggestions"):
        parts.append("建议：" + str(reflection["suggestions"]))
    next_focus = reflection.get("nextFocus") or reflection.get("next_focus")
    if next_focus:
        parts.append("下一步：" + str(next_focus))
    return "\n".join(parts).strip(), weak_points


def load_history_chunks(
    store: BackendStore,
    *,
    exclude_session_id: int | None = None,
    profile_user_id: str | None = None,
    limit: int = 40,
) -> list[HistoryChunk]:
    from ..profile_identity import DEFAULT_PROFILE_USER_ID, context_profile_user_id

    chunks: list[HistoryChunk] = []
    profile_user_id = profile_user_id or DEFAULT_PROFILE_USER_ID
    after_chat, after_interview = store.history_boundary(profile_user_id)

    def visible(saved: dict[str, Any]) -> bool:
        ctx = saved.get("context") or {}
        return bool(saved and not saved.get("archivedAt") and ctx.get("memory_sharing_enabled", True)
                    and context_profile_user_id(ctx) == profile_user_id)


    conversations = store.list_conversations(limit=limit, include_archived=False)
    interviews = store.list_interview_sessions(status="completed", limit=limit)

    needed_ids: set[int] = set()
    for conv in conversations:
        conv_id = conv.get("id")
        if conv_id is not None and conv_id > after_chat and conv_id != exclude_session_id:
            needed_ids.add(int(conv_id))
    for interview in interviews:
        interview_id = interview.get("sessionId")
        interview_conv_id = interview.get("conversationSessionId")
        if interview_id is None or interview_id <= after_interview:
            continue
        if interview_conv_id is None or interview_conv_id == exclude_session_id:
            continue
        needed_ids.add(int(interview_conv_id))
    conv_map = store.get_conversations_by_ids(sorted(needed_ids)) if needed_ids else {}

    for conv in conversations:
        conv_id = conv.get("id")
        if conv_id <= after_chat or conv_id == exclude_session_id:
            continue
        saved = conv_map.get(int(conv_id))
        if not saved or not visible(saved):
            continue
        ctx = saved.get("context") or {}
        text = _conversation_chunk_text(saved, ctx)
        if not text:
            continue
        chunks.append(
            HistoryChunk(
                source_type="conversation",
                source_id=int(conv_id),
                title=str(saved.get("title") or f"会话 #{conv_id}"),
                text=text,
                conversation_session_id=int(conv_id),
                updated_at=str(saved.get("updatedAt") or ""),
            )
        )

    for interview in interviews:
        interview_id = interview.get("sessionId")
        if interview_id is None or interview_id <= after_interview:
            continue
        interview_conv_id = interview.get("conversationSessionId")
        if exclude_session_id is not None and interview_conv_id == exclude_session_id:
            continue
        if interview_conv_id is not None:
            if not visible(conv_map.get(int(interview_conv_id)) or {}):
                continue
        elif profile_user_id != DEFAULT_PROFILE_USER_ID:
            # An unlinked interview has no verified person binding.
            continue
        text, weak_points = _interview_chunk_text(interview)
        if not text:
            continue
        chunks.append(
            HistoryChunk(
                source_type="interview",
                source_id=int(interview_id),
                title=str(interview.get("title") or f"模拟面试 #{interview_id}"),
                text=text,
                weak_points=weak_points,
                conversation_session_id=interview.get("conversationSessionId"),
                updated_at=str(interview.get("updatedAt") or ""),
            )
        )
    return chunks


def retrieve_cross_session_history(
    store: BackendStore,
    query: str,
    *,
    exclude_session_id: int | None = None,
    profile_user_id: str | None = None,
    max_chunks: int = 5,
    min_score: float = 2.0,
    source_limit: int = 40,
    force: bool = False,
) -> list[HistoryChunk]:
    if not force and not should_retrieve_cross_session(query):
        return []

    candidates = load_history_chunks(
        store,
        exclude_session_id=exclude_session_id,
        profile_user_id=profile_user_id,
        limit=source_limit,
    )
    scored: list[HistoryChunk] = []
    for chunk in candidates:
        chunk.score = score_chunk(query, chunk)
        if chunk.score >= min_score:
            scored.append(chunk)

    # Higher score first; when tied prefer the most recently updated session/interview.
    scored.sort(key=lambda item: (item.score, item.updated_at or ""), reverse=True)
    return scored[:max_chunks]


def attach_cross_session_history(context: AgentContext, message: str, store: BackendStore | None = None) -> list[HistoryChunk]:
    from ..backend_store import get_backend_store
    from ..config import get_settings

    settings = get_settings()
    wm = context.working_memory or {}
    if not context.memory_sharing_enabled or wm.get("crossSessionRetrievalEnabled") is False:
        context.retrieved_history_chunks = []
        return []
    if not settings.agent_context_cross_session_enabled:
        context.retrieved_history_chunks = []
        return []

    backend = store or get_backend_store()
    force = should_retrieve_for_message(context, message)
    query = _effective_cross_session_query(context, message)
    from ..profile_identity import context_profile_user_id

    chunks = retrieve_cross_session_history(
        backend,
        query,
        exclude_session_id=context.session_id,
        profile_user_id=context_profile_user_id(context.to_dict()),
        max_chunks=settings.agent_context_rag_chunks,
        min_score=settings.agent_context_history_min_score,
        source_limit=settings.agent_context_history_source_limit,
        force=force,
    )
    wm = dict(context.working_memory or {})
    if chunks:
        wm["crossSessionHistoryLatch"] = True
    elif not wm.get("crossSessionHistoryLatch"):
        wm.pop("crossSessionHistoryLatch", None)
    context.working_memory = wm
    context.retrieved_history_chunks = [chunk.to_prompt_dict() for chunk in chunks]
    return chunks


def format_retrieved_history_block(chunks: list[dict[str, Any]], *, max_chars: int) -> str:
    if not chunks:
        return ""
    lines: list[str] = []
    per_chunk = max(120, max_chars // max(1, len(chunks)))
    for chunk in chunks:
        weak = chunk.get("weakPoints") or []
        weak_text = f"; weakPoints={', '.join(map(str, weak[:5]))}" if weak else ""
        lines.append(
            f"- [{chunk.get('sourceType')}#{chunk.get('sourceId')}] "
            f"{chunk.get('title')}: {_truncate(str(chunk.get('text') or ''), per_chunk)}"
            f"{weak_text}"
        )
    body = "\n".join(lines)
    return _truncate(body, max_chars)
