"""
HTTP adapter for real external job APIs.

将第三方接口返回的 JSON 归一化为与 JobPosting + job_identity 兼容的结构。
若你的字段名不同，请修改 normalize_external_job_row()，或在下方增加分支。
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from .config import Settings

logger = logging.getLogger(__name__)


def _first_str(d: dict[str, Any], *keys: str, default: str = "") -> str:
    for k in keys:
        v = d.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    return default


def _first_list_str(d: dict[str, Any], *keys: str) -> list[str]:
    for k in keys:
        v = d.get(k)
        if v is None:
            continue
        if isinstance(v, list):
            out = [str(x).strip() for x in v if str(x).strip()]
            if out:
                return out
        if isinstance(v, str) and v.strip():
            return [s.strip() for s in v.replace("，", ",").split(",") if s.strip()]
    return []


def normalize_external_job_row(
    raw: dict[str, Any],
    *,
    provider: str,
    index_fallback: int | None = None,
) -> dict[str, Any]:
    """
    第三方单条记录 -> 与 data/external_jobs_mock.json 同构的 dict（可再被 JobPosting 校验）。

    常见别名已做兜底；仍不匹配时直接改本函数或在此处根据 vendor 加分支。
    """
    jid = _first_str(raw, "id", "jobId", "positionId", "job_id", "uuid", "number")
    if not jid and index_fallback is not None:
        jid = f"{provider}-row-{index_fallback}"
    title = _first_str(raw, "title", "jobTitle", "name", "positionName", default="未知岗位")
    company = _first_str(raw, "company", "companyName", "employer", "corpName", default="未知")
    city = _first_str(raw, "city", "workCity", "location", "area")
    job_type = _first_str(raw, "jobType", "job_type", "category", "type", default="全职")
    skills = _first_list_str(raw, "skills", "skillTags", "labels", "tags")
    edu = _first_str(raw, "educationRequirement", "education", "degree", "edu", default="不限")
    desc = _first_str(
        raw,
        "description",
        "jobDescription",
        "detail",
        "content",
        "jd",
        "summary",
    )
    tags = _first_list_str(raw, "tags", "tagList") or skills[:5]
    url = _first_str(raw, "url", "link", "detailUrl", "jobUrl", "href")

    row: dict[str, Any] = {
        "id": jid,
        "provider": _first_str(raw, "provider", default=provider) or provider,
        "title": title,
        "company": company,
        "city": city or "未知",
        "jobType": job_type,
        "skills": skills or ["综合"],
        "educationRequirement": edu,
        "description": desc or f"{title} — {company}",
        "tags": tags or [],
    }
    if url:
        row["url"] = url
    return row


def _unwrap_search_payload(data: Any) -> list[Any]:
    """从常见响应外壳里取出列表。"""
    if isinstance(data, list):
        return data
    if not isinstance(data, dict):
        return []
    for key in ("data", "items", "results", "jobs", "list", "records", "rows", "content"):
        inner = data.get(key)
        if isinstance(inner, list):
            return inner
    # 单层嵌套 data.list 等
    inner_data = data.get("data")
    if isinstance(inner_data, dict):
        for key in ("items", "list", "records"):
            li = inner_data.get(key)
            if isinstance(li, list):
                return li
    return []


def search_jobs_via_http(
    settings: Settings,
    *,
    query: str,
    preferred_skills: list[str],
    limit: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    调用 EXTERNAL_JOBS_SEARCH_URL。

    默认：GET，查询参数由 EXTERNAL_JOBS_SEARCH_QUERY_PARAM 指定（默认 q），
    附加 limit 参数名 EXTERNAL_JOBS_SEARCH_LIMIT_PARAM（默认 limit）。
    认证：EXTERNAL_JOBS_API_KEY 非空时加 Authorization: Bearer <key>，
    或由 EXTERNAL_JOBS_API_AUTH_HEADER + EXTERNAL_JOBS_API_AUTH_PREFIX 自定义。
    """
    warnings: list[str] = []
    url = (settings.external_jobs_search_url or "").strip()
    if not url:
        return [], ["未配置 EXTERNAL_JOBS_SEARCH_URL"]

    provider = (settings.external_jobs_provider or "http-external").strip()
    timeout = max(1.0, float(settings.external_jobs_timeout_seconds))
    headers: dict[str, str] = {"Accept": "application/json"}
    key = (settings.external_jobs_api_key or "").strip()
    if key:
        auth_header = (settings.external_jobs_api_auth_header or "Authorization").strip()
        prefix = (settings.external_jobs_api_auth_prefix or "Bearer ").strip()
        if prefix and not prefix.endswith(" "):
            prefix = prefix + " "
        headers[auth_header] = f"{prefix}{key}" if prefix else key

    qparam = (settings.external_jobs_search_query_param or "q").strip() or "q"
    lparam = (settings.external_jobs_search_limit_param or "limit").strip() or "limit"
    params: dict[str, Any] = {qparam: query, lparam: limit}
    # 可选：把技能一并传给接口（若对方支持）
    if preferred_skills and (settings.external_jobs_search_skills_param or "").strip():
        sp = settings.external_jobs_search_skills_param.strip()
        params[sp] = ",".join(preferred_skills[:12])

    method = (settings.external_jobs_search_method or "GET").strip().upper()
    try:
        with httpx.Client(timeout=timeout) as client:
            if method == "POST":
                r = client.post(url, headers=headers, json={"query": query, "limit": limit, "keywords": query})
            else:
                r = client.get(url, headers=headers, params=params)
            r.raise_for_status()
            payload = r.json()
    except httpx.HTTPError as e:
        logger.warning("external_jobs.http.search_failed error=%s", e)
        return [], [f"外部岗位 API 搜索失败：{e!s}"]
    except ValueError as e:
        logger.warning("external_jobs.http.search_json error=%s", e)
        return [], [f"外部岗位 API 返回非 JSON：{e!s}"]

    rows = _unwrap_search_payload(payload)
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        try:
            norm = normalize_external_job_row(raw, provider=provider, index_fallback=i)
            out.append(norm)
        except Exception:
            logger.exception("external_jobs.http.normalize_failed rawKeys=%s", list(raw.keys())[:12])

    if not out and rows:
        warnings.append("外部岗位 API 有返回但未解析出有效岗位，请检查 normalize_external_job_row")
    return out[:limit], warnings


