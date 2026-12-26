import json
import re
import unicodedata

from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeModification,
    ResumeRequest,
    ResumeReviewItem,
    StructuredResume,
)
from ...target_role_normalize import normalize_role_terms
from ...tools import ResumeOutline
from .fact_checker import _extract_claims, _verify_claim
from .parser import _clean_item, _extract_json_object, _unique
from .patterns import (
    METRIC_PATTERN,
    SUMMARY_PROJECT_SIGNALS,
    SUMMARY_SECTION_SIGNALS,
    SUMMARY_SELF_TRAITS,
    _has_metric,
)


def _batch_rewrite_bullets(
    engine: NarrativeEngine,
    items: list[tuple[int, str]],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    edit_instructions: str | None = None,
    allow_creative: bool = False,
) -> dict[int, str]:
    """Rewrite multiple bullets in a single LLM call.

    Args:
        items: list of (index, raw_bullet_text) tuples.
        structured: parsed resume structure.
        jd: job description analysis.

    Returns:
        dict mapping original index to rewritten text.
        On LLM failure, falls back to per-item heuristics for ALL items.
    """
    if not items:
        return {}

    # Build fallback dict first
    fallback_dict: dict[int, str] = {idx: _clean_item(text) for idx, text in items}

    cleaned_items = [(idx, _clean_item(text)) for idx, text in items]
    # If none have meaningful content, return fallback immediately
    if not any(text for _, text in cleaned_items):
        return fallback_dict

    lines = []
    for idx, text in cleaned_items:
        display = text or items[idx][1]  # fallback to original if cleaned empty
        lines.append(f"{idx}. {display}")

    system_prompt = (
        "你是中文简历改写 Agent（适用于各行业与不同资历候选人）。输入是一组简历条目，请输出改写后的版本。"
        "要求：把原句的有效信息和用户补充自然融合成专业、具体、有成果导向的表述，不要把两者拆成无关条目。"
        "用户已明确授权 AI 合理创作：可以在项目职责、实现细节、技术方案与量化指标上合理补写具体细节"
        "（姓名、学校、公司等机构身份事实保持原文不变，不要使用“待补充”或“示例”占位符）。"
        "同时保留原句中仍然有效的事实与数字，不要为了写新内容而丢掉原句核心内容。语气客观专业，避免自夸。\n"
        "请严格输出 JSON 对象，不要输出解释：\n"
        '{"items":[{"index":0,"text":"改写后文本"},...]}'
        if allow_creative
        else (
            "你是中文简历改写 Agent（适用于各行业与不同资历候选人）。输入是一组简历条目，请输出改写后的版本。"
            "允许：同义改写、句式与结构重组、保留原意的专业表达优化，并将用户明确补充的事实自然融合进对应条目。"
            "禁止：在无用户补充依据时自行扩大职责范围或参与程度（如参与变负责、协助变主导），自行推断原文未提供的技术栈/工具/方法/业务环节"
            "，添加未经用户确认的数字/比例/排名/成果指标，"
            "改变原文否定或限定含义（如未上线写成上线、无数据写成已验证指标），以及添加原文没有的能力或收获总结。"
            "必须保留原文已有数字指标及其单位。语气客观专业，避免自夸或贬低他人的措辞。\n"
            "请严格输出 JSON 对象，不要输出解释：\n"
            '{"items":[{"index":0,"text":"改写后文本"},...]}'
        )
    )
    instruction_label = (
        "用户已授权的修改与创作要求（优先结合执行）："
        if allow_creative
        else "用户本轮修改要求与确认补充（优先融合执行，补充中的事实视为用户已确认）："
    )
    rendered = engine.render(
        system_message=system_prompt,
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD 关键词：{', '.join(jd.keywords[:12])}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n"
            + (f"{instruction_label}{edit_instructions}\n" if edit_instructions else "")
            + "待改写条目：\n"
            + "\n".join(lines)
        ),
        fallback=lambda: json.dumps(
            {"items": [{"index": idx, "text": fallback_dict[idx]} for idx, _ in items]},
            ensure_ascii=False,
        ),
    )

    payload = _extract_json_object(rendered)
    if not payload or "items" not in payload:
        return fallback_dict

    raw_list = payload["items"]
    if not isinstance(raw_list, list):
        return fallback_dict

    result: dict[int, str] = {}
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        text = entry.get("text")
        if idx is None or not isinstance(text, str):
            continue
        idx = int(idx)
        optimized = _sanitize_text(text)
        optimized = re.sub(r"^\s*(?:[-*•]\s*|\d+[.)、]\s*)", "", optimized).strip()
        if 4 <= len(optimized) <= 180:
            result[idx] = optimized
        elif idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    # Fill any missing indices from fallback
    for idx, _ in items:
        if idx not in result and idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    if engine.mode == "llm":
        result = _verify_bullet_rewrites(
            engine,
            items,
            result,
            fallback_dict,
            context_text=edit_instructions or "",
            allow_creative=allow_creative,
        )
    return result


