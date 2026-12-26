from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# Canonical action capabilities shared across planner, tool executor and UI actions.
ACTION_TOOLS: dict[str, frozenset[str]] = {
    "generate_resume": frozenset({"generate_resume"}),
    "start_interview": frozenset({"start_interview"}),
    "match_jobs": frozenset({"match_jobs", "search_jobs", "search_external_jobs"}),
}

ACTION_TASK_KINDS: dict[str, frozenset[str]] = {
    "generate_resume": frozenset({"resume_optimize"}),
    "start_interview": frozenset({"interview_start"}),
    "match_jobs": frozenset({"job_match"}),
}

ACTION_UI_TYPES: dict[str, frozenset[str]] = {
    "generate_resume": frozenset(
        {"generate_resume", "handoff_resume", "confirm_tool:generate_resume"}
    ),
    "start_interview": frozenset(
        {"start_interview", "handoff_interview", "confirm_tool:start_interview"}
    ),
    "match_jobs": frozenset(
        {
            "match_jobs",
            "search_jobs",
            "search_external_jobs",
            "handoff_match",
            "confirm_tool:match_jobs",
        }
    ),
}

NO_TOOLS_CONSTRAINT = "禁止调用任何工具"

_PREFIX_NEGATORS = (
    "不允许",
    "不需要",
    "不允许再",
    "不打算",
    "不准备",
    "禁止",
    "不准",
    "不要",
    "不用",
    "不想",
    "无需",
    "暂不",
    "暂时不",
    "暂时别",
    "先不要",
    "先不",
    "先别",
    "别",
    "不",
)
_NEGATOR_RE = re.compile("|".join(sorted(_PREFIX_NEGATORS, key=len, reverse=True)))
_CANCEL_RE = re.compile(r"取消|撤销|撤回|作废|放弃|停止|终止")
_CLAUSE_SPLIT_RE = re.compile(r"[，。；！？!?;\n]+")
_TRAILING_NEG_RE = re.compile(r"(?:不要|不用|先不|先别|别|免了|算了)(?:了|吧)?$")

# Fabrication constraints govern *how* to write, not whether to run resume workflow.
_FABRICATION_RE = re.compile(
    r"(?:(?:不要|不能|请勿|禁止|不允许|别|不用|无需)(?:再|随意|凭空)?(?:去)?)?"
    r"(?:虚构|编造|杜撰|伪造|胡编)(?:数据|经历|项目|事实|成果|内容|信息)?"
)
_NEG_EXAGGERATION_RE = re.compile(
    r"(?:不要|不能|请勿|禁止|不允许|别|不用|无需)(?:过度|过分)?(?:夸大|美化)(?:事实|成果|经历|程度)?"
)

_ADVICE_ONLY_MARKERS = (
    "把建议告诉我",
    "建议告诉我就行",
    "把思路告诉我",
    "思路告诉我",
    "优化思路告诉",
    "只给我修改建议",
    "只给修改建议",
    "只给我建议",
    "只给建议",
    "只要建议",
    "只要修改建议",
    "仅给建议",
    "仅提供建议",
    "只提建议",
    "只给建议",
    "告诉我建议",
    "给我点建议",
    "给点修改建议",
)
_EXPLICIT_NO_GENERATE_RE = re.compile(
    r"(?:不要|别|不用|先不|暂不|暂时别|暂时不)[^，。；;]{0,4}?(?:直接|马上|立刻)?生成(?:简历|新版本)?"
)


