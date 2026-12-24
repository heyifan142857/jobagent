"""Validate domain artifacts and apply the same state transitions on normal and confirmed calls."""

from dataclasses import dataclass

from ..models import InterviewResponse, MatchResponse, ResumeResponse
from .context import AgentContext
from .match_recall import set_last_match_report


@dataclass
class WorkflowResults:
    match: MatchResponse | None = None
    resume: ResumeResponse | None = None
    interview: InterviewResponse | None = None

    def apply(self, context: AgentContext, tool: str, result: object) -> None:
        if not isinstance(result, dict) or "error" in result:
            return
        if tool == "match_jobs" and "matches" in result:
            self.match = MatchResponse.model_validate(result)
            set_last_match_report(context, result)
            if result["matches"]:
                context.set_active_job_from_match(result["matches"][0])
            else:
                context.target_job_id = None
                context.refresh_working_memory()
        elif tool == "generate_resume" and "structuredResume" in result:
            self.resume = ResumeResponse.model_validate(result)
        elif tool == "start_interview" and "status" in result:
            self.interview = InterviewResponse.model_validate(result)
