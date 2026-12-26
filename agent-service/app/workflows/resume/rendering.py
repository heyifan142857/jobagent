import re
import unicodedata

from ...db import ContextThreadPoolExecutor
from ...domain_tools.resume import ProjectEntry
from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeGapAnalysis,
    ResumeModification,
    ResumeRequest,
    ResumeReviewItem,
    ResumeVariant,
    StructuredResume,
)
from ...target_role_normalize import normalize_resume_heading, normalize_resume_title
from ...tools import ResumeOutline
from .parser import _unique
from .rewriter import (
    _render_education_section,
    _render_opt_internships,
    _render_opt_projects,
    _render_skills_section,
    _render_summary,
    _sanitize_text,
    _skill_line,
)


def _allowed_bold_line(line: str) -> bool:
    stripped = line.strip()
    return bool(re.fullmatch(r"\*\*[^*]+\*\*", stripped)) or bool(
        re.fullmatch(r"- \*\*[^*]+\*\*：.*", stripped)
    )


def _resume_header(
    outline: ResumeOutline,
    structured: StructuredResume,
    request: ResumeRequest,
) -> tuple[str, list[str]]:
    raw_title = (
        outline.title or structured.headline or f"{request.candidate.name} - {request.candidate.target_role}"
    )
    title = normalize_resume_title(_sanitize_text(raw_title))
    clean_check = title.strip(" -—–")
    if clean_check in ("", "同学") and "同学" not in (request.resume_text or ""):
        title = f"{request.candidate.target_role}简历" if request.candidate.target_role else "个人简历"
    sections = [f"# {title}"]
    # Contact lines belong in the header, not in the professional summary.
    for raw in (request.resume_text or "").splitlines()[:10]:
        if raw.startswith("## "):
            break
        if re.match(r"^(?:手机|电话|邮箱|微信|QQ|Email)\s*[：:]", raw.strip(), re.I):
            sections.append(raw.strip())
    if outline.gender:
        sections.extend(["", f"性别：{_sanitize_text(outline.gender)}"])
    if outline.birth_date:
        sections.extend(["", f"出生年月：{_sanitize_text(outline.birth_date)}"])
    if outline.homepage:
        sections.extend(["", f"个人主页：{_sanitize_text(outline.homepage)}"])

    return title, sections


def _build_base_resume(
    outline: ResumeOutline,
    structured: StructuredResume,
    request: ResumeRequest,
) -> ResumeVariant:
    """Render base resume — only clean formatting, no JD customization."""
    title, sections = _resume_header(outline, structured, request)

    summary = _sanitize_text(structured.summary)
    if summary:
        sections.extend(["", "## 个人简介", "", summary])

    edu = _render_base_education(outline)
    if edu:
        sections.extend(["", "## 教育背景", *edu])

    internships = _render_base_internships(outline)
    if internships:
        sections.extend(["", "## 实习经验", *internships])

    projects = _render_base_projects(outline)
    if projects:
        sections.extend(["", "## 项目", *projects])

    skills = _render_base_skills(outline, structured)
    if skills:
        sections.extend(["", "## 技能", *skills])

    markdown = "\n".join(sections).strip()
    reviewed, _ = _final_review(markdown)
    return ResumeVariant(title=title, markdown=reviewed)


def _render_base_education(outline: ResumeOutline) -> list[str]:
    lines: list[str] = []
    for entry in outline.education:
        title = _sanitize_text(entry.title)
        date_range = _sanitize_text(entry.date_range)
        details = [_sanitize_text(d) for d in entry.details if _sanitize_text(d)]
        if not title and not details:
            continue
        if title:
            lines.append(f"**{title}**")
        if date_range:
            lines.append(f"**{date_range}**")
        for detail in details:
            lines.append(f"- {detail}")
    return lines


def _render_base_internships(outline: ResumeOutline) -> list[str]:
    lines: list[str] = []
    for entry in outline.internships:
        title = _sanitize_text(entry.title)
        date_range = _sanitize_text(entry.date_range)
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        if not title and not bullets:
            continue
        if title:
            lines.append(f"**{title}**")
        if date_range:
            lines.append(f"**{date_range}**")
        for bullet in bullets:
            lines.append(f"- {bullet}")
    return lines


