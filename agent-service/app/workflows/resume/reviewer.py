import json
import re
import unicodedata
from typing import Any

from ...llm import NarrativeEngine
from ...models import (
    ResumeToneCheck,
    ResumeTypoCheck,
    ResumeVagueCheck,
    StructuredResume,
)
from .patterns import (
    TONE_ARROGANT_COMPARISON,
    TONE_DEFENSIVE,
    TONE_ENTITLED,
    TONE_INFORMAL_FILLER,
    TONE_SELF_AGGRANDIZEMENT,
    TONE_UNPROFESSIONAL_JUDGMENT,
    VAGUE_CLICHE_PATTERNS,
    VAGUE_GENERIC_PROJECT,
    VAGUE_MISSING_SPECIFICS,
    VAGUE_NO_METRIC_PATTERNS,
    VAGUE_SKILL_PATTERNS,
    VAGUE_VERB_PATTERNS,
    _has_metric,
)


def _detect_typos(text: str) -> list[ResumeTypoCheck]:
    """Only mechanical formatting belongs here. Language edits require semantic review."""
    checks: list[ResumeTypoCheck] = []
    seen_spans: set[tuple[int, int]] = set()

    # 1. Unicode compatibility chars
    normalized = unicodedata.normalize("NFC", text)
    for i, (orig, norm) in enumerate(zip(text, normalized)):
        if orig != norm and ord(orig) > 127:
            checks.append(
                ResumeTypoCheck(
                    original=orig,
                    suggested=norm,
                    typoType="compatibility_char",
                    autoFixed=True,
                    message=f"兼容字形「{orig}」已自动修正为「{norm}」。",
                )
            )

    # 2. Repeated punctuation
    for match in re.finditer(r"([：:；;，,。])\1+", text):
        span = match.span()
        if span not in seen_spans:
            seen_spans.add(span)
            checks.append(
                ResumeTypoCheck(
                    original=match.group(),
                    suggested=match.group(1),
                    typoType="repeated",
                    autoFixed=True,
                    message=f"重复标点「{match.group()}」已自动修正。",
                )
            )

    return checks


def _apply_typo_fixes(text: str, checks: list[ResumeTypoCheck]) -> str:
    """Apply auto-fixable typo corrections to text."""
    result = text
    for check in checks:
        if check.auto_fixed:
            result = result.replace(check.original, check.suggested, 1)
    return result


QUALITATIVE_CLAIM_GROUPS: dict[str, tuple[str, ...]] = {
    "scale": (
        "高并发",
        "并发",
        "大流量",
        "海量",
        "大规模",
        "高吞吐",
        "峰值",
        "秒杀",
        "压测",
    ),
    "performance": (
        "核心链路",
        "性能",
        "响应",
        "耗时",
        "延迟",
        "吞吐",
        "瓶颈",
        "慢查询",
    ),
    "reliability": ("稳定性", "可用性", "容灾", "降级", "限流", "故障恢复", "线上稳定"),
    "security": ("权限", "认证", "鉴权", "安全", "风控", "加密", "越权"),
}


VAGUE_DETECT_SYSTEM_PROMPT = (
    "你是中文技术简历审查 Agent。分析每条简历要点，识别以下类型的模糊/空泛表述：\n"
    "1. weak_verb：使用弱动作动词（参与、协助、负责、完成、做过、进行、配合）而非强动词（设计、重构、优化、构建、交付、排查、主导）\n"
    "2. no_metric：仅有定性描述，缺少可量化的结果或指标（如「提高了系统稳定性」而非「错误率由8%降至0.5%」）\n"
    "3. cliche_self_assessment：空洞的自我评价（如「工作认真负责」「学习能力强」「团队合作精神」）\n"
    "4. generic_skill_level：模糊的技能掌握程度（如「了解 Spring Boot」）\n"
    "5. missing_specifics：缺少具体细节（如「获得过奖学金」而非「获得过人民奖学金一等奖」）\n"
    "6. generic_project：泛泛的项目描述（如「完成了CRUD功能」「参与了项目开发」）\n"
    "请严格输出 JSON 数组，每条包含 sentence（原句）、section（所属板块）、vaguenessType（类型）、confidence（0.0-1.0）、suggestionHint（具体化建议方向）、lineIndex（行号）。"
    "不要输出解释，只输出 JSON。"
)