def fetch_job_detail_via_http(
    settings: Settings,
    *,
    provider: str,
    provider_job_id: str,
) -> dict[str, Any] | None:
    """GET EXTERNAL_JOBS_DETAIL_URL_TEMPLATE，占位符 {id} 或 {providerJobId}。"""
    tmpl = (settings.external_jobs_detail_url_template or "").strip()
    if not tmpl:
        return None
    allowed = (settings.external_jobs_provider or "http-external").strip().lower()
    if provider.strip().lower() != allowed:
        return None

    pid = provider_job_id.strip()
    url = tmpl.replace("{id}", pid).replace("{providerJobId}", pid)
    timeout = max(1.0, float(settings.external_jobs_timeout_seconds))
    headers: dict[str, str] = {"Accept": "application/json"}
    key = (settings.external_jobs_api_key or "").strip()
    if key:
        auth_header = (settings.external_jobs_api_auth_header or "Authorization").strip()
        prefix = (settings.external_jobs_api_auth_prefix or "Bearer ").strip()
        if prefix and not prefix.endswith(" "):
            prefix = prefix + " "
        headers[auth_header] = f"{prefix}{key}" if prefix else key

    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(url, headers=headers)
            r.raise_for_status()
            raw = r.json()
    except Exception as e:
        logger.warning("external_jobs.http.detail_failed id=%s error=%s", pid, e)
        return None

    if isinstance(raw, dict) and "data" in raw and isinstance(raw["data"], dict):
        raw = raw["data"]
    if not isinstance(raw, dict):
        return None

    prov = (settings.external_jobs_provider or "http-external").strip()
    norm = normalize_external_job_row(raw, provider=prov)
    return norm
