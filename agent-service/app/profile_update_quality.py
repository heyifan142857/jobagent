from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class ProfileUpdateSuggestion:
    path: str
    operation: str
    old_value: Any
    new_value: Any
    reason: str
    evidence: list[str] = field(default_factory=list)
    confidence: float = 0.7
    quality_tags: list[str] = field(default_factory=list)


_MIN_CONFIDENCE = 0.6
_MAX_SKILLS = 30


# Chat agent 允许更新的画像路径（面试弱点由 InterviewAgent 负责）
CHAT_PROFILE_UPDATE_PATHS = frozenset({
    "basicInfo.name",
    "basicInfo.education",
    "careerGoals.targetRoles",
    "careerGoals.targetCompanies",
    "careerGoals.preferredCities",
    "careerGoals.preferredIndustries",
    "skills",
    "strengths",
    "weaknesses",
    "resumeIssues",
    "memorySummary",
})

_TASK_INSTRUCTION_PATTERNS = [
    "帮我看看", "帮我查", "帮我搜", "帮我找", "请问", "怎么样",
    "怎么改", "怎么办", "帮我评", "分析一下", "能帮我",
    "这个岗位", "帮我优化", "改一下", "修改一下",
]


def should_accept_chat_profile_update(
    path: str, new_value: Any, confidence: float | None, evidence: list[str] | None,
) -> tuple[bool, str]:
    if path not in CHAT_PROFILE_UPDATE_PATHS:
        return False, "unsupported_path"
    if confidence is not None and confidence < 0.6:
        return False, "low_confidence"
    if new_value is None or new_value == "" or (isinstance(new_value, list) and len(new_value) == 0):
        return False, "empty_value"
    if isinstance(new_value, str) and len(new_value) > 180:
        return False, "value_too_long"
    if isinstance(new_value, str) and any(p in new_value for p in _TASK_INSTRUCTION_PATTERNS):
        return False, "task_instruction"
    return True, "ok"
_MAX_WEAK_POINTS = 12
_MEMORY_SUMMARY_MAX_CHARS = 1200


# ── weak point canonicalization ────────────────────────────────────────────

_WEAK_POINT_CANONICAL_RULES: list[tuple[list[str], str]] = [
    (["量化不足", "缺少量化结果", "没有数据指标", "缺乏数据支撑", "无量化"], "量化结果表达不足"),
    (["项目复盘不足", "复盘不清晰", "复盘不够具体", "缺少复盘"], "项目复盘不够具体"),
    (["原理不清楚", "底层机制不了解", "原理不深入", "概念不清晰"], "技术原理理解不足"),
    (["边界条件不足", "异常场景没考虑", "边界不清", "异常处理不足"], "边界与异常场景考虑不足"),
    (["系统设计缺少权衡", "方案取舍不清", "架构权衡不足", "缺少设计思考"], "架构权衡表达不足"),
    (["STAR 不完整", "行为面试缺结果", "STAR不足", "缺少STAR结构"], "STAR 证据链不完整"),
    (["缺少项目经历", "项目引用不足", "没有真实案例"], "缺少具体项目案例"),
    (["回答太笼统", "回答空泛", "缺乏具体细节", "表述太虚"], "回答缺乏具体细节"),
    (["逻辑不清", "结构混乱", "表达不连贯"], "表达结构不够清晰"),
    (["缺少个人贡献", "角色不明确", "团队贡献不清"], "个人贡献表述不明确"),
]


def normalize_weak_point(text: str) -> str:
    text = str(text or "").strip()
    if not text:
        return ""
    normalized = ""
    for _ in text:
        ch = _
        if ch in (" ", "\u3000", "\t", "，", "。", "！", "？", "、", ";", ",", ".", "!", "?"):
            normalized += " "
            continue
        normalized += ch
    normalized = " ".join(normalized.split())
    lowered = normalized.lower()
    for patterns, canonical in _WEAK_POINT_CANONICAL_RULES:
        for pattern in patterns:
            if pattern in lowered:
                return canonical
    return normalized


