import json

from ...llm import NarrativeEngine
from ...models import JobDescriptionAnalysis, ResumeGapAnalysis, StructuredResume
from .parser import _extract_json_object, _json_list, _unique


def _ats_keywords(jd: JobDescriptionAnalysis, gap: ResumeGapAnalysis) -> list[str]:
    synonyms = {
        "Python": ["Python3"],
        "JavaScript": ["ES6"],
        "SQL": ["MySQL"],
        "Docker": ["容器化"],
        "Spring Boot": ["Spring"],
        "RESTful API": ["REST API"],
    }
    keywords = _unique([*gap.missing, *jd.required_skills, *jd.bonus_skills, *jd.keywords])
    expanded: list[str] = []
    for keyword in keywords:
        expanded.append(keyword)
        expanded.extend(synonyms.get(keyword, []))
    return _unique(expanded)[:12]


def _ats_keywords_with_llm(
    engine: NarrativeEngine,
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
    structured: StructuredResume,
) -> list[str]:
    fallback = _ats_keywords(jd, gap)
    rendered = engine.render(
        system_message=(
            "你是 ATS 关键词优化 Agent。请严格输出 JSON，不要输出解释。"
            "只选择适合在简历中自然出现的关键词，不要列无关热词。"
        ),
        human_message=(
            "请按 schema 输出：\n"
            '{"keywords":[]}\n'
            f"JD：{json.dumps(jd.model_dump(by_alias=True), ensure_ascii=False)}\n"
            f"匹配分析：{json.dumps(gap.model_dump(by_alias=True), ensure_ascii=False)}\n"
            f"候选技能：{', '.join(structured.skills[:14])}\n"
            "请输出 8-12 个中文或英文 ATS 关键词。"
        ),
        fallback=lambda: json.dumps({"keywords": fallback}, ensure_ascii=False),
    )
    payload = _extract_json_object(rendered)
    if not payload:
        return fallback
    keywords = _unique(_json_list(payload.get("keywords")))[:12]
    return keywords or fallback
