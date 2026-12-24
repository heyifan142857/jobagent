from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Iterator
from typing import Any
from uuid import uuid4

from .context import AgentContext
from .response_composer import ResponseComposer, _wrap_user_input
from .confirmed_tools import ConfirmedToolRuntime
from .interview_choice import _recommended_interview_config_from_message
from .tool_reply import ToolReplyComposer
from .workflow_results import WorkflowResults
from .control import parse_agent_decision_json, parse_control_json
from ..config import get_settings
from ..llm import NarrativeEngine
from ..logging_config import request_id_var
from ..models import (
    ChatAction,
    ChatResponse,
    InterviewResponse,
    MatchResponse,
    ResumeResponse,
    TraceStep,
)
from .execution_logger import AgentExecutionLogger
from .intent_gate import (
    IntentGateResult,
    classify_intent_by_rules,
    classify_intent,
    has_job_task_intent,
    intent_text,
    is_chat_only_intent,
    user_message_requests_interview_workflow,
    user_message_requests_match_workflow,
    user_message_requests_resume_workflow,
)
from .prompts import (
    DECISION_PROMPT,
    PLAN_PROMPT,
    SYSTEM_PROMPT,
    get_current_date_string,
)
from .registry import ToolDefinition, ToolRegistry
from .runtime import BaseAgentRuntime
from .tracing import completed_step, running_step

from .source_links import ensure_source_links

logger = logging.getLogger(__name__)

# 计划中这些步骤属于「模拟面试准备/开场」链；LLM 有时会误判为 reply 并输出长段辅导，需强制回退为执行工具。
_INTERVIEW_PLAN_TOOLS = frozenset({"start_interview", "search_interview_questions", "search_interview_experiences"})


def _intent_text(message: str) -> str:
    return intent_text(message)


def _user_message_requests_interview_workflow(message: str) -> bool:
    return user_message_requests_interview_workflow(message)


def _user_message_requests_resume_workflow(message: str) -> bool:
    return user_message_requests_resume_workflow(message)


def _user_message_requests_match_workflow(message: str) -> bool:
    return user_message_requests_match_workflow(message)


