import logging
from collections.abc import Iterator
from typing import Any

from ..job_identity import build_job_snapshot
from ..llm import NarrativeEngine
from ..models import MatchItem, MatchRequest, MatchResponse, TraceStep
from ..scoring import compute_match_scores, select_ranked_matches
from ..tools import (
    GET_JOB_DETAIL_TOOL,
    PARSE_RESUME_TOOL,
    SEARCH_EXTERNAL_JOBS_TOOL,
    SEARCH_JOBS_TOOL,
)
from ..workflow_tool_audit import invoke_tool_logged

logger = logging.getLogger(__name__)


def _running_step(step: str, summary: str, tool_calls: list[str]) -> TraceStep:
    return TraceStep(
        step=step,
        status="running",
        summary=summary,
        toolCalls=tool_calls,
        warnings=[],
    )


def _strip_job_ref(job: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in job.items() if k != "jobRef"}


def _detail_invoke_payload(job: dict[str, Any]) -> dict[str, Any]:
    ref = job.get("jobRef") or {}
    cid = ref.get("canonicalJobId")
    if cid:
        return {"canonical_job_id": cid}
    return {"job_id": job["id"]}


def _profile_hints_from_gap(
    gap_analysis: list[str],
    job_ref: dict[str, Any] | None,
    score: int = 100,
) -> list[dict[str, Any]]:
    if score < 60:
        return []
    evidence: list[str] = []
    if job_ref:
        if job_ref.get("canonicalJobId"):
            evidence.append(f"job:{job_ref['canonicalJobId']}")
        elif job_ref.get("providerJobId"):
            evidence.append(f"job:{job_ref.get('provider', '')}:{job_ref.get('providerJobId')}")
    hints: list[dict[str, Any]] = []
    for line in gap_analysis:
        s = str(line).strip()
        for prefix in ("待补强：", "待补强:", "缺口：", "缺口:", "待补强 "):
            if prefix in s:
                s = s.split(prefix, 1)[-1].strip()
                break
        if not s or s.startswith("可继续"):
            continue
        hints.append(
            {
                "type": "skill_gap",
                "path": "skills",
                "value": s,
                "reason": "岗位匹配结果中的技能缺口",
                "evidence": list(evidence),
                "confidence": 0.65,
                "suggestedOperation": "merge",
            }
        )
    return hints[:8]


