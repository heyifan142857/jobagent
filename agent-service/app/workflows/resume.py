import difflib
import logging
import hashlib
import json
import re
import time
import uuid
import unicodedata
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from ..data_store import get_data_store
from ..domain_tools.resume import ProjectEntry, _split_tech_tokens
from ..llm import NarrativeEngine
from ..models import (
    JobDescriptionAnalysis,
    ResumeClarification,
    ResumeEnrichment,
    ResumeFactCheck,
    ResumeGapAnalysis,
    ResumeModification,
    ResumeRequest,
    ResumeResponse,
    ResumeReviewDecision,
    ResumeReviewItem,
    ResumeScoreBreakdown,
    ResumeToneCheck,
    ResumeToneCorrection,
    ResumeTypoCheck,
    ResumeUserInputRequest,
    ResumeVagueCheck,
    ResumeVariant,
    StructuredResume,
    TraceStep,
)
from ..resume_phrases import (
    PROJECT_ACTION_PATTERNS,
    PROJECT_RESULT_PATTERNS,
    expression_references_for_role,
    summary_phrases_for_role,
)
from ..tools import PARSE_RESUME_TOOL, ResumeOutline, build_resume_outline, search_external_jobs
from ..workflow_tool_audit import invoke_tool_logged

logger = logging.getLogger(__name__)

WEAK_PATTERNS = ("参与", "协助", "负责相关", "了解", "熟悉", "做过", "完成过")

# ── Vague / generic content detection patterns ──
VAGUE_VERB_PATTERNS = (
    "参与", "协助", "负责", "完成", "做过", "进行", "配合",
    "帮忙", "帮忙完成", "协同", "配合完成",
)
VAGUE_NO_METRIC_PATTERNS = (
    "提高了系统稳定性", "优化了代码质量", "改进了用户体验",
    "提升了性能", "降低了成本", "加快了速度", "减少了错误",
    "提高了效率", "增强了安全性", "改善了可维护性",
)
VAGUE_CLICHE_PATTERNS = (
    "工作认真负责", "学习能力强", "团队合作精神", "积极主动",
    "吃苦耐劳", "良好的沟通能力", "责任心强", "抗压能力强",
    "善于学习", "热爱技术", "追求卓越", "团队协作能力",
    "认真踏实", "勤奋好学", "有较强的", "具备良好的",
)
VAGUE_SKILL_PATTERNS = re.compile(r"(了解|熟悉|掌握|知道|接触过)\s+[A-Za-z+#.\d一-鿿]+")
VAGUE_MISSING_SPECIFICS = (
    "获得过奖学金", "参加过比赛", "发表过论文", "担任过",
    "被评为", "获得奖项", "参加了社团", "加入了实验室",
    "参加过一些", "做过一些", "完成了一些",
)
VAGUE_GENERIC_PROJECT = (
    "完成了CRUD功能", "参与了项目开发", "负责日常维护",
    "编写了接口", "完成了前端页面", "参与了需求分析",
    "负责测试", "参与了代码审查", "按时完成了分配的开发任务",
    "保证了项目的正常推进", "负责后端部分接口的开发",
)
ACTION_VERBS = ("设计并实现", "重构并优化", "构建", "落地", "拆解并交付", "排查并修复")
METRIC_PATTERN = re.compile(r"(?:提升|降低|减少|缩短|提高|达到|从|至|到)?[^。；;\n]{0,16}(?:\d+(?:\.\d+)?%|\d+\s*(?:ms|s|秒|QPS|万|个|台|次))[^。；;\n]{0,18}", re.IGNORECASE)
SUMMARY_SELF_TRAITS = ("动手能力", "热情", "学习能力", "文献学习", "代码习惯", "协作", "沟通", "责任感", "计算机基础", "算法")
SUMMARY_PROJECT_SIGNALS = ("负责", "参与", "开发", "实现", "设计", "优化", "重构", "搭建", "上线", "项目", "系统")
SUMMARY_SECTION_SIGNALS = ("教育背景", "实习经验", "项目", "技能", "个人主页", "GPA", "奖学金")

# ── Arrogant / boastful / unprofessional tone detection patterns ──
# Each tuple is ordered by specificity/highest-confidence first.
# The heuristic scanner tries a single line against ALL pattern groups
# and picks the first match (most specific wins).

TONE_ARROGANT_COMPARISON = (
    "远超", "吊打", "碾压", "完爆", "秒杀",
    "水平远超", "我实际水平",
)
TONE_INFORMAL_FILLER = (
    "说白了", "其实就是", "你懂的", "懂的都懂",
    "本质上就是", "因为还没推广",
    "刚学的", "上个月才", "刚上手",
    "临时学", "现学",
)
TONE_UNPROFESSIONAL_JUDGMENT = (
    "烂代码", "垃圾代码", "受不了",
    "代码太强", "不便公开",
    "太拉了", "看不下去",
)
TONE_DEFENSIVE = (
    "不是技术的问题", "只是数据问题", "模型架构没问题",
    "虽然最终没通过", "但不是",
    "被下线了。但这", "虽然不是",
)
TONE_ENTITLED = (
    "大材小用", "不被重视", "怀才不遇",
    "屈才", "浪费人才",
)
TONE_SELF_AGGRANDIZEMENT = (
    "看过我 GitHub", "看过我",
    "都知道", "公认的",
    "在我面前", "不服来辩",
)


def _target_job_context(target_job_id: str | None) -> dict | None:
    if not target_job_id:
        return None
    if str(target_job_id).startswith("sha256:"):
        from ..tools import get_job_detail

        try:
            detail = get_job_detail(canonical_job_id=str(target_job_id))
            return {k: v for k, v in detail.items() if k != "jobRef"}
        except ValueError:
            return None
    for job in get_data_store().load_jobs():
        if job.id == target_job_id:
            return job.model_dump(by_alias=True)
    return None


def _effective_job_context_for_resume(
    job_context: dict | None,
    job_snapshot: dict[str, Any] | None,
    target_role: str,
) -> dict | None:
    """Merge JobSnapshot JD text / skills into posting dict for JD parsing."""
    base: dict[str, Any]
    if job_context:
        base = dict(job_context)
    else:
        base = {
            "title": target_role,
            "company": "",
            "city": "",
            "jobType": "",
            "skills": [],
            "educationRequirement": "",
            "description": "",
            "tags": [],
            "id": "",
        }
    if not job_snapshot:
        return base if job_context or base.get("description") else None

    jd_text = str(job_snapshot.get("summaryOrJD") or "").strip()
    if jd_text:
        prev = str(base.get("description") or "").strip()
        base["description"] = (jd_text + "\n\n" + prev).strip() if prev else jd_text
    snap_skills = job_snapshot.get("skills") or []
    if snap_skills:
        base["skills"] = _unique([*(base.get("skills") or []), *[str(s) for s in snap_skills]])
    ref = job_snapshot.get("jobRef") or {}
    if ref.get("title"):
        base["title"] = str(ref["title"])
    if ref.get("company"):
        base["company"] = str(ref["company"])
    return base


def _job_snapshot_from_external_job(job: dict[str, Any]) -> dict[str, Any]:
    ref = job.get("jobRef") or {}
    return {
        "title": job.get("title") or (ref.get("title") if isinstance(ref, dict) else "") or "",
        "company": job.get("company") or (ref.get("company") if isinstance(ref, dict) else "") or "",
        "summaryOrJD": job.get("description") or job.get("summary") or "",
        "skills": job.get("skills") or [],
        "jobRef": ref if isinstance(ref, dict) else {},
        "source": "external_auto",
    }


def _auto_external_job_snapshot(structured: StructuredResume, request: ResumeRequest) -> tuple[dict[str, Any] | None, list[str]]:
    """Fetch the top external JD when resume optimization has no explicit job context."""
    if request.job_snapshot or request.target_job_id:
        return None, []
    target_company = (request.target_company or "").strip()
    target_role = (request.candidate.target_role or structured.headline or "").strip()
    query = target_company or target_role
    if not query:
        return None, []
    preferred_skills = _unique([*request.candidate.skills, *structured.skills])[:8]
    try:
        result = search_external_jobs(query=query, preferred_skills=preferred_skills, limit=8 if target_company else 1)
    except Exception as exc:
        logger.warning("workflow.resume.external_jd.failed query=%s err=%s", query, exc)
        return None, [f"外部岗位 JD 自动检索失败：{exc!s}"]
    warnings = [str(item) for item in result.get("warnings") or [] if str(item).strip()]
    jobs = result.get("jobs") or []
    if not jobs:
        return None, warnings or ["未检索到可用于简历优化的外部岗位 JD。"]
    selected_job = _select_external_job_for_resume(jobs, target_company=target_company, target_role=target_role)
    snapshot = _job_snapshot_from_external_job(selected_job)
    logger.info(
        "workflow.resume.external_jd.selected title=%s company=%s provider=%s",
        snapshot.get("title"),
        snapshot.get("company"),
        (snapshot.get("jobRef") or {}).get("provider"),
    )
    return snapshot, warnings


def _select_external_job_for_resume(
    jobs: list[dict[str, Any]],
    *,
    target_company: str,
    target_role: str,
) -> dict[str, Any]:
    company_key = target_company.strip().lower()
    role_key = target_role.strip().lower()

    def score(job: dict[str, Any]) -> int:
        title = str(job.get("title") or "").lower()
        company = str(job.get("company") or "").lower()
        value = 0
        if company_key and (company_key in company or company in company_key):
            value += 80
        if role_key and (role_key in title or title in role_key):
            value += 40
        return value

    return max(jobs, key=score)


def _unique(items: list[str]) -> list[str]:
    return [item for item in dict.fromkeys(item.strip() for item in items if item and item.strip())]


def _clean_item(item: str) -> str:
    return re.sub(r"^\s*(?:[-*•◦]\s*|\d+[.)、]\s+)", "", item).strip()


def _project_highlights(structured: StructuredResume) -> list[str]:
    placeholder = "补充与你目标岗位最相关的项目成果。"
    if structured.projects and structured.projects != [placeholder]:
        return _unique(structured.projects)
    return _unique([*structured.projects, *structured.experience])


def _running_step(step: str, summary: str, tool_calls: list[str] | None = None) -> TraceStep:
    return TraceStep(
        step=step,
        status="running",
        summary=summary,
        toolCalls=tool_calls or [],
        warnings=[],
    )


def _completed_step(step: str, summary: str, warnings: list[str] | None = None) -> TraceStep:
    warning_list = warnings or []
    return TraceStep(
        step=step,
        status="fallback" if warning_list else "completed",
        summary=summary,
        toolCalls=[],
        warnings=warning_list,
    )


def _parse_suggestions(raw_text: str, fallback: list[str]) -> list[str]:
    suggestions: list[str] = []
    for line in raw_text.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)、])\s*", "", line).strip()
        if cleaned:
            suggestions.append(cleaned)
    return suggestions[:5] or fallback


