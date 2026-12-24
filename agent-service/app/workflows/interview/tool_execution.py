from __future__ import annotations

import logging
from typing import Any

from ...agent.context_adapter import InterviewContext as RuntimeInterviewContext

logger = logging.getLogger(__name__)


class InterviewToolExecutor:
    """Encapsulates InterviewAgent tool execution across all exec strategies.

    Preserves the three execution paths:
    1. Injected test toolbox (self._agent.toolbox.execute)
    2. Global tool registry (BaseAgentRuntime.execute_tool)
    3. Structured workflow tool fallback (BaseAgentRuntime.execute_workflow_tool)
    """

    def __init__(self, agent):
        self._agent = agent

    def execute(self, decision, context) -> Any:
        agent = self._agent
        session_id = context.request.conversation_session_id

        if agent.toolbox is not None:
            return agent.toolbox.execute(decision, session_id=session_id)

        if agent.registry.has(decision.name):
            runtime_context = RuntimeInterviewContext(
                candidate=context.request.candidate.model_dump(by_alias=True) if context.request.candidate else None,
                resume_text=context.resume_text,
                target_job_id=context.request.target_job_id,
                session_id=session_id,
                topic=context.target_role,
                asked_questions=[turn.content for turn in context.history if turn.speaker == "agent"],
            )
            arguments = agent.context_adapter.resolve_tool_arguments(
                decision.name,
                decision.arguments,
                runtime_context,
            )
            logger.info(
                "interview_agent.runtime_tool_call name=%s reason=%s source=%s",
                decision.name,
                decision.reason,
                decision.source,
            )
            return agent.execute_tool(decision.name, arguments, runtime_context, confirmed=True)

        return agent.execute_workflow_tool(
            decision.tool,
            decision.arguments,
            source=decision.source,
            session_id=session_id,
        )