@dataclass(frozen=True)
class IntentConstraints:
    requested_actions: list[str] = field(default_factory=list)
    forbidden_actions: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, list[str]]:
        return {
            "requestedActions": list(self.requested_actions),
            "forbiddenActions": list(self.forbidden_actions),
            "constraints": list(self.constraints),
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> IntentConstraints:
        if not isinstance(payload, dict):
            return cls()
        req = payload.get("requestedActions", payload.get("requested_actions")) or []
        forb = payload.get("forbiddenActions", payload.get("forbidden_actions")) or []
        cons = payload.get("constraints") or []
        return cls(
            requested_actions=[str(x) for x in req if str(x)],
            forbidden_actions=[str(x) for x in forb if str(x)],
            constraints=[str(x) for x in cons if str(x)],
        )


def _compact(message: str) -> str:
    return re.sub(r"\s+", "", (message or "").strip().lower())


def _segments(text: str) -> list[str]:
    parts = _CLAUSE_SPLIT_RE.split(text)
    out: list[str] = []
    for part in parts:
        cleaned = part.strip()
        cleaned = re.sub(r"^(?:但是|不过|但|然而|而是)", "", cleaned)
        if cleaned:
            out.append(cleaned)
    return out


def _extract_constraints(text: str) -> tuple[list[str], str]:
    found: list[str] = []

    def add(item: str) -> None:
        if item not in found:
            found.append(item)

    spans: list[tuple[int, int]] = []
    for m in _FABRICATION_RE.finditer(text):
        spans.append((m.start(), m.end()))
        add("禁止虚构数据")
    for m in _NEG_EXAGGERATION_RE.finditer(text):
        spans.append((m.start(), m.end()))
        add("禁止夸大事实")
    if "禁止虚构数据" in found and "仅使用已有事实" not in found:
        found.append("仅使用已有事实")

    if not spans:
        return found, text
    spans.sort()
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    out: list[str] = []
    cursor = 0
    for start, end in merged:
        out.append(text[cursor:start])
        out.append("，")
        cursor = end
    out.append(text[cursor:])
    return found, "".join(out)


def _between_forbids_target(between: str, competing_nouns: tuple[str, ...]) -> bool:
    if "除非" in between or "之前" in between:
        return False
    if any(noun in between for noun in competing_nouns):
        return False
    # Guard against a positive re-request after the negator's scope (e.g. "别改，但...").
    if any(mark in between for mark in ("但要", "但是", "不过")):
        return False
    return len(between) <= 12


def _capability_negated(text: str, targets: tuple[str, ...], competing_nouns: tuple[str, ...]) -> bool:
    target_pattern = "|".join(re.escape(t) for t in sorted(targets, key=len, reverse=True))

    for segment in _segments(text):
        for m in re.finditer(target_pattern, segment):
            t_start, t_end = m.start(), m.end()

            # 1) Prefix negator/cancel verb governing this target noun in the same segment.
            prefix = segment[:t_start]
            neg_matches = list(_NEGATOR_RE.finditer(prefix)) + list(_CANCEL_RE.finditer(prefix))
            if neg_matches:
                last = max(neg_matches, key=lambda mm: mm.start())
                between = segment[last.end() : t_start]
                if _between_forbids_target(between, competing_nouns):
                    return True

            # 2) Topic-comment trailing negator (e.g. "面试环节这次不要", "面试也别开", "面试环节先取消").
            suffix = segment[t_end:]
            trail = _TRAILING_NEG_RE.search(suffix)
            if trail and not any(n in suffix[: trail.start()] for n in competing_nouns):
                return True
            if _CANCEL_RE.search(suffix[:10]) and not any(
                n in suffix[: _CANCEL_RE.search(suffix[:10]).start()] for n in competing_nouns
            ):
                return True
            after_neg0 = _NEGATOR_RE.search(suffix[:10])
            if after_neg0 and re.fullmatch(r"[也就都还]*", suffix[: after_neg0.start()]):
                tail_after = suffix[after_neg0.end() : after_neg0.end() + 6]
                if tail_after and not any(n in tail_after for n in competing_nouns):
                    return True
            # Resume-specific: "简历暂时别生成/别改" (subject first, negated verb after 简历).
            after_neg = _NEGATOR_RE.search(suffix[:12])
            if after_neg and targets == ("简历",):
                verb_span = suffix[after_neg.end() : after_neg.end() + 6]
                if any(v in verb_span for v in ("生成", "改", "优化", "润色", "重写", "写")):
                    if not any(n in suffix[: after_neg.start()] for n in competing_nouns):
                        return True
            # Bare trailing topic "简历不要动".
            if targets == ("简历",) and re.match(r"^(?:不要|别|先别|先不)(?:动|改)?$", suffix):
                return True
    return False


def _interview_declined(text: str) -> bool:
    has_unnegated_start = ("开始面试" in text or "开始模拟面试" in text or "启动面试" in text) and not _capability_negated(
        text, ("模拟面试", "模拟模式", "面试"), ("简历", "岗位", "职位")
    )
    if not has_unnegated_start:
        if any(k in text for k in ("不想继续这个话题", "不想继续聊", "换个话题", "不想聊面试")):
            return True
        if re.search(r"(?:面试|模拟面试)[^，。；;]{0,6}(?:暂停|停一下|先停)", text) or re.search(
            r"(?:暂停|停一下|先停|中止)(?:模拟|面试)", text
        ):
            return True
    if _capability_negated(
        text,
        ("模拟面试", "模拟模式", "面试"),
        ("简历", "岗位", "职位"),
    ):
        return True
    # "先不要模拟" / "别模拟了" where 模拟 stands alone (not 模拟器/模拟题).
    for segment in _segments(text):
        for m in _NEGATOR_RE.finditer(segment):
            tail = segment[m.end() : m.end() + 8]
            if re.match(r"^(?:再|急着|去|进行|进入|开始|启动)?模拟(?=$|[^器题卷人])", tail):
                return True
    return False


def _resume_declined(text: str) -> bool:
    return _capability_negated(
        text,
        ("简历",),
        ("面试", "岗位", "职位"),
    ) or bool(_EXPLICIT_NO_GENERATE_RE.search(text))


def _job_declined(raw_compact: str) -> bool:
    pattern = r"(?:不要|不用|先不|暂不|暂时不|先别|别|无需|不需要)(?:急着)?(?:帮我|给我)?(?:再|去)?(?:找|搜|搜索|匹配|推荐|推|查询|查|推送|收)[^，。；;]{0,5}(?:岗位|职位|工作|机会)"
    if re.search(pattern, raw_compact):
        return True
    # "先不用推荐职位" / "只帮我润色简历项目，不要匹配岗位" / "别给我推职位"
    if re.search(
        r"(?:不要|不用|先不|暂不|暂时不|暂时别|先别|别|无需|不需要)[^，。；;]{0,6}(?:匹配|搜|找|推荐|推|查)[^，。；;]{0,4}(?:岗位|职位|工作|机会)",
        raw_compact,
    ):
        return True
    return False


def _advice_only(text: str, resume_forbidden: bool) -> bool:
    if any(k in text for k in _ADVICE_ONLY_MARKERS):
        return True
    if resume_forbidden and "建议" in text and ("给我" in text or "告诉我" in text or "只要" in text or "就行" in text):
        return True
    if "不要直接生成简历" in text or "别直接生成简历" in text:
        return True
    return False


def build_intent_constraints(message: str) -> IntentConstraints:
    raw_compact = _compact(message)
    constraints, cleaned_text = _extract_constraints(raw_compact)

    interview_forbidden = _interview_declined(cleaned_text)
    resume_forbidden = _resume_declined(cleaned_text) or _advice_only(
        cleaned_text, _resume_declined(cleaned_text)
    )
    job_forbidden = _job_declined(cleaned_text)
    no_tools = (
        "任何工具" in raw_compact or "所有工具" in raw_compact or "全部工具" in raw_compact
    ) and any(neg in raw_compact for neg in ("别", "不要", "先别", "先不", "不用", "禁止"))

    forbidden: list[str] = []
    if resume_forbidden:
        forbidden.append("generate_resume")
    if interview_forbidden:
        forbidden.append("start_interview")
    if job_forbidden:
        forbidden.append("match_jobs")
    if no_tools:
        forbidden = ["generate_resume", "start_interview", "match_jobs"]
        constraints.append(NO_TOOLS_CONSTRAINT)

    # Conditional future permission (e.g. "除非我后面明确确认") never requests execution now.
    if "除非" in raw_compact and "面试" in raw_compact and interview_forbidden:
        constraints.append("仅当用户后续明确确认后才可启动面试")

    advice_only = _advice_only(cleaned_text, resume_forbidden)
    requested: list[str] = []
    if advice_only:
        requested.append("resume_review")
        if "仅提供简历修改建议，不生成新版本简历" not in constraints:
            constraints.append("仅提供简历修改建议，不生成新版本简历")
    else:
        resume_positive = any(
            k in cleaned_text
            for k in (
                "改简历",
                "修改简历",
                "优化简历",
                "润色简历",
                "改写简历",
                "重写简历",
                "写简历",
                "生成简历",
                "定制简历",
                "简历优化",
                "简历改写",
            )
        ) or bool(re.search(r"把简历[^，。；;]{0,3}(?:改|优化|润色)", cleaned_text))
        if resume_positive and "generate_resume" not in forbidden:
            requested.append("generate_resume")

    if "start_interview" not in forbidden and any(
        k in cleaned_text
        for k in (
            "开始面试",
            "启动面试",
            "开始模拟面试",
            "启动模拟面试",
            "帮我模拟面试",
            "我想面试",
            "来一轮模拟面试",
            "来一场模拟面试",
            "模拟一场",
        )
    ):
        requested.append("start_interview")

    if "match_jobs" not in forbidden and any(
        k in cleaned_text for k in ("匹配岗位", "匹配一下", "岗位匹配", "找工作", "帮我找岗位")
    ):
        requested.append("match_jobs")

    return IntentConstraints(
        requested_actions=requested,
        forbidden_actions=forbidden,
        constraints=constraints,
    )


def extract_intent_constraints(message: str) -> IntentConstraints:
    return build_intent_constraints(message)


def parse_intent_constraints(payload: dict[str, Any] | None) -> IntentConstraints:
    return IntentConstraints.from_dict(payload)


def forbidden_tool_names(constraints: IntentConstraints | None) -> set[str]:
    if constraints is None:
        return set()
    out: set[str] = set()
    for action in constraints.forbidden_actions:
        out |= set(ACTION_TOOLS.get(action, frozenset()))
    if NO_TOOLS_CONSTRAINT in constraints.constraints:
        out.add("*")
    return out


def forbidden_task_kinds(constraints: IntentConstraints | None) -> set[str]:
    if constraints is None:
        return set()
    out: set[str] = set()
    for action in constraints.forbidden_actions:
        out |= set(ACTION_TASK_KINDS.get(action, frozenset()))
    return out


def forbidden_action_types(constraints: IntentConstraints | None) -> set[str]:
    if constraints is None:
        return set()
    out: set[str] = set()
    for action in constraints.forbidden_actions:
        out |= set(ACTION_UI_TYPES.get(action, frozenset()))
    return out


def filter_actions_by_constraints(actions: list[Any] | None, constraints: IntentConstraints | None) -> list[Any]:
    if actions is None:
        return []
    blocked_types = forbidden_action_types(constraints)
    if not blocked_types and (constraints is None or NO_TOOLS_CONSTRAINT not in constraints.constraints):
        return list(actions)
    blocked_tools = forbidden_tool_names(constraints)
    out: list[Any] = []
    for item in actions:
        at = getattr(item, "action_type", None) or (
            item.get("actionType") if isinstance(item, dict) else None
        )
        at_str = str(at or "")
        if at_str in blocked_types:
            continue
        if "*" in blocked_tools and at_str in {"generate_resume", "start_interview", "match_jobs", "search_jobs", "search_external_jobs"}:
            continue
        out.append(item)
    return out


def constraints_prompt_note(constraints: IntentConstraints | None) -> str:
    if constraints is None:
        return ""
    lines: list[str] = []
    if constraints.constraints:
        lines.append("本轮用户明确约束：" + "；".join(constraints.constraints))
    if constraints.forbidden_actions:
        labels = {
            "generate_resume": "简历生成/改写工具",
            "start_interview": "模拟面试启动",
            "match_jobs": "岗位匹配/搜索",
        }
        names = "、".join(labels.get(a, a) for a in constraints.forbidden_actions)
        lines.append(f"用户已禁止本轮执行：{names}，不要执行或声称已执行这些操作。")
    return "\n".join(lines)
