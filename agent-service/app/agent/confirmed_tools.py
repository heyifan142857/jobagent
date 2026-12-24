"""Resume a pending action without starting a planning loop."""

from collections.abc import Callable, Iterator
from typing import Any

from ..llm import NarrativeEngine
from ..models import ChatResponse, TraceStep
from .chat_tool_runtime import ChatToolRuntime
from .context import AgentContext
from .tracing import completed_step, running_step
from .workflow_results import WorkflowResults


class ConfirmedToolRuntime(ChatToolRuntime):
    def run_confirmed_tool(
        self,
        context: AgentContext,
        message: str,
        confirmed_action: dict[str, Any],
        *,
        specialist_id: str | None = None,
        claim: Callable[[str, str], None] | None = None,
        preamble_traces: list[TraceStep] | None = None,
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        if not context.defer_assistant_messages:
            context.add_user_message(message)
        action_type = str((confirmed_action or {}).get("actionType") or "")
        pending = context.pending_tool_confirmation or {}
        tool_name = str(pending.get("tool") or "")
        expected_action_type = f"confirm_tool:{tool_name}" if tool_name else ""
        if (
            not tool_name or action_type != expected_action_type or not self.registry.has(tool_name)
            or not pending.get("confirmationId")
            or confirmed_action.get("confirmationId") != pending["confirmationId"]
        ):
            reply_text = "没有找到可确认的待执行工具，请重新发起操作。"
            context.add_assistant_message(reply_text)
            yield from self._stream_answer_chunks(preamble_traces or [], self._chunk_text(reply_text))
            yield "result", ChatResponse(
                sessionId=context.session_id,
                message=reply_text,
                actions=[],
                trace=preamble_traces or [],
                warnings=["没有可确认的待执行工具。"],
            )
            return

        arguments = dict(pending.get("arguments") or {})

        def consume_confirmation() -> None:
            if claim is not None:
                claim(tool_name, pending["confirmationId"])
            context.pending_tool_confirmation = None

        trace_steps = list(preamble_traces or [])
        events = self.run_tool(
            tool_name, arguments, context, metadata={}, confirmed=True, before_invoke=consume_confirmation,
        )
        result = yield from self.collect_traces(events, trace_steps)
        success = self.tool_result_success(result)
        summary = self.summarize_tool_result(tool_name, result)
        if success:
            context.mark_workflow_completed(tool_name)

        if success and self.registry.has(tool_name):
            reply_text = self.registry.get(tool_name).render_response(result)
        elif isinstance(result, dict) and result.get("error"):
            reply_text = f"{self._workflow_label(tool_name)}执行失败：{result.get('error')}"
        else:
            reply_text = summary
        context.add_assistant_message(reply_text)

        from .multi_agent.handoff import record_active_specialist, suggest_handoff_actions

        artifacts = WorkflowResults()
        artifacts.apply(context, tool_name, result)
        match_result, resume_result, interview_result = artifacts.match, artifacts.resume, artifacts.interview

        handoff_actions = suggest_handoff_actions(
            specialist_id,
            match_result=match_result,
            resume_result=resume_result,
            interview_pending=interview_result is not None and interview_result.status == "in_progress",
        )
        record_active_specialist(context, specialist_id)
        yield from self._stream_answer_chunks(trace_steps, self._chunk_text(reply_text))
        yield "result", ChatResponse(
            sessionId=context.session_id,
            message=reply_text,
            actions=handoff_actions,
            match=match_result,
            resume=resume_result,
            interview=interview_result,
            activeSpecialist=specialist_id,
            trace=trace_steps,
            warnings=[] if success else self._tool_trace_warnings(tool_name, result, success),
        )

    def stream_text_reply(
        self,
        trace_steps: list[TraceStep],
        text: str,
    ) -> Iterator[tuple[str, TraceStep | str]]:
        return (yield from self._stream_answer_chunks(trace_steps, self._chunk_text(text)))

    def _stream_answer_chunks(self, all_trace_steps: list[TraceStep], chunks: Iterator[str]):
        yield "trace", running_step("agent.answer", "正在组织回答...")
        text = yield from self._stream_chunks(chunks)
        answer_step = completed_step("agent.answer", "回答已生成。")
        all_trace_steps.append(answer_step)
        yield "trace", answer_step
        return text

    def _stream_chunks(self, chunks: Iterator[str]):
        parts: list[str] = []
        for delta in chunks:
            if not delta:
                continue
            parts.append(delta)
            yield "delta", delta
        return "".join(parts)

    def _chunk_text(self, text: str) -> Iterator[str]:
        chunker = getattr(self.engine, "chunk_text", NarrativeEngine.chunk_text)
        yield from chunker(text)