ENRICH_SYSTEM_PROMPT = (
    "你是中文技术简历丰富化 Agent。对于给定的模糊表述，请生成一个具体化版本。\n"
    "仅依据每条原句改写，保留参与程度和职责范围。岗位要求和技能列表不能作为项目证据。"
    "不得虚构指标、奖项、技术、职责、场景或成果。缺少依据时保留原句，在 reason 中说明需要补充的信息。"
    "fabricatedDetails 必须为空数组。"
    "请严格输出 JSON，不要输出解释。"
)


TONE_DETECT_SYSTEM_PROMPT = (
    "你是中文技术简历语气审核 Agent。分析每条简历要点，识别以下类型的"
    "不当表述或语气问题：\n"
    '1. arrogant_comparison：贬低他人或环境的自大比较（如"远超华五 CS 硕士"、"水平远超同行"）\n'
    '2. informal_filler：非正式/口语化表述（如"上个月刚学的"、"说白了"、"就是因为没推广"）\n'
    '3. unprofessional_judgment：不专业的评价性语言（如"受不了烂代码"、"代码太强，不便公开"）\n'
    '4. defensive_rationalization：防守性推卸责任（如"只是数据问题，模型架构没问题"、"不是技术的问题"）\n'
    '5. entitled_attitude：自视过高或 entitlement 态度（如"感觉被大材小用"）\n'
    '6. self_aggrandizement：自我夸大（如"看过我 GitHub 的人都知道"、"公认的技术大牛"）\n'
    "请严格输出 JSON 数组，每项包含：\n"
    '{"sentence":"原句","section":"所属板块","toneType":"类型","confidence":0.0-1.0,"suggestionHint":"修正方向","lineIndex":0}\n'
    "不要输出解释，只输出 JSON。"
)


TONE_CORRECT_SYSTEM_PROMPT = (
    "你是中文技术简历语气修正 Agent。对于给定的不当表述，请生成一个"
    "专业、谦虚、以事实为导向的修正版本。\n"
    "修正原则：\n"
    "- 自大比较 → 客观陈述（去掉贬低他人的比较，突出实际工程成果）\n"
    "- 夸大技能 → 精准说明（聚焦核心 3-5 项技能的熟练程度，不罗列过多）\n"
    '- 非正式用语 → 专业用语（"上个月刚学的"改为表明学习能力的积极专业陈述）\n'
    '- 不专业评判 → 客观事实（"受不了烂代码"改为强调代码质量意识与重构实践）\n'
    "- 防守推卸 → 建设性反思（承认问题并说明后续分析与改进）\n"
    '- entitlement → 积极进取（将"大材小用"改为寻求更大挑战的职业动机）\n\n'
    "重要约束：\n"
    "- 修正版本必须保持技术事实不变，不能编造原文没有的数据\n"
    "- 不得增加原文未提供的工作年限、公司规模、DAU、下载量等数字\n"
    "- 修正后语气应：自信但谦虚，专业且客观\n"
    '请严格输出 JSON 对象：{"corrected":"修正后句子","reason":"修改原因"}\n'
    "不要输出解释，只输出 JSON。"
)