def _verify_bullet_rewrites(
    engine: NarrativeEngine,
    items: list[tuple[int, str]],
    result: dict[int, str],
    fallback_dict: dict[int, str],
    *,
    context_text: str = "",
    allow_creative: bool = False,
) -> dict[int, str]:
    """Verify each candidate text against its source; unverified ones revert to source."""
    corpus = " ".join(filter(None, [" ".join(fallback_dict.values()), context_text]))
    changed = []
    verified_result = dict(result)
    for idx, raw in items:
        candidate = verified_result.get(idx, "")
        source = _sanitize_text(raw)
        base = fallback_dict[idx]
        if not candidate or candidate == base:
            continue
        if candidate.replace("工作", "") == base.replace("工作", ""):
            verified_result[idx] = base
            continue
        claims = [
            c for c in _extract_claims(candidate) if c["type"] in ("metric", "technology", "improvement")
        ]
        if not allow_creative and any(not _verify_claim(c, corpus) for c in claims):
            verified_result[idx] = fallback_dict[idx]
            continue
        changed.append({"index": idx, "source": source, "candidate": candidate})
    if not changed or allow_creative:
        return verified_result

    rendered = engine.render(
        system_message=(
            "你是简历声明核验员。逐对比较 source 原句与 candidate 改写，提取 candidate 中关于候选人的事实声明，"
            "对照 source（以及 context 同项目原文）判断是否成立："
            "verdict 只能是 supported（仅同义改写、句式重组或原文明确事实，无扩大职责、无新增技术/环节/指标、否定含义一致）、"
            "insufficient（存在原文无依据的新增职责、技术栈、工作环节、数字指标或能力总结）、contradicted（与原文事实或否定含义矛盾）。"
            "注意：context 中包含用户本人明确补充确认的事实时，其中的数字、技术或细节同样属于 supported 依据，不要仅因原句未提就判 insufficient。"
            "拿不准时宁可判 insufficient。只输出 JSON："
            '{"items":[{"index":0,"verdict":"supported"}]}'
        ),
        human_message=json.dumps({"context": corpus, "pairs": changed}, ensure_ascii=False),
        fallback=lambda: '{"items":[]}',
    )
    payload = _extract_json_object(rendered)
    verdicts: dict[int, str] = {}
    if payload and isinstance(payload.get("items"), list):
        for item in payload["items"]:
            if isinstance(item.get("index"), int):
                verdicts[int(item["index"])] = str(item.get("verdict") or "").strip().lower()
    if allow_creative:
        return verified_result
    for pair in changed:
        if verdicts.get(pair["index"]) != "supported":
            verified_result[pair["index"]] = fallback_dict[pair["index"]]
    return verified_result


def _sanitize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value or "")
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


def _append_modification(
    original: str,
    optimized: str,
    modifications: list[ResumeModification],
) -> None:
    if optimized == original or len(modifications) >= 8:
        return
    reason = "使用「动作动词 + 技术/职责 + 结果」的表达，弱化空泛表述。"
    if _has_metric(original):
        reason = "保留原文量化结果，并把动作和技术栈前置。"
    modifications.append(ResumeModification(original=original, optimized=optimized, reason=reason))


def _looks_like_personal_profile(summary: str) -> bool:
    if not summary:
        return False
    if len(summary) > 120:
        return False
    if any(token in summary for token in SUMMARY_SECTION_SIGNALS):
        return False
    return any(token in summary for token in SUMMARY_SELF_TRAITS)


def _looks_like_project_description(summary: str) -> bool:
    if not summary:
        return False
    if len(summary) > 120 or any(token in summary for token in SUMMARY_SECTION_SIGNALS):
        return True
    project_hits = sum(1 for token in SUMMARY_PROJECT_SIGNALS if token in summary)
    return project_hits >= 2 and not _looks_like_personal_profile(summary)