def normalize_weak_points(incoming: list[str], existing: list[str]) -> list[str]:
    seen: set[str] = {normalize_weak_point(e) for e in existing if normalize_weak_point(e)}
    result: list[str] = list(existing)
    for item in incoming:
        if not is_actionable_weak_point(item):
            continue
        canonical = normalize_weak_point(item)
        if not canonical:
            continue
        if canonical in seen:
            continue
        contained = any(canonical in s or s in canonical for s in seen)
        if contained:
            continue
        seen.add(canonical)
        result.append(canonical)
    return result[:_MAX_WEAK_POINTS]


def should_skip_weak_point(canonical_text: str, current_score: int | None, existing_canonical: set[str]) -> bool:
    if canonical_text in existing_canonical and current_score is not None and current_score >= 80:
        return True
    return False


# ── actionable weak point filter ───────────────────────────────────────────

_SOFT_IMPROVEMENT_PATTERNS = [
    "可进一步", "可以进一步", "建议继续", "表达可更精炼",
    "整体回答基础较好", "继续保持", "提升表达效率",
    "可以补充更多细节", "可进一步优化表达",
    "回答还可以更好", "需要继续提升", "表达略显不足",
]

_GENERIC_WEAK_POINT_LABELS = {
    "表达不足",
    "细节不足",
    "回答不够好",
    "需要提升",
    "不够具体",
    "比较笼统",
    "略显不足",
}

_EMPTY_WEAK_MARKERS = {"无", "（无）", "暂无", "暂无明显薄弱点", "没有明显薄弱点"}


def is_actionable_weak_point(text: str) -> bool:
    normalized = str(text or "").strip()
    if not normalized or normalized in _EMPTY_WEAK_MARKERS:
        return False
    compact = "".join(normalized.split())
    if len(compact) < 4 or len(compact) > 36:
        return False
    if compact in _GENERIC_WEAK_POINT_LABELS:
        return False
    if any(p in normalized for p in _SOFT_IMPROVEMENT_PATTERNS):
        return False
    return True


# ── stable memory summary ──────────────────────────────────────────────────


def build_stable_memory_summary(
    profile: dict[str, Any],
    payload: dict[str, Any],
    interview_type: str = "simple",
) -> str:
    reflection = payload.get("reflection") or {}
    score = payload.get("overallScore")
    weak = [
        normalize_weak_point(str(w))
        for w in (reflection.get("weakPoints") or reflection.get("weak_points") or [])
        if str(w).strip() and is_actionable_weak_point(str(w))
    ]
    suggestions = str(reflection.get("suggestions") or "").strip()
    next_focus = str(reflection.get("nextFocus") or reflection.get("next_focus") or "").strip()

    old_weak = [normalize_weak_point(str(w)) for w in (profile.get("interviewWeakPoints") or []) if str(w).strip()]
    merged_weak = normalize_weak_points(weak, old_weak)

    target_role = ""
    goals = profile.get("careerGoals") or {}
    if isinstance(goals, dict):
        roles = goals.get("targetRoles") or []
        if roles:
            target_role = str(roles[0]).strip()

    skills = (profile.get("skills") or [])[:5]
    skill_str = "、".join(str(s) for s in skills if s) if skills else ""

    strengths = [str(s) for s in (profile.get("strengths") or []) if str(s).strip()][:3]
    strength_str = "；".join(strengths) if strengths else ""

    parts: list[str] = []
    if target_role:
        parts.append(f"求职方向：{target_role}。")
    if strength_str:
        parts.append(f"当前优势：{strength_str}。")
    if skill_str:
        parts.append(f"主要技能：{skill_str}。")
    if merged_weak:
        parts.append(f"当前面试薄弱点：{'、'.join(merged_weak[:5])}。")
    elif score is not None and score >= 85:
        parts.append("最近面试表现较稳定，暂无明显新增薄弱点。")
    if score is not None:
        parts.append(f"最近面试得分：{score}。")
    if suggestions:
        parts.append(f"改进建议：{suggestions[:120]}。")
        if next_focus:
            parts.append(f"下一步重点：{next_focus[:80]}。")

    summary = "".join(parts)
    if len(summary) > _MEMORY_SUMMARY_MAX_CHARS:
        summary = summary[:_MEMORY_SUMMARY_MAX_CHARS - 3] + "..."
    return summary


