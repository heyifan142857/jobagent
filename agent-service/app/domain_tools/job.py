from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any

from ..config import get_settings
from ..data_store import get_data_store
from ..external_jobs_http import fetch_job_detail_via_http, search_jobs_via_http
from ..job_identity import (
    PROVIDER_LOCAL,
    build_job_snapshot,
    job_ref_from_external_row,
    job_ref_from_local_job,
)
from ..models import CandidateProfile, JobPosting, StructuredResume
from ..role_family import is_job_role_compatible, is_search_hard_excluded
from .helpers import normalize_skill
from ..zizai_jobs import apply_zizai_work, fetch_zizai_work_list

logger = logging.getLogger(__name__)

# Allows get_job_detail(canonical) to resolve rows returned by HTTP search but
# not persisted in local JSON.
_EXTERNAL_JOB_BY_CANONICAL: dict[str, dict[str, Any]] = {}
_MAX_CANONICAL_JOB_CACHE = 300


def remember_external_rows_for_canonical_lookup(raw_rows: Iterable[dict[str, Any]]) -> None:
    for raw in raw_rows:
        try:
            ref = job_ref_from_external_row(raw)
        except Exception:
            continue
        cid = ref.get("canonicalJobId")
        if isinstance(cid, str) and cid:
            _EXTERNAL_JOB_BY_CANONICAL[cid] = raw
    while len(_EXTERNAL_JOB_BY_CANONICAL) > _MAX_CANONICAL_JOB_CACHE:
        _EXTERNAL_JOB_BY_CANONICAL.pop(next(iter(_EXTERNAL_JOB_BY_CANONICAL)))


_RE_QUERY_SPLIT = re.compile(r"[\s/／|，,、；;]+")


def _query_match_tokens(query_lower: str) -> set[str]:
    """Tokenize CN/EN role queries so titles like「高级前端开发」能命中「前端工程师」。"""
    tokens: set[str] = set()
    q = (query_lower or "").strip().lower()
    if not q:
        return tokens
    if len(q) >= 2:
        tokens.add(q)
    for part in _RE_QUERY_SPLIT.split(q):
        part = part.strip()
        if len(part) >= 2:
            tokens.add(part)
    for marker in (
        "前端", "后端", "全栈", "测试", "运维", "算法", "数据", "android", "ios",
        "java", "python", "go", "golang", "react", "vue", "typescript", "javascript",
        "工程师", "开发",
    ):
        if marker in q:
            tokens.add(marker)
    for i in range(len(q) - 1):
        bigram = q[i : i + 2].strip()
        if len(bigram) >= 2 and not bigram.isspace():
            tokens.add(bigram)
    return tokens


def job_search_score(
    job: JobPosting,
    query_lower: str,
    wanted: set[str],
    preferred_city: str | None = None,
    *,
    candidate_role: str | None = None,
) -> int:
    if candidate_role and is_search_hard_excluded(candidate_role, job.title, job.job_type):
        return -100

    score = 0
    title_lower = job.title.lower()
    job_type_lower = job.job_type.lower()
    query_tokens = _query_match_tokens(query_lower)
    if query_lower in title_lower or query_lower in job_type_lower:
        score += 35
    elif any(token in title_lower or token in job_type_lower for token in query_tokens if len(token) >= 2):
        score += 20
    elif any(token in title_lower for token in query_tokens if len(token) >= 2):
        score += 12

    overlap = wanted.intersection({normalize_skill(skill) for skill in job.skills if normalize_skill(skill)})
    score += len(overlap) * 12
    score += sum(4 for tag in job.tags if query_lower in tag.lower())
    if preferred_city and job.city and preferred_city.strip() == job.city.strip():
        score += 20
    return score


