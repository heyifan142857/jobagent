"""Multi-dimension job matching score engine.

Pipeline
    1. Preprocess candidate  -> education, canonical skills, preferred city, experience
    2. Preprocess each job   -> canonical skills, required/bonus split, education, city
    3. Score each compatible job with transparent weighted dimensions
    4. Sort by score descending

Data-sparse profiles use neutral dimension fallbacks. Rule-based scoring works with
``llm=None`` (the production workflow default).
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from typing import Any

from ..llm import NarrativeEngine
from ..models import CandidateProfile, StructuredResume
from ..role_family import is_job_role_compatible, role_alignment_bonus
from .normalize import (
    COMMON_SYNONYMS,
    filter_canonical_skills,
    filter_hard_technical_skills,
    normalize_skill,
    normalize_skills_with_llm,
    related_skill_credit,
)

logger = logging.getLogger(__name__)

_EDU_LEVEL: dict[str, int] = {
    "无": 0,
    "大专": 1,
    "专科": 1,
    "本科": 2,
    "硕士": 3,
    "博士": 4,
}
_EDU_PATTERN = re.compile("|".join(_EDU_LEVEL))
_VOCAB_DENYLIST = {"本科", "硕士", "博士", "大专", "专科", "不限", "英语", "cet-4", "cet-6"}


def _parse_education_level(text: str | None, *, pick: str = "max") -> int:
    if not text:
        return 0
    levels = [_EDU_LEVEL[m] for m in _EDU_PATTERN.findall(text)]
    if not levels:
        return 0
    return max(levels) if pick == "max" else min(levels)


def _extract_candidate_education(
    profile: CandidateProfile,
    parsed: StructuredResume,
) -> int:
    level = 0
    if profile.education:
        level = max(level, _parse_education_level(profile.education, pick="max"))
    for edu_line in parsed.education:
        level = max(level, _parse_education_level(edu_line, pick="max"))
    return level


def _skill_regex_pattern(skill: str) -> re.Pattern[str] | None:
    cleaned = (skill or "").strip().lower()
    if not cleaned or len(cleaned) < 2:
        return None
    escaped = re.escape(cleaned).replace(r"\ ", r"\s+")
    if cleaned.isascii() and cleaned[0].isalnum():
        escaped = rf"(?<![a-z0-9_]){escaped}(?![a-z0-9_])"
    return re.compile(escaped, re.I)


@lru_cache(maxsize=1)
def _skill_vocab_patterns() -> tuple[tuple[re.Pattern[str], str], ...]:
    vocab: set[str] = set(COMMON_SYNONYMS) | {v for v in COMMON_SYNONYMS.values() if v}
    try:
        from ..data_store import get_data_store

        for job in get_data_store().load_jobs():
            vocab.update(str(s) for s in (job.skills or []) if s)
    except Exception as exc:
        logger.debug("scoring.vocab local skills unavailable: %s", exc)

    entries: list[tuple[re.Pattern[str], str]] = []
    seen_patterns: set[str] = set()
    for raw in sorted(vocab, key=lambda s: len(s.strip()), reverse=True):
        cleaned = raw.strip().lower()
        canonical = normalize_skill(cleaned)
        if not canonical or canonical in _VOCAB_DENYLIST or cleaned in seen_patterns:
            continue
        if not filter_hard_technical_skills({canonical}):
            continue
        pattern = _skill_regex_pattern(cleaned)
        if pattern is not None:
            seen_patterns.add(cleaned)
            entries.append((pattern, canonical))
    return tuple(entries)


def _discover_skills_in_text(text: str) -> set[str]:
    if not text or not text.strip():
        return set()
    found: set[str] = set()
    for pattern, canonical in _skill_vocab_patterns():
        if pattern.search(text):
            found.add(canonical)
    return found


def _extract_candidate_context(
    profile: CandidateProfile,
    parsed: StructuredResume,
    llm: NarrativeEngine | None,
) -> dict[str, Any]:
    edu_level = _extract_candidate_education(profile, parsed)

    raw_skills = [str(s) for s in (list(profile.skills) + list(parsed.skills)) if str(s).strip()]
    synonym_map = normalize_skills_with_llm(raw_skills, None)
    canonical_skills = filter_canonical_skills(
        {synonym_map.get(s) or normalize_skill(s) for s in raw_skills}
    )
    corpus_parts = [
        parsed.summary or "",
        profile.summary or "",
        *parsed.projects,
        *parsed.experience,
        *parsed.internships,
    ]
    corpus = "\n".join(str(p) for p in corpus_parts if p)
    canonical_skills |= _discover_skills_in_text(corpus)
    canonical_skills = filter_canonical_skills(canonical_skills)

    city = _extract_candidate_city(profile, parsed, llm)

    logger.info(
        "scoring.candidate_ctx edu=%d skills=%d city=%s",
        edu_level, len(canonical_skills), city or "(none)",
    )
    return {
        "canonical_skills": canonical_skills,
        "education_level": edu_level,
        "city": city or None,
        "experience_years": _candidate_years_experience(profile.experience_level),
    }


def _extract_candidate_city(
    profile: CandidateProfile,
    parsed: StructuredResume,
    llm: NarrativeEngine | None,
) -> str | None:
    """Determine the candidate's preferred city (explicit > summary > optional LLM).

    Work/internship history locations are intentionally not treated as preferred city.
    """
    if profile.preferred_city and profile.preferred_city.strip():
        return profile.preferred_city.strip()

    summary = (profile.summary or "") + " " + (parsed.summary or "")
    for name in _COMMON_CITIES:
        if name in summary:
            return name

    if llm is not None and llm.mode == "llm" and llm._llm is not None:
        texts = parsed.experience + parsed.internships + parsed.projects[:3]
        combined = " ".join(texts)
        if combined.strip():
            prompt = (
                f"从以下文本中提取候选人期望的工作城市。\n\n{combined}\n\n"
                "如果没有明确的城市信息，输出 null。\n"
                "只输出城市名称或 null，不要额外解释。"
            )
            raw = llm.render(
                "你是一个信息提取助手。",
                prompt,
                fallback=lambda: "null",
            )
            raw = raw.strip().strip('"').strip("'")
            if raw.lower() != "null" and raw:
                return raw
    return None


_COMMON_CITIES: list[str] = [
    "北京", "上海", "广州", "深圳", "杭州", "成都", "南京",
    "武汉", "西安", "苏州", "长沙", "合肥", "重庆", "天津",
    "厦门", "宁波", "青岛", "大连", "沈阳", "珠海", "无锡",
    "佛山", "福州", "济南", "哈尔滨", "郑州", "昆明", "贵阳",
    "南宁", "海口", "兰州", "银川", "西宁", "拉萨", "呼和浩特",
    "乌鲁木齐", "香港", "澳门", "台北",
]


def _extract_jobs_context(
    jobs: list[dict[str, Any]],
    llm: NarrativeEngine | None,
) -> dict[str, dict[str, Any]]:
    all_raw_skills: list[str] = []
    for job in jobs:
        for s in job.get("skills") or []:
            all_raw_skills.append(str(s))
    unique_raw = list(set(all_raw_skills))
    synonym_map = normalize_skills_with_llm(unique_raw, None)
    batched = _batch_analyze_jd_skills(jobs, llm, synonym_map)

    results: dict[str, dict[str, Any]] = {}
    for job in jobs:
        jid = str(job.get("id", ""))
        raw_skills = [str(s) for s in (job.get("skills") or []) if str(s).strip()]
        canonical = filter_canonical_skills(
            {synonym_map.get(s) or normalize_skill(s) for s in raw_skills}
        )
        canonical_order: list[str] = []
        for s in raw_skills:
            c = normalize_skill(synonym_map.get(s) or normalize_skill(s))
            if c and c not in canonical_order:
                canonical_order.append(c)

        if not canonical:
            discovered = sorted(_discover_skills_in_text(job.get("description") or ""))[:12]
            canonical = set(discovered)
            canonical_order = discovered

        if jid in batched:
            required, bonus = batched[jid]
        else:
            required, bonus = _rule_split_jd_skills(job, canonical)
        required = set(required) & canonical
        bonus = set(bonus) & canonical - required
        required |= canonical - required - bonus

        edu_req = _parse_education_level(job.get("educationRequirement") or "", pick="min")
        city = (job.get("city") or "").strip()

        results[jid] = {
            "canonical_skills": canonical,
            "canonical_order": canonical_order,
            "required_skills": required,
            "bonus_skills": bonus,
            "education_requirement": edu_req,
            "city": city,
            "min_experience_years": _job_min_years_experience(job.get("description") or ""),
        }

    return results


_BONUS_JD_MARKERS: tuple[str, ...] = (
    "优先", "加分", "nice to have", "preferred", "非必须", "了解即可",
)


def _rule_split_jd_skills(
    job: dict[str, Any],
    canonical: set[str],
) -> tuple[set[str], set[str]]:
    """Conservative rule split: only mark bonus when every mention qualifies it as optional."""
    desc = (job.get("description") or "").strip()
    if not desc or not canonical:
        return set(canonical), set()
    clauses = [c.strip() for c in re.split(r"[\n;；。]+", desc) if c.strip()]
    required: set[str] = set()
    bonus: set[str] = set()
    for skill in canonical:
        pattern = _skill_regex_pattern(skill)
        mentioning = [
            c for c in clauses
            if (pattern.search(c) if pattern is not None else skill in c.lower())
        ]
        if mentioning and all(
            any(marker in c.lower() for marker in _BONUS_JD_MARKERS) for c in mentioning
        ):
            bonus.add(skill)
        else:
            required.add(skill)
    return required, bonus


def _batch_analyze_jd_skills(
    jobs: list[dict[str, Any]],
    llm: NarrativeEngine | None,
    synonym_map: dict[str, str],
) -> dict[str, tuple[set[str], set[str]]]:
    if llm is None or llm.mode == "heuristic" or llm._llm is None:
        return {}

    analyzable = [
        job for job in jobs if len((job.get("description") or "").strip()) >= 30
    ]
    if not analyzable:
        return {}

    result: dict[str, tuple[set[str], set[str]]] = {}
    batch_size = 6
    for start in range(0, len(analyzable), batch_size):
        batch = analyzable[start : start + batch_size]
        result.update(_call_llm_jd_batch(batch, llm, synonym_map))
    return result


def _call_llm_jd_batch(
    batch: list[dict[str, Any]],
    llm: NarrativeEngine,
    synonym_map: dict[str, str],
) -> dict[str, tuple[set[str], set[str]]]:
    entries = []
    for job in batch:
        jid = job.get("id", "")
        raw_skills = job.get("skills") or []
        canonical = sorted(filter_canonical_skills(
            {synonym_map.get(str(s)) or normalize_skill(str(s)) for s in raw_skills}
        ))
        desc = (job.get("description") or "")[:500]
        entries.append(
            f"--- 岗位 {jid} ---\n"
            f"标题：{job.get('title', '')}\n"
            f"技能：{json.dumps(canonical, ensure_ascii=False)}\n"
            f"描述：{desc}"
        )

    prompt = (
        "你是岗位技能分析专家。对以下每个岗位，从技能列表中区分哪些是"
        "**必需技能**（明确要求精通/熟练掌握/核心职责中涉及的），"
        "哪些是**加分技能**（了解/优先/有经验者佳/非必须）。\n\n"
        + "\n\n".join(entries) + "\n\n"
        "输出 JSON 格式，每个岗位一个条目：\n"
        "{{\n"
        '  "job_id_1": {{"required": [...], "bonus": [...]}},\n'
        '  "job_id_2": {{"required": [...], "bonus": [...]}}\n'
        "}}\n"
        "只输出JSON，不要额外解释。如果某个岗位没有加分技能，bonus 为空数组。"
    )

    raw = llm.render(
        "你是一个岗位技能分析助手。只输出JSON。",
        prompt,
        fallback=lambda: json.dumps({}),
    )

    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("expected dict")
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("scoring.jd_batch.parse_error error=%s raw=%s", exc, raw[:200])
        return {}

    result: dict[str, tuple[set[str], set[str]]] = {}
    for job in batch:
        jid = str(job.get("id", ""))
        raw_skills = job.get("skills") or []
        canonical = filter_canonical_skills(
            {synonym_map.get(str(s)) or normalize_skill(str(s)) for s in raw_skills}
        )

        entry = data.get(jid, {})
        if not isinstance(entry, dict):
            entry = {}
        req_set = {normalize_skill(str(s)) for s in entry.get("required", []) if s} - {""}
        bonus_set = {normalize_skill(str(s)) for s in entry.get("bonus", []) if s} - {""}
        req_set &= canonical
        bonus_set &= canonical - req_set
        unclassified = canonical - req_set - bonus_set
        if unclassified:
            req_set |= unclassified
        result[jid] = (req_set, bonus_set)

    return result


# ── scoring formula ─────────────────────────────────────────────────────────

def _compute_single_score(
    *,
    candidate_skills: set[str],
    required_skills: set[str],
    bonus_skills: set[str],
    target_role: str,
    job_title: str,
    job_type: str,
    candidate_edu_level: int,
    job_edu_requirement: int,
    candidate_city: str | None,
    job_city: str,
    candidate_experience_years: float | None = None,
    job_min_experience_years: float | None = None,
) -> int:
    """Pure rule-based composite score (0..100)."""
    base_score = 5

    hard_required = filter_hard_technical_skills(required_skills)
    hard_bonus = filter_hard_technical_skills(bonus_skills) - hard_required

    n_req = len(hard_required)
    if n_req:
        credit_sum = sum(related_skill_credit(s, candidate_skills) for s in hard_required)
        required_score = 50.0 * (credit_sum / n_req)
    else:
        required_score = 20.0

    bonus_score = (
        5.0 * (len(candidate_skills & hard_bonus) / len(hard_bonus))
        if hard_bonus else 0.0
    )

    role_score = max(0, role_alignment_bonus(target_role, job_title, job_type))
    edu_score = _education_score(candidate_edu_level, job_edu_requirement)
    city_score = _city_score(candidate_city, job_city)
    exp_score = _experience_score(candidate_experience_years, job_min_experience_years)

    total = (
        base_score
        + required_score
        + bonus_score
        + role_score
        + edu_score
        + city_score
        + exp_score
    )
    return max(0, min(100, int(round(total))))


def _education_score(candidate: int, required: int) -> int:
    if candidate == 0:
        return 4
    if required == 0 or candidate >= required:
        return 8
    if candidate + 1 >= required:
        return 4
    return 0


def _city_tokens(city: str | None) -> list[str]:
    raw = (city or "").strip()
    if not raw:
        return []
    tokens: list[str] = []
    for part in re.split(r"[,，、/／|｜\s]+", raw):
        p = part.strip()
        if p.endswith("市") and len(p) > 2:
            p = p[:-1]
        if p:
            tokens.append(p)
    return tokens


def _city_score(candidate: str | None, job_city: str) -> int:
    c_tokens = _city_tokens(candidate)
    if not c_tokens:
        return 4
    j_lower = (job_city or "").strip().lower()
    if any(k in j_lower for k in ("远程", "remote", "全国")):
        return 6
    j_tokens = _city_tokens(job_city)
    nearby_score = 0
    for c in c_tokens:
        for j in j_tokens:
            if c == j or (len(c) >= 2 and len(j) >= 2 and (c in j or j in c)):
                return 7
            if (c, j) in _NEARBY_CITIES or (j, c) in _NEARBY_CITIES:
                nearby_score = 4
    return nearby_score


_NEARBY_CITIES: set[tuple[str, str]] = {
    ("北京", "天津"),
    ("北京", "廊坊"),
    ("广州", "深圳"),
    ("广州", "佛山"),
    ("深圳", "东莞"),
    ("深圳", "珠海"),
    ("上海", "苏州"),
    ("上海", "杭州"),
    ("上海", "南京"),
    ("杭州", "南京"),
    ("苏州", "南京"),
    ("苏州", "无锡"),
    ("成都", "重庆"),
}


def _candidate_years_experience(experience_level: str | None) -> float | None:
    text = (experience_level or "").strip()
    if not text:
        return None
    if any(k in text for k in ("应届", "在校", "实习", "无经验", "0年")):
        return 0.0
    m_range = re.search(r"(\d{1,2})\s*[-~～至]\s*(\d{1,2})\s*年", text)
    if m_range:
        return float(m_range.group(1))
    m_num = re.search(r"(\d{1,2})\s*年", text)
    if m_num:
        return float(m_num.group(1))
    return None


def _job_min_years_experience(description: str) -> float | None:
    if not description:
        return None
    m_range = re.search(r"(\d{1,2})\s*[-~～至]\s*(\d{1,2})\s*年", description)
    if m_range:
        return float(m_range.group(1))
    m_plus = re.search(r"(\d{1,2})\s*年以上", description)
    if m_plus:
        return float(m_plus.group(1))
    m_exp = re.search(r"(\d{1,2})\s*年(?:相关)?(?:工作)?经验", description)
    if m_exp:
        return float(m_exp.group(1))
    return None


def _experience_score(candidate_years: float | None, job_min_years: float | None) -> int:
    if candidate_years is None or job_min_years is None:
        return 3
    if candidate_years >= job_min_years:
        return 5
    if candidate_years + 1 >= job_min_years:
        return 3
    return 0


# ── public API ──────────────────────────────────────────────────────────────

def compute_match_scores(
    candidate: CandidateProfile | dict[str, Any],
    parsed_resume: StructuredResume | dict[str, Any],
    jobs: list[dict[str, Any]],
    llm: NarrativeEngine | None = None,
) -> list[dict[str, Any]]:
    """Score role-compatible jobs and sort by composite score descending."""
    profile = (
        candidate
        if isinstance(candidate, CandidateProfile)
        else CandidateProfile.model_validate(candidate)
    )
    parsed = (
        parsed_resume
        if isinstance(parsed_resume, StructuredResume)
        else StructuredResume.model_validate(parsed_resume)
    )

    candidate_ctx = _extract_candidate_context(profile, parsed, llm)
    jobs_ctx = _extract_jobs_context(jobs, llm)

    results: list[dict[str, Any]] = []
    for job in jobs:
        jid = str(job.get("id", ""))
        jctx = jobs_ctx.get(jid, {})
        title = job.get("title", "")
        job_type = job.get("jobType", "")

        if not is_job_role_compatible(profile.target_role, title, job_type):
            continue

        required_skills = jctx.get("required_skills") or set()
        bonus_skills = jctx.get("bonus_skills") or set()
        if not required_skills and not bonus_skills:
            required_skills = jctx.get("canonical_skills") or set()

        hard_required = filter_hard_technical_skills(required_skills)
        hard_bonus = filter_hard_technical_skills(bonus_skills) - hard_required

        score = _compute_single_score(
            candidate_skills=candidate_ctx["canonical_skills"],
            required_skills=hard_required,
            bonus_skills=hard_bonus,
            target_role=profile.target_role,
            job_title=title,
            job_type=job_type,
            candidate_edu_level=candidate_ctx["education_level"],
            job_edu_requirement=jctx.get("education_requirement", 0),
            candidate_city=candidate_ctx.get("city"),
            job_city=jctx.get("city", ""),
            candidate_experience_years=candidate_ctx.get("experience_years"),
            job_min_experience_years=jctx.get("min_experience_years"),
        )

        result = _build_result(
            job_id=jid,
            score=score,
            title=title,
            required_skills=hard_required,
            bonus_skills=hard_bonus,
            candidate_skills=candidate_ctx["canonical_skills"],
            skill_order=jctx.get("canonical_order") or [],
        )
        results.append(result)

    results.sort(key=lambda r: r["score"], reverse=True)
    return results


def select_ranked_matches(
    matches: list[dict[str, Any]],
    *,
    limit: int = 15,
    min_score: int = 60,
) -> list[dict[str, Any]]:
    """Pick final matches: >= min_score first, then backfill to limit with next-best.

    When fewer than ``limit`` jobs reach ``min_score``, backfill items below
    ``min_score`` are returned so callers still receive candidates; workflow adds
    a warning to flag them as fallback references.
    """
    if not matches:
        return []

    sorted_matches = sorted(matches, key=lambda item: int(item.get("score") or 0), reverse=True)
    qualified = [item for item in sorted_matches if int(item.get("score") or 0) >= min_score]
    if len(qualified) >= limit:
        return qualified[:limit]
    picked: list[dict[str, Any]] = list(qualified)
    seen = {str(item.get("jobId") or "") for item in picked}
    for item in sorted_matches:
        jid = str(item.get("jobId") or "")
        if jid and jid in seen:
            continue
        picked.append(item)
        if jid:
            seen.add(jid)
        if len(picked) >= limit:
            break
    return picked[:limit]


def _ordered(skills: set[str], skill_order: list[str]) -> list[str]:
    ordered = [s for s in skill_order if s in skills]
    remaining = sorted(skills - set(skill_order))
    return ordered + remaining


def _build_result(
    *,
    job_id: str,
    score: int,
    title: str,
    required_skills: set[str],
    bonus_skills: set[str],
    candidate_skills: set[str],
    skill_order: list[str] | None = None,
) -> dict[str, Any]:
    """Construct result consistent with the scoring skill sets."""
    order = skill_order or []
    req_skills = required_skills
    bonus_only = bonus_skills - req_skills
    matched_req = _ordered(candidate_skills & req_skills, order)
    matched_bonus = _ordered((candidate_skills & bonus_only) - (candidate_skills & req_skills), order)
    strengths = [f"已覆盖技能：{s}" for s in (matched_req + matched_bonus)[:3]]
    if not strengths:
        strengths = [
            "目标岗位方向与你的练习方向接近"
            if score >= 60
            else "岗位方向有一定相关性，但核心技能覆盖较少"
        ]

    missing = _ordered(req_skills - candidate_skills, order)
    gap_analysis = [f"待补强：{s}" for s in missing[:3]]
    if not gap_analysis:
        gap_analysis = ["可继续补充量化成果和业务影响"]

    if score >= 85:
        summary = f"{title} 与你的目标方向高度契合，综合匹配度 {score} 分。"
    elif score >= 70:
        summary = f"{title} 与你的目标方向较为契合，综合匹配度 {score} 分。"
    elif score >= 60:
        summary = f"{title} 与你的目标方向有一定契合度，综合匹配度 {score} 分。"
    else:
        summary = f"{title} 与你的目标方向部分相关，技能或条件仍有差距（综合匹配度 {score} 分），可作保底参考。"

    return {
        "jobId": job_id,
        "score": score,
        "summary": summary,
        "strengths": strengths,
        "gapAnalysis": gap_analysis,
    }
