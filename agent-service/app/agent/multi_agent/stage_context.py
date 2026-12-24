"""Stage outputs and prior-job references shared by specialist executors."""

from typing import Any

from ..context import AgentContext
from ..context_composer import ContextComposer
from ..stage_result import StageResult
from .execution_plan import ExecutionStage


def context_summary(context: AgentContext, message: str) -> str:
    try:
        return ContextComposer().compose_for_plan(context, message)
    except Exception:
        return context.context_summary()


def _as_plain_data(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _as_plain_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_as_plain_data(v) for v in value]
    if hasattr(value, "model_dump"):
        try:
            return _as_plain_data(value.model_dump(by_alias=True))
        except TypeError:
            return _as_plain_data(value.model_dump())
    if hasattr(value, "dict"):
        try:
            return _as_plain_data(value.dict())
        except TypeError:
            return _as_plain_data(value.dict)
    return str(value)


def _first_non_empty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _is_contextual_research_query(query: str) -> bool:
    text = str(query or "").lower().strip()
    if not text:
        return False
    markers = (
        "top job",
        "first job",
        "top company",
        "first company",
        "matched company",
        "this company",
        "that company",
        "this job",
        "that job",
        "排名第一",
        "第一名",
        "首个",
        "该公司",
        "这家公司",
        "这个公司",
        "该岗位",
        "这个岗位",
        "匹配岗位",
        "匹配结果",
        "前两",
        "前二",
        "两名",
        "刚才",
        "上一步",
    )
    return any(marker in text for marker in markers)


def _looks_like_compound_request(message: str) -> bool:
    text = str(message or "").lower()
    separators = ("然后", "再", "并", "同时", "之后", "，", ",", " and ", " then ")
    task_markers = (
        "匹配",
        "检索",
        "搜索",
        "查询",
        "画像",
        "简历",
        "面试",
        "match",
        "search",
        "profile",
        "resume",
        "interview",
    )
    return any(sep in text for sep in separators) and sum(1 for marker in task_markers if marker in text) >= 2


def _extract_top_match_from_data(data: Any) -> dict[str, Any] | None:
    plain = _as_plain_data(data)
    if not isinstance(plain, dict):
        return None
    matches = plain.get("matches")
    if not isinstance(matches, list) or not matches:
        return None
    first = matches[0]
    if not isinstance(first, dict):
        return None
    top = {
        "jobId": _first_non_empty(first.get("jobId"), first.get("job_id"), first.get("id")),
        "canonicalJobId": _first_non_empty(first.get("canonicalJobId"), first.get("canonical_job_id")),
        "title": _first_non_empty(first.get("title"), first.get("jobTitle"), first.get("job_title")),
        "company": _first_non_empty(first.get("company"), first.get("companyName"), first.get("company_name")),
        "score": first.get("score"),
        "summary": _first_non_empty(first.get("summary"), first.get("reason")),
    }
    for details_key in ("job", "jobSnapshot", "job_snapshot", "jobRef", "job_ref"):
        details = first.get(details_key) if isinstance(first.get(details_key), dict) else {}
        if isinstance(details, dict):
            top["title"] = top["title"] or _first_non_empty(details.get("title"), details.get("jobTitle"))
            top["company"] = top["company"] or _first_non_empty(details.get("company"), details.get("companyName"))
            top["jobId"] = top["jobId"] or _first_non_empty(details.get("jobId"), details.get("id"))
    return {k: v for k, v in top.items() if v not in ("", None, [])}


def _active_jobs_from_context(context: AgentContext, *, limit: int = 3) -> list[dict[str, Any]]:
    wm = context.working_memory or {}
    candidates: list[Any] = [
        wm.get("topMatchedJob"),
        wm.get("activeJobRef"),
        wm.get("lastStageResult"),
    ]
    stage_results = wm.get("stageResults")
    if isinstance(stage_results, list):
        candidates.extend(reversed(stage_results))
    tool_results = getattr(context, "tool_results", {}) or {}
    candidates.append(tool_results.get("match_jobs"))

    jobs: list[dict[str, Any]] = []

    def add_job(job: dict[str, Any]) -> None:
        clean = {k: v for k, v in job.items() if v not in ("", None, [])}
        if not clean:
            return
        key = (
            str(clean.get("jobId") or clean.get("canonicalJobId") or ""),
            str(clean.get("company") or ""),
            str(clean.get("title") or ""),
        )
        existing = {
            (
                str(item.get("jobId") or item.get("canonicalJobId") or ""),
                str(item.get("company") or ""),
                str(item.get("title") or ""),
            )
            for item in jobs
        }
        if key not in existing:
            jobs.append(clean)

    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        if candidate.get("topMatchedJob") and isinstance(candidate.get("topMatchedJob"), dict):
            nested = candidate["topMatchedJob"]
            if nested.get("company") or nested.get("title") or nested.get("jobId"):
                add_job(dict(nested))
                continue
        if candidate.get("matches"):
            matches = candidate.get("matches")
            if isinstance(matches, list):
                for match in matches[:limit]:
                    top = _extract_top_match_from_data({"matches": [match]})
                    if top:
                        add_job(top)
                continue
        if candidate.get("company") or candidate.get("title") or candidate.get("jobId"):
            add_job({
                k: v
                for k, v in {
                    "company": candidate.get("company"),
                    "title": candidate.get("title"),
                    "jobId": candidate.get("jobId") or candidate.get("canonicalJobId"),
                    "canonicalJobId": candidate.get("canonicalJobId"),
                }.items()
                if v not in ("", None, [])
            })
    return jobs[:limit]


def _compact_stage_result(stage: ExecutionStage, outcome: StageResult) -> dict[str, Any]:
    payload = outcome.response
    tools = {c["tool"]: c.get("result") for c in outcome.calls if c.get("success")}
    result: dict[str, Any] = {
        "taskId": stage.task_id,
        "taskKind": stage.task_kind,
        "owner": stage.owner,
        "goal": stage.goal,
        "status": outcome.status,
    }
    if stage.workflow_tool:
        result["tool"] = stage.workflow_tool
        if outcome.status != "success":
            return result
        top = _extract_top_match_from_data(payload.match if payload and payload.match else tools.get(stage.workflow_tool))
        if top:
            result["topMatchedJob"] = top
            if top.get("company"):
                result["company"] = top["company"]
            if top.get("title"):
                result["title"] = top["title"]
    elif stage.owner == "research":
        result["toolResults"] = _as_plain_data(tools)
        result["sourceCount"] = len(outcome.sources)
    elif stage.task_kind == "profile_update":
        update_result = tools.get("propose_profile_update")
        if update_result:
            result["profileUpdate"] = _as_plain_data(update_result)
    return result


def _record_stage_result(stage: ExecutionStage, context: AgentContext, outcome: StageResult) -> None:
    result = _compact_stage_result(stage, outcome)
    context.working_memory["lastStageResult"] = result
    stage_results = context.working_memory.setdefault("stageResults", [])
    if isinstance(stage_results, list):
        stage_results.append(result)
        del stage_results[:-8]
    top = result.get("topMatchedJob")
    if isinstance(top, dict):
        context.working_memory["topMatchedJob"] = top
        if top.get("company"):
            context.working_memory["activeCompany"] = top["company"]
        if top.get("title"):
            context.working_memory["activeJobTitle"] = top["title"]
        if top.get("jobId"):
            context.working_memory["activeJobId"] = top["jobId"]