def _detect_vague_heuristic(markdown: str, structured: StructuredResume) -> list[dict[str, Any]]:
    """Rule-based vague content detection — fallback when LLM unavailable.

    Scans each markdown line against VAGUE_* patterns and returns up to 8
    detected vague items with their type, section, confidence, and suggestion.
    """
    results: list[dict[str, Any]] = []
    lines = markdown.splitlines()

    for line_idx, line in enumerate(lines):
        stripped = line.strip()
        # Only consider substantive lines (at least 6 chars, contains Chinese)
        if not stripped or len(stripped) < 6:
            continue
        if not re.search(r"[一-鿿]", stripped):
            continue

        # Determine likely section from content
        section = _infer_section_from_line(stripped, structured)

        # 1. Check cliché self-assessments (highest confidence — patterns are exact)
        if any(pattern in stripped for pattern in VAGUE_CLICHE_PATTERNS):
            results.append(
                {
                    "sentence": stripped[:200],
                    "section": section,
                    "vaguenessType": "cliche_self_assessment",
                    "confidence": 0.85,
                    "suggestionHint": "用具体项目成果或可验证的经历替代空洞的自我评价",
                    "lineIndex": line_idx,
                }
            )
            if len(results) >= 8:
                break
            continue

        # 2. Check missing specifics
        if any(pattern in stripped for pattern in VAGUE_MISSING_SPECIFICS):
            results.append(
                {
                    "sentence": stripped[:200],
                    "section": section,
                    "vaguenessType": "missing_specifics",
                    "confidence": 0.85,
                    "suggestionHint": "补充具体名称、级别、数量或时间",
                    "lineIndex": line_idx,
                }
            )
            if len(results) >= 8:
                break
            continue

        has_weak = any(pattern in stripped for pattern in VAGUE_VERB_PATTERNS)
        has_metric = _has_metric(stripped)

        # 3. Check generic project descriptions (before weak_verb — more specific)
        if any(pattern in stripped for pattern in VAGUE_GENERIC_PROJECT):
            results.append(
                {
                    "sentence": stripped[:200],
                    "section": section,
                    "vaguenessType": "generic_project",
                    "confidence": 0.80,
                    "suggestionHint": "补充具体的技术栈、业务场景和量化成果",
                    "lineIndex": line_idx,
                }
            )
            if len(results) >= 8:
                break
            continue

        # 4. Check weak verbs without metrics
        if has_weak and not has_metric:
            results.append(
                {
                    "sentence": stripped[:200],
                    "section": section,
                    "vaguenessType": "weak_verb",
                    "confidence": 0.75,
                    "suggestionHint": "使用强动作动词（设计、重构、构建、交付、排查）并补充量化结果",
                    "lineIndex": line_idx,
                }
            )
            if len(results) >= 8:
                break
            continue

        # 5. Check qualitative-only statements (no metric, improvement-like phrasing)
        if not has_metric and any(pattern in stripped for pattern in VAGUE_NO_METRIC_PATTERNS):
            results.append(
                {
                    "sentence": stripped[:200],
                    "section": section,
                    "vaguenessType": "no_metric",
                    "confidence": 0.78,
                    "suggestionHint": "补充可量化的改进指标（如错误率降低百分比、响应时间变化等）",
                    "lineIndex": line_idx,
                }
            )
            if len(results) >= 8:
                break
            continue

        # 6. Check generic skill levels
        if VAGUE_SKILL_PATTERNS.search(stripped) and not has_metric:
            results.append(
                {
                    "sentence": stripped[:200],
                    "section": "skill",
                    "vaguenessType": "generic_skill_level",
                    "confidence": 0.70,
                    "suggestionHint": "补充使用该技能的具体业务场景和量化成果",
                    "lineIndex": line_idx,
                }
            )
            if len(results) >= 8:
                break

    return results


def _infer_section_from_line(line: str, structured: StructuredResume | None) -> str:
    """Infer which resume section a line belongs to based on content."""
    lower = line.lower()
    # Check against structured fields (skip if None — e.g. from heuristic-only paths)
    if structured is not None:
        for skill_name in structured.skills[:20]:
            if skill_name and len(skill_name) >= 2 and skill_name.lower() in lower:
                return "project"  # skills mentioned in context are usually in project/experience
        for edu_item in structured.education[:3]:
            if edu_item and len(edu_item) >= 4 and edu_item[:4] in line:
                return "education"
        for proj_item in structured.projects[:5]:
            if proj_item and len(proj_item) >= 6 and proj_item[:6] in line:
                return "project"
        for exp_item in structured.experience[:3]:
            if exp_item and len(exp_item) >= 6 and exp_item[:6] in line:
                return "internship"
        for intern_item in structured.internships[:3]:
            if intern_item and len(intern_item) >= 6 and intern_item[:6] in line:
                return "internship"
    # Heuristic signals
    if any(kw in line for kw in ("GPA", "绩点", "专业", "大学", "学院", "学士", "硕士", "博士")):
        return "education"
    if any(kw in line for kw in ("奖学金", "比赛", "社团", "活动", "证书")):
        return "education"
    if any(kw in line for kw in ("实习", "入职", "工作", "负责", "参与", "完成", "交付")):
        return "internship"
    if any(kw in line for kw in ("项目", "系统", "平台", "开发", "搭建", "设计", "架构")):
        return "project"
    if any(kw in line for kw in ("技能", "掌握", "了解", "熟悉", "精通")):
        return "skill"
    return "other"


