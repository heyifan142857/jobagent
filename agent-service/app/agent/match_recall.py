"""Recall prior match_jobs results without re-running the workflow."""

from __future__ import annotations

from typing import Any

import re

from .context import AgentContext

_MATCH_RECALL_PHRASES: tuple[str, ...] = (
    "之前匹配",
    "上次匹配",
    "刚才匹配",
    "刚刚匹配",
    "刚匹配",
    "匹配结果",
    "匹配到了什么",
    "匹配了哪些",
    "匹配了哪些岗",
    "之前推荐的岗",
    "刚才推荐的",
    "刚才推荐",
    "之前推荐",
    "第一个岗位",
    "第二个岗位",
    "第三个岗位",
    "最高分",
    "匹配分最高",
    "分数最高",
    "刚才那些岗位",
    "之前那些岗位",
    "那些匹配",
    "匹配的岗位信息",
    "上次推荐的",
    "回顾一下匹配",
    "看看匹配结果",
    "匹配情况",
    "之前匹配的岗位",
    "上次匹配的岗位",
    "展开全部匹配结果",
    "全部匹配结果",
    "匹配了多少",
    "匹配了几个",
)

_NEW_MATCH_MARKERS: tuple[str, ...] = (
    "重新匹配",
    "再匹配",
    "刷新匹配",
    "帮我匹配",
    "帮我再匹配",
    "再搜",
    "重新搜",
    "再来一次匹配",
)


def user_message_requests_match_recall(message: str) -> bool:
    """True when the user asks about an existing match report, not a new run."""
    raw = (message or "").strip()
    if not raw:
        return False
    if any(marker in raw for marker in _NEW_MATCH_MARKERS):
        return False
    if any(phrase in raw for phrase in _MATCH_RECALL_PHRASES):
        return True
    if (
        re.search(r"(?:第\s*[一二三四五12345]\s*[个名条]?|首个)", raw)
        and any(
            m in raw
            for m in (
                "刚才",
                "刚刚",
                "刚",
                "之前",
                "上次",
                "上面",
                "这批",
                "那批",
                "列表",
                "结果",
            )
        )
        and not any(m in raw for m in ("重新", "再来一", "帮我匹配", "帮我搜", "再搜"))
    ):
        return True
    recall_context_markers = (
        "之前",
        "上次",
        "刚才",
        "刚刚",
        "前面",
        "已有",
        "已经",
        "结果",
        "推荐的",
        "匹配到",
        "匹配了",
    )
    if (
        "匹配" in raw
        and any(q in raw for q in ("什么", "哪些", "多少", "几个", "怎么样", "如何"))
        and any(marker in raw for marker in recall_context_markers)
    ):
        if not any(
            k in raw
            for k in ("帮我", "给我", "重新", "再匹配", "来一", "做一下", "做一次")
        ):
            return True
    return False


def has_stored_match_report(context: AgentContext) -> bool:
    return get_last_match_report(context) is not None


def _search_result_report(context: AgentContext) -> dict[str, Any] | None:
    for tool_name in ("search_external_jobs", "search_jobs"):
        stored = context.get_tool_result(tool_name)
        rows = []
        if isinstance(stored, dict):
            rows = stored.get("jobs") or stored.get("results") or []
        elif isinstance(stored, list):
            rows = stored
        if isinstance(rows, list) and rows:
            items = [_normalize_match_item(r) for r in rows if isinstance(r, dict)]
            items = [m for m in items if m["title"]]
            if items:
                return {
                    "matchCount": len(items),
                    "matches": items[:15],
                    "source": "search",
                    "queryTool": tool_name,
                }
    return None


def _normalize_match_item(item: dict[str, Any]) -> dict[str, Any]:
    snap = item.get("jobSnapshot") if isinstance(item.get("jobSnapshot"), dict) else {}
    job = item.get("job") if isinstance(item.get("job"), dict) else {}
    title = (
        snap.get("title")
        or job.get("title")
        or item.get("title")
        or _title_from_summary(item.get("summary"))
    )
    company = snap.get("company") or job.get("company") or item.get("company") or ""
    city = snap.get("city") or job.get("city") or item.get("city") or ""
    return {
        "jobId": str(item.get("jobId") or item.get("job_id") or job.get("id") or ""),
        "title": str(title or "岗位").strip(),
        "company": str(company or "").strip(),
        "city": str(city or "").strip(),
        "score": (int(item["score"]) if item.get("score") is not None else None),
        "summary": str(
            item.get("summary") or item.get("description") or item.get("content") or ""
        ).strip(),
        "jobRef": item.get("jobRef") if isinstance(item.get("jobRef"), dict) else None,
    }


