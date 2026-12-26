import json
from typing import Any

from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeGapAnalysis,
    ResumeModification,
    ResumeVariant,
    StructuredResume,
)
from ...resume_phrases import expression_references_for_role
from .parser import _extract_json_object, _json_list, _unique
from .rewriter import _has_metric, _sanitize_text


def _quality_checks(
    gap: ResumeGapAnalysis,
    modifications: list[ResumeModification],
    review_checks: list[str],
) -> list[str]:
    checks = [
        "已使用标准 Markdown 标题和项目符号，避免复杂表格，便于 ATS 解析。",
        "请对照原始材料核实数字、项目归属与职责范围。",
    ]
    checks.extend(review_checks)
    if gap.weak_expressions:
        checks.append(f"发现 {len(gap.weak_expressions)} 条弱表达，已优先重写其中 {len(modifications)} 条。")
    if gap.missing:
        checks.append("存在 JD 缺失技能，建议只在具备真实经历时补充到项目或技能区。")
    return checks


def _quality_checks_with_llm(
    engine: NarrativeEngine,
    gap: ResumeGapAnalysis,
    modifications: list[ResumeModification],
    review_checks: list[str],
    optimized_resume: ResumeVariant,
) -> list[str]:
    fallback = _quality_checks(gap, modifications, review_checks)
    rendered = engine.render(
        system_message=(
            "你是中文简历质量复核 Agent。请严格输出 JSON，不要输出解释。"
            "检查 ATS 结构、真实性风险、弱表达、格式问题和下一步人工核对点。"
        ),
        human_message=(
            "请按 schema 输出：\n"
            '{"checks":[]}\n'
            f"匹配分析：{json.dumps(gap.model_dump(by_alias=True), ensure_ascii=False)}\n"
            f"修改说明：{json.dumps([item.model_dump() for item in modifications], ensure_ascii=False)}\n"
            f"规则校验：{'; '.join(review_checks)}\n"
            f"最终简历 Markdown：\n{optimized_resume.markdown}\n"
            "请输出 3-6 条中文质量检查结论。"
        ),
        fallback=lambda: json.dumps({"checks": fallback}, ensure_ascii=False),
    )
    payload = _extract_json_object(rendered)
    if not payload:
        return fallback
    checks = _unique(_json_list(payload.get("checks")))[:6]
    return checks or fallback


def _expression_references(target_role: str, structured: StructuredResume) -> list[str]:
    return expression_references_for_role(target_role, structured.skills)


def _default_suggestions(
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
    modifications: list[ResumeModification],
    structured: StructuredResume,
) -> list[str]:
    suggestions: list[str] = []
    if gap.missing:
        suggestions.append(f"仅在真实掌握时补充 JD 关键词：{', '.join(gap.missing[:4])}。")
    if gap.weak_expressions:
        suggestions.append("继续把「参与/协助/负责」类弱表达改成「动作动词 + 技术 + 结果」。")
    if not any(
        _has_metric(item)
        for item in [
            *structured.projects,
            *structured.experience,
            *structured.internships,
        ]
    ):
        suggestions.append("为 1-2 个核心项目补充可验证指标，例如响应时间、QPS、用户规模或缺陷下降比例。")
    if modifications:
        suggestions.append("投递前逐条核对修改内容，删除无法证明的结果表达。")
    if jd.keywords:
        suggestions.append(f"在项目描述中自然覆盖 ATS 高频词：{', '.join(jd.keywords[:4])}。")
    return _unique(suggestions)[:5] or ["简历结构已标准化，下一步建议补充更具体的量化结果和业务影响。"]


def _supplement_project_lines(user_supplements: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for item in user_supplements:
        if not isinstance(item, dict):
            continue
        supplement_type = str(item.get("type") or item.get("requestType") or "missing_project")
        if supplement_type != "missing_project":
            continue
        project_name = _sanitize_text(str(item.get("projectName") or item.get("name") or "补充项目"))
        tech_stack = _sanitize_text(str(item.get("techStack") or ""))
        responsibilities = _sanitize_text(
            str(item.get("responsibilities") or item.get("responsibility") or "")
        )
        results = _sanitize_text(str(item.get("results") or item.get("result") or ""))
        parts = [project_name]
        if tech_stack:
            parts.append(f"技术栈：{tech_stack}")
        if responsibilities:
            parts.append(f"职责：{responsibilities}")
        if results:
            parts.append(f"结果：{results}")
        line = "；".join(part for part in parts if part)
        if line:
            lines.append(line)
    return _unique(lines)


def _merge_user_supplements(
    structured: StructuredResume, user_supplements: list[dict[str, Any]]
) -> StructuredResume:
    supplement_projects = _supplement_project_lines(user_supplements)
    if not supplement_projects:
        return structured
    existing_projects = [
        item for item in structured.projects if item and item != "补充与你目标岗位最相关的项目成果。"
    ]
    return structured.model_copy(update={"projects": _unique([*existing_projects, *supplement_projects])})