def _detect_vague_content(
    engine: NarrativeEngine,
    markdown: str,
    structured: StructuredResume,
) -> list[ResumeVagueCheck]:
    """Detect vague / fluffy content with LLM, falling back to heuristics.

    Returns up to 8 ResumeVagueCheck items identifying sentences that
    lack concrete details and would benefit from enrichment.
    """
    fallback_list = _detect_vague_heuristic(markdown, structured)

    rendered = engine.render(
        system_message=VAGUE_DETECT_SYSTEM_PROMPT,
        human_message=(
            f"请按 schema 输出 JSON 数组：\n"
            f'[{{"sentence":"","section":"","vaguenessType":"","confidence":0.0,"suggestionHint":"","lineIndex":0}}]\n'
            f"目标岗位：{structured.headline}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n"
            f"简历 Markdown：\n{markdown}\n"
            "请逐条分析每条简历要点，标记你认为模糊或空泛的表述。"
        ),
        fallback=lambda: json.dumps(fallback_list, ensure_ascii=False),
    )

    # Try parsing as JSON array first, then as JSON object with embedded list
    try:
        payload_list = json.loads(rendered)
        if isinstance(payload_list, list):
            pass  # use as-is
        elif isinstance(payload_list, dict):
            payload_list = (
                payload_list.get("items") or payload_list.get("results") or payload_list.get("vague") or []
            )
            if not isinstance(payload_list, list):
                payload_list = []
        else:
            payload_list = []
    except (json.JSONDecodeError, TypeError):
        payload_list = []

    if not payload_list:
        return [
            ResumeVagueCheck(
                sentence=item["sentence"],
                section=item["section"],
                vaguenessType=item["vaguenessType"],
                confidence=item["confidence"],
                suggestionHint=item["suggestionHint"],
                lineIndex=item["lineIndex"],
            )
            for item in fallback_list
        ]

    results: list[ResumeVagueCheck] = []
    for item in payload_list:
        if not isinstance(item, dict):
            continue
        sentence = str(item.get("sentence", "")).strip()
        if not sentence or len(sentence) < 4:
            continue
        results.append(
            ResumeVagueCheck(
                sentence=sentence[:200],
                section=str(item.get("section", "other")),
                vaguenessType=str(item.get("vaguenessType", "weak_verb")),
                confidence=float(item.get("confidence", 0.5)),
                suggestionHint=str(item.get("suggestionHint", "")),
                lineIndex=int(item.get("lineIndex", 0)),
            )
        )

    return (
        results[:8]
        if results
        else [
            ResumeVagueCheck(
                sentence=item["sentence"],
                section=item["section"],
                vaguenessType=item["vaguenessType"],
                confidence=item["confidence"],
                suggestionHint=item["suggestionHint"],
                lineIndex=item["lineIndex"],
            )
            for item in fallback_list
        ]
    )


TONE_CONFIDENCE_MAP: dict[str, float] = {
    "unprofessional_judgment": 0.85,
    "defensive_rationalization": 0.85,
    "arrogant_comparison": 0.85,
    "self_aggrandizement": 0.80,
    "entitled_attitude": 0.80,
    "informal_filler": 0.70,
}


TONE_SUGGESTION_MAP: dict[str, str] = {
    "arrogant_comparison": "将自大比较改为客观陈述，用实际工程成果代替与他人比较。",
    "informal_filler": "删除口语化表述或替换为专业用语。",
    "unprofessional_judgment": "将负面评判改为正面专业表述，突出质量意识和实践。",
    "defensive_rationalization": "将防守式推卸改为建设性反思或客观陈述事实。",
    "entitled_attitude": "将 entitlement 改为积极的职业动机和发展诉求。",
    "self_aggrandizement": "删除自夸式表述，用具体可验证的经历代替。",
}


TONE_PATTERN_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("unprofessional_judgment", TONE_UNPROFESSIONAL_JUDGMENT),
    ("defensive_rationalization", TONE_DEFENSIVE),
    ("arrogant_comparison", TONE_ARROGANT_COMPARISON),
    ("self_aggrandizement", TONE_SELF_AGGRANDIZEMENT),
    ("entitled_attitude", TONE_ENTITLED),
    ("informal_filler", TONE_INFORMAL_FILLER),
]