def _rank_raw_job_rows(
    raw_list: list[dict[str, Any]],
    *,
    query: str,
    preferred_skills: list[str],
    limit: int,
    preferred_city: str | None,
    candidate_role: str | None,
    min_score: int,
    job_ref_builder,
) -> list[dict[str, Any]]:
    query_lower = query.lower()
    role_hint = (candidate_role or query).strip()
    wanted = {normalize_skill(skill) for skill in preferred_skills if normalize_skill(skill)}
    scored: list[tuple[int, dict[str, Any]]] = []
    for raw in raw_list:
        job = JobPosting.model_validate(raw)
        score = job_search_score(job, query_lower, wanted, preferred_city, candidate_role=role_hint)
        if score < min_score:
            continue
        scored.append((score, raw))
    scored.sort(key=lambda item: item[0], reverse=True)
    results: list[dict[str, Any]] = []
    for _score, raw in scored:
        row = JobPosting.model_validate(raw).model_dump(by_alias=True)
        row["jobRef"] = job_ref_builder(raw)
        results.append(row)
        if len(results) >= limit:
            break
    return results


def search_jobs(
    query: str,
    preferred_skills: list[str],
    limit: int = 15,
    preferred_city: str | None = None,
    *,
    candidate_role: str | None = None,
) -> list[dict]:
    """Search local job postings by target role and preferred skills."""
    jobs = get_data_store().load_jobs()
    raw_list = [job.model_dump(by_alias=True) for job in jobs]
    results = _rank_raw_job_rows(
        raw_list,
        query=query,
        preferred_skills=preferred_skills,
        limit=limit,
        preferred_city=preferred_city,
        candidate_role=candidate_role,
        min_score=8,
        job_ref_builder=lambda raw: job_ref_from_local_job({**raw, "job_id": raw["id"]}),
    )
    logger.info(
        "tool.search_jobs query=%s preferredSkills=%s limit=%s totalJobs=%s resultIds=%s",
        query,
        len(preferred_skills),
        limit,
        len(jobs),
        [job["id"] for job in results],
    )
    return results


def _external_fetch_limit(requested_limit: int) -> int:
    return min(50, max(requested_limit, 15) * 2)


def search_external_jobs(
    query: str,
    preferred_skills: list[str],
    limit: int = 15,
    preferred_city: str | None = None,
    *,
    candidate_role: str | None = None,
) -> dict[str, Any]:
    """Search external job postings: real HTTP API if configured, else data/external_jobs_mock.json."""
    from ..job_search_cache import build_search_cache_key, get_cached_search, set_cached_search

    settings = get_settings()
    cache_ttl = float(getattr(settings, "external_jobs_search_cache_ttl_seconds", 300.0))
    cache_key = build_search_cache_key(keyword=query, limit=limit, source="external_search")
    cached = get_cached_search(cache_key, ttl_seconds=cache_ttl)
    if cached is not None:
        jobs, cache_warnings = cached
        return {
            "jobs": jobs,
            "count": len(jobs),
            "query": query,
            "warnings": [*cache_warnings, "命中岗位搜索缓存（5 分钟内同关键词复用）。"],
        }

    if not _agent_tool_enabled("search_external_jobs"):
        logger.info("tool.search_external_jobs disabled_by_agent_tool_config query=%s", query)
        return {
            "jobs": [],
            "count": 0,
            "query": query,
            "warnings": ["外部岗位检索已在工具管理中关闭，已改用本地岗位库。"],
            "source": "disabled",
        }
    store = get_data_store()
    warnings: list[str] = []
    raw_list: list[dict[str, Any]] = []
    source = "mock"

    fetch_limit = _external_fetch_limit(limit)
    zai_key = (settings.zai_api_key or "").strip()
    use_zizai = settings.zizai_jobs_enabled and bool(zai_key)
    if use_zizai:
        source = "zizai"
        logger.info(
            "tool.search_external_jobs provider=zizai.work keyword=%s limit=%s fetchLimit=%s base=%s",
            query[:80],
            limit,
            fetch_limit,
            (settings.zizai_api_base_url or "")[:64],
        )
        raw_list, zw = fetch_zizai_work_list(settings, keyword=query, limit=fetch_limit)
        warnings.extend(zw)
        if raw_list:
            logger.info("tool.search_external_jobs zizai.ok raw=%s", len(raw_list))
        else:
            logger.warning(
                "tool.search_external_jobs zizai.empty_or_failed warnings=%s",
                zw,
            )
            warnings.append("自在招聘 API 无可用结果或调用失败，未使用本地 mock 数据。")
            raw_list = []
    elif settings.external_jobs_http_enabled and (settings.external_jobs_search_url or "").strip():
        source = "http"
        if zai_key and not settings.zizai_jobs_enabled:
            logger.info(
                "tool.search_external_jobs skip_zizai (ZIZAI_JOBS_ENABLED=false) using EXTERNAL_JOBS HTTP"
            )
        http_rows, http_warnings = search_jobs_via_http(
            settings,
            query=query,
            preferred_skills=preferred_skills,
            limit=fetch_limit,
        )
        warnings.extend(http_warnings)
        if http_rows:
            raw_list = http_rows
        else:
            warnings.append("外部岗位 HTTP 无可用结果或调用失败，未使用本地 mock 数据。")
            raw_list = []
    else:
        source = "mock"
        if settings.zizai_jobs_enabled and not zai_key:
            logger.warning("tool.search_external_jobs missing ZAI_API_KEY - using mock external_jobs_mock.json")
            warnings.append("未配置 ZAI_API_KEY，当前使用本地外部岗位 mock；如需真实自在招聘岗位，请在 agent-service/.env 配置 ZAI_API_KEY。")
        elif not settings.zizai_jobs_enabled:
            logger.debug("tool.search_external_jobs ZIZAI_JOBS_ENABLED=false - using mock external_jobs_mock.json")
        raw_list = store.load_external_mock_jobs_raw()

    remember_external_rows_for_canonical_lookup(raw_list)

    rank_min_score = 0 if source in {"zizai", "http"} else 8
    results = _rank_raw_job_rows(
        raw_list,
        query=query,
        preferred_skills=preferred_skills,
        limit=limit,
        preferred_city=preferred_city,
        candidate_role=candidate_role,
        min_score=rank_min_score,
        job_ref_builder=job_ref_from_external_row,
    )
    logger.info(
        "tool.search_external_jobs query=%s source=%s preferredSkills=%s limit=%s rawCount=%s resultIds=%s",
        query,
        source,
        len(preferred_skills),
        limit,
        len(raw_list),
        [j.get("id") for j in results],
    )
    if not raw_list and not warnings:
        warnings.append("external_jobs_mock.json 为空或不存在，返回空列表")
    if source in {"zizai", "http"} and raw_list and len(results) < limit:
        warnings.append(
            f"外部 API 返回 {len(raw_list)} 条原始岗位，排序后 {len(results)} 条；"
            f"已达当前关键词/库存上限（目标 {limit} 条）。"
        )
    if results:
        set_cached_search(cache_key, results, warnings, ttl_seconds=cache_ttl)
    return {
        "jobs": results,
        "count": len(results),
        "query": query,
        "warnings": warnings,
        "source": source,
    }