def _title_from_summary(summary: Any) -> str:
    if not summary:
        return ""
    text = str(summary).strip()
    if "（" in text:
        return text.split("（", 1)[0].strip()
    return text[:56]


def resolve_recall_match_index(message: str | None) -> int | None:
    """Map user ordinal phrases to 0-based match list index."""
    msg = (message or "").strip()
    if not msg:
        return None
    if any(k in msg for k in ("第三", "第3", "第 3", "第三个", "3个")):
        return 2
    if any(k in msg for k in ("第二", "第2", "第 2", "第二个", "2个", "第二个岗位")):
        return 1
    if any(
        k in msg for k in ("第一", "第1", "第 1", "第一个", "1个", "首个", "第一个岗位")
    ):
        return 0
    if "第二" in msg and any(k in msg for k in ("换", "看", "就这个", "想")):
        return 1
    return None


def maybe_apply_active_job_from_recall(
    context: AgentContext, message: str | None
) -> int | None:
    """Switch working_memory.activeJobRef when user refers to Nth matched job."""
    idx = resolve_recall_match_index(message)
    if idx is None:
        return None
    report = get_last_match_report(context)
    if not report:
        return None
    matches = list(report.get("matches") or [])
    if idx < 0 or idx >= len(matches):
        return None
    from .working_memory import apply_active_job_from_match

    apply_active_job_from_match(context, matches[idx])
    return idx


def set_last_match_report(context: AgentContext, result: Any) -> None:
    if not isinstance(result, dict):
        return
    raw_matches = result.get("matches") or []
    if not isinstance(raw_matches, list) or not raw_matches:
        return
    matches = [_normalize_match_item(m) for m in raw_matches if isinstance(m, dict)]
    if not matches:
        return
    wm = dict(context.working_memory or {})
    report_id = (
        f"match:{context.session_id}"
        if context.session_id is not None
        else "match:current"
    )
    wm["activeMatchReportId"] = report_id
    wm["lastMatchReport"] = {
        "reportId": report_id,
        "matchCount": len(matches),
        "matches": matches[:15],
        "targetRole": (context.candidate or {}).get("targetRole")
        or wm.get("targetRole"),
    }
    context.working_memory = wm
    context.refresh_working_memory()


def get_last_match_report(context: AgentContext) -> dict[str, Any] | None:
    wm = context.working_memory or {}
    report = wm.get("lastMatchReport")
    if isinstance(report, dict) and report.get("matches"):
        return report
    search_report = _search_result_report(context)
    if search_report:
        return search_report
    stored = context.get_tool_result("match_jobs")
    if not isinstance(stored, dict):
        return None
    raw_matches = stored.get("matches") or []
    if not isinstance(raw_matches, list) or not raw_matches:
        return None
    matches = [_normalize_match_item(m) for m in raw_matches if isinstance(m, dict)]
    if not matches:
        return None
    return {"matchCount": len(matches), "matches": matches[:15]}


def format_match_recall_reply(context: AgentContext, message: str | None = None) -> str:
    report = get_last_match_report(context)
    if not report:
        return "当前会话里还没有岗位匹配记录。你可以先说「帮我匹配岗位」，我完成后再回顾结果。"
    matches: list[dict[str, Any]] = list(report.get("matches") or [])
    n = int(report.get("matchCount") or len(matches))
    if not matches:
        return "上次匹配没有返回岗位。你可以换关键词后说「重新匹配」再试一次。"

    msg = (message or "").strip()
    label = "检索结果" if report.get("source") == "search" else "匹配结果"
    lines: list[str] = [f"根据本会话**已有**的{label}（共 {n} 个，未重新检索）："]

    ordinal_idx = resolve_recall_match_index(msg)
    if ordinal_idx is not None and 0 <= ordinal_idx < len(matches):
        focus = [matches[ordinal_idx]]
    elif any(k in msg for k in ("第一", "1个", "首个", "top1", "最高")):
        focus = matches[:1]
    elif any(k in msg for k in ("前三", "前3", "top3")):
        focus = matches[:3]
    else:
        focus = matches[:12]

    for i, m in enumerate(focus, 1):
        head = f"{i}. **{m['title']}**"
        if m.get("company"):
            head += f" · {m['company']}"
        if m.get("city"):
            head += f" · {m['city']}"
        if m.get("score") is not None:
            head += f"（匹配分 {m['score']}）"
        lines.append(head)
        if m.get("summary"):
            lines.append(f"   {m['summary'][:120]}")

    if n > len(focus):
        lines.append(
            f"… 另有 {n - len(focus)} 个岗位在对话卡片中，需要可说「展开全部匹配结果」。"
        )
    lines.append("若要重新检索岗位，请明确说「重新匹配」或「换关键词再匹配」。")
    return "\n".join(lines)