def _detect_tone_heuristic(
    markdown: str,
    structured: StructuredResume | None = None,
) -> list[dict[str, Any]]:
    """Rule-based tone issue detection — fallback when LLM unavailable.

    Scans each markdown line against TONE_* pattern groups (ordered by
    specificity) and returns up to 8 detected items with type, section,
    confidence, and suggestion hint. The first matching pattern wins per line.
    """
    results: list[dict[str, Any]] = []
    lines = markdown.splitlines()

    for line_idx, line in enumerate(lines):
        stripped = line.strip()
        # Only consider substantive lines with Chinese content
        if not stripped or len(stripped) < 6:
            continue
        if not re.search(r"[一-鿿]", stripped):
            continue

        # 1. Check pattern groups in priority order (first match wins)
        matched = False
        for tone_type, patterns in TONE_PATTERN_GROUPS:
            if any(p in stripped for p in patterns):
                results.append(
                    {
                        "sentence": stripped[:200],
                        "section": _infer_section_from_line(stripped, structured),
                        "toneType": tone_type,
                        "confidence": TONE_CONFIDENCE_MAP.get(tone_type, 0.70),
                        "suggestionHint": TONE_SUGGESTION_MAP.get(
                            tone_type,
                            "修正为更专业谦虚的表达。",
                        ),
                        "lineIndex": line_idx,
                    }
                )
                matched = True
                if len(results) >= 8:
                    break
                continue
        if matched:
            continue

    return results


def _tone_checks_from_dicts(items: list[dict]) -> list[ResumeToneCheck]:
    """Convert heuristic result dicts to ResumeToneCheck objects."""
    return [
        ResumeToneCheck(
            sentence=item["sentence"],
            section=item.get("section", "other"),
            toneType=item.get("toneType", "unprofessional_judgment"),
            confidence=item.get("confidence", 0.85),
            suggestionHint=item.get("suggestionHint", ""),
            lineIndex=item.get("lineIndex", 0),
        )
        for item in items
    ]


def _detect_tone_issues(
    engine: NarrativeEngine,
    markdown: str,
    structured: StructuredResume,
) -> list[ResumeToneCheck]:
    """Detect arrogant/boastful/unprofessional tone with LLM,
    falling back to heuristic patterns.

    Returns up to 8 ResumeToneCheck items identifying sentences that
    have problematic tone and would benefit from professional correction.
    """
    fallback_list = _detect_tone_heuristic(markdown, structured)

    rendered = engine.render(
        system_message=TONE_DETECT_SYSTEM_PROMPT,
        human_message=(
            f"请按 schema 输出 JSON 数组：\n"
            f'[{{"sentence":"","section":"","toneType":"","confidence":0.0,"suggestionHint":"","lineIndex":0}}]\n'
            f"目标岗位：{structured.headline}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n"
            f"简历 Markdown：\n{markdown}\n"
            "请逐条分析每条简历要点，标记你认为语气不当的表述。"
        ),
        fallback=lambda: json.dumps(fallback_list, ensure_ascii=False),
    )

    # Try parsing as JSON array first, then as JSON object with embedded list
    try:
        payload_list = json.loads(rendered)
        if isinstance(payload_list, list):
            pass
        elif isinstance(payload_list, dict):
            payload_list = (
                payload_list.get("items")
                or payload_list.get("results")
                or payload_list.get("tone_issues")
                or []
            )
            if not isinstance(payload_list, list):
                payload_list = []
        else:
            payload_list = []
    except (json.JSONDecodeError, TypeError):
        payload_list = []

    if not payload_list:
        return _tone_checks_from_dicts(fallback_list)

    results: list[ResumeToneCheck] = []
    for item in payload_list:
        if not isinstance(item, dict):
            continue
        sentence = str(item.get("sentence", "")).strip()
        if not sentence or len(sentence) < 4:
            continue
        results.append(
            ResumeToneCheck(
                sentence=sentence[:200],
                section=str(item.get("section", "other")),
                toneType=str(item.get("toneType", "unprofessional_judgment")),
                confidence=float(item.get("confidence", 0.5)),
                suggestionHint=str(item.get("suggestionHint", "")),
                lineIndex=int(item.get("lineIndex", 0)),
            )
        )

    return results[:8] if results else _tone_checks_from_dicts(fallback_list)
