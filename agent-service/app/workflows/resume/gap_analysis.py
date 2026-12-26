import json
import re

from ...llm import NarrativeEngine
from ...models import JobDescriptionAnalysis, ResumeGapAnalysis, StructuredResume
from .parser import _clean_item, _extract_json_object, _json_int, _json_list, _unique
from .patterns import WEAK_PATTERNS
from .rewriter import _has_metric


def _job_description_analysis(job_context: dict | None, target_role: str) -> JobDescriptionAnalysis:
    if not job_context:
        return JobDescriptionAnalysis(
            requiredSkills=[],
            bonusSkills=[],
            keywords=_unique([target_role]),
            responsibilities=[],
        )

    required_skills = _unique(job_context.get("skills", []))
    tags = _unique(job_context.get("tags", []))
    description = job_context.get("description", "")
    responsibilities = _unique(
        [part for part in re.split(r"[。；;，,]", description) if len(part.strip()) > 6]
    )[:6]
    bonus_skills = [
        item for item in tags if item.lower() not in {skill.lower() for skill in required_skills}
    ][:5]
    keywords = _unique(
        [
            *required_skills,
            *bonus_skills,
            job_context.get("jobType", ""),
            job_context.get("title", ""),
            *responsibilities,
        ]
    )[:16]
    return JobDescriptionAnalysis(
        requiredSkills=required_skills,
        bonusSkills=bonus_skills,
        keywords=keywords,
        responsibilities=responsibilities,
    )


def _job_description_analysis_with_llm(
    engine: NarrativeEngine,
    job_context: dict | None,
    target_role: str,
) -> JobDescriptionAnalysis:
    fallback = _job_description_analysis(job_context, target_role)
    context_text = json.dumps(job_context or {"title": target_role, "description": ""}, ensure_ascii=False)
    rendered = engine.render(
        system_message=(
            "你是资深招聘 JD 分析 Agent。请严格输出 JSON，不要输出解释。"
            "从目标岗位和 JD 中提取硬性技能、加分技能、ATS 关键词和职责。"
            "不要编造 JD 中没有出现或无法从岗位合理推断的技能。"
        ),
        human_message=(
            "请按 schema 输出：\n"
            '{"requiredSkills":[],"bonusSkills":[],"keywords":[],"responsibilities":[]}\n'
            f"目标岗位：{target_role}\n"
            f"JD JSON：{context_text}"
        ),
        fallback=lambda: fallback.model_dump_json(by_alias=True),
    )
    payload = _extract_json_object(rendered)
    if not payload:
        return fallback
    parsed = JobDescriptionAnalysis(
        requiredSkills=_unique(_json_list(payload.get("requiredSkills")))[:12],
        bonusSkills=_unique(_json_list(payload.get("bonusSkills")))[:8],
        keywords=_unique(_json_list(payload.get("keywords")))[:16],
        responsibilities=_unique(_json_list(payload.get("responsibilities")))[:8],
    )
    return parsed if parsed.required_skills or parsed.keywords else fallback


def _contains_skill(text: str, skill: str) -> bool:
    return skill.lower() in text.lower()


def _gap_analysis(
    structured: StructuredResume, jd: JobDescriptionAnalysis, resume_text: str | None
) -> ResumeGapAnalysis:
    corpus = " ".join(
        [
            resume_text or "",
            structured.summary,
            " ".join(structured.skills),
            " ".join(structured.projects),
            " ".join(structured.experience),
            " ".join(structured.internships),
        ]
    )
    matched = [skill for skill in jd.required_skills if _contains_skill(corpus, skill)]
    missing = [skill for skill in jd.required_skills if skill not in matched]
    if not jd.required_skills:
        matched = structured.skills[:5]
        missing = []

    weak_expressions: list[str] = []
    for item in _unique([*structured.projects, *structured.experience, *structured.internships]):
        cleaned = _clean_item(item)
        if any(pattern in cleaned for pattern in WEAK_PATTERNS) and not _has_metric(cleaned):
            weak_expressions.append(cleaned)
        if len(weak_expressions) == 5:
            break

    if jd.required_skills:
        score = 45 + round(45 * (len(matched) / max(1, len(jd.required_skills))))
    else:
        score = 68
    if _has_metric(corpus):
        score += 5
    if weak_expressions:
        score -= min(10, len(weak_expressions) * 2)
    return ResumeGapAnalysis(
        matched=_unique(matched),
        missing=_unique(missing),
        weakExpressions=weak_expressions,
        score=max(35, min(score, 95)),
    )


def _gap_analysis_with_llm(
    engine: NarrativeEngine,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    resume_text: str | None,
) -> ResumeGapAnalysis:
    fallback = _gap_analysis(structured, jd, resume_text)
    rendered = engine.render(
        system_message=(
            "你是简历与 JD 匹配分析 Agent。请严格输出 JSON，不要输出解释。"
            "只基于候选人简历和 JD 做匹配，不要替候选人补充未体现的经历。"
        ),
        human_message=(
            "请按 schema 输出：\n"
            '{"matched":[],"missing":[],"weakExpressions":[],"score":0}\n'
            f"JD：{json.dumps(jd.model_dump(by_alias=True), ensure_ascii=False)}\n"
            f"结构化简历：{json.dumps(structured.model_dump(), ensure_ascii=False)}\n"
            f"原始简历文本：{resume_text or ''}\n"
            "score 为 0-100 的整数，weakExpressions 选择最需要优化的原句。"
        ),
        fallback=lambda: fallback.model_dump_json(by_alias=True),
    )
    payload = _extract_json_object(rendered)
    if not payload:
        return fallback
    return ResumeGapAnalysis(
        matched=_unique(_json_list(payload.get("matched")))[:12],
        missing=_unique(_json_list(payload.get("missing")))[:12],
        weakExpressions=_unique(_json_list(payload.get("weakExpressions")))[:6],
        score=max(35, min(_json_int(payload.get("score"), fallback.score), 95)),
    )