def _render_base_projects(outline: ResumeOutline) -> list[str]:
    lines: list[str] = []
    for entry in outline.projects:
        name = _sanitize_text(entry.name) or "项目经历"
        tech_stack = [_sanitize_text(s) for s in entry.tech_stack if _sanitize_text(s)]
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        lines.append(f"### {name}")
        if tech_stack:
            lines.append(f"`{'、'.join(tech_stack)}`")
        if bullets:
            for bullet in bullets:
                lines.append(f"- {bullet}")
    return lines


def _render_base_skills(outline: ResumeOutline, structured: StructuredResume) -> list[str]:
    if outline.skills:
        return [
            _skill_line(_sanitize_text(s.name), _sanitize_text(s.description))
            for s in outline.skills
            if s.name
        ]
    return [_skill_line(name) for name in _unique(structured.skills)[:8]]


def _merge_fragment_project_names(outline: ResumeOutline, resume_text: str) -> ResumeOutline:
    """Merge verb/status fragments misidentified as project titles into their parent project."""

    def is_fragment(name: str) -> bool:
        n = (name or "").strip()
        if not n:
            return True
        if re.search(r"(?:只在|仅在|本地运行|无性能数据|暂无|待补充)", n):
            return True
        return bool(
            re.match(r"^(?:我|本人)?(?:负责|参与|协助|主导)[^，。；、]{1,12}$", n)
            and not re.search(r"(?:系统|平台|项目|工具|网站|服务|应用)$", n)
        )

    if not any(is_fragment(p.name or "") for p in outline.projects):
        return outline

    merged: list[ProjectEntry] = []
    for entry in outline.projects:
        if is_fragment(entry.name or ""):
            lines = ([entry.description] if entry.description.strip() else []) + list(entry.bullets)
            extra_name = (entry.name or "").strip()
            if (
                extra_name
                and re.match(r"^(?:我|本人)?(?:负责|参与|协助)", extra_name)
                and extra_name not in lines
            ):
                lines.insert(0, extra_name)
            if not merged:
                fallback_name = "项目经历"
                m = re.search(
                    r"(?:学生项目|项目经历|项目名称|项目)\s*[:：]\s*([^。；\n，,]{2,24})",
                    resume_text,
                )
                if m:
                    fallback_name = m.group(1).strip()
                merged.append(ProjectEntry(name=fallback_name, bullets=[]))
            prev = merged[-1]
            for line in lines:
                cleaned = _sanitize_text(line)
                if cleaned and cleaned not in prev.bullets and cleaned != prev.name:
                    prev.bullets.append(cleaned)
            for tech in entry.tech_stack:
                if tech not in prev.tech_stack:
                    prev.tech_stack.append(tech)
        else:
            from copy import deepcopy

            merged.append(deepcopy(entry))
    from dataclasses import replace

    return replace(outline, projects=merged)


def _build_targeted_resume(
    engine: NarrativeEngine,
    outline: ResumeOutline,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
    request: ResumeRequest,
) -> ResumeVariant:
    """Render targeted resume — JD-based ordering, matched items first."""
    title, sections = _resume_header(outline, structured, request)

    summary = _sanitize_text(structured.summary)
    if summary:
        sections.extend(["", "## 个人简介", "", summary])

    edu = _render_education_section(outline)
    if edu:
        sections.extend(["", "## 教育背景", *edu])

    internships = _render_targeted_internships(outline, jd)
    if internships:
        sections.extend(["", "## 实习经验", *internships])

    projects = _render_targeted_projects(outline, jd)
    if projects:
        sections.extend(["", "## 项目", *projects])

    skills = _render_targeted_skills(outline, structured, jd, gap)
    if skills:
        sections.extend(["", "## 技能", *skills])

    markdown = "\n".join(sections).strip()
    reviewed, _ = _final_review(markdown)
    return ResumeVariant(title=title, markdown=reviewed)


def _render_targeted_internships(outline: ResumeOutline, jd: JobDescriptionAnalysis) -> list[str]:
    lines: list[str] = []
    for entry in outline.internships:
        title = _sanitize_text(entry.title)
        date_range = _sanitize_text(entry.date_range)
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        if not title and not bullets:
            continue
        if title:
            lines.append(f"**{title}**")
        if date_range:
            lines.append(f"**{date_range}**")
        # Order bullets: those mentioning JD keywords first
        if jd.required_skills:
            matched = [b for b in bullets if any(s.lower() in b.lower() for s in jd.required_skills)]
            others = [b for b in bullets if b not in matched]
            ordered = matched + others
        else:
            ordered = bullets
        for bullet in ordered:
            lines.append(f"- {bullet}")
    return lines


