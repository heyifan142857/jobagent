import logging
from collections.abc import Iterator

from ..models import InterviewRequest, MatchRequest, ResumeRequest, TraceStep, WorkflowRequest, WorkflowResponse
from .interview import DEFAULT_INTERVIEW_ROUNDS, iter_interview_start_events
from .matching import iter_match_events
from .resume import iter_resume_events

logger = logging.getLogger(__name__)


def _running_plan_step(target_role: str) -> TraceStep:
    return TraceStep(
        step="workflow.plan",
        status="running",
        summary=f"正在为 {target_role} 安排完整求职练习流程。",
        toolCalls=[],
        warnings=[],
    )


def iter_workflow_events(request: WorkflowRequest) -> Iterator[tuple[str, TraceStep | WorkflowResponse]]:
    logger.info(
        "workflow.full.start targetRole=%s targetJobId=%s resumeChars=%s",
        request.candidate.target_role,
        request.target_job_id,
        len(request.resume_text or ""),
    )
    yield "trace", _running_plan_step(request.candidate.target_role)
    plan_step = TraceStep(
        step="workflow.plan",
        status="completed",
        summary=f"为 {request.candidate.target_role} 生成完整求职流程计划：岗位匹配 -> 简历定制 -> 面试计划。",
        toolCalls=[],
        warnings=[],
    )
    yield "trace", plan_step

    trace: list[TraceStep] = [plan_step]
    warnings: list[str] = []

    match_result = None
    for event, payload in iter_match_events(
        MatchRequest(
            candidate=request.candidate,
            resumeText=request.resume_text,
            limit=3,
            conversationSessionId=request.conversation_session_id,
        )
    ):
        if event == "trace":
            yield event, payload
        else:
            match_result = payload
    if match_result is None:
        raise ValueError("Workflow match stage did not produce a result")
    logger.info("workflow.full.match_completed matchCount=%s warnings=%s", len(match_result.matches), len(match_result.warnings))

    warnings.extend(match_result.warnings)
    trace.extend(match_result.trace)
    match_complete_step = TraceStep(
        step="workflow.execute_match",
        status="completed",
        summary="已完成岗位匹配子任务。",
        toolCalls=[],
        warnings=[],
    )
    trace.append(match_complete_step)
    yield "trace", match_complete_step

    target_job_id = request.target_job_id
    if not target_job_id and match_result.matches:
        m0 = match_result.matches[0]
        ref = m0.job_ref
        if ref is None and m0.job_snapshot:
            ref = m0.job_snapshot.get("jobRef")
        if ref and ref.get("canonicalJobId"):
            target_job_id = ref["canonicalJobId"]
        else:
            target_job_id = m0.job_id

    resume_result = None
    for event, payload in iter_resume_events(
        ResumeRequest(
            candidate=request.candidate,
            targetJobId=target_job_id,
            resumeText=request.resume_text,
            conversationSessionId=request.conversation_session_id,
        )
    ):
        if event == "trace":
            yield event, payload
        else:
            resume_result = payload
    if resume_result is None:
        raise ValueError("Workflow resume stage did not produce a result")
    logger.info("workflow.full.resume_completed suggestions=%s warnings=%s", len(resume_result.suggestions), len(resume_result.warnings))

    warnings.extend(resume_result.warnings)
    trace.extend(resume_result.trace)
    resume_complete_step = TraceStep(
        step="workflow.execute_resume",
        status="completed",
        summary="已完成简历生成子任务。",
        toolCalls=[],
        warnings=[],
    )
    trace.append(resume_complete_step)
    yield "trace", resume_complete_step

    interview_result = None
    for event, payload in iter_interview_start_events(
        InterviewRequest(
            action="start",
            candidate=request.candidate,
            targetJobId=target_job_id,
            resumeText=request.resume_text,
            rounds=DEFAULT_INTERVIEW_ROUNDS,
            conversationSessionId=request.conversation_session_id,
        )
    ):
        if event == "trace":
            yield event, payload
        else:
            interview_result = payload
    if interview_result is None:
        raise ValueError("Workflow interview stage did not produce a result")
    logger.info("workflow.full.interview_completed sessionStatus=%s warnings=%s", interview_result.status, len(interview_result.warnings))

    warnings.extend(interview_result.warnings)
    trace.extend(interview_result.trace)
    interview_complete_step = TraceStep(
        step="workflow.execute_interview",
        status="completed",
        summary="已完成面试计划子任务。",
        toolCalls=[],
        warnings=[],
    )
    trace.append(interview_complete_step)
    yield "trace", interview_complete_step

    yield "result", WorkflowResponse(
        match=match_result,
        resume=resume_result,
        interview=interview_result,
        trace=trace,
        warnings=warnings,
    )
    logger.info("workflow.full.end warnings=%s traceSteps=%s", len(warnings), len(trace))


def run_workflow(request: WorkflowRequest) -> WorkflowResponse:
    final_result: WorkflowResponse | None = None
    for event, payload in iter_workflow_events(request):
        if event == "result":
            final_result = payload

    if final_result is None:
        raise ValueError("Workflow did not produce a result")

    return final_result