# ── pending update creation helper ─────────────────────────────────────────


def create_pending_from_suggestion(store, suggestion: ProfileUpdateSuggestion, session_id: int | None = None) -> dict | None:
    if suggestion.confidence < _MIN_CONFIDENCE:
        return None
    if suggestion.evidence:
        primary_evidence = suggestion.evidence[0]
        existing = store.find_pending_update_by_evidence(primary_evidence, path=suggestion.path)
        if existing is not None:
            return None
    return store.create_pending_profile_update(
        source_type=suggestion.quality_tags[0] if suggestion.quality_tags else "profile_suggestion",
        operation=suggestion.operation,
        path=suggestion.path,
        new_value=suggestion.new_value,
        old_value=suggestion.old_value,
        reason=suggestion.reason,
        evidence=suggestion.evidence,
        confidence=suggestion.confidence,
        session_id=session_id,
    )


# ── resume upload quality filters ──────────────────────────────────────────

_INVALID_NAME_PATTERNS = {"同学", "求职者", "本人", "候选人", "应聘者", "无", "匿名", "未知", "空", "a", "anonymous", "test", "测试"}


def is_valid_name(name: str) -> bool:
    cleaned = str(name or "").strip().lower()
    if not cleaned or cleaned in _INVALID_NAME_PATTERNS:
        return False
    if len(cleaned) < 2:
        return False
    return True


_GENERIC_SKILL_WORDS = {
    "熟悉", "了解", "掌握", "精通", "项目经验", "团队合作", "沟通能力",
    "学习能力", "工作经验", "实习经验", "专业", "负责", "参与",
    "熟练", "使用", "具备", "具有", "良好", "较强",
}