def _render_summary(
    engine: NarrativeEngine,
    request: ResumeRequest,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> str:
    summary = _sanitize_text(structured.summary)
    if summary and not _looks_like_project_description(summary):
        fallback = summary
    elif request.candidate.target_role:
        fallback = f"求职方向：{request.candidate.target_role}"
    else:
        fallback = ""
    rendered = engine.render(
        system_message=(
            "你是中文简历个人简介写作 Agent。只输出一段客观简短的个人简介，不要输出标题。"
            "只能使用原始摘要、真实技能和已提供经历中明确有依据的信息进行概括，"
            "不得自行添加学习能力、工程能力、协作能力、责任心等原文无支撑的能力或性格标签。"
            "不要编造年限、公司规模、业务规模或未出现的奖项；语气客观，信息不足时只写求职方向。"
        ),
        human_message=(
            f"目标岗位：{request.candidate.target_role}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n"
            f"原始摘要：{summary or '无'}\n"
            f"JD关键词（仅作方向参考，不是候选人已具备技能）：{', '.join(jd.keywords[:12]) or '无'}\n"
            + (
                f"本轮修改要求（不得突破原文事实边界）：{request.edit_instructions}\n"
                if request.edit_instructions
                else ""
            )
            + "只输出有原文依据的简介内容；若原文摘要为空且没有目标岗位，返回空字符串。"
        ),
        fallback=lambda: fallback,
    )
    optimized = normalize_role_terms(_sanitize_text(rendered))
    source_pool = f"{summary} {' '.join(structured.skills)} {request.candidate.target_role}"
    ungrounded_labels = (
        "学习能力",
        "工程能力",
        "工程实践",
        "协作能力",
        "抗压能力",
        "责任心强",
        "经验丰富",
        "扎实功底",
    )
    if any(label in optimized and label not in source_pool for label in ungrounded_labels):
        return fallback
    bare_summary = optimized.strip(" \"'“”‘’（）()")
    if bare_summary in ("", "无", "暂无", "暂无内容", "无内容", "待补充"):
        return fallback
    if (
        not optimized
        or "待补充" in optimized
        or _looks_like_project_description(optimized)
        or len(optimized) > 160
    ):
        return fallback
    return optimized


def _render_education_section(outline: ResumeOutline) -> list[str]:
    lines: list[str] = []
    for entry in outline.education:
        title = _sanitize_text(entry.title)
        date_range = _sanitize_text(entry.date_range)
        details = [_sanitize_text(detail) for detail in entry.details if _sanitize_text(detail)]
        if not title and not details:
            continue
        if title:
            lines.append(f"**{title}**")
        if date_range:
            lines.append(f"**{date_range}**")
        for detail in details:
            lines.append(f"- {detail}")
        lines.append("")
    return lines[:-1] if lines and lines[-1] == "" else lines


def _render_opt_internships(
    engine: NarrativeEngine,
    outline: ResumeOutline,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    edit_instructions: str | None = None,
    allow_creative: bool = False,
) -> tuple[list[str], list[ResumeReviewItem], list[ResumeModification]]:
    lines: list[str] = []
    modifications: list[ResumeModification] = []
    review_items: list[ResumeReviewItem] = []

    # Collect all bullets across entries with (entry_idx, bullet_idx) as key
    bullet_items: list[tuple[int, str]] = []  # (global_idx, text)
    bullet_position: list[tuple[int, int, int]] = []  # (global_idx, entry_idx, bullet_idx)
    global_idx = 0
    for ei, entry in enumerate(outline.internships):
        title = _sanitize_text(entry.title)
        date_range = _sanitize_text(entry.date_range)
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        if not title and not bullets:
            continue
        for bi, bullet in enumerate(bullets):
            bullet_items.append((global_idx, bullet))
            bullet_position.append((global_idx, ei, bi))
            global_idx += 1

    # Batch rewrite all bullets
    rewritten = (
        _batch_rewrite_bullets(
            engine, bullet_items, structured, jd, edit_instructions, allow_creative=allow_creative
        )
        if bullet_items
        else {}
    )

    # Rebuild lines using batch results
    bp_iter = iter(bullet_position) if bullet_position else iter([])
    for ei, entry in enumerate(outline.internships):
        title = _sanitize_text(entry.title)
        date_range = _sanitize_text(entry.date_range)
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        if not title and not bullets:
            continue
        if title:
            lines.append(f"**{title}**")
        if date_range:
            lines.append(f"**{date_range}**")
        for bi, bullet in enumerate(bullets):
            gi, _, _ = next(bp_iter)
            optimized = rewritten.get(gi, _clean_item(bullet))
            lines.append(f"- {optimized}")
            _append_modification(bullet, optimized, modifications)
        lines.append("")
    return (
        (lines[:-1] if lines and lines[-1] == "" else lines),
        review_items,
        modifications,
    )


def _modification_reason(original: str) -> str:
    if _has_metric(original):
        return "保留原文量化结果，并把动作和技术栈前置。"
    return "使用「动作动词 + 技术/职责 + 结果」的表达，弱化空泛表述。"


def _batch_project_descriptions(
    engine: NarrativeEngine,
    items: list[tuple[int, str, str]],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> dict[int, str]:
    """Generate descriptions for multiple projects in a single LLM call.

    Args:
        items: list of (index, project_name, original_description) tuples.
        structured: parsed resume structure.
        jd: job description analysis.

    Returns:
        dict mapping index to generated project description.
        On LLM failure, falls back to per-item heuristics.
    """
    if not items:
        return {}

    fallback_dict: dict[int, str] = {idx: _sanitize_text(desc) for idx, name, desc in items}

    lines = []
    for idx, name, desc in items:
        display_name = name or "项目经历"
        display_desc = desc or "无"
        lines.append(f"{idx}. 项目名称：{display_name} | 原描述：{display_desc}")

    rendered = engine.render(
        system_message=(
            "你是中文简历项目描述优化 Agent。只允许对原描述中已有的事实做同义改写、句式重组与客观润色。"
            "若原描述为空、过短或缺少实质信息，直接返回原描述原文，严禁为了凑句长或字数而新增项目背景、核心模块、实现功能、技术价值、项目目的或收获。"
            "禁止推断技术栈、业务规模、职责边界或成果指标。\n"
            "请严格输出 JSON 对象，不要输出解释：\n"
            '{"items":[{"index":0,"text":"40-90字中文描述"},...]}'
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            "待优化项目：\n" + "\n".join(lines)
        ),
        fallback=lambda: json.dumps(
            {"items": [{"index": idx, "text": fallback_dict[idx]} for idx, _, _ in items]},
            ensure_ascii=False,
        ),
    )

    payload = _extract_json_object(rendered)
    if not payload or "items" not in payload:
        return fallback_dict

    raw_list = payload["items"]
    if not isinstance(raw_list, list):
        return fallback_dict

    result: dict[int, str] = {}
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        text = entry.get("text")
        if idx is None or not isinstance(text, str):
            continue
        idx = int(idx)
        optimized = _sanitize_text(text)
        if 8 <= len(optimized) <= 140:
            result[idx] = optimized
        elif idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    for idx, _, _ in items:
        if idx not in result and idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    if engine.mode == "llm":
        extra_ctx = " ".join(f"{n} {d}" for _, n, d in items)
        verify_items = [(idx, desc or f"项目名称：{name}") for idx, name, desc in items]
        result = _verify_bullet_rewrites(engine, verify_items, result, fallback_dict, context_text=extra_ctx)
    return result


def _batch_skill_descriptions(
    engine: NarrativeEngine,
    items: list[tuple[int, str]],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> dict[int, str]:
    """Generate descriptions for multiple skills in a single LLM call.

    Args:
        items: list of (index, skill_name) tuples.
        structured: parsed resume structure.
        jd: job description analysis.

    Returns:
        dict mapping index to generated skill description.
        On LLM failure, falls back to per-item heuristics.
    """
    if not items:
        return {}

    fallback_dict: dict[int, str] = {idx: "" for idx, name in items}

    lines = []
    for idx, name in items:
        lines.append(f"{idx}. {name}")

    rendered = engine.render(
        system_message=(
            "你是技术简历技能描述 Agent。输入是一组技能名称，"
            "请为每条输出一句技能描述。"
            "仅根据对应经历描述实际用法，技能名本身不能证明实践经验，无证据返回空字符串。\n"
            "请严格输出 JSON 对象，不要输出解释：\n"
            '{"items":[{"index":0,"text":"15-45字中文描述"},...]}'
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"候选技能列表：{', '.join(structured.skills[:14])}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            f"经历：{json.dumps([*structured.projects, *structured.internships, *structured.experience], ensure_ascii=False)}\n"
            "待描述技能：\n" + "\n".join(lines)
        ),
        fallback=lambda: json.dumps(
            {"items": [{"index": idx, "text": fallback_dict[idx]} for idx, _ in items]},
            ensure_ascii=False,
        ),
    )

    payload = _extract_json_object(rendered)
    if not payload or "items" not in payload:
        return fallback_dict

    raw_list = payload["items"]
    if not isinstance(raw_list, list):
        return fallback_dict

    result: dict[int, str] = {}
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        text = entry.get("text")
        if idx is None or not isinstance(text, str):
            continue
        idx = int(idx)
        optimized = _sanitize_text(text)
        if 6 <= len(optimized) <= 80:
            result[idx] = optimized
        elif idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    for idx, _ in items:
        if idx not in result and idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    return result


def _render_opt_projects(
    engine: NarrativeEngine,
    outline: ResumeOutline,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    edit_instructions: str | None = None,
    allow_creative: bool = False,
) -> tuple[list[str], list[ResumeReviewItem], list[ResumeModification]]:
    lines: list[str] = []
    modifications: list[ResumeModification] = []
    review_items: list[ResumeReviewItem] = []

    # Collect project descriptions for batch call
    proj_items: list[tuple[int, str, str]] = []
    # Collect project bullets for batch call
    bullet_items: list[tuple[int, str]] = []
    bullet_position: list[tuple[int, int, int]] = []  # (bullet_global_idx, project_idx, bullet_idx)
    bullet_global_idx = 0

    for pi, entry in enumerate(outline.projects):
        project_name = _sanitize_text(entry.name) or "项目经历"
        if entry.description.strip():
            proj_items.append((pi, project_name, _sanitize_text(entry.description)))
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        for bi, bullet in enumerate(bullets):
            bullet_items.append((bullet_global_idx, bullet))
            bullet_position.append((bullet_global_idx, pi, bi))
            bullet_global_idx += 1

    # Batch calls
    project_descs = _batch_project_descriptions(engine, proj_items, structured, jd) if proj_items else {}
    rewritten = (
        _batch_rewrite_bullets(
            engine, bullet_items, structured, jd, edit_instructions, allow_creative=allow_creative
        )
        if bullet_items
        else {}
    )

    # Rebuild lines using batch results
    bp_idx = 0
    for pi, entry in enumerate(outline.projects):
        project_name = _sanitize_text(entry.name) or "项目经历"
        tech_stack = [_sanitize_text(skill) for skill in entry.tech_stack if _sanitize_text(skill)]
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        lines.append(f"### {project_name}")
        if tech_stack:
            lines.append(f"`{'、'.join(tech_stack)}`")
        lines.append("")
        if desc := project_descs.get(pi):
            lines.extend(["- **项目描述**：", f"  {desc}", ""])
        if bullets:
            lines.append("- **工作内容**：")
            for bi, bullet in enumerate(bullets):
                if bp_idx < len(bullet_position):
                    gi, _, _ = bullet_position[bp_idx]
                    optimized = rewritten.get(gi, _clean_item(bullet))
                    bp_idx += 1
                else:
                    optimized = _clean_item(bullet)
                lines.append(f"  - {optimized}")
                _append_modification(bullet, optimized, modifications)
        lines.append("")
    return (
        (lines[:-1] if lines and lines[-1] == "" else lines),
        review_items,
        modifications,
    )


def _render_skills_section(
    engine: NarrativeEngine,
    outline: ResumeOutline,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> list[str]:
    # Mentioning a technology alone is not evidence of proficiency.
    names = {s.name: s.description for s in outline.skills if s.name}
    if not names:
        names = dict.fromkeys(_unique(structured.skills)[:8], "")
    pending = [(i, name) for i, (name, desc) in enumerate(names.items()) if not desc]
    descriptions = _batch_skill_descriptions(engine, pending, structured, jd) if pending else {}
    lines = []
    for i, (name, desc) in enumerate(names.items()):
        detail = _sanitize_text(desc or descriptions.get(i, ""))
        lines.append(_skill_line(name, detail))
    return lines


def _skill_line(name: str, detail: str = "") -> str:
    return f"- **{name}**：{detail}" if detail else f"- {name}"
