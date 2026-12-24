"""Multi-dimension job matching score engine.

Pipeline
    1. Preprocess candidate  → extract education, skill synoyms, city, experience
    2. Preprocess each job   → extract required/bonus skills, education req, city
    3. For each job compute  → multi-dimension weighted score
    4. Sort & return

Data-sparse profiles are handled gracefully: each dimension has a neutral
fallback that neither helps nor hurts.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from ..llm import NarrativeEngine
from ..models import CandidateProfile, StructuredResume
from ..role_family import is_job_role_compatible, role_alignment_bonus, role_title_aligned
from .normalize import (
    expand_skills_for_overlap,
    filter_canonical_skills,
    filter_hard_technical_skills,
    normalize_skill,
    normalize_skills_with_llm,
)

logger = logging.getLogger(__name__)

# ── education levels (higher = more advanced) ────────────────────────────────
_EDU_LEVEL: dict[str, int] = {
    "无": 0,
    "大专": 1,
    "专科": 1,
    "本科": 2,
    "硕士": 3,
    "博士": 4,
}
_EDU_PATTERN = re.compile("|".join(_EDU_LEVEL))


def _parse_education_level(text: str | None) -> int:
    if not text:
        return 0
    m = _EDU_PATTERN.search(text)
    return _EDU_LEVEL.get(m[0], 0) if m else 0


# ── candidate context ───────────────────────────────────────────────────────

def _extract_candidate_education(
    profile: CandidateProfile,
    parsed: StructuredResume,
) -> int:
    level = 0
    if profile.education:
        level = max(level, _parse_education_level(profile.education))
    for edu_line in parsed.education:
        level = max(level, _parse_education_level(edu_line))
    return level


def _extract_candidate_context(
    profile: CandidateProfile,
    parsed: StructuredResume,
    llm: NarrativeEngine | None,
) -> dict[str, Any]:
    """Build a candidate context dict consumed by the scoring formula."""
    # 1. education
    edu_level = _extract_candidate_education(profile, parsed)

    # 2. candidate canonical skills — rules only for accuracy (avoid LLM mis-mapping e.g. React→18)
    raw_skills = list(profile.skills) + list(parsed.skills)
    try:
        from ..domain_tools.resume import _split_tech_tokens

        for text in parsed.projects + parsed.experience + parsed.internships:
            raw_skills.extend(_split_tech_tokens(str(text)))
    except Exception:
        pass
    synonym_map = normalize_skills_with_llm(raw_skills, None)
    canonical_skills = filter_canonical_skills(
        {synonym_map.get(s, normalize_skill(s)) for s in raw_skills}
    )

    # 3. city — prefer structured preferred_city, fall back to text extraction
    city = _extract_candidate_city(profile, parsed, llm)

    logger.info(
        "scoring.candidate_ctx edu=%d skills=%d city=%s",
        edu_level, len(canonical_skills), city or "(none)",
    )
    return {
        "canonical_skills": canonical_skills,
        "education_level": edu_level,
        "city": city,                      # None → unknown
    }


def _extract_candidate_city(
    profile: CandidateProfile,
    parsed: StructuredResume,
    llm: NarrativeEngine | None,
) -> str | None:
    """Try to determine the candidate's target city.

    Priority:
      1. ``profile.preferred_city`` (structured field — populated from user
         profile, agent conversation understanding, or manual form input)
      2. Profile/parsed summary keyword match
      3. LLM extraction from experience/projects text
      4. Keyword scan of experience/projects
    """
    # 1. Structured preferred_city field — highest priority
    if profile.preferred_city and profile.preferred_city.strip():
        city = profile.preferred_city.strip()
        logger.info("scoring.city_structured city=%s", city)
        return city

    # 2. Check summary for city mentions
    summary = (profile.summary or "") + " " + (parsed.summary or "")
    for name in _COMMON_CITIES:
        if name in summary:
            return name

    # LLM extraction from experience + projects text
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
                logger.info("scoring.city_llm_extracted city=%s", raw)
                return raw

    # Keyword scan on experience/projects
    for text in parsed.experience + parsed.internships + parsed.projects:
        for name in _COMMON_CITIES:
            if name in text:
                return name

    return None


_COMMON_CITIES: list[str] = [
    "北京", "上海", "广州", "深圳", "杭州", "成都", "南京",
    "武汉", "西安", "苏州", "长沙", "合肥", "重庆", "天津",
    "厦门", "宁波", "青岛", "大连", "沈阳", "珠海", "无锡",
    "佛山", "福州", "济南", "哈尔滨", "郑州", "昆明", "贵阳",
    "南宁", "海口", "兰州", "银川", "西宁", "拉萨", "呼和浩特",
    "乌鲁木齐", "香港", "澳门", "台北",
]


# ── job context ─────────────────────────────────────────────────────────────

def _extract_jobs_context(
    jobs: list[dict[str, Any]],
    llm: NarrativeEngine | None,
) -> dict[str, dict[str, Any]]:
    """Build a {job_id → job_context} dict for every job.

    The context includes canonical skills, required/bonus skill split,
    parsed education requirement, and city.

    JD skill analysis is **batched** into 1–2 LLM calls instead of N
    to avoid excessive API round-trip latency.
    """
    # Gather all raw skills and skill-to-job mapping
    all_raw_skills: list[str] = []
    skill_from_job: dict[str, set[str]] = {}  # raw_skill → {job_id, …}
    for job in jobs:
        jid = job.get("id", "")
        for s in job.get("skills") or []:
            all_raw_skills.append(s)
            skill_from_job.setdefault(s, set()).add(jid)

    # Deduplicate for LLM call
    unique_raw = list(set(all_raw_skills))
    # Use LLM synonym resolution only for small skill sets; the built-in table
    # covers ~90% of CS tech-stack synonyms and avoids 5-6 LLM round trips.
    synonym_map = normalize_skills_with_llm(unique_raw, None)

    # Batch-analyze all JDs at once
    batched = _batch_analyze_jd_skills(jobs, llm, synonym_map)

    # Build per-job context
    results: dict[str, dict[str, Any]] = {}
    for job in jobs:
        jid = job.get("id", "")
        raw_skills = job.get("skills") or []
        canonical = {synonym_map.get(s, normalize_skill(s)) for s in raw_skills}
        required, bonus = batched.get(jid, (canonical, set()))

        edu_req = _parse_education_level(job.get("educationRequirement") or "")
        city = job.get("city") or ""

        results[jid] = {
            "canonical_skills": canonical,
            "required_skills": required,
            "bonus_skills": bonus,
            "education_requirement": edu_req,
            "city": city.strip(),
        }

    return results


def _batch_analyze_jd_skills(
    jobs: list[dict[str, Any]],
    llm: NarrativeEngine | None,
    synonym_map: dict[str, str],
) -> dict[str, tuple[set[str], set[str]]]:
    """Analyze job descriptions in **batches** (max 6 per call).

    Returns ``{job_id: (required_set, bonus_set)}``.  Jobs with short
    descriptions or when LLM is unavailable fall back to treating all
    canonical skills as required.  Multiple LR-sized batches prevent
    any single call from being large enough to trigger an API timeout.
    """
    if llm is None or llm.mode == "heuristic" or llm._llm is None:
        return {}

    # Only batch-analyze jobs with meaningful descriptions
    analyzable = []
    for job in jobs:
        desc = (job.get("description") or "").strip()
        if len(desc) >= 30:
            analyzable.append(job)

    if not analyzable:
        return {}

    result: dict[str, tuple[set[str], set[str]]] = {}
    batch_size = 6

    for start in range(0, len(analyzable), batch_size):
        batch = analyzable[start : start + batch_size]
        batch_result = _call_llm_jd_batch(batch, llm, synonym_map)
        result.update(batch_result)

    return result


def _call_llm_jd_batch(
    batch: list[dict[str, Any]],
    llm: NarrativeEngine,
    synonym_map: dict[str, str],
) -> dict[str, tuple[set[str], set[str]]]:
    """Send *batch* of job descriptions in one LLM call."""
    entries = []
    for job in batch:
        jid = job.get("id", "")
        raw_skills = job.get("skills") or []
        canonical = sorted({synonym_map.get(s, normalize_skill(s)) for s in raw_skills})
        desc = (job.get("description") or "")[:500]  # shorter excerpt per job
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
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("scoring.jd_batch.parse_error error=%s raw=%s", exc, raw[:200])
        return {}

    result: dict[str, tuple[set[str], set[str]]] = {}
    for job in batch:
        jid = job.get("id", "")
        raw_skills = job.get("skills") or []
        canonical = {synonym_map.get(s, normalize_skill(s)) for s in raw_skills}

        entry = data.get(jid, {})
        req_set = set(normalize_skill(s) for s in entry.get("required", []))
        bonus_set = set(normalize_skill(s) for s in entry.get("bonus", []))
        req_set &= canonical
        bonus_set &= canonical
        unclassified = canonical - req_set - bonus_set
        if unclassified:
            req_set |= unclassified

        result[jid] = (req_set, bonus_set)
        logger.debug("scoring.jd_batch job=%s required=%d bonus=%d", jid, len(req_set), len(bonus_set))

    return result


def _analyze_jd_skills(
    job: dict[str, Any],
    llm: NarrativeEngine | None,
    canonical_skills: set[str],
) -> tuple[set[str], set[str]]:
    """Split *canonical_skills* into required vs. bonus sets.

    Uses LLM on the job description text when available; otherwise treats
    the full canonical set as required.
    """
    if llm is None or llm.mode == "heuristic" or llm._llm is None:
        return canonical_skills, set()

    desc = job.get("description") or ""
    if len(desc) < 30:
        return canonical_skills, set()

    prompt = (
        f"岗位标题：{job.get('title', '')}\n"
        f"技能列表：{json.dumps(list(canonical_skills), ensure_ascii=False)}\n"
        f"岗位描述：{desc[:1200]}\n\n"
        "从技能列表中区分哪些是**必需技能**（明确要求精通/熟练掌握），"
        "哪些是**加分技能**（了解/优先/有经验者佳）。\n"
        "输出JSON：{{\"required\": [...], \"bonus\": [...]}}\n"
        "仅返回JSON，不要额外解释。"
    )
    raw = llm.render(
        "你是一个岗位技能分析助手。只输出JSON。",
        prompt,
        fallback=lambda: json.dumps({"required": list(canonical_skills), "bonus": []}, ensure_ascii=False),
    )
    try:
        data = json.loads(raw)
        req_set = set(normalize_skill(s) for s in data.get("required", []))
        bonus_set = set(normalize_skill(s) for s in data.get("bonus", []))
        # Ensure they are subsets of canonical_skills
        req_set &= canonical_skills
        bonus_set &= canonical_skills
        # Any canonical skill not classified defaults to required
        unclassified = canonical_skills - req_set - bonus_set
        if unclassified:
            req_set |= unclassified
        return req_set, bonus_set
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("scoring.jd_analysis.parse_error error=%s raw=%s", exc, raw[:200])
        return canonical_skills, set()


# ── scoring formula ─────────────────────────────────────────────────────────

def _compute_single_score(
    *,
    candidate_skills: set[str],
    required_skills: set[str],
    bonus_skills: set[str],
    title_contains_target: bool,
    target_role: str,
    job_title: str,
    job_type: str,
    candidate_edu_level: int,
    job_edu_requirement: int,
    candidate_city: str | None,
    job_city: str,
) -> int:
    """Pure rule-based scorer — no LLM, no I/O."""
    score = 30  # base (aligned jobs should not start artificially low)

    hard_required = filter_hard_technical_skills(required_skills)
    hard_bonus = filter_hard_technical_skills(bonus_skills)
    expanded_candidate = expand_skills_for_overlap(candidate_skills)

    required_overlap = (candidate_skills & hard_required) | (
        expanded_candidate & expand_skills_for_overlap(hard_required)
    )
    bonus_overlap = (candidate_skills & hard_bonus) | (
        expanded_candidate & expand_skills_for_overlap(hard_bonus)
    )
    missing_required = set(hard_required)
    for req in list(missing_required):
        if req in candidate_skills:
            missing_required.discard(req)
            continue
        related = expand_skills_for_overlap({req})
        if expanded_candidate & related:
            missing_required.discard(req)

    score += min(36, len(required_overlap) * 9)       # +9 per required skill, cap 36
    score += min(8, len(bonus_overlap) * 2)         # +2 per bonus skill, cap 8
    score -= min(12, len(missing_required) * 3)     # -3 per missing hard skill, cap 12

    # ── 2. Title / role match (≈18 pt) ─────────────────────────────────────
    score += role_alignment_bonus(target_role, job_title, job_type)
    if title_contains_target:
        score += 8
    if target_role.lower() in job_type.lower():
        score += 4

    # ── 3. Education (≈10 pt) ──────────────────────────────────────────────
    score += _education_score(candidate_edu_level, job_edu_requirement)

    # ── 4. City (≈8 pt) ────────────────────────────────────────────────────
    score += _city_score(candidate_city, job_city)

    return max(0, min(98, int(score)))


def _education_score(candidate: int, required: int) -> int:
    if candidate == 0:
        return 5   # unknown → neutral
    if candidate >= required:
        return 10  # meets or exceeds
    if candidate + 1 >= required:
        return 5   # one level below
    return 0        # significant gap


def _city_score(candidate: str | None, job_city: str) -> int:
    if candidate is None or not candidate.strip():
        return 4   # unknown → neutral
    c = candidate.strip()
    j = job_city.strip()
    if c == j:
        return 8
    # Same metro area / nearby cities
    if (c, j) in _NEARBY_CITIES or (j, c) in _NEARBY_CITIES:
        return 5
    return 0


# Pairs of cities considered "nearby" for scoring purposes
_NEARBY_CITIES: set[tuple[str, str]] = {
    ("北京", "天津"),
    ("广州", "深圳"),
    ("广州", "佛山"),
    ("深圳", "珠海"),
    ("上海", "苏州"),
    ("上海", "杭州"),
    ("上海", "南京"),
    ("杭州", "南京"),
    ("苏州", "南京"),
    ("苏州", "无锡"),
    ("西安", "成都"),
    ("成都", "重庆"),
}


# ── public API ──────────────────────────────────────────────────────────────

def compute_match_scores(
    candidate: CandidateProfile | dict[str, Any],
    parsed_resume: StructuredResume | dict[str, Any],
    jobs: list[dict[str, Any]],
    llm: NarrativeEngine | None = None,
) -> list[dict[str, Any]]:
    """Score all *jobs* for the given *candidate*.

    Returns a list of score dicts sorted descending, each compatible with the
    existing ``MatchItem`` schema::

        {"jobId": str, "score": int, "summary": str,
         "strengths": list[str], "gapAnalysis": list[str]}

    The preprocessing (LLM skill normalisation, JD analysis) happens in batch
    before any per-job scoring so the hot loop is pure arithmetic.
    """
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

    # 1. Preprocess
    candidate_ctx = _extract_candidate_context(profile, parsed, llm)
    jobs_ctx = _extract_jobs_context(jobs, llm)

    # 2. Score
    results: list[dict[str, Any]] = []

    for job in jobs:
        jid = job.get("id", "")
        jctx = jobs_ctx.get(jid, {})
        title = job.get("title", "")
        job_type = job.get("jobType", "")

        if not is_job_role_compatible(profile.target_role, title, job_type):
            continue

        required_skills = jctx.get("required_skills") or set()
        bonus_skills = jctx.get("bonus_skills") or set()
        if not required_skills and not bonus_skills:
            required_skills = jctx.get("canonical_skills") or set()

        score = _compute_single_score(
            candidate_skills=candidate_ctx["canonical_skills"],
            required_skills=required_skills,
            bonus_skills=bonus_skills,
            title_contains_target=role_title_aligned(profile.target_role, title),
            target_role=profile.target_role,
            job_title=title,
            job_type=job_type,
            candidate_edu_level=candidate_ctx["education_level"],
            job_edu_requirement=jctx.get("education_requirement", 0),
            candidate_city=candidate_ctx.get("city"),
            job_city=jctx.get("city", ""),
        )

        result = _build_result(
            job_id=jid,
            score=score,
            title=title,
            required_skills=required_skills,
            bonus_skills=bonus_skills,
            candidate_skills=candidate_ctx["canonical_skills"],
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
    """Pick final match list for API response.

    - Prefer scores >= min_score, up to limit (may return fewer than limit).
    - If none reach min_score, return top limit jobs sorted by score descending.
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


def _build_result(
    *,
    job_id: str,
    score: int,
    title: str,
    required_skills: set[str],
    bonus_skills: set[str],
    candidate_skills: set[str],
) -> dict[str, Any]:
    """Construct the result dict matching the ``score_match`` output schema."""
    # strengths — matched required skills first, then matched bonus skills
    matched_req = sorted((candidate_skills & required_skills))
    matched_bonus = sorted((candidate_skills & bonus_skills) - required_skills)
    strengths = [f"已覆盖技能：{s}" for s in (matched_req + matched_bonus)[:3]]
    if not strengths:
        strengths = ["目标岗位方向与你的练习方向接近"]

    # gaps — missing required skills
    missing = sorted(required_skills - candidate_skills)
    gap_analysis = [f"待补强：{s}" for s in missing[:3]]
    if not gap_analysis:
        gap_analysis = ["可继续补充量化成果和业务影响"]

    summary = f"{title} 与你的目标方向较为契合，技能匹配度约为 {score}% 。"

    return {
        "jobId": job_id,
        "score": score,
        "summary": summary,
        "strengths": strengths,
        "gapAnalysis": gap_analysis,
    }
