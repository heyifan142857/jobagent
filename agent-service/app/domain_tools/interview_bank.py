from __future__ import annotations

from typing import Any

from ..data_store import get_data_store
from ..job_identity import utc_now_iso


def interview_text_blob(row: dict[str, Any]) -> str:
    parts = [
        str(row.get("company") or ""),
        str(row.get("role") or ""),
        str(row.get("topic") or ""),
        str(row.get("summary") or ""),
        str(row.get("question") or ""),
        " ".join(row.get("tags") or []),
    ]
    for fu in row.get("followUps") or []:
        parts.append(str(fu))
    if row.get("probeIfBrief"):
        parts.append(str(row.get("probeIfBrief")))
    return " ".join(parts).lower()


def score_interview_row(row: dict[str, Any], query_lower: str, filter_company: str | None, filter_role: str | None) -> int:
    score = interview_text_blob(row).count(query_lower) * 8 if query_lower else 0
    blob = interview_text_blob(row)
    if query_lower and query_lower in blob:
        score += 20
    fc = (filter_company or "").strip().lower()
    if fc and fc in str(row.get("company") or "").lower():
        score += 25
    fr = (filter_role or "").strip().lower()
    if fr and fr in str(row.get("role") or "").lower():
        score += 25
    return score


def search_interview_experiences(
    query: str,
    company: str | None = None,
    role: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Search mock interview experience posts (data/interview_experiences_mock.json)."""
    rows = get_data_store().load_interview_experiences_mock()
    query_lower = (query or "").strip().lower()
    scored: list[tuple[int, dict[str, Any]]] = []
    for row in rows:
        scored.append((score_interview_row(row, query_lower, company, role), row))
    scored.sort(key=lambda x: x[0], reverse=True)
    items_out: list[dict[str, Any]] = []
    for _, row in scored[:limit]:
        item = dict(row)
        item.setdefault("source", "mock-interview-bank")
        item.setdefault("fetchedAt", utc_now_iso())
        items_out.append(item)
    warnings: list[str] = []
    if not rows:
        warnings.append("interview_experiences_mock.json 为空或不存在")
    return {"items": items_out, "count": len(items_out), "query": query or "", "warnings": warnings}


def interview_bank_role_filter(query_lower: str) -> str | None:
    """Use role metadata to lift relevance for role-specific question-bank rows."""
    if not query_lower:
        return None
    if any(x in query_lower for x in ("前端", "react", "vue", "typescript", "webpack", "vite", "web", "ui", "h5")):
        return "前端"
    if "测试" in query_lower or query_lower.startswith("qa"):
        return "测试"
    if "java" in query_lower or "spring" in query_lower:
        return "java"
    if "python" in query_lower or "fastapi" in query_lower or "django" in query_lower:
        return "python"
    if ("go" in query_lower or "golang" in query_lower) and any(x in query_lower for x in ("后端", "服务", "并发", "工程师")):
        return "go"
    if any(x in query_lower for x in ("大模型", "llm", "agent", "rag", "算法")):
        return "大模型"
    return None


def search_interview_questions(
    query: str,
    topic: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """Search mock interview question bank (data/interview_questions_mock.json)."""
    rows = get_data_store().load_interview_questions_mock()
    query_lower = (query or "").strip().lower()
    topic_lower = (topic or "").strip().lower()
    role_filter = interview_bank_role_filter(query_lower)
    scored: list[tuple[int, dict[str, Any]]] = []
    for row in rows:
        base = score_interview_row(row, query_lower, None, role_filter)
        blob = interview_text_blob(row)
        if topic_lower and topic_lower in blob:
            base += 18
        scored.append((base, row))
    scored.sort(key=lambda x: x[0], reverse=True)
    items_out: list[dict[str, Any]] = []
    for _, row in scored[:limit]:
        item = dict(row)
        item.setdefault("source", "mock-interview-bank")
        item.setdefault("fetchedAt", utc_now_iso())
        items_out.append(item)
    warnings: list[str] = []
    if not rows:
        warnings.append("interview_questions_mock.json 为空或不存在")
    return {"items": items_out, "count": len(items_out), "query": query or "", "warnings": warnings}


def infer_job_family(target_role: str) -> str:
    role = target_role.lower()
    mapping = [
        ("前端", "前端"),
        ("react", "前端"),
        ("javascript", "前端"),
        ("typescript", "前端"),
        ("移动端", "前端"),
        ("android", "前端"),
        ("ios", "前端"),
        ("flutter", "前端"),
        ("客户端", "前端"),
        ("后端", "后端"),
        ("java", "后端"),
        ("spring", "后端"),
        ("go", "后端"),
        ("全栈", "后端"),
        ("测试", "后端"),
        ("运维", "后端"),
        ("devops", "后端"),
        ("sre", "后端"),
        ("安全", "后端"),
        ("嵌入式", "后端"),
        ("agent", "AI"),
        ("ai", "AI"),
        ("python", "AI"),
        ("算法", "AI"),
        ("机器学习", "AI"),
        ("nlp", "AI"),
        ("推荐", "AI"),
        ("视觉", "AI"),
        ("产品", "产品"),
        ("运营", "产品"),
        ("客户成功", "产品"),
        ("解决方案", "产品"),
        ("实施", "产品"),
        ("项目", "产品"),
        ("人力", "产品"),
        ("销售", "产品"),
        ("数据", "数据"),
        ("bi", "数据"),
        ("风控", "数据"),
        ("商业", "数据"),
    ]
    for keyword, family in mapping:
        if keyword in role:
            return family
    return "通用"


_INTERVIEW_QUESTION_FALLBACKS: list[str] = [
    "请举一个你主导或深度参与的技术方案，说明背景、你的职责、关键难点与量化结果。",
    "描述一次线上故障或严重 Bug 的排查过程：如何定位根因、如何止损与复盘。",
    "你如何把业务需求拆解为可交付的技术任务？举一个跨团队协作的例子。",
    "请谈谈你在性能或稳定性上做过的优化，指标前后对比如何衡量。",
    "如果需求在开发中途发生重大变更，你会如何调整计划并与干系人沟通。",
    "你最近学习的一项新技术是什么，如何评估是否引入到现有项目中。",
]


def pick_interview_questions(target_role: str, count: int = 3) -> list[str]:
    """Return question stems; pad with generic prompts until ``count``."""
    templates = get_data_store().load_interview_templates()
    family = infer_job_family(target_role)
    selected: list[str] = [str(q).strip() for q in (templates.get(family, []) + templates.get("通用", [])) if str(q).strip()]
    out: list[str] = list(selected[:count])
    i = 0
    while len(out) < count:
        out.append(_INTERVIEW_QUESTION_FALLBACKS[i % len(_INTERVIEW_QUESTION_FALLBACKS)])
        i += 1
    return out[:count]