def _job_dedup_keys(job: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    ref = job.get("jobRef") or {}
    if ref.get("canonicalJobId"):
        keys.add(f"cid:{ref['canonicalJobId']}")
    if ref.get("provider") and ref.get("providerJobId"):
        keys.add(f"pid:{ref['provider']}:{ref['providerJobId']}")
    if job.get("id"):
        keys.add(f"id:{job['id']}")
    title = "".join(str(job.get("title") or "").split()).lower()
    company = "".join(str(job.get("company") or "").split()).lower()
    if title and company:
        keys.add(f"tc:{title}|{company}")
    return keys


def _merge_unique_jobs(primary: list[dict[str, Any]], extra: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for job in primary + extra:
        keys = _job_dedup_keys(job)
        if not keys or (keys & seen):
            continue
        seen |= keys
        merged.append(job)
    return merged


def _merge_profile_hints(rows: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for row in rows:
        for h in row:
            key = (str(h.get("type")), str(h.get("value")))
            if key in seen:
                continue
            seen.add(key)
            out.append(h)
    return out[:24]


def iter_match_events(request: MatchRequest) -> Iterator[tuple[str, TraceStep | MatchResponse]]:
    trace: list[TraceStep] = []
    warning = NarrativeEngine().warning()
    warnings = [warning] if warning else []
    logger.info(
        "workflow.match.start targetRole=%s skills=%s limit=%s resumeChars=%s",
        request.candidate.target_role,
        len(request.candidate.skills),
        request.limit or 15,
        len(request.resume_text or ""),
    )

    yield "trace", _running_step("react.parse_resume", "正在解析简历与项目经历。", [PARSE_RESUME_TOOL.name])
    parsed_resume = invoke_tool_logged(
        PARSE_RESUME_TOOL,
        {
            "resume_text": request.resume_text,
            "candidate": request.candidate.model_dump(by_alias=True),
        },
        source="workflow.match",
        session_id=request.conversation_session_id,
    )
    parse_step = TraceStep(
        step="react.parse_resume",
        status="fallback" if warning else "completed",
        summary="先解析简历与项目经历，确定后续检索关键词。",
        toolCalls=[PARSE_RESUME_TOOL.name],
        warnings=warnings,
    )
    trace.append(parse_step)
    yield "trace", parse_step

    limit_n = request.limit or 15
    search_limit = min(max(limit_n * 3, limit_n + 15), 60)
    target_role = request.candidate.target_role
    from ..job_query_infer import infer_match_search_query

    parsed_skills = parsed_resume.get("skills") if isinstance(parsed_resume, dict) else []
    skills = list(dict.fromkeys([
        *[str(s) for s in (request.candidate.skills or []) if str(s).strip()],
        *[str(s) for s in (parsed_skills or []) if str(s).strip()],
    ]))[:20]
    q = infer_match_search_query(
        target_role=request.candidate.target_role,
        resume_text=request.resume_text,
        skills=skills,
        parsed_resume=parsed_resume if isinstance(parsed_resume, dict) else None,
    )
    preferred_city = getattr(request.candidate, "preferred_city", None) or None

    external_jobs: list[dict[str, Any]] = []
    ext_warnings: list[str] = []
    external_live = False
    used_fallback = True

    if request.use_external_jobs:
        yield "trace", _running_step(
            "react.search_external_jobs",
            f"正在外部岗位库中检索「{q}」。",
            [SEARCH_EXTERNAL_JOBS_TOOL.name],
        )
        ext_wrap = invoke_tool_logged(
            SEARCH_EXTERNAL_JOBS_TOOL,
            {
                "query": q,
                "preferred_skills": skills,
                "limit": search_limit,
                "preferred_city": preferred_city,
                "candidate_role": target_role,
            },
            source="workflow.match",
            session_id=request.conversation_session_id,
        )
        external_jobs = list(ext_wrap.get("jobs") or [])
        ext_warnings = list(ext_wrap.get("warnings") or [])
        ext_source = str(ext_wrap.get("source") or "")
        external_live = ext_source in {"zizai", "http"}
        used_fallback = len(external_jobs) == 0
    else:
        warnings.append("外部岗位检索已关闭，使用本地 jobs.json。")

    if ext_warnings:
        warnings.extend(ext_warnings)

    if used_fallback:
        if request.use_external_jobs:
            warnings.append("外部岗位库无命中，已降级使用本地 jobs.json。")
        yield "trace", _running_step(
            "react.search_jobs",
            f"外部无结果，正在使用本地岗位库检索「{q}」。",
            [SEARCH_JOBS_TOOL.name],
        )
        search_results = invoke_tool_logged(
            SEARCH_JOBS_TOOL,
            {
                "query": q,
                "preferred_skills": skills,
                "limit": search_limit,
                "preferred_city": preferred_city,
                "candidate_role": target_role,
            },
            source="workflow.match",
            session_id=request.conversation_session_id,
        )
        search_step = TraceStep(
            step="react.search_jobs",
            status="completed",
            summary=f"本地库检索到 {len(search_results)} 个岗位（外部检索已降级）。",
            toolCalls=[SEARCH_JOBS_TOOL.name],
            warnings=[],
        )
    else:
        search_results = external_jobs
        search_step = TraceStep(
            step="react.search_external_jobs",
            status="completed",
            summary=f"外部岗位库检索到 {len(search_results)} 个岗位。",
            toolCalls=[SEARCH_EXTERNAL_JOBS_TOOL.name],
            warnings=[],
        )

    search_results = _merge_unique_jobs(search_results, [])

    # 外部真实 API 已有命中但不足目标条数：用本地 jobs.json 补足（非 external mock）。
    if (
        not used_fallback
        and external_live
        and len(search_results) < limit_n
    ):
        local_supplement = invoke_tool_logged(
            SEARCH_JOBS_TOOL,
            {
                "query": q,
                "preferred_skills": skills,
                "limit": search_limit,
                "preferred_city": preferred_city,
                "candidate_role": target_role,
            },
            source="workflow.match",
            session_id=request.conversation_session_id,
        )
        before = len(search_results)
        search_results = _merge_unique_jobs(search_results, local_supplement)
        if len(search_results) > search_limit:
            search_results = search_results[:search_limit]
        if len(search_results) > before:
            warnings.append(
                f"外部 API 仅 {before} 条，已从本地岗位库补足至 {len(search_results)} 条（未使用 mock）。"
            )

    trace.append(search_step)
    yield "trace", search_step

    logger.info(
        "workflow.match.search_completed fallback=%s targetRole=%s resultIds=%s",
        used_fallback,
        q,
        [job["id"] for job in search_results],
    )

    total_jobs = len(search_results)
    yield "trace", _running_step(
        "react.get_job_detail",
        f"正在补充岗位详情（0/{total_jobs}）…",
        [GET_JOB_DETAIL_TOOL.name],
    )
    detailed_jobs = []
    for index, job in enumerate(search_results, start=1):
        detail = invoke_tool_logged(
            GET_JOB_DETAIL_TOOL,
            _detail_invoke_payload(job),
            source="workflow.match",
            session_id=request.conversation_session_id,
        )
        detailed_jobs.append(detail)
        if index < total_jobs and (index == 1 or index % 3 == 0 or index == total_jobs - 1):
            yield "trace", _running_step(
                "react.get_job_detail",
                f"正在补充岗位详情（{index}/{total_jobs}）…",
                [GET_JOB_DETAIL_TOOL.name],
            )

    detail_step = TraceStep(
        step="react.get_job_detail",
        status="completed",
        summary="补充岗位详情，用于后续技能缺口与匹配度计算。",
        toolCalls=[GET_JOB_DETAIL_TOOL.name],
        warnings=[],
    )
    trace.append(detail_step)
    yield "trace", detail_step

    yield "trace", _running_step(
        "react.score_match",
        "正在分析岗位匹配度（规则引擎）。",
        ["compute_match_scores"],
    )
    matches = compute_match_scores(
        candidate=request.candidate,
        parsed_resume=parsed_resume,
        jobs=detailed_jobs,
        llm=None,
    )
    if not matches and not used_fallback:
        local_results = invoke_tool_logged(
            SEARCH_JOBS_TOOL,
            {
                "query": q,
                "preferred_skills": skills,
                "limit": search_limit,
                "preferred_city": preferred_city,
                "candidate_role": target_role,
            },
            source="workflow.match",
            session_id=request.conversation_session_id,
        )
        known_ids = {str(j.get("id")) for j in detailed_jobs}
        for job in local_results or []:
            if str(job.get("id")) in known_ids:
                continue
            detail = invoke_tool_logged(
                GET_JOB_DETAIL_TOOL,
                _detail_invoke_payload(job),
                source="workflow.match",
                session_id=request.conversation_session_id,
            )
            detailed_jobs.append(detail)
        if detailed_jobs:
            matches = compute_match_scores(
                candidate=request.candidate,
                parsed_resume=parsed_resume,
                jobs=detailed_jobs,
                llm=None,
            )
            if matches:
                warnings.append("外部候选与目标方向不匹配，已从本地岗位库补充候选。")
    top_matches = select_ranked_matches(matches, limit=limit_n, min_score=60)
    if top_matches and any(int(item.get("score") or 0) < 60 for item in top_matches):
        warnings.append(
            f"匹配分达到 60 分的岗位不足 {limit_n} 个，已按分数从高到低补充低于 60 分的保底参考岗位。"
        )
    detailed_by_id = {j["id"]: j for j in detailed_jobs}

    per_hint_rows: list[list[dict[str, Any]]] = []
    match_items: list[MatchItem] = []
    for item in top_matches:
        dj = detailed_by_id.get(item["jobId"])
        payload: dict[str, Any] = dict(item)
        job_ref = None
        if dj:
            snap = build_job_snapshot(dj)
            payload["jobRef"] = snap["jobRef"]
            payload["jobSnapshot"] = snap
            job_ref = snap["jobRef"]
        hints = _profile_hints_from_gap(
            item.get("gapAnalysis") or [],
            job_ref,
            score=int(item.get("score") or 0),
        )
        payload["profileUpdateHints"] = hints
        per_hint_rows.append(hints)
        match_items.append(MatchItem.model_validate(payload))

    merged_hints = _merge_profile_hints(per_hint_rows)

    logger.info(
        "workflow.match.score_completed topMatches=%s",
        [{"jobId": item["jobId"], "score": item["score"]} for item in top_matches],
    )
    score_step = TraceStep(
        step="react.score_match",
        status="completed",
        summary="计算岗位匹配分，并抽取优势与技能缺口。",
        toolCalls=["compute_match_scores"],
        warnings=[],
    )
    trace.append(score_step)
    yield "trace", score_step

    finish_step = TraceStep(
        step="react.finish",
        status="completed",
        summary="岗位匹配链路完成，已返回 Top 匹配岗位。",
        toolCalls=[],
        warnings=[],
    )
    trace.append(finish_step)
    yield "trace", finish_step

    yield "result", MatchResponse(
        matches=match_items,
        trace=trace,
        warnings=warnings,
        profile_update_hints=merged_hints,
    )
    logger.info(
        "workflow.match.end matchCount=%s warnings=%s hints=%s",
        len(match_items),
        len(warnings),
        len(merged_hints),
    )


def run_match(request: MatchRequest) -> MatchResponse:
    final_result: MatchResponse | None = None
    for event, payload in iter_match_events(request):
        if event == "result":
            final_result = payload

    if final_result is None:
        raise ValueError("Match workflow did not produce a result")

    return final_result