def _render_targeted_projects(outline: ResumeOutline, jd: JobDescriptionAnalysis) -> list[str]:
    lines: list[str] = []
    # Order projects: those with JD keyword mentions first
    projects = list(outline.projects)
    if jd.required_skills:
        projects.sort(
            key=lambda p: sum(
                1
                for s in jd.required_skills
                if s.lower()
                in (
                    _sanitize_text(p.name)
                    + " ".join(_sanitize_text(t) for t in p.tech_stack)
                    + (_sanitize_text(p.description) or "")
                ).lower()
            ),
            reverse=True,
        )
    for entry in projects:
        name = _sanitize_text(entry.name) or "项目经历"
        tech_stack = [_sanitize_text(s) for s in entry.tech_stack if _sanitize_text(s)]
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        lines.append(f"### {name}")
        if tech_stack:
            lines.append(f"`{'、'.join(tech_stack)}`")
        if bullets:
            for bullet in bullets:
                lines.append(f"- {bullet}")
    return lines


def _render_targeted_skills(
    outline: ResumeOutline,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
) -> list[str]:
    matched_skills = {s.lower() for s in gap.matched}
    all_skills: list[tuple[str, str, bool]] = []
    if outline.skills:
        for s in outline.skills:
            name = _sanitize_text(s.name)
            if not name:
                continue
            desc = _sanitize_text(s.description)
            all_skills.append((name, desc, name.lower() in matched_skills))
    else:
        for s in _unique(structured.skills)[:8]:
            all_skills.append((s, "", s.lower() in matched_skills))
    # Matched first
    all_skills.sort(key=lambda x: (not x[2], x[0]))
    return [_skill_line(name, desc) for name, desc, _ in all_skills]


def _final_review(markdown: str) -> tuple[str, list[str]]:
    reviewed = unicodedata.normalize("NFC", markdown)
    checks: list[str] = []
    if reviewed != markdown:
        checks.append("已修正兼容字符与异常符号，避免出现[项⽬]这类字形问题。")

    reviewed = normalize_resume_heading(reviewed)
    deduped_punctuation = re.sub(r"([：:；;，,。])\1+", r"\1", reviewed)
    if deduped_punctuation != reviewed:
        checks.append("已修正重复标点。")
        reviewed = deduped_punctuation

    lines: list[str] = []
    removed_bold = 0
    for line in reviewed.splitlines():
        if "**" in line and not _allowed_bold_line(line):
            line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
            removed_bold += 1
        lines.append(line.rstrip())
    if removed_bold:
        checks.append(f"检测到 {removed_bold} 处非模板加粗，已自动移除。")

    reviewed = "\n".join(lines)
    reviewed = re.sub(r"\n{3,}", "\n\n", reviewed).strip()

    if re.search(r"\b(?:xxx|xxxx|20xx)\b", reviewed, re.IGNORECASE):
        checks.append("检测到占位符（如 xxx/20xx），投递前请替换为真实信息。")
    if not checks:
        checks.append("未发现明显的异常符号、占位符或越界加粗。")
    return reviewed, checks


