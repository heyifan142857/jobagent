"""Isolate speculative changes until the chat turn produces its public result."""

from copy import deepcopy
from dataclasses import replace

from .context import AgentContext


class ChatTurn:
    # The planner and specialists never own session identity, permissions,
    # long-term profile or the official dialogue. Only commit session outputs.
    _outputs = (
        "candidate", "target_job_id", "active_resume_asset_id", "active_interview_session_id",
        "interview_opening_question_history", "completed_workflows", "tool_results",
        "pending_tool_confirmation", "tool_calls", "observations", "artifacts",
        "active_artifacts", "working_memory",
    )
    _transient = ("_rag_catalog_text", "currentResearchSources", "researchSources", "researchEvidence")

    def __init__(self, session: AgentContext, message: str):
        self.session = session
        self.message = message
        self.context = deepcopy(replace(session, logger=None, plan=[], current_iteration=0))
        self.context.logger = session.logger
        self.context.defer_assistant_messages = True
        for key in self._transient:
            self.context.working_memory.pop(key, None)
        self.context.add_user_message(message)

    def commit(self, answer: str) -> None:
        for key in self._transient:
            self.context.working_memory.pop(key, None)
        for name in self._outputs:
            setattr(self.session, name, getattr(self.context, name))
        self.session.add_user_message(self.message)
        self.session.add_assistant_message(answer)