def _agent_tool_enabled(tool_name: str) -> bool:
    try:
        from ..agent.tool_management import enabled_agent_tool_names

        return tool_name in enabled_agent_tool_names()
    except Exception:
        return True


def resolve_job_by_canonical(canonical_job_id: str) -> dict[str, Any] | None:
    cid = canonical_job_id.strip()
    if not cid:
        return None
    cached = _EXTERNAL_JOB_BY_CANONICAL.get(cid)
    if cached is not None:
        row = JobPosting.model_validate(cached).model_dump(by_alias=True)
        row["jobRef"] = job_ref_from_external_row(cached)
        return row
    store = get_data_store()
    for job in store.load_jobs():
        row = job.model_dump(by_alias=True)
        ref = job_ref_from_local_job({**row, "job_id": row["id"]})
        if ref["canonicalJobId"] == cid:
            row["jobRef"] = ref
            return row
    for raw in store.load_external_mock_jobs_raw():
        ref = job_ref_from_external_row(raw)
        if ref["canonicalJobId"] == cid:
            row = JobPosting.model_validate(raw).model_dump(by_alias=True)
            row["jobRef"] = ref
            return row
    return None


def get_job_detail(
    job_id: str | None = None,
    provider: str | None = None,
    provider_job_id: str | None = None,
    canonical_job_id: str | None = None,
) -> dict[str, Any]:
    """Fetch one job by legacy local id, provider+providerJobId, or canonicalJobId."""
    store = get_data_store()
    settings = get_settings()
    cid = (canonical_job_id or "").strip()
    if cid:
        hit = resolve_job_by_canonical(cid)
        if hit is not None:
            logger.debug(
                "tool.get_job_detail canonical=%s title=%s company=%s",
                cid,
                hit.get("title"),
                hit.get("company"),
            )
            return hit
        if "/" in cid:
            prov_part, pid_part = cid.split("/", 1)
            provider = prov_part.strip().lower()
            provider_job_id = pid_part.strip()
            logger.info(
                "tool.get_job_detail canonical_fallback provider=%s pid=%s cid=%s",
                provider,
                provider_job_id,
                cid,
            )
        else:
            logger.warning("tool.get_job_detail.missing canonicalJobId=%s", cid)
            raise ValueError(f"Job {cid} not found")

    prov = (provider or "").strip().lower()
    pid = (provider_job_id or "").strip()
    if prov and pid:
        if prov == PROVIDER_LOCAL:
            for job in store.load_jobs():
                if job.id == pid:
                    row = job.model_dump(by_alias=True)
                    row["jobRef"] = job_ref_from_local_job({**row, "job_id": row["id"]})
                    logger.debug("tool.get_job_detail local id=%s title=%s", pid, job.title)
                    return row
        else:
            for raw in store.load_external_mock_jobs_raw():
                rid = str(raw.get("id") or "")
                rprov = str(raw.get("provider") or "mock-external").strip().lower()
                if rid == pid and rprov == prov:
                    row = JobPosting.model_validate(raw).model_dump(by_alias=True)
                    row["jobRef"] = job_ref_from_external_row(raw)
                    logger.debug("tool.get_job_detail external id=%s provider=%s", pid, prov)
                    return row
            if settings.external_jobs_http_enabled:
                hit = fetch_job_detail_via_http(settings, provider=prov, provider_job_id=pid)
                if hit is not None:
                    remember_external_rows_for_canonical_lookup([hit])
                    row = JobPosting.model_validate(hit).model_dump(by_alias=True)
                    row["jobRef"] = job_ref_from_external_row(hit)
                    logger.debug("tool.get_job_detail http id=%s provider=%s", pid, prov)
                    return row
        logger.warning("tool.get_job_detail.missing provider=%s providerJobId=%s", prov, pid)
        raise ValueError(f"Job {prov}/{pid} not found")

    lid = (job_id or "").strip()
    if lid:
        for job in store.load_jobs():
            if job.id == lid:
                row = job.model_dump(by_alias=True)
                row["jobRef"] = job_ref_from_local_job({**row, "job_id": row["id"]})
                logger.debug("tool.get_job_detail jobId=%s title=%s company=%s", job.id, job.title, job.company)
                return row
        logger.warning("tool.get_job_detail.missing jobId=%s", lid)
        raise ValueError(f"Job {lid} not found")

    raise ValueError("需要 job_id（本地）、canonical_job_id 或 provider+provider_job_id")


