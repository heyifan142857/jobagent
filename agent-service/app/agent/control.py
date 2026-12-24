from __future__ import annotations

import json
from typing import Any


def parse_json_object(raw: str | None) -> dict[str, Any] | None:
    """Parse a JSON object from raw LLM output.

    LLMs often wrap JSON with short prose or markdown fences. This helper first
    tries the full text, then the outermost brace span, while still rejecting
    non-object JSON values.
    """
    text = (raw or "").strip()
    if not text:
        return None

    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        candidates.insert(0, text[start:end + 1])

    seen: set[str] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def parse_control_json(raw: str | None, *, required_key: str) -> dict[str, Any] | None:
    parsed = parse_json_object(raw)
    if isinstance(parsed, dict) and required_key in parsed:
        return parsed
    return None


def parse_agent_decision_json(raw: str | None) -> dict[str, Any] | None:
    return parse_control_json(raw, required_key="action")
