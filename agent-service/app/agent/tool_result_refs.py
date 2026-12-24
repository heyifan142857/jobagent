"""Tool result reference extraction for context prompt injection (P1).

Raw results stay in AgentContext for audit; prompts receive summary + refs only.
"""

from __future__ import annotations

from typing import Any


def build_tool_call_refs(tool_name: str, result: Any, *, call_id: str) -> dict[str, Any]:
    """Return artifactRef and rawResultRef for a tool call record."""
    artifact_ref = _extract_artifact_ref(tool_name, result)
    raw_ref = f"tool_call:{call_id}"
    return {
        "artifactRef": artifact_ref,
        "rawResultRef": raw_ref,
    }


def _extract_artifact_ref(tool_name: str, result: Any) -> dict[str, Any] | None:
    if not isinstance(result, dict):
        return None

    if tool_name == "match_jobs":
        matches = result.get("matches") or []
        if not matches:
            return None
        top = []
        for item in matches[:3]:
            if not isinstance(item, dict):
                continue
            top.append(
                {
                    "jobId": item.get("jobId"),
                    "score": item.get("score"),
                    "summary": _short(str(item.get("summary") or ""), 120),
                }
            )
        return {"kind": "match_report", "matchCount": len(matches), "topMatches": top}

    if tool_name == "generate_resume":
        return {
            "kind": "resume_optimization",
            "score": (result.get("gapAnalysis") or {}).get("score") if isinstance(result.get("gapAnalysis"), dict) else None,
            "suggestionCount": len(result.get("suggestions") or []),
        }

    if tool_name == "start_interview":
        return {
            "kind": "interview_session",
            "sessionId": result.get("sessionId") or result.get("id"),
            "status": result.get("status"),
        }

    if tool_name in {"search_jobs", "search_external_jobs"}:
        jobs = result.get("jobs") or result.get("results") or []
        return {"kind": "job_search", "resultCount": len(jobs) if isinstance(jobs, list) else 0}

    if tool_name == "fetch_webpage":
        return {
            "kind": "web_page",
            "url": result.get("url") or result.get("sourceUrl"),
            "charCount": len(str(result.get("content") or result.get("text") or "")),
        }

    if tool_name == "web_search":
        items = result.get("results") or result.get("items") or []
        return {"kind": "web_search", "resultCount": len(items) if isinstance(items, list) else 0}

    if tool_name == "read_artifact":
        artifact = result.get("artifact") if isinstance(result.get("artifact"), dict) else {}
        return {
            "kind": "artifact",
            "artifactId": artifact.get("id") or result.get("artifactId"),
            "fileName": artifact.get("fileName") or artifact.get("title"),
        }

    return None


def format_tool_call_for_prompt(item: dict[str, Any], *, max_summary_chars: int) -> str:
    """Format one tool call for LLM prompt — summary and refs only, no raw result."""
    status = "success" if item.get("success") else "failed"
    summary = _short(str(item.get("summary") or ""), max_summary_chars)
    lines = [f"- id={item.get('id')} tool={item.get('tool')} [{status}]", f"  summary: {summary}"]
    artifact_ref = item.get("artifactRef")
    if artifact_ref:
        lines.append(f"  artifactRef: {_compact_ref(artifact_ref)}")
    raw_ref = item.get("rawResultRef")
    if raw_ref:
        lines.append(f"  rawResultRef: {raw_ref} (use read_artifact or re-invoke tool for full payload)")
    return "\n".join(lines)


def _compact_ref(ref: dict[str, Any]) -> str:
    parts = [f"kind={ref.get('kind')}"]
    for key in ("matchCount", "resultCount", "charCount", "sessionId", "artifactId", "url"):
        if ref.get(key) is not None:
            parts.append(f"{key}={ref[key]}")
    top = ref.get("topMatches")
    if isinstance(top, list) and top:
        titles = [str(m.get("summary") or m.get("jobId") or "")[:40] for m in top[:3]]
        parts.append("top=" + "; ".join(t for t in titles if t))
    return ", ".join(parts)


def _short(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
