import re
from typing import Any

from ...models import (
    JobDescriptionAnalysis,
    ResumeGapAnalysis,
    ResumeScoreBreakdown,
    StructuredResume,
)
from .rewriter import _has_metric


def _score_breakdown(
    gap: ResumeGapAnalysis,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    resume_text: str | None,
) -> ResumeScoreBreakdown:
    """Generate structured score breakdown with per-skill evidence."""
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
    skill_details: list[dict[str, Any]] = []
    for skill in jd.required_skills:
        pattern = re.escape(skill).replace(r"\ ", r"\s*")
        in_corpus = bool(re.search(rf"(?<![a-zA-Z0-9]){pattern}(?![a-zA-Z0-9])", corpus, re.I))
        sentences = []
        match_method = "none"
        if in_corpus:
            for section_text in [
                structured.summary,
                *structured.projects,
                *structured.experience,
                *structured.internships,
            ]:
                if skill.lower() in section_text.lower():
                    sentences.append(section_text[:80])
                    if len(sentences) >= 2:
                        break
            match_method = "exact_skill"
        skill_details.append(
            {
                "skill": skill,
                "status": "matched" if in_corpus else "missing",
                "evidenceSentences": sentences,
                "matchMethod": match_method if in_corpus else "none",
                "reason": "技能关键词命中" if in_corpus else "简历中未发现该技能关键词",
            }
        )
    # Project context-based matching
    for skill in jd.bonus_skills:
        if skill.lower() in corpus.lower() and skill.lower() not in {
            s["skill"].lower() for s in skill_details
        }:
            project_matches = [p for p in structured.projects if skill.lower() in p.lower()]
            skill_details.append(
                {
                    "skill": skill,
                    "status": "matched",
                    "evidenceSentences": project_matches[:2],
                    "matchMethod": "project_context",
                    "reason": "在项目经历中发现该技能",
                }
            )

    score_coverage = (
        45 + round(45 * (len(gap.matched) / max(1, len(jd.required_skills)))) if jd.required_skills else 60
    )
    has_metric_corpus = _has_metric(corpus)
    score_breakdown_dict = {
        "skillCoverage": score_coverage,
        "projectRelevance": 15
        if structured.projects and structured.projects[0] != "补充与你目标岗位最相关的项目成果。"
        else 5,
        "quantifiedResults": 10 if has_metric_corpus else 0,
        "weakExpressions": max(-10, -len(gap.weak_expressions) * 2),
        "structureCompleteness": 10,
    }
    return ResumeScoreBreakdown(
        skillDetails=skill_details,
        scoreBreakdown=score_breakdown_dict,
    )


_QUESTION_COPY: dict[str, dict[str, str]] = {
    "projectName": {
        "question": "你最想写进简历的相关项目叫什么？",
        "hint": "先有一个真实项目名就够了，后面的问题都可以补充或跳过。",
        "placeholder": "例如：校园二手交易平台、订单中心重构……",
    },
    "techStack": {
        "question": "这个项目里，你实际用过哪些技术？分别解决了什么问题？",
        "hint": "只写你亲手用过、面试时能展开讲的技术。",
        "placeholder": "例如：用 Redis 缓存商品详情，用 MySQL 存订单数据……",
    },
    "responsibilities": {
        "question": "在这个项目里，哪一块是你亲手做的？具体做了什么？",
        "hint": "把「参与、协助、负责」换成具体动作和你负责的模块。",
        "placeholder": "例如：我独立负责库存扣减和订单超时关闭模块……",
    },
    "results": {
        "question": "这件事最后做成了什么？有真实的数据或结果吗？",
        "hint": "可以写上线效果、响应时间、吞吐量、使用人数或覆盖范围；没有精确数据也没关系。",
        "placeholder": "填写可核实的交付结果或前后变化，没有可靠数据可跳过。",
    },
}