class AgentCore(ConfirmedToolRuntime):
    def __init__(self, engine: NarrativeEngine, registry: ToolRegistry, allowed_tools: Iterable[str] | None = None) -> None:
        super().__init__(engine, registry, allowed_tools)
        self.responses = ResponseComposer(engine)
        self.context_composer = self.responses.context_composer
        self.tool_replies = ToolReplyComposer(engine, self.registry, self.context_composer)
        settings = get_settings()
        self.max_plan_steps = max(1, settings.agent_max_plan_steps)
        self.max_iterations = max(1, settings.agent_max_iterations)
        self.max_repair_attempts = max(0, settings.agent_max_repair_attempts)
        self._intent_gate_cache_key: tuple[int, int, str] | None = None
        self._intent_gate_cache_result: IntentGateResult | None = None

    # ------------------------------------------------------------------
    # 主入口：Plan -> Execute -> Observe 循环
    # ------------------------------------------------------------------
    def run(self, context: AgentContext, message: str) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        context.add_user_message(message)
        warnings = list(self.engine.warnings())

        # 初始化执行日志
        settings = get_settings()
        context.logger = AgentExecutionLogger(
            task_id=request_id_var.get(),
            log_dir=settings.log_dir if settings.agent_execution_log_enabled else None,
            enabled=settings.agent_execution_log_enabled,
        )
        context.logger.log_task_start(
            message,
            context.context_summary(),
            working_memory_summary=context.working_memory_summary(),
            working_memory=context.working_memory,
        )

        yield "trace", TraceStep(
            step="agent.working_memory",
            status="completed",
            summary=context.working_memory_summary(),
            metadata={
                "workingMemory": context.working_memory or {},
                "sessionSummaryPreview": (context.session_summary or "")[:400],
            },
        )

        if context.retrieved_history_chunks:
            chunk_titles = [str(item.get("title") or item.get("sourceId")) for item in context.retrieved_history_chunks]
            yield "trace", TraceStep(
                step="agent.history_retrieval",
                status="completed",
                summary="检索到相关历史会话：" + "、".join(chunk_titles[:5]),
                metadata={"chunks": context.retrieved_history_chunks},
            )

        logger.info(
            "agent.run.start messageChars=%s historyCount=%s targetJobId=%s mode=%s",
            len(message),
            len(context.history),
            context.target_job_id,
            self.engine.mode,
        )

        # ---------------- 阶段 1：制定计划 ----------------
        from .match_recall import has_stored_match_report, user_message_requests_match_recall
        from .intent_gate import classify_intent_by_rules

        recall_request = user_message_requests_match_recall(message)
        if recall_request:
            yield "trace", running_step("agent.bootstrap", "正在回顾已有匹配结果…")
        else:
            yield "trace", running_step("agent.bootstrap", "正在理解你的需求…")
            yield "trace", running_step("agent.plan", "正在制定执行计划…")

        if recall_request:
            intent_gate = classify_intent_by_rules(message)
        else:
            intent_gate = self._classify_intent(context, message)
        intent_step = TraceStep(
            step="agent.intent_gate",
            status="completed",
            summary=self._intent_gate_trace_summary(intent_gate),
            toolCalls=list(intent_gate.plan),
            warnings=[],
            metadata=self._intent_gate_trace_metadata(intent_gate),
        )
        yield "trace", intent_step
        bootstrap_done = "已回顾匹配结果。" if recall_request else "已理解你的需求。"
        yield "trace", completed_step("agent.bootstrap", bootstrap_done)

        from .match_recall import format_match_recall_reply

        if intent_gate.intent == "match_recall" or (
            recall_request and has_stored_match_report(context)
        ):
            if has_stored_match_report(context):
                recall_text = format_match_recall_reply(context, message)
                context.add_assistant_message(recall_text)
                recall_step = completed_step("agent.match_recall", "已根据本会话已有匹配结果直接回答，未重新执行 match_jobs。")
                all_trace_steps = [intent_step, recall_step]
                stored_match = context.get_tool_result("match_jobs")
                recalled_match = (
                    MatchResponse.model_validate(stored_match)
                    if isinstance(stored_match, dict) and stored_match.get("matches")
                    else None
                )
                response_text = yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(recall_text))
                yield "result", ChatResponse(
                    sessionId=context.session_id,
                    message=response_text,
                    actions=[],
                    match=recalled_match,
                    trace=all_trace_steps,
                    warnings=warnings,
                )
                logger.info("agent.run.match_recall session=%s", context.session_id)
                return
            recall_text = "当前会话里还没有岗位匹配记录。你可以先说「帮我匹配岗位」。"
            context.add_assistant_message(recall_text)
            recall_step = completed_step("agent.match_recall", "用户询问匹配结果但会话内无历史匹配。")
            response_text = yield from self._stream_answer_chunks([intent_step, recall_step], self._chunk_text(recall_text))
            yield "result", ChatResponse(
                sessionId=context.session_id,
                message=response_text,
                actions=[],
                trace=[intent_step, recall_step],
                warnings=warnings,
            )
            return

        yield from self.run_tail(
            context,
            message,
            intent_gate=intent_gate,
            intent_step=intent_step,
            warnings=warnings,
        )

    def run_tail(
        self,
        context: AgentContext,
        message: str,
        *,
        intent_gate: IntentGateResult,
        intent_step: TraceStep,
        forced_plan: list[str] | None = None,
        preamble_traces: list[TraceStep] | None = None,
        warnings: list[str] | None = None,
        specialist_id: str | None = None,
    ) -> Iterator[tuple[str, TraceStep | ChatResponse | str]]:
        warnings = list(warnings or self.engine.warnings())

        if forced_plan is not None:
            plan_names = [name for name in forced_plan if self.registry.has(name)][: self.max_plan_steps]
        elif intent_gate.should_call_tool and intent_gate.plan:
            plan_names = [name for name in intent_gate.plan if self.registry.has(name)][: self.max_plan_steps]
        else:
            plan_names = self._plan(context, message)

        settings = get_settings()
        react_pre_steps: list[TraceStep] = []
        if not plan_names and settings.agent_react_on_empty_plan:
            boosted, react_reason = self._react_loose_plan(context, message)
            if boosted:
                plan_names = boosted
                react_pre_steps.append(
                    TraceStep(
                        step="agent.react.bootstrap",
                        status="completed",
                        summary=self._react_trace_summary(boosted, react_reason),
                        toolCalls=list(plan_names),
                        warnings=[],
                    )
                )
        for rs in react_pre_steps:
            yield "trace", rs

        context.update_plan(plan_names)
        context.logger.log_plan(plan_names)

        plan_summary = self._tool_sequence_label(plan_names) if plan_names else "无需额外处理，直接回复"
        if react_pre_steps:
            plan_summary = f"{plan_summary}（已补全必要步骤）"
        plan_step = completed_step(
            "agent.plan",
            f"执行计划：{plan_summary}",
        )
        yield "trace", plan_step
        if "match_jobs" in plan_names:
            yield "trace", running_step(
                "agent.match_prepare",
                "即将检索并匹配岗位（解析简历 → 搜索岗位库 → 计算匹配度），请稍候…",
            )

        # ---------------- 阶段 2：按步骤执行 ----------------
        match_result: MatchResponse | None = None
        resume_result: ResumeResponse | None = None
        interview_result: InterviewResponse | None = None
        tool_call_summaries: list[str] = []
        all_trace_steps: list[TraceStep] = list(preamble_traces or []) + react_pre_steps + [intent_step, plan_step]
        direct_reply_text: str | None = None

        executed_count = 0
        while executed_count < self.max_iterations:
            pending = context.get_pending_steps()
            if not pending:
                break

            step = pending[0]
            context.current_iteration += 1

            if step.tool_name == "start_interview":
                context.mark_step_status(step.tool_name, "skipped", "等待用户选择面试练习入口")
                choice_step = completed_step(
                    "agent.interview_choice",
                    "已识别到面试练习意图，等待用户选择在对话中快速练习或进入面试专页。",
                )
                yield "trace", choice_step
                all_trace_steps.append(choice_step)
                reply_text = "可以开始模拟面试，请先选择练习方式。"
                context.add_assistant_message(reply_text)
                context.logger.log_task_end(reply_text, executed_count)
                yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(reply_text))
                yield "result", ChatResponse(
                    sessionId=context.session_id,
                    message=reply_text,
                    actions=[
                        ChatAction(
                            actionType="start_interview",
                            description="开始模拟面试",
                            interviewConfig=_recommended_interview_config_from_message(
                                message,
                                context,
                                engine=self.engine,
                                registry=self.registry,
                            ),
                        )
                    ],
                    match=match_result,
                    resume=resume_result,
                    interview=interview_result,
                    trace=all_trace_steps,
                    warnings=[w for w in self.engine.warnings() if w not in warnings],
                )
                return

            # ---- 2.1 思考：基于当前状态重新决策 ----
            yield "trace", running_step(
                "agent.think",
                f"正在评估下一步：{self._workflow_label(step.tool_name)}...",
            )

            decision = self._decide(context, message, current_step=step.tool_name)
            context.logger.log_think(decision)
            logger.info(
                "agent.decision action=%s tool=%s reasoningChars=%s",
                decision.get("action"),
                decision.get("tool"),
                len(decision.get("reasoning", "")),
            )

            think_step = completed_step(
                "agent.think",
                self._decision_trace_summary(decision, step.tool_name),
            )
            yield "trace", think_step
            all_trace_steps.append(think_step)

            # ---- 2.2 执行或跳过 ----
            if decision.get("action") == "skip":
                context.mark_step_status(step.tool_name, "skipped", decision.get("reasoning", ""))
                context.logger.log_observation(f"跳过 {step.tool_name}：{decision.get('reasoning', '')}")
                yield "trace", completed_step(
                    f"agent.skip.{step.tool_name}",
                    f"暂不处理{self._workflow_label(step.tool_name)}。",
                )
                executed_count += 1
                continue

            if decision.get("action") == "reply":
                # LLM 可能在仍有待执行面试链工具时输出「复盘/辅导 + 准备好了吗」类 reply，导致 total_steps=0 且 interview_result 为空。
                if (
                    step.tool_name in _INTERVIEW_PLAN_TOOLS
                    and _user_message_requests_interview_workflow(message)
                ):
                    logger.info(
                        "agent.decision.override_reply_to_tool step=%s msgChars=%s",
                        step.tool_name,
                        len(message),
                    )
                    decision = {
                        "reasoning": "用户明确要模拟面试相关流程，覆盖误判的 reply，执行当前计划步骤。",
                        "action": "tool_call",
                        "tool": step.tool_name,
                        "arguments": self._default_arguments(step.tool_name, context),
                    }
                elif _user_message_requests_match_workflow(message) and "match_jobs" in context.get_remaining_plan_names():
                    # 计划可能被 LLM 排成 search_jobs -> match_jobs；若当前步是 search_jobs 仍会误判 reply，需跳过前置步并强制执行 match_jobs。
                    remaining = context.get_remaining_plan_names()
                    skip_reason = "用户明确要求岗位匹配，跳过前置步骤以执行 match_jobs"
                    for tn in remaining:
                        if tn == "match_jobs":
                            break
                        context.mark_step_status(tn, "skipped", skip_reason)
                        context.logger.log_observation(f"跳过 {tn}：{skip_reason}")
                        logger.info("agent.plan.skip_before_match_jobs step=%s", tn)
                        yield "trace", completed_step(
                            f"agent.skip.{tn}",
                            f"暂不处理{self._workflow_label(tn)}，先完成岗位匹配。",
                        )
                    logger.info(
                        "agent.decision.override_reply_to_tool tool=match_jobs pendingWas=%s msgChars=%s",
                        step.tool_name,
                        len(message),
                    )
                    decision = {
                        "reasoning": "用户明确要求岗位匹配（含外部检索链路），覆盖误判的 reply，执行 match_jobs。",
                        "action": "tool_call",
                        "tool": "match_jobs",
                        "arguments": self._default_arguments("match_jobs", context),
                    }
                elif (
                    step.tool_name == "web_search"
                    and self.registry.has("web_search")
                    and context.get_remaining_plan_names()
                    and context.get_remaining_plan_names()[0] == "web_search"
                ):
                    args = self._default_arguments("web_search", context, message)
                    query = str(args.get("query") or "").strip()
                    if query:
                        logger.info(
                            "agent.decision.override_reply_to_tool tool=web_search msgChars=%s",
                            len(message),
                        )
                        decision = {
                            "reasoning": "当前计划要求联网核验外部可变信息，覆盖误判的直接回复，执行 web_search。",
                            "action": "tool_call",
                            "tool": "web_search",
                            "arguments": args,
                        }
                    else:
                        direct_reply_text = "你想让我搜索什么内容？请告诉我关键词或完整问题。"
                        break
                else:
                    # 计划中途中断时，直接使用决策阶段生成的回复，避免最终阶段重新生成导致跑偏。
                    direct_reply_text = decision.get("content") or self._generate_direct_reply(context, message)
                    break

            # 确定实际要调用的工具
            tool_name = decision.get("tool") or step.tool_name
            tool_args = decision.get("arguments", {})
            if not self.registry.has(tool_name):
                logger.warning("agent.tool.skip_unknown name=%s", tool_name)
                context.mark_step_status(step.tool_name, "failed", f"未知工具 {tool_name}")
                executed_count += 1
                continue

            resolved_args = self._resolve_arguments(tool_name, tool_args, context)
            context.logger.log_tool_call(tool_name, resolved_args)
            logger.info("agent.tool.start name=%s argKeys=%s", tool_name, sorted(resolved_args.keys()))

            yield "trace", TraceStep(
                step=f"agent.tool.{tool_name}",
                status="running",
                summary=self._tool_running_summary(tool_name),
                toolCalls=[tool_name],
                warnings=[],
                metadata=self._tool_trace_metadata(tool_name, resolved_args, context=context),
            )

            # ---- 2.3 执行工具 ----
            if tool_name == "start_interview":
                interview_config = _recommended_interview_config_from_message(
                    message,
                    context,
                    engine=self.engine,
                    registry=self.registry,
                )
                from ..workflows.interview.interview_plan import INTERVIEW_TYPE_STRATEGIES

                strategy = INTERVIEW_TYPE_STRATEGIES.get(
                    interview_config.get("interviewType", "simple"),
                    INTERVIEW_TYPE_STRATEGIES["simple"],
                )
                type_label = str(strategy.label or "通用面试")
                interview_config["interviewTypeLabel"] = type_label
                confirmation_result = {
                    "requiresConfirmation": True,
                    "risk": "low",
                    "interviewConfig": interview_config,
                }
                context.pending_tool_confirmation = {
                    "tool": tool_name,
                    "arguments": resolved_args,
                    "risk": "low",
                }
                tool_call_id = context.add_tool_call(
                    tool_name,
                    resolved_args,
                    confirmation_result,
                    success=False,
                    summary=f"已生成{type_label}推荐配置，等待用户选择练习方式。",
                )
                context.add_observation(
                    f"已生成{type_label}推荐配置，等待用户选择练习方式。",
                    tool_call_id=tool_call_id,
                    data={"requiresConfirmation": True, "interviewConfig": interview_config},
                )
                context.mark_step_status(step.tool_name, "skipped", "等待用户选择练习方式")
                choice_step = TraceStep(
                    step="agent.interview_choice",
                    status="completed",
                    summary=f"已生成推荐配置：{type_label}，等待用户确认练习方式。",
                    toolCalls=["start_interview"],
                    warnings=[],
                    metadata={
                        **self._tool_trace_metadata(tool_name, resolved_args, confirmation_result, context),
                        "requiresConfirmation": True,
                        "interviewConfig": interview_config,
                    },
                )
                yield "trace", choice_step
                all_trace_steps.append(choice_step)
                reply_text = (
                    f"我建议先选择练习方式，并已为你推荐：{type_label}。\n\n"
                    f"原因：{interview_config.get('recommendationReason') or '根据当前对话推荐。'}\n\n"
                    "你可以在对话中快速练习，也可以进入面试专页确认或修改类型、轮数和关注方向。"
                )
                context.add_assistant_message(reply_text)
                context.logger.log_task_end(reply_text, executed_count)
                yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(reply_text))
                yield "result", ChatResponse(
                    sessionId=context.session_id,
                    message=reply_text,
                    actions=[
                        ChatAction(
                            actionType="start_interview",
                            description=f"开始{type_label}",
                            interviewConfig=interview_config,
                        )
                    ],
                    match=match_result,
                    resume=resume_result,
                    interview=interview_result,
                    trace=all_trace_steps,
                    warnings=[w for w in self.engine.warnings() if w not in warnings],
                )
                return

            streamed_wf_traces = self.registry.get(tool_name).stream_handler is not None
            tool_result = yield from self.collect_traces(
                self.execute_events(tool_name, resolved_args, context), all_trace_steps,
            )
            if self._tool_requires_confirmation(tool_result):
                result_label = self._summarize_tool_result(tool_name, tool_result)
                confirmation_id = uuid4().hex
                context.pending_tool_confirmation = {
                    "confirmationId": confirmation_id,
                    "tool": tool_name,
                    "arguments": resolved_args,
                    "risk": tool_result.get("risk") if isinstance(tool_result, dict) else None,
                }
                tool_call_id = context.add_tool_call(
                    tool_name,
                    resolved_args,
                    tool_result,
                    success=False,
                    summary=result_label,
                )
                context.add_observation(result_label, tool_call_id=tool_call_id, data={"requiresConfirmation": True})
                context.mark_step_status(step.tool_name, "skipped", result_label)
                confirmation_step = TraceStep(
                    step=f"agent.tool.{tool_name}",
                    status="warning",
                    summary=result_label,
                    toolCalls=[tool_name],
                    warnings=["该工具需要用户确认后才能执行。"],
                    metadata=self._tool_trace_metadata(tool_name, resolved_args, tool_result, context),
                )
                yield "trace", confirmation_step
                all_trace_steps.append(confirmation_step)
                reply_text = self._confirmation_required_reply(tool_name, resolved_args, tool_result)
                context.add_assistant_message(reply_text)
                yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(reply_text))
                yield "result", ChatResponse(
                    sessionId=context.session_id,
                    message=reply_text,
                    actions=[
                        ChatAction(
                            actionType=f"confirm_tool:{tool_name}",
                            confirmationId=confirmation_id,
                            description=f"确认执行{self._workflow_label(tool_name)}",
                        )
                    ],
                    match=match_result,
                    resume=resume_result,
                    interview=interview_result,
                    trace=all_trace_steps,
                    warnings=["该工具需要用户确认后才能执行。"],
                )
                return
            tool_name, resolved_args, tool_result = self._repair_execution_with_budget(
                context,
                message,
                step.tool_name,
                tool_name,
                resolved_args,
                tool_result,
            )
            if isinstance(tool_result, dict) and "error" in tool_result and not tool_result.get("_repair_exhausted"):
                repair = self._repair_after_error(context, message, tool_name, resolved_args, tool_result)
                repair_step = TraceStep(
                    step="agent.repair",
                    status="completed",
                    summary=repair.get("reasoning", f"{tool_name} 执行失败，Agent 正在修正。"),
                    toolCalls=[repair.get("tool")] if repair.get("tool") else [],
                    warnings=[str(tool_result.get("error", ""))],
                )
                yield "trace", repair_step
                all_trace_steps.append(repair_step)
                action = repair.get("action")
                if action in ("retry", "fallback_tool") and repair.get("tool"):
                    original_step_name = step.tool_name
                    tool_name = repair["tool"]
                    resolved_args = self._resolve_arguments(tool_name, repair.get("arguments", {}), context)
                    tool_result = self._execute_tool(tool_name, resolved_args, context)
                    if action == "fallback_tool" and tool_name != original_step_name:
                        context.mark_step_status(original_step_name, "skipped", repair.get("reasoning", "fallback tool used"))
                elif action == "ask_user":
                    reply_text = repair.get("question") or "执行时缺少必要信息，请补充后我再继续。"
                    context.add_assistant_message(reply_text)
                    yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(reply_text))
                    yield "result", ChatResponse(
                        sessionId=context.session_id,
                        message=reply_text,
                        actions=[],
                        match=match_result,
                        resume=resume_result,
                        interview=interview_result,
                        trace=all_trace_steps,
                        warnings=[str(tool_result.get("error", ""))],
                    )
                    return
                elif action == "skip":
                    context.mark_step_status(step.tool_name, "skipped", repair.get("reasoning", "tool failed"))
                    executed_count += 1
                    continue
            success = self._tool_result_success(tool_result)
            result_label = self._summarize_tool_result(tool_name, tool_result)
            tool_trace_status = self._tool_trace_status(tool_name, tool_result, success)
            tool_trace_warnings = self._tool_trace_warnings(tool_name, tool_result, success)
            tool_call_id = context.add_tool_call(
                tool_name,
                resolved_args,
                tool_result,
                success=success,
                summary=result_label,
            )
            if success:
                context.mark_workflow_completed(tool_name)
                context.mark_step_status(tool_name, "completed")
                # NOTE: Do NOT mark step.tool_name as completed when tool_name differs.
                # The repair path already handles fallback-replacement marking;
                # an LLM deviation (deciding a different tool than planned) should
                # leave the original step pending so it retries on the next iteration.
            else:
                context.mark_step_status(step.tool_name, "failed", str(tool_result.get("error", "")))

            tool_call_summaries.append(f"{self._workflow_label(tool_name)}：{result_label}")
            if success and tool_name == "get_current_date" and self.registry.has(tool_name):
                direct_reply_text = self.registry.get(tool_name).render_response(tool_result)
            context.logger.log_tool_result(tool_name, result_label, success)
            logger.info("agent.tool.end name=%s summary=%s success=%s", tool_name, result_label, success)

            completed_tool_step = TraceStep(
                step=f"agent.tool.{tool_name}",
                status=tool_trace_status,
                summary=result_label,
                toolCalls=[tool_name],
                warnings=tool_trace_warnings,
                metadata=self._tool_trace_metadata(tool_name, resolved_args, tool_result, context),
            )
            yield "trace", completed_tool_step
            all_trace_steps.append(completed_tool_step)

            # ---- 2.4 透传 workflow 内部 trace（流式工具已逐条推送则跳过） ----
            if not streamed_wf_traces and isinstance(tool_result, dict) and "trace" in tool_result:
                wf_traces = tool_result["trace"]
                if isinstance(wf_traces, list):
                    for wf_trace_item in wf_traces:
                        if isinstance(wf_trace_item, dict):
                            # 将 workflow 内部 trace 标记为子步骤，让前端时间线更丰富。
                            wf_step = TraceStep.model_validate(wf_trace_item)
                            yield "trace", wf_step
                            all_trace_steps.append(wf_step)
                            if wf_step.step in {"profile_update_committed", "profile_update_proposed", "profile_read"}:
                                context.logger.log_profile_trace(
                                    wf_step.step,
                                    wf_step.summary,
                                    {
                                        "tool": tool_name,
                                        "sessionId": context.session_id,
                                        "payload": wf_step.model_dump(by_alias=True).get("payload"),
                                    },
                                )

            artifacts = WorkflowResults(match_result, resume_result, interview_result)
            artifacts.apply(context, tool_name, tool_result)
            match_result, resume_result, interview_result = artifacts.match, artifacts.resume, artifacts.interview

            # ---- 2.5 观察与动态调整 ----
            observation = self._summarize_tool_result(tool_name, tool_result)
            context.add_observation(observation, tool_call_id=tool_call_id)
            context.logger.log_observation(observation)

            adjustment = self._check_plan_adjustment(context, tool_name, tool_result)
            if adjustment:
                old_plan = context.get_remaining_plan_names()
                new_plan = adjustment.get("new_plan", [])
                reason = adjustment.get("reason", "")
                context.logger.log_plan_adjustment(reason, old_plan, new_plan)
                context.adjust_plan(new_plan)

                observe_step = completed_step(
                    "agent.observe",
                    f"已整理结果：{observation}。{reason}",
                )
                yield "trace", observe_step
                all_trace_steps.append(observe_step)
                plan_adjust_step = completed_step(
                    "agent.plan_adjust",
                    f"接下来处理：{self._tool_sequence_label(new_plan)}",
                )
                yield "trace", plan_adjust_step
                all_trace_steps.append(plan_adjust_step)
            else:
                observe_step = completed_step(
                    "agent.observe",
                    f"已整理结果：{observation}。",
                )
                yield "trace", observe_step
                all_trace_steps.append(observe_step)

            continuation = self._should_continue(context, message, tool_name, tool_result)
            continue_step = TraceStep(
                step="agent.continue",
                status="completed",
                summary=self._continuation_trace_summary(continuation),
                toolCalls=continuation.get("next_tools", []) or [],
                warnings=[],
            )
            yield "trace", continue_step
            all_trace_steps.append(continue_step)

            executed_count += 1
            continue_decision = continuation.get("decision")
            if continue_decision == "stop":
                break
            if continue_decision == "ask_user":
                reply_text = continuation.get("question") or "还缺少必要信息，请补充后我再继续。"
                context.add_assistant_message(reply_text)
                context.logger.log_task_end(reply_text, executed_count)
                yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(reply_text))
                yield "result", ChatResponse(
                    sessionId=context.session_id,
                    message=reply_text,
                    actions=[],
                    match=match_result,
                    resume=resume_result,
                    interview=interview_result,
                    trace=all_trace_steps,
                    warnings=[w for w in self.engine.warnings() if w not in warnings],
                )
                return
            if continue_decision == "replan":
                next_tools = [
                    name for name in continuation.get("next_tools", [])
                    if isinstance(name, str) and self.registry.has(name)
                ][: self.max_plan_steps]
                if next_tools:
                    context.adjust_plan(next_tools)

        # ---------------- 阶段 3：生成最终回复 ----------------
        sources = None
        if context.aggregate_workflow_results:
            # The orchestrator will render all successful artifacts together.
            response_text = direct_reply_text or "；".join(tool_call_summaries)
        elif interview_result is not None:
            from ..workflows.interview import format_interview_for_chat_display

            response_text = format_interview_for_chat_display(interview_result)
            response_text = yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(response_text))
        elif direct_reply_text:
            if self.tool_replies._should_use_factual_match_reply(message, match_result, resume_result, interview_result):
                response_text = self.tool_replies._factual_match_follow_up_reply(match_result, context, message)
            else:
                response_text = direct_reply_text
            response_text = self._ensure_source_links(response_text, None)
            response_text = yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(response_text))
        elif tool_call_summaries:
            if self.tool_replies._should_use_factual_match_reply(message, match_result, resume_result, interview_result):
                response_text = self.tool_replies._factual_match_follow_up_reply(match_result, context, message)
                response_text = self._ensure_source_links(response_text, None)
                response_text = yield from self._stream_answer_chunks(all_trace_steps, self._chunk_text(response_text))
            else:
                response_chunks, sources = self.tool_replies._generate_tool_response_chunks(
                    context, message, {"reasoning": "按计划执行完毕"}, tool_call_summaries
                )
                response_text = yield from self._stream_answer_chunks(all_trace_steps, response_chunks)
                response_text = self._ensure_source_links(response_text, sources)
        else:
            response_text = yield from self._stream_answer_chunks(all_trace_steps, self._generate_direct_reply_chunks(context, message))
            response_text = self._ensure_source_links(response_text, None)

        from .multi_agent.handoff import record_active_specialist, suggest_handoff_actions

        handoff_actions = suggest_handoff_actions(
            specialist_id,
            match_result=match_result,
            resume_result=resume_result,
            interview_pending=interview_result is not None and interview_result.status == "in_progress",
        )
        actions = handoff_actions + self._suggest_actions(context, list(self.registry.all_tools()))
        record_active_specialist(context, specialist_id)
        context.add_assistant_message(response_text)

        new_warnings = [w for w in self.engine.warnings() if w not in warnings]
        context.logger.log_task_end(response_text, executed_count)
        logger.info(
            "agent.run.end responseChars=%s actions=%s warnings=%s totalSteps=%s specialist=%s",
            len(response_text),
            len(actions),
            len(new_warnings),
            executed_count,
            specialist_id,
        )

        yield "result", ChatResponse(
            sessionId=context.session_id,
            message=response_text,
            actions=actions,
            match=match_result,
            resume=resume_result,
            interview=interview_result,
            activeSpecialist=specialist_id,
            trace=all_trace_steps,
            warnings=new_warnings,
            sources=sources,
        )

    def _generate_direct_reply_chunks(self, context: AgentContext, message: str) -> Iterator[str]:
        if self.engine.mode == "llm" and hasattr(self.engine, "render_stream"):
            yield from self.responses.chunks(context, message)
        else:
            yield from self._chunk_text(self._generate_direct_reply(context, message))

    def _react_loose_plan(self, context: AgentContext, message: str) -> tuple[list[str], str]:
        """ReAct 风格补链：初始计划为空时，用语义关键词补一条可执行工具序列（与 plan-and-execute 主流程衔接）。"""
        gate = self._classify_intent(context, message)
        if gate.is_reply_only and gate.intent != "ambiguous":
            return [], ""
        budget = self.max_plan_steps
        if gate.plan:
            plan = [name for name in gate.plan if self.registry.has(name)][:budget]
            if plan:
                return plan, f"ReAct：根据意图门禁补全 {self._tool_sequence_label(plan)}。"
        if (
            context.session_id is not None
            and self.registry.has("read_portrait")
            and (gate.intent == "ambiguous" or self._has_job_task_intent(_intent_text(message)))
        ):
            return ["read_portrait"][:budget], "ReAct：求职类意图但计划为空，先 read_portrait 补齐上下文。"
        return [], ""

    # ------------------------------------------------------------------
    # 计划生成
    # ------------------------------------------------------------------
    def _plan(self, context: AgentContext, message: str) -> list[str]:
        gate = self._classify_intent(context, message)
        if gate.is_reply_only:
            return []
        gate_plan = [name for name in gate.plan if self.registry.has(name)][: self.max_plan_steps]
        if gate_plan:
            return gate_plan
        if self.engine.mode == "llm":
            return self._plan_with_llm(context, message)
        return self._plan_heuristic(context, message)

    def _plan_with_llm(self, context: AgentContext, message: str) -> list[str]:
        tool_descriptions = self.registry.tool_descriptions_text()
        history_text = self._format_history(context)
        context_text = self.context_composer.compose_for_plan(context, message)

        prompt = PLAN_PROMPT.format(
            history=history_text,
            message=_wrap_user_input(message),
            context_summary=context_text,
            tool_descriptions=tool_descriptions,
            current_date=get_current_date_string(),
        )
        prompt += (
            "\n\n额外要求：计划阶段需要先判断当前上下文是否足以执行候选工具。"
            "如果用户只是寒暄、确认对话历史、问你是谁、表达感谢或普通聊天，必须输出 []，不要调用工具。"
            "只有用户明确表达求职任务、岗位探索、简历优化、面试练习、职业规划等领域意图时，才输出工具计划。"
            "用户目标不明确不等于必须调用 search_jobs；只有存在岗位/求职探索意图但关键词不足时才考虑 search_jobs。"
            "如果缺少信息，不要依赖系统硬拦截；请优先利用已有历史、简历文本、用户画像和可用工具补足。"
            "如果需要读取记忆，可以把 read_portrait 作为计划步骤；如果仍不足，再通过后续决策回复用户追问。"
            "可选步骤以工具注册表为准。"
        )
        prompt += (
            "\n\nDecision policy: completed_workflows is historical evidence only, not a lock. "
            "If the user asks to redo, refine, compare, continue, or run a workflow again, you may call the same tool again. "
            "Do not reply that a task is already completed unless the user is only asking for status or prior results. "
            "For casual chat or history questions, use action=reply and do not call tools."
        )
        prompt += (
            f"\nPlan budget: return at most {self.max_plan_steps} tool steps for the initial plan. "
            "If the task needs more work later, rely on the continue/replan controller instead of packing everything into one plan."
        )

        raw = self.engine.render(
            system_message=SYSTEM_PROMPT.format(
                tool_descriptions=tool_descriptions,
                context_summary=context_text,
                current_date=get_current_date_string(),
            ),
            human_message=prompt,
            fallback=lambda: "",
        )

        if raw:
            parsed = self._parse_plan_json(raw)
            if parsed:
                # 过滤掉未注册的工具名称
                return [s for s in parsed if self.registry.has(s)][: self.max_plan_steps]

        return self._plan_heuristic(context, message)

    def _plan_heuristic(self, context: AgentContext, message: str) -> list[str]:
        gate = classify_intent_by_rules(message)
        if gate.is_reply_only:
            return []
        return [name for name in gate.plan if self.registry.has(name)][: self.max_plan_steps]

    def _is_chat_only_intent(self, message: str) -> bool:
        return is_chat_only_intent(message)

    def _has_job_task_intent(self, text: str) -> bool:
        return has_job_task_intent(text)

    # ------------------------------------------------------------------
    # 决策
    # ------------------------------------------------------------------
    def _decide(self, context: AgentContext, message: str, current_step: str | None = None) -> dict:
        gate = self._classify_intent(context, message)
        if gate.is_reply_only:
            if gate.intent == "ambiguous" and current_step in {"read_portrait", "read_user_profile"} and self.registry.has(current_step):
                return {
                    "reasoning": "意图不够明确，先读取用户档案补齐上下文。",
                    "action": "tool_call",
                    "tool": current_step,
                    "arguments": self._default_arguments(current_step, context),
                }
            return {
                "reasoning": f"意图门禁判断为 {gate.intent}，不调用工具。",
                "action": "reply",
                "content": self._chat_response_heuristic(context, message),
            }
        if current_step == "fetch_webpage" and self.registry.has("fetch_webpage"):
            args = self._default_arguments("fetch_webpage", context, message)
            if not str(args.get("url") or "").strip():
                return {
                    "reasoning": "网页抓取缺少明确 URL。",
                    "action": "reply",
                    "content": "请把要总结或分析的网页链接发给我。",
                }
            return {
                "reasoning": "用户提供了明确 URL，按计划直接抓取网页内容。",
                "action": "tool_call",
                "tool": "fetch_webpage",
                "arguments": args,
            }
        if current_step == "get_current_date" and self.registry.has("get_current_date"):
            return {
                "reasoning": "用户询问当前日期或时间，按计划直接读取本地日期。",
                "action": "tool_call",
                "tool": "get_current_date",
                "arguments": self._default_arguments("get_current_date", context, message),
            }
        if current_step == "web_search" and self.registry.has("web_search"):
            args = self._default_arguments("web_search", context, message)
            if not str(args.get("query") or "").strip():
                return {
                    "reasoning": "联网搜索缺少明确 query，且上下文中没有可继承的搜索主题。",
                    "action": "reply",
                    "content": "你想让我搜索什么内容？请告诉我关键词或完整问题。",
                }
            return {
                "reasoning": "用户询问外部可变事实，按计划直接联网搜索核验。",
                "action": "tool_call",
                "tool": "web_search",
                "arguments": args,
            }
        # 工作流工具：意图门禁已确认用户意图并制定了计划，严格按计划执行，不允许 LLM 偏离
        if current_step in {"match_jobs", "generate_resume"} and self.registry.has(current_step):
            return {
                "reasoning": "意图门禁已确认用户意图，严格按当前计划步骤执行工作流工具。",
                "action": "tool_call",
                "tool": current_step,
                "arguments": self._default_arguments(current_step, context, message),
            }
        if self.engine.mode == "llm":
            return self._decide_with_llm(context, message, current_step)
        return self._decide_heuristic(context, message, current_step)

    def _decide_with_llm(self, context: AgentContext, message: str, current_step: str | None = None) -> dict:
        tool_descriptions = self.registry.tool_descriptions_text()
        history_text = self._format_history(context)
        context_text = self.context_composer.compose_for_decision(context, message, current_step)
        context_text += (
            "\nDecision policy: completed_workflows is historical evidence only, not a lock. "
            "If the user asks to redo, refine, compare, continue, or run a workflow again, the same tool may be called again. "
            "For casual chat or history questions, reply directly and do not call tools."
        )
        current_plan_str = " -> ".join(context.get_remaining_plan_names()) or "无"

        prompt = DECISION_PROMPT.format(
            history=history_text,
            message=_wrap_user_input(message),
            context_summary=context_text,
            current_plan=current_plan_str,
            current_step=current_step or "未指定",
            tool_descriptions=tool_descriptions,
            current_date=get_current_date_string(),
        )
        prompt += (
            "\n\n上下文检查要求：你必须在决定调用工具前自行判断参数是否足够。"
            "优先从当前上下文、简历文本、历史对话和用户画像中补足参数；必要时调用 read_portrait。"
            "只有当工具确实无法从现有上下文或画像推断参数时，才用 reply 向用户追问信息。"
            "不要假设系统会在工具执行前替你做统一信息充足性拦截。"
        )
        if current_step == "web_search":
            prompt += (
                "\n\n联网搜索 query 特别要求：web_search 的 query 参数应优先直接提取当前用户消息中的搜索关键词。"
                "如果当前消息只是「帮我搜索一下」「查一下」这类没有搜索对象的短续接指令，"
                "必须继承最近一轮有实质内容的用户问题作为 query。"
                "不得用上下文中用户画像的 targetRole 或 skills 替换或「修正」。"
                "例如用户说「搜索 AI 工程师趋势」，即使用户画像 targetRole 是「后端工程师」，"
                "query 也必须是「AI 工程师 2025 就业趋势」而非「后端工程师就业趋势」。"
                "用户明确说出的搜索目标具有最高优先级，禁止自作主张改变搜索方向。"
            )

        raw = self.engine.render(
            system_message=SYSTEM_PROMPT.format(
                tool_descriptions=tool_descriptions,
                context_summary=context_text,
                current_date=get_current_date_string(),
            ),
            human_message=prompt,
            fallback=lambda: "",
        )

        if raw:
            parsed = self._parse_decision_json(raw)
            if parsed:
                normalized = self._normalize_decision_arguments(parsed, context, message, current_step)
                if normalized is not None:
                    return normalized

        return self._decide_heuristic(context, message, current_step)

    def _decide_heuristic(self, context: AgentContext, message: str, current_step: str | None = None) -> dict:
        gate = classify_intent_by_rules(message)
        if gate.is_reply_only:
            return {
                "reasoning": "Conservative fallback: chat-only message, no tool call.",
                "action": "reply",
                "content": self._chat_response_heuristic(context, message),
            }

        if current_step and self.registry.has(current_step):
            default_args = self._default_arguments(current_step, context, message)
            if current_step == "web_search" and not str(default_args.get("query") or "").strip():
                return {
                    "reasoning": "Conservative fallback: web search request has no searchable subject.",
                    "action": "reply",
                    "content": "你想让我搜索什么内容？请告诉我关键词或完整问题。",
                }
            return {
                "reasoning": f"Conservative fallback follows the already selected plan step {self._workflow_label(current_step)}.",
                "action": "tool_call",
                "tool": current_step,
                "arguments": default_args,
            }

        for tool_name in gate.plan:
            if self.registry.has(tool_name):
                default_args = self._default_arguments(tool_name, context, message)
                if tool_name == "web_search" and not str(default_args.get("query") or "").strip():
                    return {
                        "reasoning": "Conservative fallback: web search request has no searchable subject.",
                        "action": "reply",
                        "content": "你想让我搜索什么内容？请告诉我关键词或完整问题。",
                    }
                return {
                    "reasoning": f"Conservative fallback matched explicit intent for {self._workflow_label(tool_name)}.",
                    "action": "tool_call",
                    "tool": tool_name,
                    "arguments": default_args,
                }

        if current_step and self.registry.has(current_step):
            default_args = self._default_arguments(current_step, context, message)
            if current_step == "web_search" and not str(default_args.get("query") or "").strip():
                return {
                    "reasoning": "Conservative fallback: web search request has no searchable subject.",
                    "action": "reply",
                    "content": "你想让我搜索什么内容？请告诉我关键词或完整问题。",
                }
            return {
                "reasoning": f"Conservative fallback follows the already selected plan step {self._workflow_label(current_step)}.",
                "action": "tool_call",
                "tool": current_step,
                "arguments": default_args,
            }

        return {
            "reasoning": "Conservative fallback: no reliable tool intent found.",
            "action": "reply",
            "content": self._chat_response_heuristic(context, message),
        }

    def _generate_direct_reply(self, context: AgentContext, message: str) -> str:
        return "".join(self.responses.chunks(context, message))

    def _chat_response_heuristic(self, context: AgentContext, message: str) -> str:
        return self.responses.heuristic(context, message)

    def _build_tool_response_prompt(self, context, message, decision, summaries, sources):
        return self.tool_replies._build_tool_response_prompt(context, message, decision, summaries, sources)

    def _extract_web_sources(self, context):
        return self.tool_replies._extract_web_sources(context)

    def _ensure_source_links(self, text: str, sources: list[dict] | None) -> str:
        """Backward-compatible wrapper; delegates to the public module."""
        return ensure_source_links(text, sources)

    # ------------------------------------------------------------------
    # 观察与动态调整
    # ------------------------------------------------------------------
    def _check_plan_adjustment(self, context: AgentContext, tool_name: str, result: Any) -> dict | None:
        if self.registry.has(tool_name):
            return self.registry.get(tool_name).suggest_plan_adjustment(context, result)
        return None
    def _should_continue(self, context: AgentContext, message: str, tool_name: str, result: Any) -> dict:
        pending = context.get_remaining_plan_names()
        if not pending:
            return {
                "decision": "stop",
                "reasoning": "计划已完成，停止工具调用并生成最终回复。",
                "next_tools": [],
                "question": "",
            }
        if self.engine.mode == "llm":
            return self._should_continue_with_llm(context, message, tool_name, result)
        return self._should_continue_heuristic(context, tool_name, result)

    def _should_continue_with_llm(self, context: AgentContext, message: str, tool_name: str, result: Any) -> dict:
        context_text = self.context_composer.compose_for_continue(
            context,
            message,
            tool_name,
            self._summarize_tool_result(tool_name, result),
        )
        prompt = (
            "你是一个求职 Agent 的运行时控制器。请根据当前任务、上下文、刚执行的工具结果判断下一步。\n"
            "只能输出 JSON，不要输出解释文本。\n"
            'JSON schema: {"decision":"continue|stop|ask_user|replan","reasoning":"string","next_tools":["tool_name"],"question":"string"}\n'
            f"当前日期：{get_current_date_string()}\n"
            f"用户最新请求：\n{_wrap_user_input(message)}\n"
            f"上下文：\n{context_text}\n"
            f"剩余计划：{context.get_remaining_plan_names()}\n"
            f"刚执行工具：{tool_name}\n"
            f"工具结果摘要：{self._summarize_tool_result(tool_name, result)}\n"
        )
        prompt += f"\nContinuation budget: any replan next_tools must contain at most {self.max_plan_steps} tools."
        raw = self.engine.render(
            system_message="你负责决定 Agent 是否继续行动、停止、询问用户或重规划。必须返回严格 JSON。",
            human_message=prompt,
            fallback=lambda: "",
        )
        parsed = self._parse_control_json(raw, required_key="decision") if raw else None
        if parsed and parsed.get("decision") in {"continue", "stop", "ask_user", "replan"}:
            parsed.setdefault("reasoning", "LLM 控制器完成继续判断。")
            parsed.setdefault("next_tools", [])
            parsed.setdefault("question", "")
            return parsed
        return self._should_continue_heuristic(context, tool_name, result)

    def _should_continue_heuristic(self, context: AgentContext, tool_name: str, result: Any) -> dict:
        if isinstance(result, dict) and "error" in result:
            return {
                "decision": "replan",
                "reasoning": f"{tool_name} 执行失败，尝试重新规划或交给错误修复逻辑处理。",
                "next_tools": context.get_remaining_plan_names(),
                "question": "",
            }
        pending = context.get_remaining_plan_names()
        if not pending:
            return {
                "decision": "stop",
                "reasoning": "当前计划已完成，停止工具调用并生成最终回复。",
                "next_tools": [],
                "question": "",
            }
        return {
            "decision": "continue",
            "reasoning": f"{self._workflow_label(tool_name)} 已完成，继续执行剩余计划。",
            "next_tools": pending,
            "question": "",
        }

    def _repair_after_error(
        self,
        context: AgentContext,
        message: str,
        tool_name: str,
        arguments: dict,
        error_result: dict,
        attempt: int = 1,
    ) -> dict:
        if self.engine.mode == "llm":
            return self._repair_after_error_with_llm(context, message, tool_name, arguments, error_result, attempt)
        return self._repair_after_error_heuristic(context, tool_name, arguments, error_result, attempt)

    def _repair_after_error_with_llm(
        self,
        context: AgentContext,
        message: str,
        tool_name: str,
        arguments: dict,
        error_result: dict,
        attempt: int = 1,
    ) -> dict:
        context_text = self.context_composer.compose_for_repair(
            context,
            message,
            tool_name,
            arguments,
            error_result.get("error"),
        )
        prompt = (
            "工具调用失败。请判断如何自我修正。\n"
            "只能输出 JSON，不要输出解释文本。\n"
            'JSON schema: {"action":"retry|fallback_tool|ask_user|skip","tool":"tool_name","arguments":{},"reasoning":"string","question":"string"}\n'
            f"当前日期：{get_current_date_string()}\n"
            f"用户最新请求：\n{_wrap_user_input(message)}\n"
            f"上下文：\n{context_text}\n"
            f"可用工具：\n{self.registry.tool_descriptions_text()}\n"
            f"失败工具：{tool_name}\n"
            f"失败参数：{json.dumps(arguments, ensure_ascii=False)}\n"
            f"错误：{error_result.get('error')}\n"
        )
        prompt += f"\nRepair budget: this is attempt {attempt} of {self.max_repair_attempts}."
        raw = self.engine.render(
            system_message="你负责在工具失败后选择重试、替代工具、向用户追问信息或跳过。必须返回严格 JSON。",
            human_message=prompt,
            fallback=lambda: "",
        )
        parsed = self._parse_control_json(raw, required_key="action") if raw else None
        if parsed and parsed.get("action") in {"retry", "fallback_tool", "ask_user", "skip"}:
            parsed.setdefault("tool", tool_name if parsed.get("action") == "retry" else "")
            parsed.setdefault("arguments", arguments if parsed.get("action") == "retry" else {})
            parsed.setdefault("reasoning", "LLM 已给出错误修复策略。")
            parsed.setdefault("question", "")
            if parsed.get("tool") and not self.registry.has(parsed["tool"]):
                return self._repair_after_error_heuristic(context, tool_name, arguments, error_result, attempt)
            return parsed
        return self._repair_after_error_heuristic(context, tool_name, arguments, error_result, attempt)

    def _repair_after_error_heuristic(self, context: AgentContext, tool_name: str, arguments: dict, error_result: dict, attempt: int = 1) -> dict:
        error_text = str(error_result.get("error", ""))
        if any(key in error_text.lower() for key in ["missing", "required", "none", "empty", "缺少", "为空"]):
            return {
                "action": "ask_user",
                "tool": "",
                "arguments": {},
                "reasoning": f"{self._workflow_label(tool_name)} 缺少必要输入，转为询问用户补充信息。",
                "question": self._ask_for_info_reply_heuristic(),
            }
        if tool_name == "get_job_detail" and self.registry.has("search_jobs"):
            return {
                "action": "fallback_tool",
                "tool": "search_jobs",
                "arguments": {"query": context.candidate.get("targetRole", "")} if context.candidate else {},
                "reasoning": "岗位详情读取失败，改用岗位搜索获取候选岗位。",
                "question": "",
            }
        if self.registry.has(tool_name) and attempt <= self.max_repair_attempts:
            retried_args = dict(arguments)
            retried_args["_repair_attempt"] = attempt
            return {
                "action": "retry",
                "tool": tool_name,
                "arguments": retried_args,
                "reasoning": "工具失败原因不明确，先使用相同上下文重试一次。",
                "question": "",
            }
        return {
            "action": "skip",
            "tool": "",
            "arguments": {},
            "reasoning": f"{self._workflow_label(tool_name)} 持续失败，跳过该步骤并继续可执行流程。",
            "question": "",
        }

    # ------------------------------------------------------------------
    # 工具执行
    # ------------------------------------------------------------------
    def _repair_execution_with_budget(
        self,
        context: AgentContext,
        message: str,
        original_step_name: str,
        tool_name: str,
        resolved_args: dict,
        tool_result: Any,
    ) -> tuple[str, dict, Any]:
        if self.max_repair_attempts <= 0 or not (isinstance(tool_result, dict) and "error" in tool_result):
            return tool_name, resolved_args, tool_result

        current_tool = tool_name
        current_args = resolved_args
        current_result = tool_result
        for attempt in range(1, self.max_repair_attempts + 1):
            repair = self._repair_after_error(
                context,
                message,
                current_tool,
                current_args,
                current_result,
                attempt=attempt,
            )
            action = repair.get("action")
            if action not in {"retry", "fallback_tool"} or not repair.get("tool"):
                # Mark exhausted so the outer loop does NOT call _repair_after_error again.
                if isinstance(current_result, dict):
                    current_result = dict(current_result)
                    current_result["_repair_exhausted"] = True
                return current_tool, current_args, current_result

            current_tool = repair["tool"]
            current_args = self._resolve_arguments(current_tool, repair.get("arguments", {}), context)
            current_args["_repair_attempt"] = attempt
            current_result = self._execute_tool(current_tool, current_args, context)
            if not (isinstance(current_result, dict) and "error" in current_result):
                if action == "fallback_tool" and current_tool != original_step_name:
                    context.mark_step_status(original_step_name, "skipped", repair.get("reasoning", "fallback tool used"))
                return current_tool, current_args, current_result

        if isinstance(current_result, dict):
            current_result = dict(current_result)
            current_result["_repair_exhausted"] = True
            current_result["_repair_attempts"] = self.max_repair_attempts
        return current_tool, current_args, current_result

    @staticmethod
    def _sanitize_tool_result(value: Any, max_str_len: int = 100_000) -> Any:
        """Recursively sanitize tool results before they reach the frontend.

        - HTML-escapes ``<`` / ``>`` in all string values (prevents XSS)
        - Truncates strings longer than *max_str_len*
        - Preserves dict / list structure and non-string scalars
        """
        return BaseAgentRuntime.sanitize_tool_result(value, max_str_len)

    def _suggest_actions(self, context: AgentContext, tools: list[ToolDefinition]) -> list[ChatAction]:
        remaining = [
            t for t in tools
            if t.category == "workflow"
        ]
        actions: list[ChatAction] = []
        for tool in remaining[:3]:
            actions.append(ChatAction(
                actionType=tool.name,
                description=tool.label(),
            ))
        return actions

    def _classify_intent(self, context: AgentContext, message: str) -> IntentGateResult:
        cache_key = (id(context), len(context.history), message)
        if self._intent_gate_cache_key == cache_key and self._intent_gate_cache_result is not None:
            return self._intent_gate_cache_result

        context_text = self.context_composer.compose_for_plan(context, message)
        result = classify_intent(
            message=message,
            context_summary=context_text,
            engine=self.engine,
            max_plan_steps=self.max_plan_steps,
        )
        self._intent_gate_cache_key = cache_key
        self._intent_gate_cache_result = result
        logger.info(
            "agent.intent_gate intent=%s confidence=%.2f shouldCallTool=%s source=%s plan=%s freshness=%s category=%s",
            result.intent,
            result.confidence,
            result.should_call_tool,
            result.source,
            result.plan,
            result.requires_freshness,
            result.freshness_category,
        )
        return result

    def _intent_gate_trace_metadata(self, gate: IntentGateResult) -> dict[str, Any]:
        metadata: dict[str, Any] = {
            "intent": gate.intent,
            "confidence": round(gate.confidence, 4),
            "source": gate.source,
        }
        if gate.requires_freshness:
            metadata["requiresFreshness"] = True
            metadata["freshnessReason"] = gate.freshness_reason
            metadata["freshnessCategory"] = gate.freshness_category
        return {key: value for key, value in metadata.items() if value not in ("", [], None)}

    def _intent_gate_trace_summary(self, gate: IntentGateResult) -> str:
        intent_labels = {
            "chat": "普通对话",
            "resume_status_query": "简历状态确认",
            "resume_optimize": "简历优化/诊断",
            "job_match": "岗位匹配",
            "interview_start": "模拟面试",
            "job_search": "岗位检索",
            "career_planning": "职业规划",
            "full_workflow": "完整求职流程",
            "web_search": "联网搜索",
            "web_fetch": "网页抓取",
            "current_date": "日期查询",
            "ambiguous": "需求不明确",
            "match_recall": "回顾匹配结果",
        }
        label = intent_labels.get(gate.intent, gate.intent)
        source = "模型" if gate.source == "llm" else "规则"
        confidence = int(round(gate.confidence * 100))
        if gate.should_call_tool and gate.plan:
            return f"{source}判断意图为「{label}」（置信度 {confidence}%），允许执行：{self._tool_sequence_label(gate.plan)}。"
        if gate.reply_hint == "resume_visibility":
            return f"{source}判断为「{label}」（置信度 {confidence}%），只回答简历状态。"
        return f"{source}判断意图为「{label}」（置信度 {confidence}%），本轮不调用工具。"

    def _react_trace_summary(self, tool_names: list[str], fallback_reason: str) -> str:
        if tool_names:
            return f"已根据你的需求补全处理步骤：{self._tool_sequence_label(tool_names)}。"
        return fallback_reason or "已补全处理步骤。"

    def _decision_trace_summary(self, decision: dict, current_step: str | None) -> str:
        action = decision.get("action")
        tool_name = decision.get("tool") or current_step or ""
        if action == "tool_call" and tool_name:
            return f"已确定下一步：{self._workflow_label(tool_name)}。"
        if action == "reply":
            return "已有足够信息，可以直接回复。"
        if action == "skip":
            return "这一步暂不需要处理。"
        if current_step:
            return f"准备处理{self._workflow_label(current_step)}。"
        return "已确定下一步。"

    def _continuation_trace_summary(self, continuation: dict) -> str:
        decision = continuation.get("decision")
        next_tools = [
            name for name in (continuation.get("next_tools") or [])
            if isinstance(name, str)
        ]
        if decision == "continue" and next_tools:
            return f"还需要继续处理：{self._tool_sequence_label(next_tools)}。"
        if decision == "ask_user":
            return "需要补充信息后继续。"
        if decision == "replan":
            if next_tools:
                return f"需要调整后续步骤：{self._tool_sequence_label(next_tools)}。"
            return "需要调整后续步骤。"
        return "当前处理已完成，准备回复。"

    def _format_history(self, context: AgentContext) -> str:
        return self.context_composer.format_dialogue(context)

    # ------------------------------------------------------------------
    # JSON 解析辅助
    # ------------------------------------------------------------------
    def _parse_decision_json(self, raw: str) -> dict | None:
        """Parse LLM decision JSON, supporting nested objects like tool arguments.

        Uses outermost-brace extraction (same strategy as _parse_control_json)
        instead of a flat regex, so nested ``{"arguments": {...}}`` is handled.
        """
        parsed = parse_agent_decision_json(raw)
        if not parsed:
            return None
        if parsed["action"] == "tool_call" and "tool" in parsed:
            if "arguments" not in parsed:
                parsed["arguments"] = {}
            return parsed
        if parsed["action"] == "reply" and "content" in parsed:
            return parsed
        if parsed["action"] == "skip" and "reasoning" in parsed:
            return parsed
        return None

    def _parse_control_json(self, raw: str, required_key: str) -> dict | None:
        return parse_control_json(raw, required_key=required_key)

    def _ask_for_info_reply(self, context: AgentContext, message: str) -> str:
        """当信息不足时，生成引导用户提供信息的回复。"""
        if self.engine.mode == "llm":
            history_text = self._format_history(context)
            prompt = (
                f"用户消息：{message}\n"
                f"对话历史：{history_text}\n"
                "当前用户尚未提供简历，也没有明确的目标岗位或技能信息。"
                "请友好地引导用户上传简历或告知目标岗位，语气简洁自然。"
            )
            return self.engine.render(
                system_message="你是一名中文求职助手，请用简洁友好的语言回复。",
                human_message=prompt,
                fallback=lambda: self._ask_for_info_reply_heuristic(),
            )
        return self._ask_for_info_reply_heuristic()

    def _ask_for_info_reply_heuristic(self) -> str:
        return (
            "为了帮你更精准地匹配岗位和优化简历，我还需要了解一些信息。\n\n"
            "你可以：\n"
            "- 上传你的简历（支持 PDF、DOCX、TXT）\n"
            "- 或直接告诉我你的目标岗位和掌握的技能\n\n"
            "有了这些信息后，我就能为你开始岗位匹配、简历优化或模拟面试了。"
        )

    def _parse_plan_json(self, raw: str) -> list[str] | None:
        text = raw.strip()
        # 先尝试直接解析 JSON 数组
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(item) for item in parsed if isinstance(item, str)]
        except json.JSONDecodeError:
            pass

        # 再尝试从文本中提取 JSON 数组
        match = re.search(r"\[[^\[\]]*\]", text, re.DOTALL)
        if match:
            try:
                parsed = json.loads(match.group())
                if isinstance(parsed, list):
                    return [str(item) for item in parsed if isinstance(item, str)]
            except json.JSONDecodeError:
                pass

        return None