def fetch_job_jd(
    job_id: str | None = None,
    provider: str | None = None,
    provider_job_id: str | None = None,
    canonical_job_id: str | None = None,
) -> dict[str, Any]:
    """Return full posting plus JobSnapshot (JD text in summaryOrJD)."""
    detail = get_job_detail(
        job_id=job_id,
        provider=provider,
        provider_job_id=provider_job_id,
        canonical_job_id=canonical_job_id,
    )
    snapshot = build_job_snapshot(detail)
    return {
        "job": detail,
        "jobRef": detail["jobRef"],
        "jobSnapshot": snapshot,
    }


def apply_zizai_job(work_pin: str) -> dict[str, Any]:
    """Submit an application through Zizai (zizai.work)."""
    return apply_zizai_work(get_settings(), work_pin=(work_pin or "").strip())


def score_match(candidate: dict, job: dict, parsed_resume: dict) -> dict:
    """Score candidate-job fit — delegates to the unified scoring engine."""
    from ..scoring.compute import compute_match_scores

    results = compute_match_scores(candidate, parsed_resume, [job], llm=None)
    if results:
        return results[0]

    candidate_profile = CandidateProfile.model_validate(candidate)
    job_posting = JobPosting.model_validate(job)
    return {
        "jobId": job_posting.id,
        "score": 0,
        "summary": f"{job_posting.title} 暂无法计算匹配度。",
        "strengths": ["目标岗位方向与你的练习方向接近"],
        "gapAnalysis": ["可继续补充量化成果和业务影响"],
    }

