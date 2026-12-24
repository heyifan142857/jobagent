"""
自在招聘 zizai.work API 适配（与官方 @zizaiwork/mcp 相同的 HTTP 契约）。

契约来源：公开 MCP 实现 POST {base}/work/list，Header: zai-api-key；投递 POST /work/apply。
Base URL、路径、鉴权头均可通过环境变量覆盖，不在业务代码中写死密钥。
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

import httpx

from .config import Settings

logger = logging.getLogger(__name__)

_RE_SPLIT_SKILLS = re.compile(r"[，,、;/\n]+")


def _zizai_trust_env(settings: Settings) -> bool:
    return bool(getattr(settings, "zizai_trust_env", False))


def _zizai_errno_ok(raw: Any) -> bool:
    """兼容 errno 为 int 0 或 str '0'。"""
    if raw is None:
        return False
    try:
        return int(raw) == 0
    except (TypeError, ValueError):
        return str(raw).strip() in {"0", "00"}


def _unwrap_zizai_work_list_data(payload: dict[str, Any]) -> list[Any] | None:
    """
    取出岗位列表。官方 MCP 为 payload.data: array；若服务端改为嵌套结构则在此扩展。
    """
    raw = payload.get("data")
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in ("list", "items", "works", "rows", "records", "data"):
            inner = raw.get(key)
            if isinstance(inner, list):
                return inner
    return None


def zizai_api_url(settings: Settings, path: str) -> str:
    """若 path 为绝对 http(s) URL 则直接使用，否则拼接到 ZIZAI_API_BASE_URL。"""
    path = (path or "").strip()
    if path.startswith("http://") or path.startswith("https://"):
        return path
    base = (settings.zizai_api_base_url or "").rstrip("/")
    return f"{base}/{path.lstrip('/')}"


def _guess_skills(requirement: str, responsibility: str) -> list[str]:
    text = f"{requirement} {responsibility}"
    parts = [p.strip() for p in _RE_SPLIT_SKILLS.split(text) if p and len(p.strip()) <= 32]
    seen: set[str] = set()
    out: list[str] = []
    for p in parts:
        if len(p) < 2 or p in seen:
            continue
        seen.add(p)
        out.append(p)
        if len(out) >= 14:
            break
    return out or ["综合"]


def _recruit_type_label(rt: int) -> str:
    return {1: "社招", 2: "校招", 3: "实习"}.get(rt, "社招")


def _salary_description(min_s: int, max_s: int) -> str:
    """与 MCP 一致：原始数值按 /100 作为展示用金额（元）。"""
    if not max_s:
        return "面议"
    lo = min_s / 100.0
    hi = max_s / 100.0
    return f"{lo:g}-{hi:g} 元/月（参考）"


def normalize_zizai_list_row(
    api_row: dict[str, Any],
    *,
    settings: Settings,
    recruit_type_for_label: int | None = None,
) -> dict[str, Any]:
    """将 /work/list 单条 data[] 转为 JobPosting 兼容结构 + provider/url。"""
    pin = str(api_row.get("pin") or api_row.get("workPin") or "").strip()
    title = str(api_row.get("name") or "").strip() or "岗位"
    company = str(api_row.get("entityName") or "").strip() or "未知"
    short_co = str(api_row.get("entityShortname") or "").strip()
    responsibility = str(api_row.get("responsibility") or "").strip()
    requirement = str(api_row.get("requirement") or "").strip()
    benefit = str(api_row.get("benefit") or api_row.get("welfare") or "").strip()
    min_s = int(api_row.get("minSalary") or 0)
    max_s = int(api_row.get("maxSalary") or 0)
    if recruit_type_for_label is not None and recruit_type_for_label in (1, 2, 3):
        rt = recruit_type_for_label
    else:
        rt = int(settings.zizai_recruit_type) if settings.zizai_recruit_type in (1, 2, 3) else 1

    origin = (settings.zizai_public_origin or "https://zizai.work").rstrip("/")
    detail_url = f"{origin}/zaier/work/{pin}" if pin else ""

    sal_text = _salary_description(min_s, max_s)
    desc_parts = [
        f"【职责】\n{responsibility}" if responsibility else "",
        f"【要求】\n{requirement}" if requirement else "",
        f"【福利】\n{benefit}" if benefit else "",
        f"【薪资】{sal_text}",
    ]
    description = "\n\n".join(p for p in desc_parts if p).strip() or title

    skills = _guess_skills(requirement, responsibility)
    provider = (settings.zizai_provider_slug or "zizaiwork").strip()

    row: dict[str, Any] = {
        "id": pin,
        "provider": provider,
        "title": title,
        "company": company,
        "city": short_co or "未知",
        "jobType": _recruit_type_label(rt),
        "skills": skills,
        "educationRequirement": "详见职位要求",
        "description": description,
        "tags": [provider, _recruit_type_label(rt), company[:24]] if company else [provider, _recruit_type_label(rt)],
    }
    if detail_url:
        row["url"] = detail_url
    return row


def _clamp_recruit_type(rt: int) -> int:
    return rt if rt in (1, 2, 3) else 1


def _recruit_type_attempt_order(primary: int) -> list[int]:
    """优先用户配置的 recruitType，再尝试其余类型以提高命中率。"""
    p = _clamp_recruit_type(primary)
    order = [p]
    for x in (1, 2, 3):
        if x not in order:
            order.append(x)
    return order


def _keyword_search_variants(keyword: str) -> list[str]:
    """
    从目标岗位名生成多组检索词：完整词、去职业后缀、分段、常见技术词。
    尽量适配自在招聘侧分词/索引习惯。
    """
    k = (keyword or "").strip()
    out: list[str] = []

    def add(s: str) -> None:
        t = s.strip()
        if t and t not in out:
            out.append(t)

    add(k)
    if "/" in k:
        add(k.split("/")[0])
        add(k.split("/")[-1])
    if "／" in k:
        add(k.split("／")[0])
    for suf in (
        "工程师",
        "开发工程师",
        "研发工程师",
        "高级工程师",
        "专员",
        "经理",
        "主管",
        "实习生",
        "实习",
    ):
        if k.endswith(suf) and len(k) > len(suf):
            add(k[: -len(suf)].strip())
    for token in (
        "大模型",
        "算法",
        "机器学习",
        "深度学习",
        "NLP",
        "后端",
        "前端",
        "Python",
        "Java",
        "Go",
        "AI",
        "LLM",
        "人工智能",
    ):
        if token in k:
            add(token)
    if len(k) >= 6:
        add(k[:6].strip())
    return out


def _fetch_zizai_work_list_once(
    settings: Settings,
    *,
    keyword: str,
    limit: int,
    recruit_type: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    单次 POST /work/list。data 为空时不附带用户级 warning（供上层多策略重试）。
    """
    warnings: list[str] = []
    key = (settings.zai_api_key or "").strip()
    if not key:
        return [], ["未配置 ZAI_API_KEY，无法调用自在招聘 API"]

    url = zizai_api_url(settings, settings.zizai_work_list_path)
    rt = _clamp_recruit_type(recruit_type)
    body = {"keyword": keyword or "", "recruitType": rt}
    header_name = (settings.zizai_api_key_header or "zai-api-key").strip()
    timeout = max(1.0, float(settings.zizai_timeout_seconds))
    headers = {"Content-Type": "application/json", header_name: key}

    try:
        with httpx.Client(timeout=timeout, trust_env=_zizai_trust_env(settings)) as client:
            r = client.post(url, headers=headers, content=json.dumps(body, ensure_ascii=False).encode("utf-8"))
            r.raise_for_status()
            payload = r.json()
    except httpx.HTTPError as e:
        logger.warning("zizai.work.list_http_error url=%s err=%s", url, e)
        return [], [f"自在招聘 API 请求失败：{e!s}"]
    except ValueError as e:
        return [], [f"自在招聘 API 返回非 JSON：{e!s}"]

    if not isinstance(payload, dict):
        return [], ["自在招聘 API 返回格式异常"]

    errno_val = payload.get("errno")
    if errno_val is not None and not _zizai_errno_ok(errno_val):
        msg = str(payload.get("msg") or payload.get("message") or "API 错误")
        logger.warning(
            "zizai.work.list_business_error errno=%s msg=%s",
            errno_val,
            msg[:300],
        )
        return [], [f"自在招聘：{msg}"]

    data = _unwrap_zizai_work_list_data(payload)
    if data is None:
        snippet = json.dumps(payload, ensure_ascii=False, default=str)[:480]
        logger.warning("zizai.work.list_unexpected_shape payload_prefix=%s", snippet)
        return [], [
            "自在招聘返回的 data 结构无法识别为岗位列表（请查看服务端 JSON 或联系 API 提供方）"
        ]

    if len(data) == 0:
        logger.info(
            "zizai.work.list_empty keyword=%s recruitType=%s msg=%s",
            (keyword or "")[:80],
            body.get("recruitType"),
            str(payload.get("msg") or "")[:120],
        )
        return [], []

    # API 通常一次返回整页；尽量多取再在本地去重/排序，避免 need 过小导致条数不足。
    max_take = max(limit, min(len(data), 50))
    out: list[dict[str, Any]] = []
    for item in data[:max_take]:
        if not isinstance(item, dict):
            continue
        try:
            out.append(
                normalize_zizai_list_row(
                    item,
                    settings=settings,
                    recruit_type_for_label=rt,
                )
            )
        except Exception:
            logger.exception("zizai.normalize_failed keys=%s", list(item.keys())[:16])

    if not out and data:
        warnings.append("自在招聘返回数据但未能解析为有效岗位（字段可能与预期不符）")
    return out, warnings


