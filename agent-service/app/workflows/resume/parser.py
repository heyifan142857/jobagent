import json
import re

from ...models import StructuredResume, TraceStep


def _unique(items: list[str]) -> list[str]:
    return [item for item in dict.fromkeys(item.strip() for item in items if item and item.strip())]


def _clean_item(item: str) -> str:
    return re.sub(r"^\s*(?:[-*•◦]\s*|\d+[.)、]\s+)", "", item).strip()


def _project_highlights(structured: StructuredResume) -> list[str]:
    placeholder = "补充与你目标岗位最相关的项目成果。"
    if structured.projects and structured.projects != [placeholder]:
        return _unique(structured.projects)
    return _unique([*structured.projects, *structured.experience])


def _running_step(step: str, summary: str, tool_calls: list[str] | None = None) -> TraceStep:
    return TraceStep(
        step=step,
        status="running",
        summary=summary,
        toolCalls=tool_calls or [],
        warnings=[],
    )


def _completed_step(step: str, summary: str, warnings: list[str] | None = None) -> TraceStep:
    warning_list = warnings or []
    return TraceStep(
        step=step,
        status="fallback" if warning_list else "completed",
        summary=summary,
        toolCalls=[],
        warnings=warning_list,
    )


def _parse_suggestions(raw_text: str, fallback: list[str]) -> list[str]:
    suggestions: list[str] = []
    for line in raw_text.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)、])\s*", "", line).strip()
        if cleaned:
            suggestions.append(cleaned)
    return suggestions[:5] or fallback


def _extract_json_object(raw_text: str) -> dict | None:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        loaded = json.loads(text)
        return loaded if isinstance(loaded, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            loaded = json.loads(match.group(0))
            return loaded if isinstance(loaded, dict) else None
        except json.JSONDecodeError:
            return None


def _json_list(value: object) -> list[str]:
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            if isinstance(item, dict):
                text = (
                    item.get("detail")
                    or item.get("message")
                    or item.get("text")
                    or item.get("summary")
                    or item.get("check")
                )
                category = item.get("type") or item.get("category")
                if text:
                    rendered = str(text).strip()
                    if category:
                        rendered = f"{category}：{rendered}"
                    if rendered:
                        out.append(rendered)
                continue
            rendered = str(item).strip()
            if rendered:
                out.append(rendered)
        return out
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _json_int(value: object, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback
