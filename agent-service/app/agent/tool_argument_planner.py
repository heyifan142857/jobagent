from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..llm import NarrativeEngine
from .registry import ToolRegistry


@dataclass
class PlannedToolArguments:
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    confidence: float = 0.0


def plan_tool_arguments(
    *,
    engine: NarrativeEngine | None,
    registry: ToolRegistry,
    tools: list[str],
    message: str,
    context_block: str,
    system_hint: str = "",
) -> list[PlannedToolArguments]:
    valid_tools = [tool for tool in tools if registry.has(tool)]
    if not valid_tools or engine is None or getattr(engine, "mode", None) != "llm":
        return []

    tool_specs = []
    for tool in valid_tools:
        spec = registry.get(tool)
        tool_specs.append(
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            }
        )

    prompt = (
        "You are the execution argument planner for selected tools.\n"
        "The tool choice and execution order are already fixed. Your only job is to fill tool arguments.\n"
        "Use the structured context to resolve references like top matched job, first company, this company, or previous result.\n"
        "Never pass the full multi-step user request as a search query. Search queries must be concrete and scoped.\n"
        "If a reference cannot be resolved, leave that argument empty instead of using the unresolved phrase.\n"
        f"{system_hint}\n\n"
        "Selected tool schemas JSON:\n"
        f"{json.dumps(tool_specs, ensure_ascii=False, default=str)[:6000]}\n\n"
        "Context JSON/text:\n"
        f"{context_block[:7000]}\n\n"
        "User message:\n"
        f"{message}\n\n"
        "Output ONLY JSON in this format:\n"
        '{"tool_calls":[{"tool":"tool_name","arguments":{},"reason":"...","confidence":0.0}]}'
    )
    raw = engine.render(
        system_message="You are a tool argument planner. Fill tool call arguments from context. Output strict JSON only.",
        human_message=prompt,
        fallback=lambda: "",
    )
    parsed = _parse_json_object(raw)
    if not parsed:
        return []
    calls = parsed.get("tool_calls") or parsed.get("toolCalls") or []
    if not isinstance(calls, list):
        return []
    results: list[PlannedToolArguments] = []
    valid = set(valid_tools)
    for item in calls:
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or item.get("name") or "").strip()
        if tool not in valid:
            continue
        args = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
        try:
            confidence = float(item.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        results.append(
            PlannedToolArguments(
                tool=tool,
                arguments=dict(args),
                reason=str(item.get("reason") or "").strip(),
                confidence=max(0.0, min(1.0, confidence)),
            )
        )
    return results


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None