def _extract_json_object(raw_text: str) -> dict | None:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        loaded = json.loads(text)
        return loaded if isinstance(loaded, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            loaded = json.loads(match.group(0))
            return loaded if isinstance(loaded, dict) else None
        except json.JSONDecodeError:
            return None


def _json_list(value: object) -> list[str]:
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            if isinstance(item, dict):
                text = (
                    item.get("detail")
                    or item.get("message")
                    or item.get("text")
                    or item.get("summary")
                    or item.get("check")
                )
                category = item.get("type") or item.get("category")
                if text:
                    rendered = str(text).strip()
                    if category:
                        rendered = f"{category}：{rendered}"
                    if rendered:
                        out.append(rendered)
                continue
            rendered = str(item).strip()
            if rendered:
                out.append(rendered)
        return out
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _json_int(value: object, fallback: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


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
    responsibilities = _unique([part for part in re.split(r"[。；;，,]", description) if len(part.strip()) > 6])[:6]
    bonus_skills = [
        item for item in tags
        if item.lower() not in {skill.lower() for skill in required_skills}
    ][:5]
    keywords = _unique([
        *required_skills,
        *bonus_skills,
        job_context.get("jobType", ""),
        job_context.get("title", ""),
        *responsibilities,
    ])[:16]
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


def _gap_analysis(structured: StructuredResume, jd: JobDescriptionAnalysis, resume_text: str | None) -> ResumeGapAnalysis:
    corpus = " ".join([
        resume_text or "",
        structured.summary,
        " ".join(structured.skills),
        " ".join(structured.projects),
        " ".join(structured.experience),
        " ".join(structured.internships),
    ])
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


def _has_metric(text: str) -> bool:
    return bool(METRIC_PATTERN.search(text))


def _extract_metric(text: str) -> str | None:
    match = METRIC_PATTERN.search(text)
    return match.group(0).strip("，,。；; ") if match else None


def _extract_project_metric(text: str) -> str | None:
    qps_match = re.search(r"QPS\s*从\s*\d+\s*提升到\s*\d+", text, re.IGNORECASE)
    if qps_match:
        return f"将 {qps_match.group(0)}"
    percent_match = re.search(
        r"(?:响应速度|加载时间|接口耗时|查询耗时|效率|成本)?\s*(?:提升|提高|降低|减少)\s*\d+(?:\.\d+)?%",
        text,
        re.IGNORECASE,
    )
    if percent_match:
        return percent_match.group(0).strip()
    return _extract_metric(text)


def _mentioned_technologies(text: str, skills: list[str], keywords: list[str]) -> list[str]:
    candidates = _unique([*skills, *keywords])
    return [item for item in candidates if item and _contains_skill(text, item)][:4]


def _rewrite_action(item: str) -> str:
    for pattern, action in PROJECT_ACTION_PATTERNS:
        if re.search(pattern, item, re.IGNORECASE):
            return action
    return ACTION_VERBS[0]


def _rewrite_result(item: str) -> str:
    metric = _extract_metric(item)
    if metric:
        return metric
    for pattern, result in PROJECT_RESULT_PATTERNS:
        if re.search(pattern, item, re.IGNORECASE):
            return result
    return "支撑业务功能稳定交付"


def _result_already_covered(result: str, text: str) -> bool:
    if result in text:
        return True
    result_topics = [
        ("扩展",),
        ("稳定", "线上"),
        ("性能", "响应", "耗时", "QPS"),
        ("权限", "认证", "登录", "SSO"),
        ("解耦", "耦合"),
        ("复用", "封装"),
    ]
    return any(
        any(keyword in result for keyword in topic)
        and any(keyword in text for keyword in topic)
        for topic in result_topics
    )


def _drop_overlapping_action_prefix(action: str, text: str) -> str:
    overlap_prefixes = {
        "定位数据库瓶颈并优化": ("定位", "优化", "查询", "通过慢查询定位"),
        "设计缓存策略并优化": ("使用", "采用", "通过使用", "查询", "优化"),
        "引入消息机制并解耦": ("使用", "采用", "引入"),
        "定位并排查": ("排查", "协助排查", "定位"),
        "开发、重构并维护": ("开发", "重构", "维护"),
        "拆解需求并设计技术方案": ("需求分析", "分析", "设计"),
        "设计并落地": ("设计",),
        "设计并实现": ("开发", "实现", "建设"),
        "拆解并分析": ("分析",),
    }
    stripped = text.strip()
    for prefix in overlap_prefixes.get(action, ()):
        if stripped.startswith(prefix):
            return stripped[len(prefix):].lstrip(" ，,、")
    return stripped


def _rewrite_common_backend_item(cleaned: str) -> str | None:
    if "电商购物系统" in cleaned and "系统架构设计" in cleaned:
        return "负责电商购物系统架构设计与后端开发，重点优化高并发场景下的核心链路性能。"

    if "Redis" in cleaned and "商品详情" in cleaned and "缓存" in cleaned:
        metric = _extract_project_metric(cleaned)
        sentence = "使用 Redis 缓存商品详情页数据，提升高并发访问处理能力"
        if metric:
            sentence = f"{sentence}，{metric}"
        return f"{sentence}。"

    if "Redis" in cleaned and "QPS" in cleaned:
        metric = _extract_project_metric(cleaned)
        sentence = "使用 Redis 优化秒杀商品列表查询性能"
        if metric:
            sentence = f"{sentence}，{metric}"
        return f"{sentence}。"

    if "需求分析" in cleaned and "技术方案设计" in cleaned:
        subject = re.sub(r"^(参与|协助|负责|完成|进行)\s*", "", cleaned)
        subject = re.split(r"的需求分析", subject, maxsplit=1)[0].strip(" ，,")
        result = _rewrite_result(cleaned)
        return f"拆解{subject}需求并设计技术方案，{result}。"

    if "开发、重构" in cleaned and "维护" in cleaned:
        subject = re.sub(r"^(参与|协助|负责|完成|进行)\s*", "", cleaned)
        subject = re.split(r"的开发、重构", subject, maxsplit=1)[0].strip(" ，,")
        rest = ""
        if "，" in cleaned:
            rest = cleaned.split("，", maxsplit=1)[1].rstrip("。；;")
            rest = re.sub(r"^(参与|协助|负责|完成|进行)\s*", "", rest)
        result = _rewrite_result(cleaned)
        sentence = f"开发、重构并维护{subject}"
        if rest:
            sentence = f"{sentence}，{rest}"
        if not _result_already_covered(result, sentence):
            sentence = f"{sentence}，{result}"
        return f"{sentence}。"

    if "RabbitMQ" in cleaned or "消息队列" in cleaned:
        content = re.sub(r"^(使用|采用|通过|基于)\s*", "", cleaned).rstrip("。；;")
        content = re.sub(r"RabbitMQ", "RabbitMQ ", content, count=1)
        result = _rewrite_result(cleaned)
        sentence = f"引入 {content}"
        if not _result_already_covered(result, sentence):
            sentence = f"{sentence}，{result}"
        return f"{sentence}。"

    if "Nginx" in cleaned and ("Tomcat" in cleaned or "高并发" in cleaned):
        result = _rewrite_result(cleaned)
        sentence = "使用 Nginx 反向代理并搭建 Tomcat 集群，缓解前台页面高并发访问压力"
        if not _result_already_covered(result, sentence):
            sentence = f"{sentence}，{result}"
        return f"{sentence}。"

    return None


def _rewrite_bullet(item: str, structured: StructuredResume, jd: JobDescriptionAnalysis) -> str:
    cleaned = _clean_item(item)
    common_rewrite = _rewrite_common_backend_item(cleaned)
    if common_rewrite:
        return common_rewrite

    action = _rewrite_action(cleaned)

    stripped = re.sub(r"^(参与|协助|负责|完成|做过|进行)\s*", "", cleaned)
    stripped = stripped.rstrip("。；;")
    stripped = _drop_overlapping_action_prefix(action, stripped)
    result = _rewrite_result(cleaned)

    if result and not _result_already_covered(result, stripped):
        return f"{action}{stripped}，{result}。"
    return f"{action}{stripped}。"


def _batch_rewrite_bullets(
    engine: NarrativeEngine,
    items: list[tuple[int, str]],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    edit_instructions: str | None = None,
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
    fallback_dict: dict[int, str] = {
        idx: _rewrite_bullet(text, structured, jd)
        for idx, text in items
    }

    cleaned_items = [(idx, _clean_item(text)) for idx, text in items]
    # If none have meaningful content, return fallback immediately
    if not any(text for _, text in cleaned_items):
        return fallback_dict

    lines = []
    for idx, text in cleaned_items:
        display = text or items[idx][1]  # fallback to original if cleaned empty
        lines.append(f"{idx}. {display}")

    rendered = engine.render(
        system_message=(
            "你是中文技术简历改写 Agent。输入是一组简历 bullet，"
            "请为每条输出改写后的版本。"
            "使用「动作动词 + 技术/职责 + 结果」的表达，弱化参与/协助/负责等空泛开头。"
            "必须保留原文已有数字指标，不得新增未给出的数字、公司、奖项或经历。"
            "注意语气谦虚客观，避免自夸或贬低他人的措辞。\n"
            "请严格输出 JSON 对象，不要输出解释：\n"
            '{"items":[{"index":0,"text":"改写后文本"},...]}'
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD 关键词：{', '.join(jd.keywords[:12])}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n"
            + (f"用户本轮修改要求（优先满足，但不得虚构事实或夸大职责）：{edit_instructions}\n" if edit_instructions else "")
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
        if 8 <= len(optimized) <= 180:
            result[idx] = optimized
        elif idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    # Fill any missing indices from fallback
    for idx, _ in items:
        if idx not in result and idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    return result


def _rewrite_bullet_with_llm(
    engine: NarrativeEngine,
    item: str,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> str:
    fallback = _rewrite_bullet(item, structured, jd)
    cleaned = _clean_item(item)
    if not cleaned:
        return fallback
    rendered = engine.render(
        system_message=(
            "你是中文技术简历改写 Agent。只输出一条简历 bullet，不要输出解释。"
            "使用「动作动词 + 技术/职责 + 结果」的表达，弱化参与/协助/负责等空泛开头。"
            "必须保留原文已有数字指标，不得新增未给出的数字、公司、奖项或经历。"
            "注意语气谦虚客观，避免自夸或贬低他人的措辞。"
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD 关键词：{', '.join(jd.keywords[:12])}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n"
            f"原句：{cleaned}\n"
            "请改写为 1 条中文 bullet 正文，结尾用句号，不要带项目符号。"
        ),
        fallback=lambda: fallback,
    )
    optimized = _sanitize_text(rendered)
    optimized = re.sub(r"^\s*(?:[-*•]\s*|\d+[.)、]\s*)", "", optimized).strip()
    return optimized if 8 <= len(optimized) <= 180 else fallback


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


def _default_profile_summary(target_role: str, skills: list[str]) -> str:
    phrases = [phrase.rstrip("。；;，, ") for phrase in summary_phrases_for_role(target_role, skills) if phrase.strip()]
    if not phrases:
        return "具备扎实的计算机基础与良好的工程实现能力，能够持续学习并优化交付质量。"
    return "，".join([phrases[0], *phrases[1:2]]) + "。"


def _render_summary(engine: NarrativeEngine, request: ResumeRequest, structured: StructuredResume, jd: JobDescriptionAnalysis) -> str:
    summary = _sanitize_text(structured.summary)
    fallback = summary if summary and not _looks_like_project_description(summary) else _default_profile_summary(request.candidate.target_role, structured.skills)
    rendered = engine.render(
        system_message=(
            "你是中文求职简历个人简介写作 Agent。只输出一段个人简介，不要输出标题。"
            "简介应介绍候选人的整体特质、学习能力、工程能力和岗位匹配度。"
            "不要复述整段项目经历，不要编造年限、公司规模、DAU、下载量或未出现的奖项。"
            "注意语气谦虚客观，避免过度自我评价。"
        ),
        human_message=(
            f"目标岗位：{request.candidate.target_role}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n"
            f"原始摘要：{summary or '无'}\n"
            f"JD关键词：{', '.join(jd.keywords[:12]) or '无'}\n"
            + (f"本轮修改要求：{request.edit_instructions}\n" if request.edit_instructions else "")
            + "请写 1 段 60-100 字中文个人简介。可参考：动手能力强、对算法或工程问题有热情、具备良好的文献学习和持续优化能力。"
        ),
        fallback=lambda: fallback,
    )
    optimized = _sanitize_text(rendered)
    if not optimized or _looks_like_project_description(optimized) or len(optimized) > 160:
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
    rewritten = _batch_rewrite_bullets(engine, bullet_items, structured, jd, edit_instructions) if bullet_items else {}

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
            optimized = rewritten.get(gi, _rewrite_bullet(bullet, structured, jd))
            lines.append(f"- {optimized}")
            _append_modification(bullet, optimized, modifications)
        lines.append("")
    return (lines[:-1] if lines and lines[-1] == "" else lines), review_items, modifications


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

    fallback_dict: dict[int, str] = {
        idx: _project_description(name, desc)
        for idx, name, desc in items
    }

    lines = []
    for idx, name, desc in items:
        display_name = name or "项目经历"
        display_desc = desc or "无"
        lines.append(f"{idx}. 项目名称：{display_name} | 原描述：{display_desc}")

    rendered = engine.render(
        system_message=(
            "你是中文技术简历项目描述优化 Agent。输入是一组项目信息，"
            "请为每条输出优化后的项目描述。"
            "用 1 句话概括项目背景、核心模块和技术价值，不要新增原文没有的业务规模或指标。\n"
            "请严格输出 JSON 对象，不要输出解释：\n"
            '{"items":[{"index":0,"text":"40-90字中文描述"},...]}'
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            "待优化项目：\n"
            + "\n".join(lines)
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

    return result


def _project_description(project_name: str, description: str) -> str:
    cleaned_description = _sanitize_text(description)
    if cleaned_description:
        return cleaned_description
    if project_name:
        return f"{project_name}项目，主要围绕相关业务功能的设计、开发与优化展开。"
    return "围绕相关业务场景开展开发、优化与交付工作。"


def _project_description_with_llm(
    engine: NarrativeEngine,
    project_name: str,
    description: str,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> str:
    fallback = _project_description(project_name, description)
    rendered = engine.render(
        system_message=(
            "你是中文技术简历项目描述优化 Agent。只输出一条项目描述，不要输出标题。"
            "用 1 句话概括项目背景、核心模块和技术价值，不要新增原文没有的业务规模或指标。"
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"项目名称：{project_name}\n"
            f"原项目描述：{description or '无'}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            "请输出 40-90 字中文项目描述。"
        ),
        fallback=lambda: fallback,
    )
    optimized = _sanitize_text(rendered)
    return optimized if 8 <= len(optimized) <= 140 else fallback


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

    fallback_dict: dict[int, str] = {
        idx: _skill_description(name)
        for idx, name in items
    }

    lines = []
    for idx, name in items:
        lines.append(f"{idx}. {name}")

    rendered = engine.render(
        system_message=(
            "你是技术简历技能描述 Agent。输入是一组技能名称，"
            "请为每条输出一句技能描述。"
            "基于简历已出现内容描述掌握程度，不要夸大为精通。\n"
            "请严格输出 JSON 对象，不要输出解释：\n"
            '{"items":[{"index":0,"text":"15-45字中文描述"},...]}'
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"候选技能列表：{', '.join(structured.skills[:14])}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            "待描述技能：\n"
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
        if 6 <= len(optimized) <= 80:
            result[idx] = optimized
        elif idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    for idx, _ in items:
        if idx not in result and idx in fallback_dict:
            result[idx] = fallback_dict[idx]

    return result


def _skill_description(skill_name: str) -> str:
    return f"具备 {skill_name} 相关实践经验。"


def _skill_description_with_llm(
    engine: NarrativeEngine,
    skill_name: str,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> str:
    fallback = _skill_description(skill_name)
    rendered = engine.render(
        system_message=(
            "你是技术简历技能描述 Agent。只输出一句技能描述，不要输出标题。"
            "基于简历已出现内容描述掌握程度，不要夸大为精通。"
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"技能：{skill_name}\n"
            f"候选技能列表：{', '.join(structured.skills[:14])}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            "请输出 1 句 15-45 字中文描述。"
        ),
        fallback=lambda: fallback,
    )
    optimized = _sanitize_text(rendered)
    return optimized if 6 <= len(optimized) <= 80 else fallback


def _render_opt_projects(
    engine: NarrativeEngine,
    outline: ResumeOutline,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    edit_instructions: str | None = None,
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
        proj_items.append((pi, project_name, _sanitize_text(entry.description or "")))
        bullets = [_sanitize_text(item) for item in entry.bullets if _sanitize_text(item)]
        for bi, bullet in enumerate(bullets):
            bullet_items.append((bullet_global_idx, bullet))
            bullet_position.append((bullet_global_idx, pi, bi))
            bullet_global_idx += 1

    # Batch calls
    project_descs = _batch_project_descriptions(engine, proj_items, structured, jd) if proj_items else {}
    rewritten = _batch_rewrite_bullets(engine, bullet_items, structured, jd, edit_instructions) if bullet_items else {}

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
        lines.append("- **项目描述**：")
        desc = project_descs.get(pi, _project_description(project_name, entry.description or ""))
        lines.append(f"  {desc}")
        lines.append("")
        lines.append("- **工作内容**：")
        if bullets:
            for bi, bullet in enumerate(bullets):
                if bp_idx < len(bullet_position):
                    gi, _, _ = bullet_position[bp_idx]
                    optimized = rewritten.get(gi, _rewrite_bullet(bullet, structured, jd))
                    bp_idx += 1
                else:
                    optimized = _rewrite_bullet(bullet, structured, jd)
                lines.append(f"  - {optimized}")
                _append_modification(bullet, optimized, modifications)
        else:
            lines.append("  - 可补充项目中最能体现岗位匹配度的职责、技术和结果。")
        lines.append("")
    return (lines[:-1] if lines and lines[-1] == "" else lines), review_items, modifications


def _render_skills_section(engine: NarrativeEngine, outline: ResumeOutline, structured: StructuredResume, jd: JobDescriptionAnalysis) -> list[str]:
    if outline.skills:
        # Collect skills that need LLM-generated descriptions
        skill_batch_items: list[tuple[int, str]] = []
        skill_name_map: dict[int, str] = {}  # idx -> name for skills with existing descriptions
        for si, skill in enumerate(outline.skills):
            name = _sanitize_text(skill.name)
            if not name:
                continue
            existing_desc = _sanitize_text(skill.description)
            if existing_desc:
                skill_name_map[si] = name
            else:
                skill_batch_items.append((si, name))

        # Batch-generate descriptions for skills that need them
        batch_results = _batch_skill_descriptions(engine, skill_batch_items, structured, jd) if skill_batch_items else {}

        rendered = []
        for si, skill in enumerate(outline.skills):
            name = _sanitize_text(skill.name)
            if not name:
                continue
            if si in skill_name_map:
                desc = skill_name_map[si]
            else:
                desc = batch_results.get(si, _skill_description(name))
            rendered.append(f"- **{name}**：{desc}")
        if rendered:
            return rendered
    # Fallback: use structured skills list
    skill_list = _unique(structured.skills)[:8]
    if skill_list:
        batch_items = [(i, name) for i, name in enumerate(skill_list)]
        batch_results = _batch_skill_descriptions(engine, batch_items, structured, jd) if batch_items else {}
        return [
            f"- **{name}**：{batch_results.get(i, _skill_description(name))}"
            for i, name in enumerate(skill_list)
        ]
    return []


def _allowed_bold_line(line: str) -> bool:
    stripped = line.strip()
    return (
        bool(re.fullmatch(r"\*\*[^*]+\*\*", stripped))
        or bool(re.fullmatch(r"- \*\*[^*]+\*\*：.*", stripped))
    )


def _build_base_resume(
    outline: ResumeOutline,
    structured: StructuredResume,
    request: ResumeRequest,
) -> ResumeVariant:
    """Render base resume — only clean formatting, no JD customization."""
    title = _sanitize_text(outline.title) or _sanitize_text(structured.headline) or f"{request.candidate.name} - {request.candidate.target_role}"
    sections = [f"# {title}"]

    if outline.gender:
        sections.extend(["", f"性别：{_sanitize_text(outline.gender)}"])
    if outline.birth_date:
        sections.extend(["", f"出生年月：{_sanitize_text(outline.birth_date)}"])
    if outline.homepage:
        sections.extend(["", f"个人主页：{_sanitize_text(outline.homepage)}"])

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
        return [f"- **{_sanitize_text(s.name)}**：{_sanitize_text(s.description) or _skill_description(_sanitize_text(s.name))}" for s in outline.skills if _sanitize_text(s.name)]
    return [f"- **{s}**：{_skill_description(s)}" for s in _unique(structured.skills)[:8]]


def _build_targeted_resume(
    engine: NarrativeEngine,
    outline: ResumeOutline,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
    request: ResumeRequest,
) -> ResumeVariant:
    """Render targeted resume — JD-based ordering, matched items first."""
    title = _sanitize_text(outline.title) or _sanitize_text(structured.headline) or f"{request.candidate.name} - {request.candidate.target_role}"
    sections = [f"# {title}"]

    if outline.gender:
        sections.extend(["", f"性别：{_sanitize_text(outline.gender)}"])
    if outline.birth_date:
        sections.extend(["", f"出生年月：{_sanitize_text(outline.birth_date)}"])
    if outline.homepage:
        sections.extend(["", f"个人主页：{_sanitize_text(outline.homepage)}"])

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
        projects.sort(key=lambda p: sum(1 for s in jd.required_skills if s.lower() in (_sanitize_text(p.name) + " ".join(_sanitize_text(t) for t in p.tech_stack) + (_sanitize_text(p.description) or "")).lower()), reverse=True)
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
            desc = _sanitize_text(s.description) or _skill_description(name)
            all_skills.append((name, desc, name.lower() in matched_skills))
    else:
        for s in _unique(structured.skills)[:8]:
            all_skills.append((s, _skill_description(s), s.lower() in matched_skills))
    # Matched first
    all_skills.sort(key=lambda x: (not x[2], x[0]))
    return [f"- **{name}**：{desc}" for name, desc, _ in all_skills]


def _final_review(markdown: str) -> tuple[str, list[str]]:
    reviewed = unicodedata.normalize("NFC", markdown)
    checks: list[str] = []
    if reviewed != markdown:
        checks.append("已修正兼容字符与异常符号，避免出现[项⽬]这类字形问题。")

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
) -> str:
    rendered = engine.render(
        system_message=(
            "你是中文技术简历终稿润色 Agent。只输出完整 Markdown 简历，不要输出解释。"
            "保持事实边界与清晰的 Markdown 标题结构；若用户有明确修改要求（精简、删除、调序、突出某经历），优先执行。"
            "不得新增原文没有的数字、公司、学历、奖项、项目或工作经历。"
            "注意语气谦虚客观，修正自大或不专业的措辞。"
        ),
        human_message=(
            f"目标岗位与候选标题：{structured.headline}\n"
            f"JD关键词：{', '.join(jd.keywords[:12])}\n"
            + (f"用户本轮修改要求（优先执行，但不得虚构数字、公司、技术或经历）：\n{edit_instructions}\n" if edit_instructions else "")
            + f"待润色 Markdown：\n{markdown}"
        ),
        fallback=lambda: markdown,
    )
    polished = rendered.strip()
    if not polished.startswith("# ") or "## 个人简介" not in polished or "## 技能" not in polished:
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
    title = _sanitize_text(outline.title) or _sanitize_text(structured.headline) or f"{request.candidate.name} - {request.candidate.target_role}"
    sections = [f"# {title}"]

    if outline.gender:
        sections.extend(["", f"性别：{_sanitize_text(outline.gender)}"])
    if outline.birth_date:
        sections.extend(["", f"出生年月：{_sanitize_text(outline.birth_date)}"])
    if outline.homepage:
        sections.extend(["", f"个人主页：{_sanitize_text(outline.homepage)}"])

    # ── Parallel block: render summary, internships, projects, skills ──
    # Education is heuristic-only (no LLM), run inline.
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_summary = pool.submit(_render_summary, _child_engine(), request, structured, jd)
        f_internships = pool.submit(_render_opt_internships, _child_engine(), outline, structured, jd, request.edit_instructions)
        f_projects = pool.submit(_render_opt_projects, _child_engine(), outline, structured, jd, request.edit_instructions)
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
    sections.extend(["", "## 个人简介", "", summary])

    education = _render_education_section(outline)
    if education:
        sections.extend(["", "## 教育背景", *education])

    if intern_lines:
        sections.extend(["", "## 实习经验", *intern_lines])

    if proj_lines:
        sections.extend(["", "## 项目", *proj_lines])

    sections.extend(["", "## 技能", *skill_lines])

    # ── Polish (sequential — needs the full draft markdown) ──
    draft_markdown = "\n".join(sections).strip()
    polished_markdown = _polish_markdown_with_llm(engine, draft_markdown, structured, jd, request.edit_instructions)
    reviewed_markdown, _ = _final_review(polished_markdown)
    return ResumeVariant(title=title, markdown=reviewed_markdown), modifications, review_items, sections


# ── Draft session store (module-level, in-memory) ──────────────────────
# Stores intermediate state from draft phase so finalize can rebuild the
# optimized resume without re-running expensive LLM calls.
# TODO: migrate to DB-backed store for production persistence.

_draft_sessions: dict[str, dict] = {}
_DRAFT_SESSION_TTL_SECONDS = 3600  # 1 hour


def _store_draft_state(session_id: str, state: dict) -> None:
    """Store draft intermediate state keyed by reviewSessionId."""
    state["_stored_at"] = time.time()
    _draft_sessions[session_id] = state
    _evict_expired_drafts()
    logger.info("draft_session.stored sessionId=%s keys=%s", session_id, list(state.keys()))


def _load_draft_state(session_id: str) -> dict | None:
    """Load draft state by reviewSessionId. Returns None if expired or missing."""
    _evict_expired_drafts()
    state = _draft_sessions.get(session_id)
    if state is None:
        logger.warning("draft_session.missing sessionId=%s", session_id)
        return None
    return dict(state)


def _evict_expired_drafts() -> None:
    now = time.time()
    expired = [
        sid for sid, s in _draft_sessions.items()
        if now - s.get("_stored_at", 0) > _DRAFT_SESSION_TTL_SECONDS
    ]
    for sid in expired:
        del _draft_sessions[sid]
        logger.info("draft_session.evicted sessionId=%s", sid)


def _bullet_body(line: str) -> str:
    return re.sub(r"^\s*[-*]\s*", "", line.strip()).strip()


def _replace_bullet_body(line: str, replacement: str) -> str:
    match = re.match(r"^(\s*[-*]\s*)", line)
    prefix = match.group(1) if match else ""
    return f"{prefix}{replacement}" if prefix else replacement


def _replace_review_text(
    lines: list[str],
    item: ResumeReviewItem,
    replacement: str,
    candidates: list[str],
) -> bool:
    """Replace a review item's text in rendered markdown lines.

    Draft markdown may have gone through a polish pass, so exact string
    containment is not reliable enough. Fall back to normalized bullet-body
    comparison while preserving list indentation.
    """
    cleaned_replacement = _sanitize_text(replacement)
    cleaned_candidates = [_sanitize_text(candidate) for candidate in candidates if _sanitize_text(candidate)]
    for i, line in enumerate(lines):
        for candidate in cleaned_candidates:
            if candidate in line:
                lines[i] = line.replace(candidate, cleaned_replacement)
                return True

    normalized_candidates = {_normalize_text_for_match(candidate) for candidate in cleaned_candidates}
    for i, line in enumerate(lines):
        body = _bullet_body(line)
        normalized_body = _normalize_text_for_match(body)
        if normalized_body in normalized_candidates:
            lines[i] = _replace_bullet_body(line, cleaned_replacement)
            return True

    if 0 <= item.index < len(lines):
        body = _bullet_body(lines[item.index])
        normalized_body = _normalize_text_for_match(body)
        if normalized_body in normalized_candidates:
            lines[item.index] = _replace_bullet_body(lines[item.index], cleaned_replacement)
            return True
    return False


def _apply_review_decisions(
    engine: NarrativeEngine,
    draft_state: dict,
    review_decisions: list[ResumeReviewDecision],
    user_supplements: list[dict[str, Any]],
) -> tuple[ResumeVariant, list[ResumeModification], list[ResumeReviewItem], list[str]]:
    """Rebuild optimized resume sections by applying user review decisions.

    Returns (optimized_resume, modifications, updated_review_items, raw_sections).

    Decision semantics:
      - Regular items: accept → keep suggestedSentence; reject → revert to originalSentence.
      - fact_check items: accept → keep claim; reject → delete the sentence from markdown;
        supplement → rewrite with user evidence.
    """
    structured = (
        draft_state["structured"]
        if isinstance(draft_state["structured"], StructuredResume)
        else StructuredResume.model_validate(draft_state["structured"])
    )
    jd = (
        draft_state["jd"]
        if isinstance(draft_state["jd"], JobDescriptionAnalysis)
        else JobDescriptionAnalysis.model_validate(draft_state["jd"])
    )
    title: str = draft_state["title"]
    sections: list[str] = list(draft_state["raw_sections"])
    modifications: list[ResumeModification] = [
        ResumeModification(**m) if isinstance(m, dict) else m
        for m in draft_state.get("modifications", [])
    ]
    review_items: list[ResumeReviewItem] = [
        ResumeReviewItem(**ri) if isinstance(ri, dict) else ri
        for ri in draft_state.get("review_items", [])
    ]

    # Build quick decision lookup by item_id
    decision_map: dict[str, ResumeReviewDecision] = {}
    for d in review_decisions:
        decision_map[d.item_id] = d

    # ── Phase 1: Apply regular (non-fact_check) decisions to raw_sections ──
    for item in review_items:
        if item.id.startswith("fact_"):
            continue  # handled in Phase 2 at the markdown level
        decision = decision_map.get(item.id)
        if decision is None:
            continue

        item.decision = decision.decision
        if decision.supplement_text:
            item.supplement_text = decision.supplement_text

        if decision.decision == "accept":
            item.status = "accepted"
            _replace_review_text(
                sections,
                item,
                item.suggested_sentence,
                [item.original_sentence, item.suggested_sentence],
            )

        elif decision.decision == "reject":
            item.status = "rejected"
            _replace_review_text(
                sections,
                item,
                item.original_sentence,
                [item.suggested_sentence, item.original_sentence],
            )

        elif decision.decision == "supplement":
            item.status = "needs_evidence"
            supplement_text = decision.supplement_text or ""
            rewritten = _rewrite_bullet_with_supplement(
                engine, item.original_sentence, item.section,
                supplement_text, structured, jd,
            )
            _replace_review_text(
                sections,
                item,
                rewritten,
                [item.suggested_sentence, item.original_sentence],
            )
            item.suggested_sentence = rewritten

    # ── Rebuild markdown from updated sections (NO LLM polish — deterministic only) ──
    draft_markdown = "\n".join(sections).strip()

    # ── Phase 2: Apply fact_check decisions at the markdown level ──
    for item in review_items:
        if not item.id.startswith("fact_"):
            continue
        decision = decision_map.get(item.id)
        if decision is None:
            continue

        item.decision = decision.decision
        if decision.supplement_text:
            item.supplement_text = decision.supplement_text

        target_sentence = _sanitize_text(item.suggested_sentence)
        if not target_sentence:
            continue

        if decision.decision == "reject":
            # Delete the problematic sentence from the markdown
            item.status = "rejected"
            lines = draft_markdown.splitlines()
            kept: list[str] = []
            for line in lines:
                stripped = line.strip()
                # Strip bullet prefix for comparison
                bullet_body = re.sub(r"^\s*[-*]\s*", "", stripped).strip()
                if _sanitize_text(bullet_body) == target_sentence:
                    continue  # remove this line
                kept.append(line)
            draft_markdown = "\n".join(kept)

        elif decision.decision == "accept":
            item.status = "accepted"
            # Keep the claim as-is — nothing to change

        elif decision.decision == "supplement":
            item.status = "needs_evidence"
            supplement_text = decision.supplement_text or ""
            rewritten = _rewrite_bullet_with_supplement(
                engine, item.original_sentence, item.section,
                supplement_text, structured, jd,
            )
            # Replace in markdown: try exact match first, then per-line
            if item.suggested_sentence in draft_markdown:
                draft_markdown = draft_markdown.replace(item.suggested_sentence, rewritten)
            else:
                lines = draft_markdown.splitlines()
                for i, line in enumerate(lines):
                    bullet_body = re.sub(r"^\s*[-*]\s*", "", line.strip()).strip()
                    if _sanitize_text(bullet_body) == target_sentence:
                        lines[i] = line.replace(
                            item.suggested_sentence if item.suggested_sentence in line else bullet_body,
                            rewritten,
                        )
                draft_markdown = "\n".join(lines)
            item.suggested_sentence = rewritten

    # ── Final deterministic review only (no LLM polish) ──
    reviewed, _ = _final_review(draft_markdown)
    return ResumeVariant(title=title, markdown=reviewed), modifications, review_items, sections


def _rewrite_bullet_with_supplement(
    engine: NarrativeEngine,
    original: str,
    section: str,
    supplement_text: str,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> str:
    """Re-rewrite a bullet with user-supplied evidence/context."""
    s = section.strip().lower()
    if "project" in s:
        prefix = "项目经验"
    elif "intern" in s:
        prefix = "实习经验"
    else:
        prefix = "工作经历"

    rendered = engine.render(
        system_message=(
            "你是中文技术简历优化 Agent。用户提供了补充信息，请根据补充内容重写这条简历要点。"
            "使用\"动作动词 + 技术/职责 + 结果\"的表达。不要编造用户未提供的数字或事实。"
            "只输出一条优化后中文句子，不要输出标题或解释。"
        ),
        human_message=(
            f"岗位方向：{structured.headline}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            f"所属板块：{prefix}\n"
            f"原始句子：{original}\n"
            f"用户补充说明：{supplement_text}\n"
            "请输出优化后的句子。"
        ),
        fallback=lambda: original,
    )
    rewritten = _sanitize_text(rendered)
    return rewritten if len(rewritten) >= 4 else original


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


COMMON_TYPO_MAP: dict[str, str] = {
    "Mysql": "MySQL", "mysql": "MySQL", "SQLite": "SQLite", "sqlite": "SQLite",
    "Springboot": "Spring Boot", "SpringBoot": "Spring Boot", "springboot": "Spring Boot",
    "Redis": "Redis", "Vue": "Vue", "VUE": "Vue", "Javascript": "JavaScript",
    "Typescript": "TypeScript", "Golang": "Go", "Python3": "Python 3",
    "Opencv": "OpenCV", "Pytorch": "PyTorch", "Tensorflow": "TensorFlow",
    "K8s": "Kubernetes", "k8s": "Kubernetes",
    "Docker": "Docker", "Webpack": "Webpack", "MySql": "MySQL",
    "Spring": "Spring", "spring": "Spring",
}
CHINESE_TYPO_MAP: dict[str, str] = {
    "架购": "架构", "布署": "部署", "部暑": "部署", "部属": "部署",
    "其它": "其他", "的自己": "的", "非常常": "非常",
}


def _detect_typos(text: str) -> list[ResumeTypoCheck]:
    """Detect compatibility chars, repeated punctuation, common misspellings."""
    checks: list[ResumeTypoCheck] = []
    seen_spans: set[tuple[int, int]] = set()

    # 1. Unicode compatibility chars
    normalized = unicodedata.normalize("NFC", text)
    for i, (orig, norm) in enumerate(zip(text, normalized)):
        if orig != norm and ord(orig) > 127:
            checks.append(ResumeTypoCheck(
                original=orig,
                suggested=norm,
                typoType="compatibility_char",
                autoFixed=True,
                message=f'兼容字形「{orig}」已自动修正为「{norm}」。',
            ))

    # 2. Repeated punctuation
    for match in re.finditer(r"([：:；;，,。])\1+", text):
        span = match.span()
        if span not in seen_spans:
            seen_spans.add(span)
            checks.append(ResumeTypoCheck(
                original=match.group(),
                suggested=match.group(1),
                typoType="repeated",
                autoFixed=True,
                message=f'重复标点「{match.group()}」已自动修正。',
            ))

    # 3. Repeated words (Chinese)
    for match in re.finditer(r"([一-鿿])\1{2,}", text):
        span = match.span()
        if span not in seen_spans:
            seen_spans.add(span)
            word = match.group()
            checks.append(ResumeTypoCheck(
                original=word,
                suggested=word[0],
                typoType="repeated",
                autoFixed=True,
                message=f"重复词「{word}」已自动修正。",
            ))

    # 4. Common technical name spelling
    for wrong, correct in COMMON_TYPO_MAP.items():
        if wrong == correct:
            continue
        for match in re.finditer(re.escape(wrong), text):
            span = match.span()
            if span not in seen_spans:
                seen_spans.add(span)
                checks.append(ResumeTypoCheck(
                    original=wrong,
                    suggested=correct,
                    typoType="technical_name",
                    autoFixed=True,
                    message=f"技术名拼写「{wrong}」已自动修正为「{correct}」。",
                ))

    # 5. Chinese typo map
    for wrong, correct in CHINESE_TYPO_MAP.items():
        for match in re.finditer(re.escape(wrong), text):
            span = match.span()
            if span not in seen_spans:
                seen_spans.add(span)
                checks.append(ResumeTypoCheck(
                    original=wrong,
                    suggested=correct,
                    typoType="spelling",
                    autoFixed=True,
                    message=f"错别字「{wrong}」已自动修正为「{correct}」。",
                ))

    return checks


def _apply_typo_fixes(text: str, checks: list[ResumeTypoCheck]) -> str:
    """Apply auto-fixable typo corrections to text."""
    result = text
    for check in checks:
        if check.auto_fixed:
            result = result.replace(check.original, check.suggested, 1)
    return result


QUALITATIVE_CLAIM_GROUPS: dict[str, tuple[str, ...]] = {
    "scale": ("高并发", "并发", "大流量", "海量", "大规模", "高吞吐", "峰值", "秒杀", "压测"),
    "performance": ("核心链路", "性能", "响应", "耗时", "延迟", "吞吐", "瓶颈", "慢查询"),
    "reliability": ("稳定性", "可用性", "容灾", "降级", "限流", "故障恢复", "线上稳定"),
    "security": ("权限", "认证", "鉴权", "安全", "风控", "加密", "越权"),
}


# ═══════════════════════════════════════════════════════════════
# Vague / generic content detection + enrichment
# ═══════════════════════════════════════════════════════════════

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
    "1. arrogant_comparison：贬低他人或环境的自大比较（如\"远超华五 CS 硕士\"、\"水平远超同行\"）\n"
    "2. informal_filler：非正式/口语化表述（如\"上个月刚学的\"、\"说白了\"、\"就是因为没推广\"）\n"
    "3. unprofessional_judgment：不专业的评价性语言（如\"受不了烂代码\"、\"代码太强，不便公开\"）\n"
    "4. defensive_rationalization：防守性推卸责任（如\"只是数据问题，模型架构没问题\"、\"不是技术的问题\"）\n"
    "5. entitled_attitude：自视过高或 entitlement 态度（如\"感觉被大材小用\"）\n"
    "6. self_aggrandizement：自我夸大（如\"看过我 GitHub 的人都知道\"、\"公认的技术大牛\"）\n"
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
    "- 非正式用语 → 专业用语（\"上个月刚学的\"改为表明学习能力的积极专业陈述）\n"
    "- 不专业评判 → 客观事实（\"受不了烂代码\"改为强调代码质量意识与重构实践）\n"
    "- 防守推卸 → 建设性反思（承认问题并说明后续分析与改进）\n"
    "- entitlement → 积极进取（将\"大材小用\"改为寻求更大挑战的职业动机）\n\n"
    "重要约束：\n"
    "- 修正版本必须保持技术事实不变，不能编造原文没有的数据\n"
    "- 不得增加原文未提供的工作年限、公司规模、DAU、下载量等数字\n"
    "- 修正后语气应：自信但谦虚，专业且客观\n"
    "请严格输出 JSON 对象：{\"corrected\":\"修正后句子\",\"reason\":\"修改原因\"}\n"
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
        if not re.search(r'[一-鿿]', stripped):
            continue

        # Determine likely section from content
        section = _infer_section_from_line(stripped, structured)

        # 1. Check cliché self-assessments (highest confidence — patterns are exact)
        if any(pattern in stripped for pattern in VAGUE_CLICHE_PATTERNS):
            results.append({
                "sentence": stripped[:200],
                "section": section,
                "vaguenessType": "cliche_self_assessment",
                "confidence": 0.85,
                "suggestionHint": "用具体项目成果或可验证的经历替代空洞的自我评价",
                "lineIndex": line_idx,
            })
            if len(results) >= 8:
                break
            continue

        # 2. Check missing specifics
        if any(pattern in stripped for pattern in VAGUE_MISSING_SPECIFICS):
            results.append({
                "sentence": stripped[:200],
                "section": section,
                "vaguenessType": "missing_specifics",
                "confidence": 0.85,
                "suggestionHint": "补充具体名称、级别、数量或时间",
                "lineIndex": line_idx,
            })
            if len(results) >= 8:
                break
            continue

        has_weak = any(pattern in stripped for pattern in VAGUE_VERB_PATTERNS)
        has_metric = _has_metric(stripped)

        # 3. Check generic project descriptions (before weak_verb — more specific)
        if any(pattern in stripped for pattern in VAGUE_GENERIC_PROJECT):
            results.append({
                "sentence": stripped[:200],
                "section": section,
                "vaguenessType": "generic_project",
                "confidence": 0.80,
                "suggestionHint": "补充具体的技术栈、业务场景和量化成果",
                "lineIndex": line_idx,
            })
            if len(results) >= 8:
                break
            continue

        # 4. Check weak verbs without metrics
        if has_weak and not has_metric:
            results.append({
                "sentence": stripped[:200],
                "section": section,
                "vaguenessType": "weak_verb",
                "confidence": 0.75,
                "suggestionHint": "使用强动作动词（设计、重构、构建、交付、排查）并补充量化结果",
                "lineIndex": line_idx,
            })
            if len(results) >= 8:
                break
            continue

        # 5. Check qualitative-only statements (no metric, improvement-like phrasing)
        if not has_metric and any(pattern in stripped for pattern in VAGUE_NO_METRIC_PATTERNS):
            results.append({
                "sentence": stripped[:200],
                "section": section,
                "vaguenessType": "no_metric",
                "confidence": 0.78,
                "suggestionHint": "补充可量化的改进指标（如错误率降低百分比、响应时间变化等）",
                "lineIndex": line_idx,
            })
            if len(results) >= 8:
                break
            continue

        # 6. Check generic skill levels
        if VAGUE_SKILL_PATTERNS.search(stripped) and not has_metric:
            results.append({
                "sentence": stripped[:200],
                "section": "skill",
                "vaguenessType": "generic_skill_level",
                "confidence": 0.70,
                "suggestionHint": "补充使用该技能的具体业务场景和量化成果",
                "lineIndex": line_idx,
            })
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
                payload_list.get("items")
                or payload_list.get("results")
                or payload_list.get("vague")
                or []
            )
            if not isinstance(payload_list, list):
                payload_list = []
        else:
            payload_list = []
    except (json.JSONDecodeError, TypeError):
        payload_list = []

    if not payload_list:
        return [ResumeVagueCheck(
            sentence=item["sentence"],
            section=item["section"],
            vaguenessType=item["vaguenessType"],
            confidence=item["confidence"],
            suggestionHint=item["suggestionHint"],
            lineIndex=item["lineIndex"],
        ) for item in fallback_list]

    results: list[ResumeVagueCheck] = []
    for item in payload_list:
        if not isinstance(item, dict):
            continue
        sentence = str(item.get("sentence", "")).strip()
        if not sentence or len(sentence) < 4:
            continue
        results.append(ResumeVagueCheck(
            sentence=sentence[:200],
            section=str(item.get("section", "other")),
            vaguenessType=str(item.get("vaguenessType", "weak_verb")),
            confidence=float(item.get("confidence", 0.5)),
            suggestionHint=str(item.get("suggestionHint", "")),
            lineIndex=int(item.get("lineIndex", 0)),
        ))

    return results[:8] if results else [
        ResumeVagueCheck(
            sentence=item["sentence"],
            section=item["section"],
            vaguenessType=item["vaguenessType"],
            confidence=item["confidence"],
            suggestionHint=item["suggestionHint"],
            lineIndex=item["lineIndex"],
        ) for item in fallback_list
    ]


# ── Tone issue detection ────────────────────────────────────────────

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
        if not re.search(r'[一-鿿]', stripped):
            continue

        # 1. Check pattern groups in priority order (first match wins)
        matched = False
        for tone_type, patterns in TONE_PATTERN_GROUPS:
            if any(p in stripped for p in patterns):
                results.append({
                    "sentence": stripped[:200],
                    "section": _infer_section_from_line(stripped, structured),
                    "toneType": tone_type,
                    "confidence": TONE_CONFIDENCE_MAP.get(tone_type, 0.70),
                    "suggestionHint": TONE_SUGGESTION_MAP.get(
                        tone_type,
                        "修正为更专业谦虚的表达。",
                    ),
                    "lineIndex": line_idx,
                })
                matched = True
                if len(results) >= 8:
                    break
                continue
        if matched:
            continue

    return results


def _tone_checks_from_dicts(items: list[dict]) -> list[ResumeToneCheck]:
    """Convert heuristic result dicts to ResumeToneCheck objects."""
    return [ResumeToneCheck(
        sentence=item["sentence"],
        section=item.get("section", "other"),
        toneType=item.get("toneType", "unprofessional_judgment"),
        confidence=item.get("confidence", 0.85),
        suggestionHint=item.get("suggestionHint", ""),
        lineIndex=item.get("lineIndex", 0),
    ) for item in items]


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
        results.append(ResumeToneCheck(
            sentence=sentence[:200],
            section=str(item.get("section", "other")),
            toneType=str(item.get("toneType", "unprofessional_judgment")),
            confidence=float(item.get("confidence", 0.5)),
            suggestionHint=str(item.get("suggestionHint", "")),
            lineIndex=int(item.get("lineIndex", 0)),
        ))

    return results[:8] if results else _tone_checks_from_dicts(fallback_list)


def _enrich_vague_heuristic(
    vague_item: dict[str, Any],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> dict[str, Any]:
    """Limited heuristic enrichment — swaps weak verbs, can't fabricate details.

    Used as fallback when LLM is unavailable. Only handles weak_verb type;
    other vague types get a placeholder suggesting manual enrichment.
    """
    sentence = str(vague_item.get("sentence", ""))
    vagueness_type = str(vague_item.get("vaguenessType", "weak_verb"))

    if vagueness_type == "weak_verb":
        for old_prefix, new_prefix in (
            ("参与了", "投入了"), ("参与", "投入"), ("协助了", "配合了"), ("协助", "配合"),
            ("负责了", "承担了"), ("负责", "承担"), ("协同", "配合"), ("进行", "开展"),
        ):
            if sentence.startswith(old_prefix) and len(sentence) > len(old_prefix):
                return {
                    "enriched": f"{new_prefix}{sentence[len(old_prefix):]}",
                    "fabricatedDetails": [],
                    "reason": "以同等职责强度的动词优化表述（启发式规则，未夸大贡献、未虚构内容）。",
                }

    # For other types, return a hint
    hint = vague_item.get("suggestionHint", "建议补充具体细节")
    return {
        "enriched": sentence,
        "fabricatedDetails": [],
        "reason": f"检测到 {vagueness_type} 类型模糊表述。{hint}（LLM 不可用，请在审阅时手动补充具体细节。）",
    }


def _enrich_vague_content(
    engine: NarrativeEngine,
    vague_checks: list[ResumeVagueCheck],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    markdown: str,
) -> list[ResumeEnrichment]:
    """Enrich vague content with LLM-generated specific details.

    Discard suggestions that declare invented details.

    Falls back to per-item heuristic enrichment when LLM is unavailable.
    """
    if not vague_checks:
        return []

    enrichments: list[ResumeEnrichment] = []

    # Pre-compute per-item fallbacks
    fallback_results: dict[int, dict] = {}
    for i, vc in enumerate(vague_checks):
        fallback_results[i] = _enrich_vague_heuristic(
            {"sentence": vc.sentence, "vaguenessType": vc.vagueness_type, "suggestionHint": vc.suggestion_hint},
            structured, jd,
        )

    # Build batch human message
    batch_lines = []
    for i, vc in enumerate(vague_checks):
        batch_lines.append(
            f"{i}. 所属板块：{vc.section}"
            f"\n   原句：{vc.sentence}"
            f"\n   模糊类型：{vc.vagueness_type}"
            f"\n   具体化方向提示：{vc.suggestion_hint}"
        )

    rendered = engine.render(
        system_message=ENRICH_SYSTEM_PROMPT + (
            "\n\n输入是多条需要具体化的模糊表述。请为每条输出优化后的版本。\n"
            '请严格输出 JSON 对象：{"items":[{"index":0,"enriched":"...","fabricatedDetails":[],"reason":""},...]}\n'
            "不要输出解释，只输出 JSON。"
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD 关键词：{', '.join(jd.keywords[:12])}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n\n"
            "待丰富化的模糊条目：\n"
            + "\n".join(batch_lines)
        ),
        fallback=lambda: json.dumps(
            {"items": [
                {"index": i, "enriched": fb.get("enriched", vc.sentence),
                 "fabricatedDetails": fb.get("fabricatedDetails", []),
                 "reason": fb.get("reason", "")}
                for i, (vc, fb) in enumerate(zip(vague_checks, [fallback_results[i] for i in range(len(vague_checks))]))
            ]},
            ensure_ascii=False,
        ),
    )

    payload = _extract_json_object(rendered)
    if not payload or "items" not in payload:
        # Full fallback
        for i, vc in enumerate(vague_checks):
            fb = fallback_results[i]
            enriched_text = str(fb.get("enriched", vc.sentence)).strip()
            if fabricated or enriched_text == vc.sentence or len(enriched_text) < 4:
                continue
            enrichments.append(ResumeEnrichment(
                original=vc.sentence,
                enriched=enriched_text,
                fabricatedDetails=_json_list(fb.get("fabricatedDetails", [])),
                reason=str(fb.get("reason", "")),
                section=vc.section,
                lineIndex=vc.line_index,
                enrichmentId=f"enrich_{hashlib.sha256(enriched_text.encode('utf-8')).hexdigest()[:12]}",
            ))
        return enrichments

    raw_list = payload["items"]
    if not isinstance(raw_list, list):
        return enrichments

    # Process each item from the batch response
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        if idx is None or not isinstance(idx, int):
            continue
        if idx < 0 or idx >= len(vague_checks):
            continue
        vc = vague_checks[idx]

        enriched_text = str(entry.get("enriched", vc.sentence)).strip()
        fabricated = _json_list(entry.get("fabricatedDetails", []))
        reason = str(entry.get("reason", "请核对改写后的表述。"))

        # Skip if enrichment didn't change anything meaningful
        if fabricated or enriched_text == vc.sentence or len(enriched_text) < 4:
            continue

        enrichment_id = f"enrich_{hashlib.sha256(enriched_text.encode('utf-8')).hexdigest()[:12]}"
        enrichments.append(ResumeEnrichment(
            original=vc.sentence,
            enriched=enriched_text,
            fabricatedDetails=fabricated,
            reason=reason,
            section=vc.section,
            lineIndex=vc.line_index,
            enrichmentId=enrichment_id,
        ))

    return enrichments


# ── Tone issue correction ────────────────────────────────────────────

TONE_HEURISTIC_CORRECTIONS: dict[str, tuple[str, str]] = {
    "受不了烂代码": (
        "有较强的代码质量意识和重构习惯，持续推动团队代码规范落地。",
        "将负面评判改为正面专业表述。",
    ),
    "代码太强，不便公开": (
        "部分项目代码涉及业务逻辑，可在面试中详细介绍技术方案。",
        "将自夸借口改为客观解释。",
    ),
    "只是数据问题": (
        "后续对数据质量进行了深入分析和针对性优化，提升了模型稳定性。",
        "将防守式推卸改为建设性反思。",
    ),
    "不是技术的问题": (
        "在后续迭代中持续优化了整体方案，积累了宝贵的工程经验。",
        "将推卸式表述改为积极改进导向。",
    ),
    "大材小用": (
        "希望在更具挑战性的技术环境中充分发挥和提升自身能力。",
        "将 entitlement 改为积极的职业动机。",
    ),
    "觉得学校教的太基础太慢": (
        "因个人发展规划选择投身创业实践。",
        "将负面评价改为中性的事实陈述。",
    ),
    "水平远超": (
        "具备扎实的计算机基础和独立的技术攻坚能力。",
        "将比较性表述改为能力描述。",
    ),
    "看过我 GitHub 的人都知道": (
        "",
        "删除自夸式表述，可用实际项目成果替代。",
    ),
}


def _correct_tone_heuristic(tone_item: dict[str, Any]) -> dict[str, Any]:
    """Limited heuristic tone correction — swaps known patterns with
    professional alternatives. Falls back to a generic correction instruction
    when the specific pattern isn't in the dictionary.

    Returns a dict with 'corrected' and 'reason' keys, matching the JSON
    schema expected by the LLM path so both routes produce the same shape.
    """
    sentence = str(tone_item.get("sentence", ""))
    tone_type = str(tone_item.get("toneType", ""))
    suggestion_hint = str(tone_item.get("suggestionHint", ""))

    # Try exact-match dictionary corrections first
    for pattern, (replacement, reason) in TONE_HEURISTIC_CORRECTIONS.items():
        if pattern in sentence:
            if not replacement:
                # Empty replacement means delete/skip this line
                return {
                    "corrected": f"【建议删除】{reason}",
                    "reason": reason,
                }
            corrected = sentence.replace(pattern, replacement)
            return {"corrected": corrected, "reason": reason}

    # Fallback: generic instruction based on tone type
    generic_reasons = {
        "arrogant_comparison": "检测到自大比较表述，建议用客观工程成果替代与他人比较。",
        "informal_filler": "检测到不正式口语化表述，建议删除或替换为专业用语。",
        "unprofessional_judgment": "检测到不专业评价，建议改为客观事实陈述。",
        "defensive_rationalization": "检测到防守推卸语气，建议改为建设性反思。",
        "entitled_attitude": "检测到 entitlement 语气，建议改为积极职业动机。",
        "self_aggrandizement": "检测到自夸表述，建议删除或用具体经历替代。",
    }
    reason = generic_reasons.get(tone_type, f"检测到不当语气（{tone_type}）。{suggestion_hint}")
    return {
        "corrected": f"【LLM 不可用，请在审阅时手动修正】{sentence}",
        "reason": f"{reason}（LLM 不可用，已标记待审阅。）",
    }


def _correct_tone_issues(
    engine: NarrativeEngine,
    tone_checks: list[ResumeToneCheck],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    markdown: str,
) -> list[ResumeToneCorrection]:
    """Correct tone issues with LLM, falling back to heuristics.

    Batches all tone checks into a single LLM call.

    Each correction pairs the original problematic sentence with a
    professional, objective alternative.
    """
    if not tone_checks:
        return []

    corrections: list[ResumeToneCorrection] = []

    # Pre-compute per-item fallbacks
    fallback_results: dict[int, dict] = {}
    for i, tc in enumerate(tone_checks):
        fallback_results[i] = _correct_tone_heuristic(
            {"sentence": tc.sentence, "toneType": tc.tone_type, "suggestionHint": tc.suggestion_hint},
        )

    # Build batch human message
    batch_lines = []
    for i, tc in enumerate(tone_checks):
        batch_lines.append(
            f"{i}. 所属板块：{tc.section}"
            f"\n   原句：{tc.sentence}"
            f"\n   语气问题类型：{tc.tone_type}"
            f"\n   修正方向：{tc.suggestion_hint}"
        )

    rendered = engine.render(
        system_message=TONE_CORRECT_SYSTEM_PROMPT + (
            "\n\n输入是多条需要修正语气的问题表述。请为每条输出修正后的版本。\n"
            '请严格输出 JSON 对象：{"items":[{"index":0,"corrected":"...","reason":""},...]}\n'
            "不要输出解释，只输出 JSON。"
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD 关键词：{', '.join(jd.keywords[:10])}\n"
            f"候选技能：{', '.join(structured.skills[:10])}\n\n"
            "待修正的语气问题：\n"
            + "\n".join(batch_lines)
        ),
        fallback=lambda: json.dumps(
            {"items": [
                {"index": i, "corrected": fb.get("corrected", tc.sentence),
                 "reason": fb.get("reason", "")}
                for i, (tc, fb) in enumerate(zip(tone_checks, [fallback_results[i] for i in range(len(tone_checks))]))
            ]},
            ensure_ascii=False,
        ),
    )

    payload = _extract_json_object(rendered)
    if not payload or "items" not in payload:
        # Full fallback
        for i, tc in enumerate(tone_checks):
            fb = fallback_results[i]
            corrected_text = str(fb.get("corrected", tc.sentence)).strip()
            if corrected_text == tc.sentence or len(corrected_text) < 4:
                continue
            correction_id = f"tone_{hashlib.sha256(corrected_text.encode('utf-8')).hexdigest()[:12]}"
            corrections.append(ResumeToneCorrection(
                original=tc.sentence,
                corrected=corrected_text,
                toneType=tc.tone_type,
                reason=str(fb.get("reason", "")),
                section=tc.section,
                lineIndex=tc.line_index,
                correctionId=correction_id,
            ))
        return corrections

    raw_list = payload["items"]
    if not isinstance(raw_list, list):
        return corrections

    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        if idx is None or not isinstance(idx, int):
            continue
        if idx < 0 or idx >= len(tone_checks):
            continue
        tc = tone_checks[idx]

        corrected_text = str(entry.get("corrected", tc.sentence)).strip()
        reason = str(entry.get("reason", "AI 已将语气修正为更专业的表述。"))

        if corrected_text == tc.sentence or len(corrected_text) < 4:
            continue

        correction_id = f"tone_{hashlib.sha256(corrected_text.encode('utf-8')).hexdigest()[:12]}"
        corrections.append(ResumeToneCorrection(
            original=tc.sentence,
            corrected=corrected_text,
            toneType=tc.tone_type,
            reason=reason,
            section=tc.section,
            lineIndex=tc.line_index,
            correctionId=correction_id,
        ))

    return corrections


_METRIC_PATTERN = re.compile(r"\d+(?:\.\d+)?(?:\s*%|\s*ms|\s*s|\s*秒|\s*QPS|\s*万|\s*个|\s*台|\s*次)?", re.IGNORECASE)


def _extract_claims(bullet: str) -> list[dict[str, Any]]:
    """Extract claims (numbers, tech stacks, project-like names) from a bullet."""
    claims: list[dict[str, Any]] = []
    # Numbers / metrics
    for match in _METRIC_PATTERN.finditer(bullet):
        claims.append({"type": "metric", "value": match.group().strip(), "position": match.start()})
    # Tech stack mentions
    tech_patterns = re.findall(r"(?<![a-zA-Z0-9])(?:Python|Java|Go|Rust|C\+\+|SpringBoot|Spring|Redis|Docker|Kubernetes|MySQL|PostgreSQL|MongoDB|React|Vue|Angular|TensorFlow|PyTorch|Kafka|RabbitMQ|Nginx|AWS|GCP|Azure)(?![a-zA-Z0-9])", bullet, re.IGNORECASE)
    for t in _unique(tech_patterns):
        claims.append({"type": "technology", "value": t, "position": bullet.lower().index(t.lower())})
    # Numbered projects/results
    for match in re.finditer(r"(?:从\d|提升|降低|提高|减少|缩短|达到)\s*\d+", bullet):
        claims.append({"type": "improvement", "value": match.group().strip(), "position": match.start()})
    seen_qualitative: set[str] = set()
    for category, keywords in QUALITATIVE_CLAIM_GROUPS.items():
        for keyword in keywords:
            if keyword in bullet and keyword not in seen_qualitative:
                seen_qualitative.add(keyword)
                claims.append({
                    "type": "qualitative",
                    "category": category,
                    "value": keyword,
                    "position": bullet.index(keyword),
                })
    return claims


def _verify_claim(claim: dict[str, Any], corpus: str) -> bool:
    """Check if a claim is supported by original text corpus."""
    value = claim.get("value", "")
    if claim.get("type") == "metric":
        # Compare whole quantities, including units, without matching substrings.
        def norm_metric(text: str) -> str:
            compact = re.sub(r"\s+", "", text.lower()).replace("％", "%").replace("毫秒", "ms")
            return re.sub(r"(\d)秒", r"\1s", compact)

        quantity = norm_metric(value)
        return any(norm_metric(match.group()) == quantity for match in _METRIC_PATTERN.finditer(corpus))
    if claim.get("type") == "technology":
        name = re.escape(value)
        if value.lower() == "springboot":
            name = r"spring[\s-]*boot"
        return bool(re.search(rf"(?<![a-z0-9]){name}(?![a-z0-9])", corpus, re.I))
    if claim.get("type") == "improvement":
        return value in corpus
    if claim.get("type") == "qualitative":
        return (value in corpus
                or _partial_qualitative_match(value, corpus)
                or _has_related_claim_context(claim.get("category", ""), corpus))
    return False


def _partial_qualitative_match(value: str, corpus: str) -> bool:
    """Fallback partial matching for qualitative claims.

    Extracts meaningful tokens (Chinese words and English terms) from the
    claim value and checks whether most of them appear in the corpus.
    This handles cases where the LLM rephrases a qualitative keyword
    while preserving the same semantic tokens.
    """
    tokens = re.findall(r"[一-鿿]+|[a-zA-Z]\w*", value)
    if not tokens:
        return False
    matched = sum(1 for t in tokens if t.lower() in corpus.lower())
    # Require at least half of the tokens to match
    return matched >= max(1, len(tokens) // 2)


def _has_related_claim_context(category: str, corpus: str) -> bool:
    keywords = QUALITATIVE_CLAIM_GROUPS.get(category, ())
    return any(keyword.lower() in corpus.lower() for keyword in keywords)


# ── Recalibrated risk assessment ──

_CONTRADICT_TECH_ALTERNATIVES: dict[str, list[str]] = {
    # If the optimized text claims tech X, but the original corpus mentions
    # a sibling tech from the same category, that's a contradiction.
    "Python": ["Java", "Go", "Rust", "C++", "C#"],
    "Java": ["Python", "Go", "C#", "Kotlin"],
    "Go": ["Java", "Python", "Rust", "C++"],
    "Rust": ["C++", "C", "Go", "Java"],
    "C++": ["Rust", "Java", "Python", "Go"],
    "MySQL": ["PostgreSQL", "MongoDB", "SQLite", "SQL Server", "Oracle"],
    "PostgreSQL": ["MySQL", "MongoDB", "SQLite"],
    "MongoDB": ["MySQL", "PostgreSQL", "Redis"],
    "Redis": ["Memcached", "MongoDB"],
    "React": ["Vue", "Angular", "Svelte"],
    "Vue": ["React", "Angular", "Svelte"],
    "Angular": ["React", "Vue"],
    "Docker": ["Podman", "containerd", "LXC"],
    "Kubernetes": ["Docker Swarm", "Nomad", "Mesos"],
    "Kafka": ["RabbitMQ", "Pulsar", "NATS"],
    "RabbitMQ": ["Kafka", "Pulsar", "ActiveMQ"],
    "Nginx": ["Apache", "Caddy", "HAProxy"],
    "AWS": ["GCP", "Azure", "阿里云"],
    "GCP": ["AWS", "Azure", "阿里云"],
    "Azure": ["AWS", "GCP"],
}


def _claim_contradicts_corpus(claim: dict[str, Any], corpus: str) -> bool:
    """Check if a claim genuinely contradicts the original corpus.

    This is stricter than mere unverifiability — the claim must directly
    conflict with information in the original (e.g., original says "Java"
    but optimized says "Python"). Simple embellishment without conflict
    is NOT a contradiction.
    """
    claim_type = claim.get("type", "")
    claim_value = str(claim.get("value", "")).strip()
    corpus_lower = corpus.lower()

    if claim_type == "technology":
        # Check if corpus mentions an alternative tech from the same category
        alternatives = _CONTRADICT_TECH_ALTERNATIVES.get(claim_value, [])
        for alt in alternatives:
            if alt.lower() in corpus_lower:
                return True
        return False

    if claim_type in ("metric", "improvement"):
        # Extract numbers and check for order-of-magnitude conflict
        claim_numbers = re.findall(r"\d+(?:\.\d+)?", claim_value)
        corpus_numbers = re.findall(r"\d+(?:\.\d+)?", corpus)
        for cn in claim_numbers:
            cn_val = float(cn)
            for cor_num in corpus_numbers:
                cor_val = float(cor_num)
                if cor_val > 0 and abs(cn_val - cor_val) > 0.01:
                    ratio = cn_val / cor_val
                    # Order-of-magnitude discrepancy (5x+) suggests contradiction
                    if ratio > 5.0 or ratio < 0.2:
                        return True
        return False

    if claim_type == "qualitative":
        # Check semantic opposites
        claim_lower = claim_value.lower()
        opposites = {
            "高并发": ["低并发", "低流量", "小流量", "单机"],
            "大规模": ["小规模", "小型", "微型"],
            "核心": ["边缘", "辅助", "次要"],
            "独立": ["协助", "参与", "辅助"],
            "主导": ["参与", "协助", "配合"],
            "设计": ["照搬", "抄", "复制"],
        }
        for keyword, antonyms in opposites.items():
            if keyword in claim_lower:
                for antonym in antonyms:
                    if antonym in corpus_lower:
                        return True
        return False

    return False


def _fact_check_risk_level(
    unverified_claims: list[dict[str, Any]],
    evidence_snippets: list[str],
    corpus: str,
) -> str:
    """Determine risk level for unverified claims (recalibrated).

    Recalibrated semantics:
      - HIGH:   only when an unverified claim CONTRADICTS the original text
                (e.g., rewrite says "Python" but original says "Java").
                This represents a genuine factual error.
      - MEDIUM: unverifiable embellishments that do NOT contradict the original.
                This covers AI enrichments, creative rephrasing, fabricated
                metrics and added technologies — all expect user review.
      - LOW:    everything verifiable in the original (caller should only
                invoke this function when there ARE unverified claims).
    """
    if not unverified_claims:
        return "low"

    for claim in unverified_claims:
        if _claim_contradicts_corpus(claim, corpus):
            return "high"

    return "medium"


def _normalize_text_for_match(text: str) -> str:
    """Normalize text for fuzzy comparison between optimized and polished text.

    Handles common changes introduced by the LLM polish step:
    - Unicode normalization (NFC)
    - Whitespace trimming
    - Common punctuation variants (—— → -, &/+ → 和, etc.)
    """
    text = unicodedata.normalize("NFC", text).strip()
    # Normalize common punctuation and connector variants
    text = text.replace("——", "--").replace("—", "-")
    text = text.replace("&", "和").replace("+", "和").replace("＋", "和")
    # Normalize whitespace runs
    text = re.sub(r"\s+", " ", text)
    return text


def _lookup_original_text(
    bullet: str,
    opt_to_orig: dict[str, str] | None,
) -> str:
    """Find the original text for a given optimized bullet.

    Tries (in order):
    1. Exact match and simple substring (original heuristic)
    2. Normalized comparison (handles polish-step changes)
    3. difflib.SequenceMatcher fuzzy match (handles larger rephrasing)
    """
    if not opt_to_orig or not bullet:
        return ""

    # Pass 1: exact and substring match (current heuristic)
    for opt_txt, orig_txt in opt_to_orig.items():
        if opt_txt == bullet or (opt_txt and bullet and (opt_txt in bullet or bullet in opt_txt)):
            return orig_txt

    # Pass 2: normalized comparison
    norm_bullet = _normalize_text_for_match(bullet)
    if norm_bullet == bullet:
        norm_bullet = ""  # skip pass 2 if normalization is a no-op
    if norm_bullet:
        for opt_txt, orig_txt in opt_to_orig.items():
            norm_opt = _normalize_text_for_match(opt_txt or "")
            if norm_opt == norm_bullet or (norm_opt and norm_bullet and
                                            (norm_opt in norm_bullet or norm_bullet in norm_opt)):
                return orig_txt

    # Pass 3: fuzzy match with SequenceMatcher
    best_ratio = 0.0
    best_orig = ""
    for opt_txt, orig_txt in opt_to_orig.items():
        if not opt_txt or not bullet:
            continue
        ratio = difflib.SequenceMatcher(None, bullet, opt_txt).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_orig = orig_txt
    if best_ratio >= 0.85 and best_orig:
        return best_orig

    return ""


def _fact_check_optimized(
    markdown: str,
    original_corpus: str,
    opt_to_orig: dict[str, str] | None = None,
    structured_msg: str = "",
    user_evidence_corpus: str = "",
) -> tuple[list[ResumeFactCheck], list[str]]:
    fact_checks: list[ResumeFactCheck] = []
    lines = markdown.splitlines()
    bullet_pattern = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = bullet_pattern.match(line)
        bullet = (match.group(1) if match else stripped).strip()
        if len(bullet) < 4 or re.fullmatch(r"\*\*[^*]+\*\*[：:]?", bullet):
            continue
        claims = _extract_claims(bullet)
        if not claims:
            continue
        original_text = _lookup_original_text(bullet, opt_to_orig)
        source = original_text if len(original_text) >= 6 else original_corpus
        local_corpus = "\n".join(filter(None, [source, user_evidence_corpus]))
        unverified = [c for c in claims if not _verify_claim(c, local_corpus)]
        evidence_snippets = [c["value"] for c in claims if c not in unverified]
        if unverified:
            risk_level = _fact_check_risk_level(unverified, evidence_snippets, local_corpus)
            unverified_snippets = [c["value"] for c in unverified]
            fact_checks.append(ResumeFactCheck(
                bulletIndex=idx,
                originalSentence=bullet,
                optimizedSentence=bullet,
                passed=False,
                riskLevel=risk_level,
                evidenceFound=bool(evidence_snippets),
                evidenceSnippets=evidence_snippets,
                message=f"以下内容缺少对应经历的证据：{', '.join(unverified_snippets)}",
                originalText=original_text,
                unverifiedSnippets=unverified_snippets,
            ))
    unverified_indices = {fc.bullet_index for fc in fact_checks if not fc.passed}
    filtered_lines = [line for idx, line in enumerate(lines) if idx not in unverified_indices]
    return fact_checks, filtered_lines


def _iter_auto_delivery_events(
    *, engine: NarrativeEngine, initial_warnings: list[str], structured: StructuredResume,
    jd: JobDescriptionAnalysis, gap: ResumeGapAnalysis, score_breakdown: ResumeScoreBreakdown,
    base_resume: ResumeVariant, targeted_resume: ResumeVariant, optimized_resume: ResumeVariant,
    modifications: list[ResumeModification], fact_checks: list[ResumeFactCheck], original_corpus: str,
    opt_to_orig: dict[str, str], user_evidence_corpus: str,
    typo_checks: list[ResumeTypoCheck], vague_checks: list[ResumeVagueCheck],
    enrichments: list[ResumeEnrichment], tone_checks: list[ResumeToneCheck],
    tone_corrections: list[ResumeToneCorrection], trace: list[TraceStep], plan: list[str],
    review_session_id: str,
):
    lines = optimized_resume.markdown.splitlines()
    drop_indices: set[int] = set()
    reverted_count = 0
    for fc in fact_checks:
        if fc.passed or not (0 <= fc.bullet_index < len(lines)):
            continue
        original = _bullet_body(fc.original_text).strip()
        if len(original) >= 6 and original in original_corpus:
            lines[fc.bullet_index] = _replace_bullet_body(lines[fc.bullet_index], original)
            reverted_count += 1
        else:
            drop_indices.add(fc.bullet_index)

    candidate_markdown = "\n".join(line for idx, line in enumerate(lines) if idx not in drop_indices)
    remaining_checks, clean_lines = _fact_check_optimized(
        candidate_markdown, original_corpus, user_evidence_corpus=user_evidence_corpus,
    )
    cleaned_markdown = _apply_typo_fixes("\n".join(clean_lines), typo_checks) if typo_checks else "\n".join(clean_lines)
    cleaned_markdown, _ = _final_review(cleaned_markdown)
    final_resume = ResumeVariant(title=optimized_resume.title, markdown=cleaned_markdown)

    norm_final = _normalize_text_for_match(cleaned_markdown)
    kept_modifications = [
        m for m in modifications
        if (m.optimized and _normalize_text_for_match(m.optimized) in norm_final)
        or m.reason == "根据你补充确认的真实经历写入"
    ]
    if reverted_count:
        yield "trace", _completed_step("resume.fact_guard", f"已将 {reverted_count} 处无充分依据的改写恢复原句。")

    ats_keywords, quality_checks, suggestions, ats_step, finalize_step = yield from _iter_final_report(
        engine, initial_warnings, structured, jd, gap, kept_modifications, final_resume,
    )
    quality_checks = [
        f"已拦截或恢复原句 {reverted_count + len(remaining_checks) + len(drop_indices)} 处证据不足表达。" if (reverted_count or remaining_checks or drop_indices) else "所有保留的事实声明均找到对应依据。",
        *quality_checks,
    ][:6]
    all_trace = [*trace, ats_step, finalize_step]
    yield "result", ResumeResponse(
        status="completed", structuredResume=structured, baseResume=base_resume,
        targetedResume=targeted_resume, optimizedResume=final_resume,
        jobDescription=jd, gapAnalysis=gap, modifications=kept_modifications,
        atsKeywords=ats_keywords, qualityChecks=quality_checks, suggestions=suggestions,
        trace=all_trace, warnings=list(dict.fromkeys([*engine.warnings(), *initial_warnings])),
        reviewItems=[], factChecks=fact_checks, typoChecks=typo_checks, vagueChecks=vague_checks,
        enrichments=enrichments, toneChecks=tone_checks, toneCorrections=tone_corrections,
        scoreBreakdown=score_breakdown, needsUserInput=[], reviewSessionId=review_session_id,
        reviewPhase="draft", optimizationPlan=plan,
    )


def _fact_review_item_id(sentence: str) -> str:
    """Stable fact-review id derived from sentence content, not markdown line number."""
    normalized = _sanitize_text(sentence)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return f"fact_{digest}"


def _score_breakdown(
    gap: ResumeGapAnalysis,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    resume_text: str | None,
) -> ResumeScoreBreakdown:
    """Generate structured score breakdown with per-skill evidence."""
    corpus = " ".join([
        resume_text or "",
        structured.summary,
        " ".join(structured.skills),
        " ".join(structured.projects),
        " ".join(structured.experience),
        " ".join(structured.internships),
    ])
    skill_details: list[dict[str, Any]] = []
    for skill in jd.required_skills:
        pattern = re.escape(skill).replace(r"\ ", r"\s*")
        in_corpus = bool(re.search(rf"(?<![a-zA-Z0-9]){pattern}(?![a-zA-Z0-9])", corpus, re.I))
        sentences = []
        match_method = "none"
        if in_corpus:
            for section_text in [structured.summary, *structured.projects, *structured.experience, *structured.internships]:
                if skill.lower() in section_text.lower():
                    sentences.append(section_text[:80])
                    if len(sentences) >= 2:
                        break
            match_method = "exact_skill"
        skill_details.append({
            "skill": skill,
            "status": "matched" if in_corpus else "missing",
            "evidenceSentences": sentences,
            "matchMethod": match_method if in_corpus else "none",
            "reason": "技能关键词命中" if in_corpus else "简历中未发现该技能关键词",
        })
    # Project context-based matching
    for skill in jd.bonus_skills:
        if skill.lower() in corpus.lower() and skill.lower() not in {s["skill"].lower() for s in skill_details}:
            project_matches = [p for p in structured.projects if skill.lower() in p.lower()]
            skill_details.append({
                "skill": skill,
                "status": "matched",
                "evidenceSentences": project_matches[:2],
                "matchMethod": "project_context",
                "reason": "在项目经历中发现该技能",
            })

    score_coverage = 45 + round(45 * (len(gap.matched) / max(1, len(jd.required_skills)))) if jd.required_skills else 60
    has_metric_corpus = _has_metric(corpus)
    score_breakdown_dict = {
        "skillCoverage": score_coverage,
        "projectRelevance": 15 if structured.projects and structured.projects[0] != "补充与你目标岗位最相关的项目成果。" else 5,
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


def _make_input_request(
    field: str, question: str, hint: str, placeholder: str, *,
    project_key: str, project_name: str = "", project_index: int | None = None,
    anchor_text: str = "", legacy_id: str | None = None, request_type: str = "project_detail",
) -> ResumeUserInputRequest:
    return ResumeUserInputRequest(
        id=f"clarify-{hashlib.sha256(f'{project_key}:{field}:{question}'.encode('utf-8')).hexdigest()[:10]}",
        type=request_type, message=question, question=question, fields=[field] if field else [],
        hint=hint, placeholder=placeholder, anchorText=anchor_text or project_name or None,
        projectName=project_name or None, projectIndex=project_index, projectKey=project_key,
        relatedItemId=legacy_id,
    )


def _project_answers(
    project: ProjectEntry, field: str, jd: JobDescriptionAnalysis, source: list[str],
) -> tuple[list[str], list[str]]:
    """Only offer verbatim evidence. Prompts guide typing and are never answers."""
    passages = _unique([p.strip() for p in [*project.bullets, project.description] if p.strip()])
    # Do not turn planned or explicitly unused technologies into factual choices.
    passages = [
        line for line in passages if line in source
        and not re.search(r"待补充|例如|计划|预计|待确认|TODO|[?？]|尚未|未使用|未采用|未完成|没有|不涉及|未上线", line, re.I)
    ]
    body = " ".join([*project.tech_stack, *passages])
    skills = _unique([*jd.required_skills, *jd.bonus_skills])

    def relevance(text: str) -> int:
        return sum(_verify_claim({"type": "technology", "value": skill}, text) for skill in skills)

    if field == "techStack":
        technologies = [c["value"] for c in _extract_claims(body) if c["type"] == "technology"]
        candidates = _unique([*project.tech_stack, *technologies])
    else:
        pattern = (r"完成|验证|通过|发布|验收|投入|实现|解决|支持|修复|节省|减少|加速|缩短"
                   if field == "results" else
                   r"开发|设计|编写|维护|实现|重构|排查|搭建|测试|调试|部署|优化|负责|协助")
        candidates = [p for p in passages if re.search(pattern, p)]
    options = [
        text for text in candidates if 0 < len(text) <= 90 and any(text in line for line in source)
    ]
    options.sort(key=relevance, reverse=True)

    prompts = []
    if field == "results":
        topics = [
            (r"Redis|缓存", "缓存命中率或接口耗时"),
            (r"MySQL|SQL|索引|数据库", "查询耗时或慢查询数量"),
            (r"React|Vue|前端|页面", "首屏加载时间或交互体验"),
            (r"Kafka|消息队列|RabbitMQ", "消息吞吐量或积压情况"),
            (r"检索|RAG|向量库", "检索准确率或召回效果"),
            (r"测试|缺陷", "测试范围或缺陷修复情况"),
        ]
        for pattern, topic in topics:
            if re.search(pattern, body, re.I):
                prompts.append(f"补充{topic}")
        if not prompts:
            prompts = [f"补充「{project.name or '该项目'}」的验收或使用情况"]
    return options[:3], prompts[:2]


def _optimization_plan(
    structured: StructuredResume, outline: ResumeOutline, jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis, missing: ResumeUserInputRequest | None,
) -> tuple[list[str], list[ResumeUserInputRequest]]:
    actions: list[str] = []
    if gap.matched:
        actions.append(f"突出与岗位最相关的经历：{'、'.join(gap.matched[:4])}")
    if gap.weak_expressions or any(re.search(r"参与|协助|配合", p) for p in structured.projects):
        actions.append("把空泛的「参与 / 负责」改成具体模块与个人贡献")
    actions.append("补充你确认的技术细节与项目成果，未确认的数据不写入")
    if gap.missing:
        actions.append(f"JD 中的{'、'.join(gap.missing[:3])}暂无简历依据，不会硬凑关键词")
    else:
        actions.append("最后统一检查事实依据、语言表达与 ATS 可读性")

    if missing:
        key = "new:main-project"
        questions: list[ResumeUserInputRequest] = []
        for field in ("projectName", "responsibilities", "techStack", "results"):
            copy = _QUESTION_COPY[field]
            questions.append(_make_input_request(
                field, copy["question"], copy["hint"], copy["placeholder"],
                project_key=key, request_type="missing_project",
            ))
        return actions, questions

    ranked: list[tuple[float, int, ProjectEntry, list[str], str]] = []
    for index, project in enumerate(outline.projects):
        name = (project.name or "").strip()
        body = " ".join([project.description, *project.tech_stack, *project.bullets]).strip()
        if not name and not body:
            continue
        weak_bullet = next((b for b in project.bullets if re.search(r"参与|协助|配合|负责|做过", b)), "")
        anchor = weak_bullet or (project.bullets[0] if project.bullets else name)
        fields: list[str] = []
        if not re.search(r"[%％]|毫秒|ms\b|QPS|上线|交付|节省|降低|提升|缩短|用户|覆盖|落地", body, re.I):
            fields.append("results")
        if not project.bullets or weak_bullet or len(body) < 50:
            fields.append("responsibilities")
        skills = [s for s in jd.required_skills if _verify_claim({"type": "technology", "value": s}, body)]
        if not skills and jd.required_skills:
            fields.append("techStack")
        if fields:
            score = len(skills) * 10 + len(fields) * 2 - index * 0.01
            ranked.append((-score, index, project, fields, anchor))

    ranked.sort(key=lambda item: item[0])
    questions = []
    per_project: dict[int, int] = {}
    for _, index, project, fields, anchor in ranked:
        name = project.name or "这段项目经历"
        for field in fields:
            if len(questions) >= 4 or per_project.get(index, 0) >= 2:
                continue
            copy = dict(_QUESTION_COPY[field])
            if field == "results" and "Redis" in " ".join(project.bullets):
                copy["question"] = f"在「{name}」里，Redis 具体用在了什么场景？性能或稳定性有什么变化？"
                copy["placeholder"] = "填写真实的缓存场景和效果，没有测量数据也可以描述验证方法。"
            elif field == "results":
                copy["question"] = f"「{name}」最后交付了什么结果？有没有前后对比？"
            elif field == "responsibilities":
                copy["question"] = f"在「{name}」中，你具体承担了哪些工作？"
            elif field == "techStack":
                copy["question"] = f"「{name}」实际用到了哪些核心技术？各自负责什么？"
            structured_index = structured.projects.index(project.name) if project.name and structured.projects.count(project.name) == 1 else index
            question = _make_input_request(
                field, copy["question"], copy["hint"], copy["placeholder"],
                project_key=f"outline:{index}", project_name=name, project_index=index,
                anchor_text=anchor, legacy_id=str(structured_index),
            )
            question.answer_options, question.follow_up_prompts = _project_answers(
                project, field, jd, structured.projects,
            )
            questions.append(question)
            per_project[index] = per_project.get(index, 0) + 1
            if len(questions) >= 4:
                break
        if len(questions) >= 4:
            break

    if not questions:
        questions.append(_make_input_request(
            "", "简历事实和结构已经比较完整，按这份优化计划直接开始？",
            "接下来只做表达优化、事实核验和排版检查，不会改动你的真实经历。", "",
            project_key="confirm:plan", request_type="plan",
        ))
    return actions, questions


def _apply_clarifications(
    structured: StructuredResume,
    outline: ResumeOutline,
    clarifications: list[ResumeClarification],
) -> tuple[StructuredResume, ResumeOutline, list[str], list[ResumeModification]]:
    valid = [
        c for c in clarifications
        if c.answer.strip() and c.field in {"projectName", "techStack", "responsibilities", "results"}
    ]
    if not valid:
        return structured, outline, [], []

    groups: dict[str, list[ResumeClarification]] = {}
    for item in valid:
        key = item.project_key or (f"outline:{item.project_index}" if item.project_index is not None else f"q:{item.question_id}")
        groups.setdefault(key, []).append(item)

    created: dict[str, ProjectEntry] = {}
    evidence_lines: list[str] = []
    extra_modifications: list[ResumeModification] = []
    extra_skills: list[str] = []
    label_prefix = re.compile(r"^(?:个人职责|主要职责|项目职责|职责|项目成果|成果|结果|技术栈|使用技术)\s*[:：]\s*")

    for key, items in groups.items():
        first = items[0]
        entry: ProjectEntry | None = None
        if key.startswith("new:"):
            entry = created.get(key)
            if entry is None:
                entry = ProjectEntry(name="补充项目")
                outline.projects.append(entry)
                created[key] = entry
        else:
            if first.project_index is not None and 0 <= first.project_index < len(outline.projects):
                indexed = outline.projects[first.project_index]
                if not first.project_name or indexed.name == first.project_name:
                    entry = indexed
            if entry is None and first.project_name:
                matches = [p for p in outline.projects if p.name == first.project_name]
                if len(matches) == 1:
                    entry = matches[0]
            if entry is None and not first.project_name and first.project_index is None and len(outline.projects) == 1:
                entry = outline.projects[0]
            if entry is None:
                raise ValueError("无法定位补充内容对应的项目，请重新生成优化计划。")

        for item in items:
            answer = label_prefix.sub("", item.answer.strip()).strip()
            if not answer:
                continue
            if item.field == "projectName":
                entry.name = answer[:80]
            elif item.field == "techStack" and entry is not None:
                tokens = [t for t in _split_tech_tokens(answer) if len(t) <= 32 and (re.search(r"[A-Za-z+#]", t) or len(t) <= 8)]
                if not tokens:
                    tokens = [answer[:40]]
                entry.tech_stack = _unique([*entry.tech_stack, *tokens])
                extra_skills.extend(tokens)
            elif item.field in {"responsibilities", "results"} and entry is not None:
                if answer in entry.bullets:
                    # A selected source sentence indicates emphasis, not a new achievement.
                    entry.bullets.remove(answer)
                    entry.bullets.insert(0, answer)
                    continue
                if answer == entry.description:
                    continue
                entry.bullets.append(answer)
                evidence_lines.append(f"{entry.name}（{item.field}）：{answer}")
                extra_modifications.append(ResumeModification(
                    original=item.original_text or item.project_name or entry.name,
                    optimized=answer,
                    reason="根据你补充确认的真实经历写入",
                    evidence=[answer],
                ))

    project_lines: list[str] = []
    for entry in outline.projects:
        if entry.name:
            project_lines.append(entry.name)
        if entry.tech_stack:
            project_lines.append(" ".join(entry.tech_stack))
        if entry.description:
            project_lines.extend(["项目描述", entry.description])
        if entry.bullets:
            project_lines.extend(["工作内容", *entry.bullets])

    updated_skills = list(structured.skills)
    for skill in extra_skills:
        if skill not in updated_skills:
            updated_skills.append(skill)
    updated_structured = structured.model_copy(update={
        "projects": project_lines,
        "skills": updated_skills,
    })
    return updated_structured, outline, evidence_lines, extra_modifications


def _check_missing_projects(structured: StructuredResume, jd: JobDescriptionAnalysis) -> ResumeUserInputRequest | None:
    """Check if candidate needs to provide project info."""
    has_projects = any(item.strip() and item != "补充与你目标岗位最相关的项目成果。" for item in structured.projects)
    has_experience = bool(structured.experience or structured.internships)
    needs_project = bool(jd.required_skills) and not has_projects and not has_experience
    if needs_project:
        return ResumeUserInputRequest(
            type="missing_project",
            message="目标岗位要求相关项目或实习经历，但简历中缺少项目信息。请补充项目经历，以便生成更有针对性的简历。",
            fields=["projectName", "techStack", "responsibilities", "results"],
        )
    return None


def _quality_checks(
    gap: ResumeGapAnalysis,
    modifications: list[ResumeModification],
    review_checks: list[str],
) -> list[str]:
    checks = [
        "已使用标准 Markdown 标题和项目符号，避免复杂表格，便于 ATS 解析。",
        "未新增未经原文支持的数字结果；缺失量化指标保留为进一步建议。",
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
    if not any(_has_metric(item) for item in [*structured.projects, *structured.experience, *structured.internships]):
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
        responsibilities = _sanitize_text(str(item.get("responsibilities") or item.get("responsibility") or ""))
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


def _merge_user_supplements(structured: StructuredResume, user_supplements: list[dict[str, Any]]) -> StructuredResume:
    supplement_projects = _supplement_project_lines(user_supplements)
    if not supplement_projects:
        return structured
    existing_projects = [
        item for item in structured.projects
        if item and item != "补充与你目标岗位最相关的项目成果。"
    ]
    return structured.model_copy(update={"projects": _unique([*existing_projects, *supplement_projects])})


def iter_resume_events(request: ResumeRequest) -> Iterator[tuple[str, TraceStep | ResumeResponse]]:
    """Resume optimization workflow with two-phase support.

    phase="draft" (default):
        Return needs_input after the base preview if evidence is missing.
        Otherwise prepare a review session or complete the delivery checks.

    phase="finalize":
        Loads draft state by reviewSessionId, applies user review decisions,
        rebuilds optimized resume, re-runs fact/typo checks, and returns
        status="completed" with the final optimizedResume.
    """
    if request.phase == "finalize":
        yield from _iter_finalize_events(request)
    else:
        yield from _iter_draft_events(request)


def _iter_draft_events(request: ResumeRequest) -> Iterator[tuple[str, TraceStep | ResumeResponse]]:
    """Draft phase: generate base + targeted resumes and review items, but no final optimized resume."""
    engine = NarrativeEngine()
    initial_warnings = engine.warnings()
    parse_warnings = list(initial_warnings)
    review_session_id = request.review_session_id or uuid.uuid4().hex[:12]
    logger.info(
        "workflow.resume.draft targetRole=%s targetJobId=%s hasStructured=%s resumeChars=%s mode=%s sessionId=%s",
        request.candidate.target_role,
        request.target_job_id,
        request.structured_resume is not None,
        len(request.resume_text or ""),
        engine.mode,
        review_session_id,
    )

    # ── Phases 1-5: parse → jd_parse → gap_analysis → base_render → targeted_render ──

    # 1. resume.parse
    yield "trace", _running_step("resume.parse", "正在解析简历结构，拆分教育、项目、实习、技能。", [PARSE_RESUME_TOOL.name])
    parse_source: str = "tool"
    _parse_args = {"resume_text": request.resume_text, "candidate": request.candidate.model_dump(by_alias=True)}
    if request.structured_resume and request.structured_resume_edited:
        raw_structured = request.structured_resume.model_dump()
        parse_source = "user_edit"
    elif request.structured_resume and request.resume_asset_id is not None:
        raw_structured = request.structured_resume.model_dump()
        parse_source = "asset"
    elif request.resume_text:
        raw_structured = invoke_tool_logged(
            PARSE_RESUME_TOOL,
            _parse_args,
            source="workflow.resume",
            session_id=request.conversation_session_id,
        )
        parse_source = "tool"
    elif request.structured_resume:
        raw_structured = request.structured_resume.model_dump()
        parse_source = "user_edit"
    else:
        raw_structured = invoke_tool_logged(
            PARSE_RESUME_TOOL,
            _parse_args,
            source="workflow.resume",
            session_id=request.conversation_session_id,
        )
        parse_source = "tool"
    structured = _merge_user_supplements(StructuredResume.model_validate(raw_structured), request.user_supplements)
    if request.plan_mode != "off":
        structured = structured.model_copy(update={
            "projects": [line for line in structured.projects if line != "补充与你目标岗位最相关的项目成果。"],
        })
    outline = build_resume_outline(
        request.resume_text,
        request.candidate,
        None if parse_source == "tool" else structured,
    )
    clarification_modifications: list[ResumeModification] = []
    if request.clarifications:
        structured, outline, evidence_lines, clarification_modifications = _apply_clarifications(
            structured, outline, request.clarifications,
        )
        if evidence_lines:
            request = request.model_copy(update={
                "resume_text": "\n".join(filter(None, [request.resume_text, "用户确认补充：", *evidence_lines])),
                "structured_resume": structured,
                "structured_resume_edited": True,
            })
    parse_step = TraceStep(
        step="resume.parse",
        status="fallback" if parse_warnings else "completed",
        summary="完成简历解析，抽取教育、技能、项目、实习经历等结构化数据。",
        toolCalls=[PARSE_RESUME_TOOL.name],
        warnings=parse_warnings,
        metadata={
            "parseSource": parse_source,
            "reviewSessionId": review_session_id,
            "resumeSnapshot": {
                "phase": "parsed",
                "title": structured.headline or request.candidate.target_role or "简历",
                "structuredSummary": {
                    "headline": structured.headline,
                    "skills": len(structured.skills or []),
                    "education": len(structured.education or []),
                    "projects": len(structured.projects or []),
                    "experience": len(structured.experience or []),
                    "internships": len(structured.internships or []),
                },
            },
        },
    )
    yield "trace", parse_step

    # 2. resume.jd_parse
    yield "trace", _running_step("resume.jd_parse", "正在解析目标岗位 JD（含 JobSnapshot 全文），识别硬性技能、加分项与关键词。")
    auto_job_snapshot, external_jd_warnings = _auto_external_job_snapshot(structured, request)
    if auto_job_snapshot:
        ref = auto_job_snapshot.get("jobRef") or {}
        external_step = _completed_step(
            "resume.external_jd",
            "已自动检索外部岗位 JD："
            f"{auto_job_snapshot.get('title') or request.candidate.target_role}"
            f"{(' · ' + str(auto_job_snapshot.get('company'))) if auto_job_snapshot.get('company') else ''}。",
            external_jd_warnings or None,
        )
        external_step.metadata = {
            "source": auto_job_snapshot.get("source"),
            "provider": ref.get("provider") if isinstance(ref, dict) else None,
            "url": ref.get("url") if isinstance(ref, dict) else None,
            "canonicalJobId": ref.get("canonicalJobId") if isinstance(ref, dict) else None,
        }
        yield "trace", external_step
    else:
        external_step = None
    job_context = _target_job_context(request.target_job_id)
    effective_job = _effective_job_context_for_resume(
        job_context,
        request.job_snapshot or auto_job_snapshot,
        request.candidate.target_role,
    )
    jd = _job_description_analysis_with_llm(engine, effective_job, request.candidate.target_role)
    jd_step = _completed_step("resume.jd_parse", "完成 JD 解析，得到硬性技能、加分项、ATS 关键词和岗位职责。")
    yield "trace", jd_step

    # 3. resume.gap_analysis
    yield "trace", _running_step("resume.gap_analysis", "正在进行简历与 JD 的匹配分析。")
    gap = _gap_analysis_with_llm(engine, structured, jd, request.resume_text)
    score_breakdown = _score_breakdown(gap, structured, jd, request.resume_text)
    gap_step = _completed_step(
        "resume.gap_analysis",
        f"匹配分析完成：匹配度 {gap.score}%，已匹配 {len(gap.matched)} 项，缺失 {len(gap.missing)} 项。",
    )
    yield "trace", gap_step

    # 4. resume.base_render
    yield "trace", _running_step("resume.base_render", "正在生成基础版简历（仅做格式清洗）。")
    base_resume = _build_base_resume(outline, structured, request)
    base_render_step = _completed_step("resume.base_render", "基础版简历完成，仅做结构清洗和 Markdown 标准化。")
    base_render_step.metadata = {
        "resumeSnapshot": {
            "phase": "base",
            "markdown": base_resume.markdown,
            "title": base_resume.title,
        },
    }
    yield "trace", base_render_step

    # resume.user_input_gate
    yield "trace", _running_step("resume.user_input_gate", "正在检查是否需要用户补充信息。")
    missing_project_req = _check_missing_projects(structured, jd)
    needs_user_input: list[ResumeUserInputRequest] = []
    plan: list[str] = []
    if request.plan_mode in {"preview", "chat"}:
        plan, questions = _optimization_plan(structured, outline, jd, gap, missing_project_req)
        needs_user_input = [q for q in questions if request.plan_mode == "preview" or q.request_type != "plan"]
    elif missing_project_req and request.plan_mode != "continue":
        needs_user_input.append(missing_project_req)
    input_gate_step = _completed_step(
        "resume.user_input_gate",
        f"已整理 {len(needs_user_input)} 个关键问题。" if needs_user_input else "证据信息已就绪，开始改写。",
    )
    yield "trace", input_gate_step

    initial_trace = [
        parse_step, *([external_step] if external_step else []), jd_step,
        gap_step, base_render_step, input_gate_step,
    ]
    if needs_user_input:
        yield "result", ResumeResponse(
            status="needs_input", structuredResume=structured, baseResume=base_resume,
            targetedResume=ResumeVariant(title="定制版", markdown=""),
            jobDescription=jd, gapAnalysis=gap, scoreBreakdown=score_breakdown,
            needsUserInput=needs_user_input, suggestions=plan, optimizationPlan=plan,
            chatContext={
                "targetRole": request.candidate.target_role, "targetJobId": request.target_job_id,
                "jobSnapshot": request.job_snapshot, "editInstructions": request.edit_instructions,
            } if request.plan_mode == "chat" else None,
            trace=initial_trace, warnings=[*external_jd_warnings, *engine.warnings()],
        )
        return

    # 5. resume.targeted_render
    yield "trace", _running_step("resume.targeted_render", "正在生成定制版简历（基于 JD 调整排序）。")
    targeted_resume = _build_targeted_resume(engine, outline, structured, jd, gap, request)
    targeted_render_step = _completed_step("resume.targeted_render", "定制版简历完成，已根据 JD 关键词调整技能排序。")
    targeted_render_step.metadata = {
        "resumeSnapshot": {
            "phase": "targeted",
            "markdown": targeted_resume.markdown,
            "title": targeted_resume.title,
        },
    }
    yield "trace", targeted_render_step

    # 6. resume.rewrite — build optimized resume with sections capture for finalize
    yield "trace", _running_step("resume.rewrite", "正在使用动作动词、技术栈和结果表达重写简历内容。")
    optimized_resume, modifications, review_items, raw_sections = _build_optimized_resume_with_sections(
        engine, request, structured, outline, jd,
    )
    modifications.extend(clarification_modifications)
    rewrite_step = _completed_step("resume.rewrite", f"完成内容优化，生成 {len(modifications)} 条修改说明。")
    rewrite_step.metadata = {
        "resumeSnapshot": {
            "phase": "rewritten",
            "markdown": optimized_resume.markdown,
            "title": optimized_resume.title,
            "modificationCount": len(modifications),
        },
    }
    yield "trace", rewrite_step

    # 6.5. resume.vague_detect — detect vague / fluffy content
    yield "trace", _running_step("resume.vague_detect", "正在检测简历中的模糊/空泛表述。")
    vague_checks = _detect_vague_content(engine, optimized_resume.markdown, structured)
    vague_step = _completed_step(
        "resume.vague_detect",
        f"模糊表述检测完成：发现 {len(vague_checks)} 处需要具体化的内容。",
    )
    vague_step.metadata = {"vagueCount": len(vague_checks)}
    yield "trace", vague_step

    # 6.6. resume.enrich — enrich vague content with plausible specifics
    yield "trace", _running_step("resume.enrich", "正在根据原句生成改写建议。")
    enrichments: list[ResumeEnrichment] = []
    if vague_checks:
        enrichments = _enrich_vague_content(engine, vague_checks, structured, jd, optimized_resume.markdown)
        for enrichment in enrichments:
            if request.auto_review:
                optimized_resume.markdown = optimized_resume.markdown.replace(enrichment.original, enrichment.enriched)
                raw_sections = [line.replace(enrichment.original, enrichment.enriched) for line in raw_sections]
            else:
                review_items.append(ResumeReviewItem(
                    id=enrichment.enrichment_id,
                    section=enrichment.section,
                    originalSentence=enrichment.original,
                    suggestedSentence=enrichment.enriched,
                    reason=enrichment.reason,
                    status="pending_review",
                    evidence=enrichment.fabricated_details,
                    riskLevel="low",
                    reviewType="enrichment",
                    index=enrichment.line_index,
                ))
    enrich_step = _completed_step(
        "resume.enrich",
        f"丰富化完成：已为 {len(enrichments)} 处模糊表述生成具体化建议。",
    )
    enrich_step.metadata = {"enrichmentCount": len(enrichments)}
    yield "trace", enrich_step

    # 6.7. resume.tone_check — detect and auto-correct arrogant/boastful/unprofessional tone
    # Corrections are applied directly (tone fixes don't change facts, no review needed).
    yield "trace", _running_step("resume.tone_check", "正在检测并修正简历中的自大/自夸/不专业语气。")
    tone_checks = _detect_tone_issues(engine, optimized_resume.markdown, structured)
    tone_corrections: list[ResumeToneCorrection] = []
    if tone_checks:
        tone_corrections = _correct_tone_issues(
            engine, tone_checks, structured, jd, optimized_resume.markdown,
        )
        for correction in tone_corrections:
            # Apply the correction directly to the markdown
            if correction.original and correction.corrected:
                optimized_resume.markdown = optimized_resume.markdown.replace(
                    correction.original, correction.corrected,
                )
                # Also update raw_sections for consistency in finalize phase
                for i, sec in enumerate(raw_sections):
                    if correction.original in sec:
                        raw_sections[i] = sec.replace(correction.original, correction.corrected)
            modifications.append(ResumeModification(
                original=correction.original,
                optimized=correction.corrected,
                reason=correction.reason,
            ))
    tone_step = _completed_step(
        "resume.tone_check",
        f"语气检测完成：修正 {len(tone_corrections)} 处不当表述。",
    )
    tone_step.metadata = {
        "toneCheckCount": len(tone_checks),
        "toneCorrectionCount": len(tone_corrections),
    }
    yield "trace", tone_step

    # 7. resume.fact_check
    yield "trace", _running_step("resume.fact_check", "正在校验优化内容的事实真实性。")
    original_corpus = " ".join([
        request.resume_text or "",
        structured.summary,
        " ".join(structured.skills),
        " ".join(structured.education),
        " ".join(structured.projects),
        " ".join(structured.experience),
        " ".join(structured.internships),
        " ".join(_supplement_project_lines(request.user_supplements)),
    ])
    # Build mapping from optimized text back to original text for better
    # fact-check display — shows users what their original text actually said.
    opt_to_orig: dict[str, str] = {}
    for m in modifications:
        if m.optimized not in opt_to_orig:
            opt_to_orig[m.optimized] = m.original
    # Also include enrichment mappings so AI-suggested enrichments
    # also show their original vague text as context.
    for enrichment in enrichments:
        if enrichment.enriched not in opt_to_orig:
            opt_to_orig[enrichment.enriched] = enrichment.original
    user_evidence_corpus = "\n".join(c.answer for c in request.clarifications if c.answer.strip())
    fact_checks, _filtered_lines = _fact_check_optimized(
        optimized_resume.markdown, original_corpus, opt_to_orig=opt_to_orig,
        user_evidence_corpus=user_evidence_corpus,
    )
    if fact_checks and not request.auto_review:
        for fc in fact_checks:
            if not fc.passed:
                fact_id = _fact_review_item_id(fc.optimized_sentence)
                review_items.append(ResumeReviewItem(
                    id=fact_id,
                    section="fact_check",
                    originalSentence=fc.original_sentence,
                    suggestedSentence=fc.optimized_sentence,
                    originalText=fc.original_text,
                    addedClaims=fc.unverified_snippets,
                    reviewType="fact_check",
                    reason=fc.message,
                    status="needs_evidence",
                    evidence=fc.evidence_snippets,
                    riskLevel=fc.risk_level,
                    index=fc.bullet_index,
                ))
    blocked_count = len([fc for fc in fact_checks if not fc.passed])
    fact_step = _completed_step(
        "resume.fact_check",
        f"事实校验完成：发现 {len(fact_checks)} 处校验项，{blocked_count} 项无原文证据。",
        [f"{fc.message}" for fc in fact_checks if not fc.passed] or None,
    )
    yield "trace", fact_step

    # 8. resume.typo_check
    yield "trace", _running_step("resume.typo_check", "正在进行错别字与异常字形检测。")
    typo_checks = _detect_typos(optimized_resume.markdown)
    typo_step = _completed_step(
        "resume.typo_check",
        f"错别字检测完成：发现 {len(typo_checks)} 处问题，已自动修复 {sum(1 for c in typo_checks if c.auto_fixed)} 处。",
    )
    yield "trace", typo_step

    if request.auto_review:
        yield from _iter_auto_delivery_events(
            engine=engine, initial_warnings=[*initial_warnings, *external_jd_warnings],
            structured=structured, jd=jd, gap=gap, score_breakdown=score_breakdown,
            base_resume=base_resume, targeted_resume=targeted_resume, optimized_resume=optimized_resume,
            modifications=modifications, fact_checks=fact_checks, original_corpus=original_corpus,
            opt_to_orig=opt_to_orig, user_evidence_corpus=user_evidence_corpus,
            typo_checks=typo_checks, vague_checks=vague_checks,
            enrichments=enrichments, tone_checks=tone_checks, tone_corrections=tone_corrections,
            trace=[*initial_trace, targeted_render_step, rewrite_step, vague_step, enrich_step, tone_step, fact_step, typo_step],
            plan=plan, review_session_id=review_session_id,
        )
        return

    # ── Annotate review items with pagination ──
    total = len(review_items)
    for i, item in enumerate(review_items):
        item.current_index = i
        item.total_count = total

    # ── Store draft state for finalize phase ──
    _store_draft_state(review_session_id, {
        "structured": structured.model_dump(by_alias=True),
        "jd": jd.model_dump(by_alias=True),
        "gap": gap.model_dump(by_alias=True),
        "outline": {"title": outline.title, "gender": outline.gender, "birth_date": outline.birth_date,
                     "homepage": outline.homepage, "education": outline.education,
                     "internships": [{"title": e.title, "date_range": e.date_range, "bullets": e.bullets}
                                     for e in outline.internships],
                     "projects": [{"name": p.name, "description": p.description} for p in outline.projects],
                     "skills": [{"name": s.name, "description": s.description} for s in outline.skills]},
        "base_resume": base_resume.model_dump(by_alias=True),
        "targeted_resume": targeted_resume.model_dump(by_alias=True),
        "modifications": [m.model_dump(by_alias=True) for m in modifications],
        "review_items": [ri.model_dump(by_alias=True) for ri in review_items],
        "vague_checks": [vc.model_dump(by_alias=True) for vc in vague_checks],
        "enrichments": [en.model_dump(by_alias=True) for en in enrichments],
        "tone_checks": [tc.model_dump(by_alias=True) for tc in tone_checks],
        "tone_corrections": [tc.model_dump(by_alias=True) for tc in tone_corrections],
        "resolved_fact_review_ids": [],
        "raw_sections": optimized_resume.markdown.splitlines(),
        "review_preview_markdown": optimized_resume.markdown,
        "title": optimized_resume.title,
        "request": {
            "candidate": request.candidate.model_dump(by_alias=True),
            "target_job_id": request.target_job_id,
            "resume_text": request.resume_text,
            "job_snapshot": request.job_snapshot,
            "conversation_session_id": request.conversation_session_id,
            "resume_asset_id": request.resume_asset_id,
            "structured_resume_edited": request.structured_resume_edited,
        },
    })

    status = "needs_review" if review_items else "completed"
    trace = [
        *initial_trace, targeted_render_step, rewrite_step, vague_step, enrich_step,
        tone_step, fact_step, typo_step,
    ]
    ats_keywords, quality_checks, suggestions = [], [], []
    if not review_items:
        if typo_checks:
            optimized_resume = optimized_resume.model_copy(update={
                "markdown": _apply_typo_fixes(optimized_resume.markdown, typo_checks),
            })
        ats_keywords, quality_checks, suggestions, ats_step, finalize_step = yield from _iter_final_report(
            engine, initial_warnings, structured, jd, gap, modifications, optimized_resume,
        )
        trace.extend([ats_step, finalize_step])

    all_warnings = [*external_jd_warnings, *engine.warnings()]
    yield "result", ResumeResponse(
        status=status,
        structuredResume=structured,
        baseResume=base_resume,
        targetedResume=targeted_resume,
        optimizedResume=optimized_resume if status == "completed" else None,
        reviewPreviewResume=optimized_resume if status != "completed" else None,
        jobDescription=jd,
        gapAnalysis=gap,
        modifications=modifications,
        atsKeywords=ats_keywords,
        qualityChecks=quality_checks,
        suggestions=suggestions,
        trace=trace,
        warnings=all_warnings,
        reviewItems=review_items,
        factChecks=fact_checks,
        typoChecks=typo_checks,
        vagueChecks=vague_checks,
        enrichments=enrichments,
        toneChecks=tone_checks,
        toneCorrections=tone_corrections,
        scoreBreakdown=score_breakdown,
        needsUserInput=needs_user_input,
        reviewSessionId=review_session_id,
        reviewPhase="draft",
        optimizationPlan=plan,
    )
    logger.info(
        "workflow.resume.draft.end status=%s score=%s modifications=%s reviewItems=%s factChecks=%s sessionId=%s",
        status, gap.score, len(modifications), len(review_items), len(fact_checks), review_session_id,
    )


def _iter_final_report(
    engine: NarrativeEngine, initial_warnings: list[str], structured: StructuredResume,
    jd: JobDescriptionAnalysis, gap: ResumeGapAnalysis,
    modifications: list[ResumeModification], optimized_resume: ResumeVariant,
):
    """Run the same delivery checks for automatic and reviewed resumes."""
    # ── 10. resume.ats ──
    yield "trace", _running_step("resume.ats", "正在强化 ATS 关键词并检查缺失词。")
    ats_keywords = _ats_keywords_with_llm(engine, jd, gap, structured)
    ats_step = _completed_step("resume.ats", f"ATS 检查完成，建议关注 {len(ats_keywords)} 个关键词。")
    yield "trace", ats_step

    # ── 11. resume.finalize ──
    yield "trace", _running_step("resume.finalize", "正在生成进一步建议与最终校验。")
    fallback_suggestions = _default_suggestions(jd, gap, modifications, structured)
    generated_suggestions = engine.render(
        system_message="你是一名中文求职简历顾问。请输出简洁、可执行的建议，每行一条，不要写标题，不要虚构经历。",
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"匹配技能：{', '.join(gap.matched) or '未提供'}\n"
            f"缺失技能：{', '.join(gap.missing) or '无'}\n"
            f"弱表达：{'; '.join(gap.weak_expressions[:3]) or '无'}\n"
            f"ATS关键词：{', '.join(ats_keywords[:8]) or '未提供'}\n"
            f"参考表达：{'; '.join(_expression_references(structured.headline, structured)) or '无'}\n"
            "请给出 3 到 4 条进一步优化建议。"
        ),
        fallback=lambda: "\n".join(fallback_suggestions),
    )
    all_warnings = engine.warnings()
    generate_warnings = [warning for warning in all_warnings if warning not in initial_warnings]
    suggestions = _parse_suggestions(generated_suggestions, fallback_suggestions)
    _, review_checks = _final_review(optimized_resume.markdown)
    quality_checks = _quality_checks_with_llm(engine, gap, modifications, review_checks, optimized_resume)
    finalize_step = _completed_step("resume.finalize", "完成最终输出与真实性/结构校验。", generate_warnings)
    finalize_step.metadata = {"resumeSnapshot": {
        "phase": "finalized", "title": optimized_resume.title,
        "markdown": optimized_resume.markdown, "modificationCount": len(modifications),
    }}
    yield "trace", finalize_step

    return ats_keywords, quality_checks, suggestions, ats_step, finalize_step


def _iter_finalize_events(request: ResumeRequest) -> Iterator[tuple[str, TraceStep | ResumeResponse]]:
    """Finalize phase: apply review decisions and build the final optimized resume."""
    engine = NarrativeEngine()
    initial_warnings = engine.warnings()
    logger.info(
        "workflow.resume.finalize sessionId=%s decisions=%s supplements=%s",
        request.review_session_id,
        len(request.review_decisions),
        len(request.user_supplements),
    )

    # ── Load draft state ──
    draft_state = _load_draft_state(request.review_session_id or "")
    if draft_state is None:
        yield "result", ResumeResponse(
            status="needs_review",
            structuredResume=StructuredResume(
                headline="", summary="", skills=[], education=[], projects=[], experience=[], internships=[],
            ),
            baseResume=ResumeVariant(title="错误", markdown=""),
            targetedResume=ResumeVariant(title="错误", markdown=""),
            optimizedResume=None,
            jobDescription=JobDescriptionAnalysis(requiredSkills=[], bonusSkills=[], keywords=[], responsibilities=[]),
            gapAnalysis=ResumeGapAnalysis(matched=[], missing=[], weakExpressions=[], score=0),
            modifications=[],
            atsKeywords=[],
            qualityChecks=[],
            suggestions=["草稿会话已过期，请重新生成草稿。"],
            trace=[],
            warnings=["draft session expired or not found"],
            reviewItems=[],
            factChecks=[],
            typoChecks=[],
            vagueChecks=[],
            enrichments=[],
            scoreBreakdown=None,
            needsUserInput=[],
            reviewSessionId=None,
            reviewPhase="draft",
        )
        return

    structured = StructuredResume.model_validate(draft_state["structured"])
    jd = JobDescriptionAnalysis.model_validate(draft_state["jd"])
    gap = ResumeGapAnalysis.model_validate(draft_state["gap"])
    base_resume = ResumeVariant.model_validate(draft_state["base_resume"])
    targeted_resume = ResumeVariant.model_validate(draft_state["targeted_resume"])
    review_items_for_trace = [
        ResumeReviewItem.model_validate(ri) if isinstance(ri, dict) else ri
        for ri in draft_state.get("review_items", [])
    ]
    # Extract vague_checks and enrichments from draft state for pass-through
    stored_vague_checks: list[ResumeVagueCheck] = [
        ResumeVagueCheck.model_validate(vc) if isinstance(vc, dict) else vc
        for vc in draft_state.get("vague_checks", [])
    ]
    stored_enrichments: list[ResumeEnrichment] = [
        ResumeEnrichment.model_validate(en) if isinstance(en, dict) else en
        for en in draft_state.get("enrichments", [])
    ]
    stored_tone_checks: list[ResumeToneCheck] = [
        ResumeToneCheck.model_validate(tc) if isinstance(tc, dict) else tc
        for tc in draft_state.get("tone_checks", [])
    ]
    stored_tone_corrections: list[ResumeToneCorrection] = [
        ResumeToneCorrection.model_validate(tc) if isinstance(tc, dict) else tc
        for tc in draft_state.get("tone_corrections", [])
    ]

    yield "trace", _completed_step("resume.parse", "从草稿会话恢复已解析简历。")

    # ── 6. resume.rewrite (apply decisions) ──
    yield "trace", _running_step("resume.rewrite", "正在应用审阅决策并重新组装优化版简历。")
    optimized_resume, modifications, updated_review_items, raw_sections = _apply_review_decisions(
        engine, draft_state, request.review_decisions, request.user_supplements,
    )
    rewrite_step = _completed_step("resume.rewrite", f"审阅决策已应用，共处理 {len(request.review_decisions)} 条决策。")
    rewrite_step.metadata = {
        "resumeSnapshot": {
            "phase": "rewritten",
            "markdown": optimized_resume.markdown,
            "title": optimized_resume.title,
            "modificationCount": len(modifications),
        },
    }
    yield "trace", rewrite_step

    # ── 7. resume.fact_check ──
    yield "trace", _running_step("resume.fact_check", "正在校验最终版简历的事实真实性。")
    req_state = draft_state.get("request", {})
    original_resume_text = req_state.get("resume_text") or request.resume_text or ""
    # Collect supplementText from draft review_items so the fact checker
    # recognises evidence the user already submitted via the rewrite API.
    # Without this, rewritten claims may be flagged as unverifiable even
    # though the user provided supporting details in a prior review round.
    draft_supplement_texts: list[str] = []
    for ri in review_items_for_trace:
        st = (ri.supplement_text or "").strip()
        if st:
            draft_supplement_texts.append(st)
    # Also collect supplementText from the current finalize request's
    # review_decisions so claims rewritten with user-supplemented evidence
    # in this round are not flagged as unverifiable.
    finalize_supplement_texts: list[str] = []
    for d in request.review_decisions:
        if d.decision == "supplement" and (d.supplement_text or "").strip():
            finalize_supplement_texts.append(d.supplement_text.strip())
    original_corpus = " ".join([
        original_resume_text,
        structured.summary,
        " ".join(structured.skills),
        " ".join(structured.education),
        " ".join(structured.projects),
        " ".join(structured.experience),
        " ".join(structured.internships),
        " ".join(_supplement_project_lines(request.user_supplements)),
        " ".join(draft_supplement_texts),
        " ".join(finalize_supplement_texts),
    ])
    # Build opt→orig mapping from modifications for fact-check display
    opt_to_orig: dict[str, str] = {}
    for m in modifications:
        if m.optimized not in opt_to_orig:
            opt_to_orig[m.optimized] = m.original
    fact_checks, _filtered_lines = _fact_check_optimized(
        optimized_resume.markdown, original_corpus, opt_to_orig=opt_to_orig,
    )
    # ── Dedup new fact_check items against already-processed decisions ──
    resolved_fact_ids: set[str] = {
        str(item)
        for item in draft_state.get("resolved_fact_review_ids", [])
        if str(item).strip()
    }
    processed_ids: set[str] = {d.item_id for d in request.review_decisions} | resolved_fact_ids
    # Build set of normalized rejected sentences to avoid re-surfacing.
    # Use both the previously persisted item state and decisions applied in
    # this finalize call, because the draft state may not yet include the
    # current turn's decisions.
    rejected_norm_sentences: set[str] = set()
    for ri in review_items_for_trace:
        if ri.decision == "reject" and ri.original_sentence:
            rejected_norm_sentences.add(_sanitize_text(ri.original_sentence))
            rejected_norm_sentences.add(_sanitize_text(ri.suggested_sentence))
    for ri in updated_review_items:
        if ri.decision == "reject":
            rejected_norm_sentences.add(_sanitize_text(ri.original_sentence))
            rejected_norm_sentences.add(_sanitize_text(ri.suggested_sentence))

    # Block claims without evidence, skipping already-processed IDs and
    # sentences that were already rejected
    blocked_fact_ids = {
        _fact_review_item_id(fc.optimized_sentence) for fc in fact_checks
        if not fc.passed
        and _fact_review_item_id(fc.optimized_sentence) not in processed_ids
        and _sanitize_text(fc.optimized_sentence) not in rejected_norm_sentences
    }
    remaining_review = [ri for ri in updated_review_items if ri.id not in blocked_fact_ids]
    if blocked_fact_ids:
        for fc in fact_checks:
            fc_id = _fact_review_item_id(fc.optimized_sentence)
            if (not fc.passed and fc_id not in processed_ids
                    and _sanitize_text(fc.optimized_sentence) not in rejected_norm_sentences
                    and fc_id not in {ri.id for ri in remaining_review}):
                remaining_review.append(ResumeReviewItem(
                    id=fc_id,
                    section="fact_check",
                    originalSentence=fc.original_sentence,
                    suggestedSentence=fc.optimized_sentence,
                    originalText=fc.original_text,
                    addedClaims=fc.unverified_snippets,
                    reviewType="fact_check",
                    reason=fc.message,
                    status="needs_evidence",
                    evidence=fc.evidence_snippets,
                    riskLevel=fc.risk_level,
                    index=fc.bullet_index,
                    currentIndex=len(remaining_review),
                    totalCount=len(remaining_review) + 1,
                ))
    fact_step = _completed_step(
        "resume.fact_check",
        f"事实校验完成：发现 {len(fact_checks)} 处校验项。",
        [f"{fc.message}" for fc in fact_checks if not fc.passed] or None,
    )
    yield "trace", fact_step

    # ── 8. resume.typo_check ──
    yield "trace", _running_step("resume.typo_check", "正在进行错别字与异常字形检测。")
    typo_checks = _detect_typos(optimized_resume.markdown)
    if typo_checks:
        corrected = _apply_typo_fixes(optimized_resume.markdown, typo_checks)
        optimized_resume = ResumeVariant(title=optimized_resume.title, markdown=corrected)
    typo_step = _completed_step(
        "resume.typo_check",
        f"错别字检测完成：发现 {len(typo_checks)} 处问题，已自动修复 {sum(1 for c in typo_checks if c.auto_fixed)} 处。",
    )
    typo_step.metadata = {
        "resumeSnapshot": {
            "phase": "finalized",
            "markdown": optimized_resume.markdown,
            "title": optimized_resume.title,
            "typoFixCount": sum(1 for c in typo_checks if c.auto_fixed),
        },
    }
    yield "trace", typo_step

    ats_keywords, quality_checks, suggestions, ats_step, finalize_step = yield from _iter_final_report(
        engine, initial_warnings, structured, jd, gap, modifications, optimized_resume,
    )
    all_warnings = engine.warnings()

    unresolved_review = [
        ri for ri in remaining_review
        if ri.status in ("needs_evidence", "pending_review")
    ]

    # ── Annotate current unresolved review queue ──
    total = len(unresolved_review)
    for i, item in enumerate(unresolved_review):
        item.current_index = i
        item.total_count = total

    # ── Determine final status ──
    has_unresolved = bool(unresolved_review)
    for decision in request.review_decisions:
        if decision.item_id.startswith("fact_") and decision.decision in {"accept", "reject"}:
            resolved_fact_ids.add(decision.item_id)
    if has_unresolved:
        final_status = "needs_review"
        # Write back to draft session so rewrite endpoint and subsequent finalize
        # calls can find the new fact_check items
        if request.review_session_id:
            # Update draft state with new review items and markdown
            current_draft = _load_draft_state(request.review_session_id)
            if current_draft:
                current_draft["review_items"] = [ri.model_dump(by_alias=True) for ri in unresolved_review]
                current_draft["resolved_fact_review_ids"] = sorted(resolved_fact_ids)
                current_draft["review_preview_markdown"] = optimized_resume.markdown
                current_draft["raw_sections"] = optimized_resume.markdown.splitlines()
                _store_draft_state(request.review_session_id, current_draft)
    else:
        final_status = "completed"
        if request.review_session_id:
            current_draft = _load_draft_state(request.review_session_id)
            if current_draft:
                current_draft["review_items"] = []
                current_draft["resolved_fact_review_ids"] = sorted(resolved_fact_ids)
                current_draft["review_preview_markdown"] = optimized_resume.markdown
                current_draft["raw_sections"] = optimized_resume.markdown.splitlines()
                _store_draft_state(request.review_session_id, current_draft)

    trace = [
        TraceStep(step="resume.parse", status="completed", summary="从草稿恢复。"),
        rewrite_step, fact_step, typo_step, ats_step, finalize_step,
    ]
    yield "result", ResumeResponse(
        status=final_status,
        structuredResume=structured,
        baseResume=base_resume,
        targetedResume=targeted_resume,
        optimizedResume=optimized_resume if final_status == "completed" else None,
        reviewPreviewResume=optimized_resume if final_status != "completed" else None,
        jobDescription=jd,
        gapAnalysis=gap,
        modifications=modifications,
        atsKeywords=ats_keywords,
        qualityChecks=quality_checks,
        suggestions=suggestions,
        trace=trace,
        warnings=all_warnings,
        reviewItems=unresolved_review if final_status != "completed" else updated_review_items,
        factChecks=fact_checks,
        typoChecks=typo_checks,
        vagueChecks=stored_vague_checks,
        enrichments=stored_enrichments,
        toneChecks=stored_tone_checks,
        toneCorrections=stored_tone_corrections,
        scoreBreakdown=None,
        needsUserInput=[],
        reviewSessionId=request.review_session_id,
        reviewPhase="supplementary" if final_status == "needs_review" else "draft",
    )
    logger.info(
        "workflow.resume.finalize.end status=%s modifications=%s suggestions=%s reviewItems=%s factChecks=%s",
        final_status, len(modifications), len(suggestions), len(remaining_review), len(fact_checks),
    )


def run_resume(request: ResumeRequest) -> ResumeResponse:
    final_result: ResumeResponse | None = None
    for event, payload in iter_resume_events(request):
        if event == "result":
            final_result = payload

    if final_result is None:
        raise ValueError("Resume workflow did not produce a result")

    return final_result