def clean_skills(raw_skills: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for s in raw_skills:
        text = str(s or "").strip()
        if not text:
            continue
        lowered = text.lower()
        if lowered in _GENERIC_SKILL_WORDS:
            continue
        if len(text) > 40:
            continue
        if any(bad in lowered for bad in ["工程师", "经理", "主管", "总监", "cto", "vp"]):
            continue
        if lowered not in seen:
            seen.add(lowered)
            result.append(text)
    return result[:_MAX_SKILLS]


def estimate_name_confidence(name: str) -> float:
    if not is_valid_name(name):
        return 0.3
    if len(name) < 3:
        return 0.5
    for ch in name:
        if "\u4e00" <= ch <= "\u9fff":
            return 0.75
    return 0.65


def estimate_role_confidence(roles: list[str], from_llm: bool = False) -> float:
    if not roles:
        return 0.2
    if from_llm:
        return 0.5
    return 0.8


# ── summary change detection ───────────────────────────────────────────────


def summary_changed_significantly(old_summary: str, new_summary: str, min_diff: int = 50) -> bool:
    return abs(len(new_summary) - len(old_summary)) >= min_diff or new_summary.strip() != old_summary.strip()


# ── resolved weakness inference ────────────────────────────────────────────

_WEAK_TYPE_MAP: dict[str, set[str]] = {
    "量化结果表达不足": {"project_deep_dive", "behavioral"},
    "项目复盘不够具体": {"project_deep_dive"},
    "技术原理理解不足": {"technical_basic"},
    "边界与异常场景考虑不足": {"technical_basic", "system_design"},
    "架构权衡表达不足": {"system_design"},
    "STAR 证据链不完整": {"behavioral"},
    "缺少具体项目案例": {"project_deep_dive"},
    "个人贡献表述不明确": {"project_deep_dive", "behavioral"},
}


def infer_resolved_weak_points(
    existing_weak: list[str],
    reflection_weak: list[str],
    overall_score: int | None,
    interview_type: str,
) -> list[str]:
    if overall_score is None or overall_score < 85:
        return []
    canonical_existing: dict[str, str] = {}
    for w in existing_weak:
        c = normalize_weak_point(w)
        if c:
            canonical_existing[c] = w
    canonical_new = {normalize_weak_point(w) for w in reflection_weak if normalize_weak_point(w)}
    resolved: list[str] = []
    for c, original in canonical_existing.items():
        if c in canonical_new:
            continue
        matching_types = _WEAK_TYPE_MAP.get(c)
        if matching_types is not None and matching_types and interview_type not in matching_types:
            continue
        resolved.append(original if original in existing_weak else c)
    return resolved


# ── structured weak point items ─────────────────────────────────────────────

_WEAK_POINT_STATUSES = {"active", "improving", "resolved", "stale", "dismissed"}
_STRONG_IMPROVEMENT_SCORE = 90


def weak_point_id(label: str) -> str:
    canonical = normalize_weak_point(label)
    if not canonical:
        canonical = "".join(c for c in str(label or "").strip() if c.isalpha() or c.isdigit())
        if not canonical:
            canonical = "unknown"
    return "wp_" + hashlib.sha256(canonical.encode()).hexdigest()[:12]


def active_weak_point_labels(items: list[dict[str, Any]]) -> list[str]:
    return [item["label"] for item in items if item.get("status") in {"active", "improving"}]


def sanitize_weak_point_items(raw: Any, fallback_labels: list[str]) -> list[dict[str, Any]]:
    if isinstance(raw, list) and raw:
        result: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or "").strip()
            if not label:
                continue
            wid = str(item.get("id") or weak_point_id(label))
            if wid in seen_ids:
                continue
            seen_ids.add(wid)
            status = str(item.get("status") or "active")
            if status not in _WEAK_POINT_STATUSES:
                status = "active"
            severity = item.get("severity") or "medium"
            if severity not in ("low", "medium", "high"):
                severity = "medium"
            evidence_list = item.get("evidence")
            if not isinstance(evidence_list, list):
                evidence_list = []
            result.append({
                "id": wid,
                "label": label,
                "status": status,
                "severity": severity,
                "confidence": item.get("confidence"),
                "evidenceCount": int(item.get("evidenceCount", len(evidence_list))),
                "firstSeenAt": item.get("firstSeenAt") or _now_iso(),
                "lastSeenAt": item.get("lastSeenAt"),
                "lastImprovedAt": item.get("lastImprovedAt"),
                "evidence": evidence_list[:10],
            })
        return result
    result: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    for label in fallback_labels:
        canonical = normalize_weak_point(label)
        if not canonical or canonical in seen_labels:
            continue
        seen_labels.add(canonical)
        result.append({
            "id": weak_point_id(label),
            "label": label,
            "status": "active",
            "severity": "medium",
            "confidence": None,
            "evidenceCount": 0,
            "firstSeenAt": _now_iso(),
            "lastSeenAt": None,
            "lastImprovedAt": None,
            "evidence": [],
        })
    return result


