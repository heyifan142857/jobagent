from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from ...models import InterviewTurn
from ...tools import pick_interview_questions


def norm_opening_key(text: str) -> str:
    text = re.sub(r"[\s！!。，,？?、；;：:\"\"''（）()\[\]【】]+", "", (text or "").lower())
    return text[:200]


def opening_similar_to_any(candidate: str, avoid_list: list[str]) -> bool:
    if not (candidate or "").strip() or not avoid_list:
        return False
    for av in avoid_list:
        if not (av or "").strip():
            continue
        a = norm_opening_key(candidate)
        b = norm_opening_key(av)
        if not a or not b:
            continue
        if a == b or SequenceMatcher(None, a, b).ratio() >= 0.88:
            return True
        shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
        if len(shorter) >= 24 and shorter in longer:
            return True
    return False


def pick_non_colliding_opening(candidates: list[str], avoid_openings: list[str]) -> str | None:
    for candidate in candidates:
        text = str(candidate).strip()
        if text and not opening_similar_to_any(text, avoid_openings):
            return text
    return None


def follow_up_hints_from_bank(items: list[dict[str, Any]], max_chars: int = 1400) -> str:
    """Build a compact hint block from mock question-bank follow-ups."""
    lines: list[str] = []
    for item in items[:8]:
        topic = (item.get("topic") or "").strip()
        stem = (str(item.get("question") or "")).strip()
        prefix = f"【{topic}】" if topic else "【题】"
        if stem:
            lines.append(f"{prefix} {stem[:100]}{'…' if len(stem) > 100 else ''}")
        for follow_up in item.get("followUps") or []:
            text = str(follow_up).strip()
            if text:
                lines.append(f"  · {text}")
        probe = (item.get("probeIfBrief") or "").strip()
        if probe:
            lines.append(f"  （若回答偏简略）{probe}")
        lines.append("")
    return "\n".join(lines).strip()[:max_chars]


def collect_prior_interview_questions(history: list[InterviewTurn]) -> list[str]:
    """Collect prior interviewer questions, excluding scored feedback turns."""
    out: list[str] = []
    for turn in history:
        if turn.speaker != "agent":
            continue
        if turn.score is not None:
            continue
        content = (turn.content or "").strip()
        if len(content) < 10:
            continue
        out.append(content)
    return out


def reply_recent_dialogue_excerpt(history: list[InterviewTurn], answer: str, *, max_turns: int = 6) -> str:
    if not history:
        return ""
    tail = list(history[-max(8, max_turns + 2) :])
    ans = (answer or "").strip()
    if tail and tail[-1].speaker == "candidate" and ans:
        last_candidate = (tail[-1].content or "").strip()
        if last_candidate == ans or (len(ans) >= 32 and last_candidate[:32] == ans[:32]):
            tail = tail[:-1]
    lines: list[str] = []
    for turn in tail[-max_turns:]:
        prefix = "面试官" if turn.speaker == "agent" else "求职者"
        lines.append(f"{prefix}：{turn.content}\n")
    return "".join(lines)


def pick_non_colliding_follow_up(candidates: list[str], avoid: list[str]) -> str | None:
    for candidate in candidates:
        text = (candidate or "").strip()
        if text and not opening_similar_to_any(text, avoid):
            return text
    return None


def extract_single_question(raw: str) -> str:
    text = (raw or "").strip().strip('"').strip("'")
    if not text:
        return text
    parts = [part.strip() for part in text.replace("\r", "").split("\n") if part.strip()]
    if not parts:
        return text[:1200]
    question_markers = ("？", "?", "吗", "哪", "怎么", "如何", "什么", "请介绍", "说说", "讲讲", "描述")
    for line in reversed(parts):
        if any(marker in line for marker in question_markers):
            return line[:1200]
    return parts[-1][:1200]


def interview_plan(
    target_role: str,
    company_name: str | None,
    rounds: int,
    bank_question_texts: list[str],
    avoid_openings: list[str] | None = None,
) -> tuple[str, list[str]]:
    avoid_openings = avoid_openings or []
    merged: list[str] = []
    seen: set[str] = set()

    def try_add(question: str) -> None:
        text = str(question).strip()
        if not text or text in seen:
            return
        if opening_similar_to_any(text, avoid_openings):
            return
        seen.add(text)
        merged.append(text)

    for question in bank_question_texts:
        try_add(question)
        if len(merged) >= rounds:
            break

    templates = pick_interview_questions(target_role, count=max(rounds * 6, 36))
    index = 0
    guard = 0
    while len(merged) < rounds and guard < 400:
        guard += 1
        try_add(templates[index % len(templates)])
        index += 1

    seq = 0
    while len(merged) < rounds:
        seq += 1
        filler = f"请结合你的经历，再举一个与「{target_role}」相关的具体例子（补充情景 {seq}）？"
        if filler not in seen:
            seen.add(filler)
            merged.append(filler)
        else:
            merged.append(f"请从另一个角度补充你与岗位相关的实践细节（{seq}）。")

    questions = merged[:rounds]
    company_segment = f"{company_name} · " if company_name else ""
    return f"{company_segment}{target_role} · 共 {len(questions)} 轮", questions