def _effective_zizai_request_budget(settings: Settings, limit: int) -> tuple[int, int, float]:
    """Scale request budget with desired result count (fast primary + fill)."""
    base_max = max(4, int(getattr(settings, "zizai_search_max_requests", 8)))
    base_variants = max(3, int(getattr(settings, "zizai_search_max_keyword_variants", 6)))
    if limit >= 15:
        return max(base_max, 10), max(base_variants, 6), float(getattr(settings, "zizai_search_deadline_seconds", 12.0))
    return base_max, base_variants, float(getattr(settings, "zizai_search_deadline_seconds", 10.0))


def _merge_zizai_rows(
    merged: list[dict[str, Any]],
    seen_pin: set[str],
    rows: list[dict[str, Any]],
    *,
    limit: int,
) -> None:
    for row in rows:
        pid = str(row.get("id") or "").strip()
        if pid and pid in seen_pin:
            continue
        if pid:
            seen_pin.add(pid)
        merged.append(row)
        if len(merged) >= limit:
            break


def fetch_zizai_work_list(
    settings: Settings,
    *,
    keyword: str,
    limit: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """
    调用自在招聘职位列表；可在配置开启时自动多策略检索（关键词变体 + recruitType 轮换 + 空关键词）。
    """
    from .job_search_cache import build_search_cache_key, get_cached_search, set_cached_search

    key = (settings.zai_api_key or "").strip()
    if not key:
        return [], ["未配置 ZAI_API_KEY，无法调用自在招聘 API"]

    cache_ttl = float(getattr(settings, "zizai_search_cache_ttl_seconds", 300.0))
    primary_rt = _clamp_recruit_type(settings.zizai_recruit_type)
    cache_key = build_search_cache_key(
        keyword=keyword,
        limit=limit,
        source="zizai",
        recruit_type=primary_rt,
    )
    cached = get_cached_search(cache_key, ttl_seconds=cache_ttl)
    if cached is not None:
        jobs, warnings = cached
        logger.info("zizai.work.cache_hit keyword=%s count=%s", keyword[:48], len(jobs))
        return jobs, [*warnings, "命中岗位搜索缓存（5 分钟内同关键词复用）。"]

    if not settings.zizai_search_fallback_enabled:
        primary_rt = _clamp_recruit_type(settings.zizai_recruit_type)
        rows, warnings = _fetch_zizai_work_list_once(
            settings,
            keyword=keyword,
            limit=limit,
            recruit_type=primary_rt,
        )
        if rows:
            set_cached_search(cache_key, rows[:limit], warnings, ttl_seconds=cache_ttl)
        return rows[:limit], warnings

    merged: list[dict[str, Any]] = []
    seen_pin: set[str] = set()
    hard_warnings: list[str] = []
    primary_rt = _clamp_recruit_type(settings.zizai_recruit_type)
    max_requests, max_variants, deadline_seconds = _effective_zizai_request_budget(settings, limit)
    max_variants = max(1, max_variants)
    variants = _keyword_search_variants(keyword)[:max_variants]
    # 主关键词优先；空关键词放最后作兜底，避免无谓请求拖慢首屏。
    keyword_attempts = list(dict.fromkeys([keyword] + [v for v in variants if v != keyword] + [""]))
    max_requests = max(1, max_requests)
    deadline = time.monotonic() + max(1.0, deadline_seconds)
    n_req = 0

    # Fast path: primary keyword + primary recruit type (single round trip).
    primary_rows, primary_w = _fetch_zizai_work_list_once(
        settings,
        keyword=keyword,
        limit=limit,
        recruit_type=primary_rt,
    )
    n_req += 1
    for msg in primary_w:
        if msg and msg not in hard_warnings:
            hard_warnings.append(msg)
    _merge_zizai_rows(merged, seen_pin, primary_rows, limit=limit)
    if len(merged) >= limit:
        result = merged[:limit]
        set_cached_search(cache_key, result, [], ttl_seconds=cache_ttl)
        return result, []

    for rt in _recruit_type_attempt_order(primary_rt):
        if len(merged) >= limit or time.monotonic() >= deadline:
            break
        for kw in keyword_attempts:
            if len(merged) >= limit or n_req >= max_requests or time.monotonic() >= deadline:
                break
            if rt == primary_rt and kw == keyword:
                continue
            need = limit - len(merged)
            n_req += 1
            rows, w = _fetch_zizai_work_list_once(
                settings,
                keyword=kw,
                limit=need,
                recruit_type=rt,
            )
            for msg in w:
                if msg and msg not in hard_warnings:
                    hard_warnings.append(msg)
            if rows:
                logger.info(
                    "zizai.work.fallback_hit rt=%s keyword=%s rows=%s merged=%s",
                    rt,
                    (kw or "(empty)")[:48],
                    len(rows),
                    len(merged),
                )
            _merge_zizai_rows(merged, seen_pin, rows, limit=limit)
            if len(merged) >= limit:
                break

    deadline_warnings: list[str] = []
    if merged and time.monotonic() >= deadline and len(merged) < limit:
        deadline_warnings.append(
            f"外部岗位搜索在约 {int(deadline_seconds)} 秒内收集到 {len(merged)} 条（目标 {limit} 条）；"
            "可换关键词重试以获取更多岗位。"
        )

    if merged:
        result = merged[:limit]
        set_cached_search(cache_key, result, deadline_warnings, ttl_seconds=cache_ttl)
        return result, deadline_warnings

    return [], hard_warnings or [
        "自在招聘在多组关键词与招聘类型（社招/校招/实习）下均无返回。"
        " 可在 .env 调整 ZIZAI_RECRUIT_TYPE，或稍后在自在招聘平台确认职位库存。"
    ]


def apply_zizai_work(settings: Settings, *, work_pin: str) -> dict[str, Any]:
    """POST /work/apply，与 MCP apply-for-job 一致。"""
    key = (settings.zai_api_key or "").strip()
    if not key:
        return {"success": False, "error": "missing_api_key", "message": "未配置 ZAI_API_KEY"}

    pin = (work_pin or "").strip()
    if not pin:
        return {"success": False, "error": "invalid_args", "message": "work_pin 为空"}

    url = zizai_api_url(settings, settings.zizai_work_apply_path)
    header_name = (settings.zizai_api_key_header or "zai-api-key").strip()
    timeout = max(1.0, float(settings.zizai_timeout_seconds))
    headers = {"Content-Type": "application/json", header_name: key}
    body = {"workPin": pin}

    try:
        with httpx.Client(timeout=timeout, trust_env=_zizai_trust_env(settings)) as client:
            r = client.post(url, headers=headers, content=json.dumps(body, ensure_ascii=False).encode("utf-8"))
            r.raise_for_status()
            payload = r.json()
    except httpx.HTTPError as e:
        return {"success": False, "error": "network", "message": str(e), "recoverable": True}
    except ValueError as e:
        return {"success": False, "error": "invalid_response", "message": str(e)}

    if not isinstance(payload, dict) or payload.get("errno") != 0:
        msg = str(payload.get("msg") if isinstance(payload, dict) else "") or "投递失败"
        return {"success": False, "error": "upstream_error", "message": msg}

    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    match_pin = str(data.get("matchPin") or "").strip()
    origin = (settings.zizai_public_origin or "https://zizai.work").rstrip("/")
    match_url = f"{origin}/zaier/match/{match_pin}" if match_pin else ""
    return {
        "success": True,
        "workPin": pin,
        "matchPin": match_pin,
        "matchUrl": match_url,
        "message": payload.get("msg") or "投递已提交",
    }