def merge_interview_weak_point_items(
    existing_items: list[dict[str, Any]],
    new_weak_points: list[str],
    *,
    session_id: int,
    score: int | None,
    evidence_summary: str,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = [dict(item) for item in existing_items]
    index_by_id: dict[str, int] = {}
    for i, item in enumerate(result):
        index_by_id[item["id"]] = i

    evidence_entry = {
        "source": "interview",
        "sessionId": session_id,
        "summary": (evidence_summary or "")[:200],
        "score": score,
        "createdAt": _now_iso(),
    }

    for label in new_weak_points:
        canonical = normalize_weak_point(label)
        if not canonical:
            continue
        wid = weak_point_id(label)
        if wid in index_by_id:
            idx = index_by_id[wid]
            item = result[idx]
            item["lastSeenAt"] = _now_iso()
            item["evidenceCount"] = int(item.get("evidenceCount", 0)) + 1
            item["confidence"] = min(1.0, (item.get("confidence") or 0.7) + 0.03)
            evidence = list(item.get("evidence") or [])
            evidence.insert(0, evidence_entry)
            item["evidence"] = evidence[:10]
            if item["status"] in ("resolved", "stale", "dismissed"):
                item["status"] = "active"
            if score is not None and score < 70:
                item["severity"] = "high"
            elif score is not None and score < 80:
                item["severity"] = "medium"
        else:
            result.append({
                "id": wid,
                "label": label,
                "status": "active",
                "severity": "high" if (score is not None and score < 70) else "medium",
                "confidence": 0.78,
                "evidenceCount": 1,
                "firstSeenAt": _now_iso(),
                "lastSeenAt": _now_iso(),
                "lastImprovedAt": None,
                "evidence": [evidence_entry],
            })
            index_by_id[wid] = len(result) - 1

    return result


def resolve_or_improve_weak_point_items(
    existing_items: list[dict[str, Any]],
    resolved_labels: list[str],
    *,
    session_id: int,
    score: int,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = [dict(item) for item in existing_items]
    resolved_canonical: set[str] = {normalize_weak_point(w) for w in resolved_labels if normalize_weak_point(w)}
    now = _now_iso()

    for item in result:
        if item.get("status") in ("resolved", "stale", "dismissed"):
            continue
        canonical = normalize_weak_point(item["label"])
        if canonical not in resolved_canonical:
            continue
        if score >= _STRONG_IMPROVEMENT_SCORE:
            item["status"] = "resolved"
        else:
            item["status"] = "improving"
        item["lastImprovedAt"] = now

    return result


# ── structured memory summary ──────────────────────────────────────────────


def sanitize_memory_summary_structured(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return {
            "stableFacts": list(raw.get("stableFacts") or [])[:10],
            "rollingSummary": str(raw.get("rollingSummary") or "")[:600],
            "recentFocus": list(raw.get("recentFocus") or [])[:5],
            "lastCompactedAt": raw.get("lastCompactedAt"),
        }
    return {
        "stableFacts": [],
        "rollingSummary": "",
        "recentFocus": [],
        "lastCompactedAt": None,
    }


def build_memory_summary_structured(profile: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    old = profile.get("memorySummaryStructured") or {}
    old = sanitize_memory_summary_structured(old)

    reflection = payload.get("reflection") or {}
    score = payload.get("overallScore")

    goals = profile.get("careerGoals") or {}
    target_role = ""
    if isinstance(goals, dict):
        roles = goals.get("targetRoles") or []
        target_role = str(roles[0]) if roles else ""

    skills = (profile.get("skills") or [])[:5]
    skill_str = "、".join(str(s) for s in skills if s)

    stable_facts: list[str] = list(old.get("stableFacts") or [])
    if target_role and target_role not in [str(f) for f in stable_facts]:
        stable_facts.insert(0, target_role)
        stable_facts = stable_facts[:5]
    if skill_str and skill_str not in [str(f) for f in stable_facts]:
        stable_facts.append(skill_str)
        stable_facts = stable_facts[:5]

    suggestions = str(reflection.get("suggestions") or "").strip()
    next_focus = str(reflection.get("nextFocus") or reflection.get("next_focus") or "").strip()

    parts: list[str] = []
    if target_role:
        parts.append(f"求职方向：{target_role}")
    if score is not None:
        parts.append(f"面试得分：{score}")
    if suggestions:
        parts.append(f"改进方向：{suggestions[:100]}")
    rolling_summary = "；".join(parts)[:600]

    recent_focus: list[str] = []
    if next_focus:
        recent_focus.append(next_focus[:80])
    for old_focus in (old.get("recentFocus") or [])[:2]:
        if old_focus not in recent_focus:
            recent_focus.append(str(old_focus)[:80])
    recent_focus = recent_focus[:3]

    return {
        "stableFacts": stable_facts,
        "rollingSummary": rolling_summary,
        "recentFocus": recent_focus,
        "lastCompactedAt": _now_iso(),
    }


def render_memory_summary(structured: dict[str, Any]) -> str:
    s = sanitize_memory_summary_structured(structured)
    parts: list[str] = []
    facts = [str(f) for f in (s.get("stableFacts") or []) if f]
    if facts:
        parts.append("、".join(facts[:3]))
    rolling = str(s.get("rollingSummary") or "").strip()
    if rolling:
        parts.append(rolling)
    return "。".join(parts)[:600]


# ── helpers ────────────────────────────────────────────────────────────────


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