def _polish_markdown_with_llm(
    engine: NarrativeEngine,
    markdown: str,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    edit_instructions: str | None = None,
    allow_creative: bool = False,
) -> str:
    polish_system = (
        "你是中文简历终稿润色 Agent。只输出完整 Markdown 简历，不要输出解释。"
        "保持清晰的 Markdown 标题结构与客观专业语气。用户已授权合理创作并要求融合其补充："
        "请保留并顺句融合用户补充及已授权的合理创作内容（实现细节、技术指标等），使全篇自然连贯，"
        "不要把这些补充和创作内容回退成原句或删去；姓名、学校、公司等身份事实保持原文不变。"
        if allow_creative
        else (
            "你是中文简历终稿润色 Agent（适用于各行业候选人）。只输出完整 Markdown 简历，不要输出解释。"
            "保持清晰的 Markdown 标题结构与客观专业语气；若用户有明确修改要求（精简、删除、调序、突出某经历），在不改变事实边界的前提下执行。"
            "除用户明确确认的补充内容外，只允许同义改写与结构、顺序调整；不要自行扩大职责范围、推断未提供的技术栈/工作环节、"
            "新增未经确认的数字指标/公司/学历/奖项/经历、把未确认建议写成已完成事实、或删改原文的否定与限定词。"
        )
    )
    rendered = engine.render(
        system_message=polish_system,
        human_message=(
            f"目标岗位与候选标题：{structured.headline}\n"
            f"JD关键词：{', '.join(jd.keywords[:12])}\n"
            + (
                f"用户本轮修改要求与补充（优先结合执行）：\n{edit_instructions}\n"
                if edit_instructions
                else ""
            )
            + f"待润色 Markdown：\n{markdown}"
        ),
        fallback=lambda: markdown,
    )
    polished = rendered.strip()
    if polished.splitlines()[:1] != markdown.splitlines()[:1] or any(
        section in markdown and section not in polished for section in ("## 个人简介", "## 技能")
    ):
        return markdown
    return polished


def _child_engine() -> NarrativeEngine:
    """Create a fresh NarrativeEngine for use in a parallel subtask.

    Each parallel task gets its own engine so that _consecutive_failures
    counts are isolated — a transient failure in one section does not
    degrade the engine used by another section.
    """
    return NarrativeEngine()


def _build_optimized_resume(
    engine: NarrativeEngine,
    request: ResumeRequest,
    structured: StructuredResume,
    outline: ResumeOutline,
    jd: JobDescriptionAnalysis,
) -> tuple[ResumeVariant, list[ResumeModification], list[ResumeReviewItem]]:
    result = _build_optimized_resume_with_sections(engine, request, structured, outline, jd)
    return (result[0], result[1], result[2])


def _build_optimized_resume_with_sections(
    engine: NarrativeEngine,
    request: ResumeRequest,
    structured: StructuredResume,
    outline: ResumeOutline,
    jd: JobDescriptionAnalysis,
) -> tuple[ResumeVariant, list[ResumeModification], list[ResumeReviewItem], list[str]]:
    modifications: list[ResumeModification] = []
    review_items: list[ResumeReviewItem] = []
    title, sections = _resume_header(outline, structured, request)

    # ── Parallel block: render summary, internships, projects, skills ──
    # Education is heuristic-only (no LLM), run inline.
    with ContextThreadPoolExecutor(max_workers=4) as pool:
        f_summary = pool.submit(_render_summary, _child_engine(), request, structured, jd)
        f_internships = pool.submit(
            _render_opt_internships,
            _child_engine(),
            outline,
            structured,
            jd,
            request.edit_instructions,
            request.allow_creative,
        )
        f_projects = pool.submit(
            _render_opt_projects,
            _child_engine(),
            outline,
            structured,
            jd,
            request.edit_instructions,
            request.allow_creative,
        )
        f_skills = pool.submit(_render_skills_section, _child_engine(), outline, structured, jd)

    summary = f_summary.result()
    intern_lines, int_reviews, intern_mods = f_internships.result()
    proj_lines, proj_reviews, proj_mods = f_projects.result()
    skill_lines = f_skills.result()

    modifications.extend(intern_mods)
    modifications.extend(proj_mods)
    review_items.extend(int_reviews)
    review_items.extend(proj_reviews)

    # ── Assemble sections in order (fast string ops, no LLM) ──
    if summary:
        sections.extend(["", "## 个人简介", "", summary])

    education = _render_education_section(outline)
    if education:
        sections.extend(["", "## 教育背景", *education])

    if intern_lines:
        sections.extend(["", "## 实习经验", *intern_lines])

    if proj_lines:
        sections.extend(["", "## 项目", *proj_lines])

    if skill_lines:
        sections.extend(["", "## 技能", *skill_lines])

    # ── Polish (sequential — needs the full draft markdown) ──
    draft_markdown = "\n".join(sections).strip()
    polished_markdown = _polish_markdown_with_llm(
        engine, draft_markdown, structured, jd, request.edit_instructions, allow_creative=request.allow_creative
    )
    reviewed_markdown, _ = _final_review(polished_markdown)
    return (
        ResumeVariant(title=title, markdown=reviewed_markdown),
        modifications,
        review_items,
        sections,
    )
