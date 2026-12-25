"""Chat-embedded mock interview: start, reply, early exit, and session cleanup."""

from __future__ import annotations

import json
import logging
from typing import Any

from ..agent.context import AgentContext
from ..agent.intent_gate import (
    INTERVIEW_EXIT_PHRASES,
    INTERVIEW_READY_ACK_PHRASES,
    INTERVIEW_RESTART_PHRASES,
    normalize_intent_text,
)
from ..api.interview_sync import patch_conversation_active_interview, persist_interview, sync_interview_result_to_context
from ..backend_store import BackendStore, get_backend_store
from ..models import CandidateProfile, ChatRequest, ChatResponse, InterviewRequest, InterviewTurn, TraceStep

logger = logging.getLogger(__name__)


def user_requests_exit_interview(msg: str) -> bool:
    """识别用户想结束对话内模拟面试；短句优先，避免误判长段作答。"""
    raw = (msg or "").strip()
    if not raw:
        return False
    t = normalize_intent_text(raw)
    if t in INTERVIEW_EXIT_PHRASES or raw in INTERVIEW_EXIT_PHRASES:
        return True
    if len(t) > 72:
        return False
    needles = (
        "面试结束",
        "结束面试",
        "退出面试",
        "结束模拟",
        "退出模拟",
        "不面试了",
        "先不面试",
        "不用面试",
        "终止面试",
        "停止面试",
        "结束本场",
        "结束这场",
    )
    if any(n in t for n in needles):
        return True
    if ("结束" in t or "退出" in t) and ("面试" in t or "模拟面试" in t):
        return True
    return False


def wants_new_interview_session(msg: str) -> bool:
    """用户明确要新开/重开模拟面试。"""
    raw = (msg or "").strip()
    if not raw:
        return False
    t = normalize_intent_text(raw)
    if t in INTERVIEW_RESTART_PHRASES or raw in INTERVIEW_RESTART_PHRASES:
        return True
    starters = (
        "开始面试",
        "开始模拟面试",
        "重新模拟面试",
        "重新开始面试",
        "重新开始模拟面试",
        "帮我开始模拟面试",
        "我要开始模拟面试",
        "我要重新",
    )
    if any(t.startswith(s) for s in starters) or any(raw.startswith(s) for s in starters):
        return True
    if "重新开始" in t and "面试" in t and len(t) <= 48:
        return True
    if "模拟面试" in raw and any(x in raw for x in ("开始", "重新", "启动", "再来", "新开")):
        return True
    if len(t) <= 24 and "面试" in t and any(t.startswith(p) for p in ("开始", "重新", "启动", "再来", "新开")):
        return True
    if raw.startswith("面试") and ("开始" in raw or "重新" in raw):
        return True
    return False


class InterviewChatBridge:
    def __init__(self, store: BackendStore | None = None) -> None:
        self._store = store or get_backend_store()

    def abandon_conversation(self, conversation_session_id: int) -> None:
        """清除对话侧的进行中模拟面试。"""
        self._abandon_in_progress_interviews(conversation_session_id)
        saved = self._store.get_conversation(conversation_session_id)
        if not saved:
            return
        ctx = AgentContext.from_dict(saved["context"])
        ctx.active_interview_session_id = None
        self._store.update_conversation(conversation_session_id, ctx.to_dict())

    def try_force_start(self, request: ChatRequest, context: AgentContext) -> ChatResponse | None:
        """用户在前端确认 Chat 快速面试后，强制新开一场。"""
        msg = (request.message or "").strip()
        if not self._confirmed_chat_quick_start(request) or not msg:
            return None

        sid = context.session_id
        if sid is None:
            sid = self._store.create_conversation(context.to_dict())
            context.session_id = sid
            context.chat_revision = 0
        self._abandon_in_progress_interviews(sid)
        context.active_interview_session_id = None
        try:
            if sid is not None:
                patch_conversation_active_interview(sid, None)
        except Exception:
            logger.exception("chat.interview.force_start_patch_failed session=%s", sid)

        profile = self._resolve_candidate_profile(request, context)
        if profile is None:
            return None

        from ..workflows.interview import DEFAULT_INTERVIEW_ROUNDS, format_interview_for_chat_display, run_interview

        resume_text = context.resume_text or request.resume_text or context.active_resume_text()
        interview_config = self._confirmed_interview_config(request)
        interview_type = str(interview_config.get("interviewType") or "simple").strip() or "simple"
        try:
            rounds = int(interview_config.get("rounds") or DEFAULT_INTERVIEW_ROUNDS)
        except (TypeError, ValueError):
            rounds = DEFAULT_INTERVIEW_ROUNDS
        rounds = max(3, min(20, rounds))
        target_role = str(interview_config.get("targetRole") or "").strip()
        target_company = str(interview_config.get("targetCompany") or "").strip()
        if target_role and not profile.target_role:
            profile = CandidateProfile(
                name=profile.name,
                targetRole=target_role,
                email=profile.email,
                phone=profile.phone,
                education=profile.education,
                experienceLevel=profile.experience_level,
                summary=profile.summary,
                skills=profile.skills,
                projects=profile.projects,
                preferredCity=profile.preferred_city,
            )
            if isinstance(context.candidate, dict):
                context.candidate["targetRole"] = target_role
        focus_instructions = interview_config.get("focusInstructions")
        if not isinstance(focus_instructions, list):
            focus_items: list[str] = []
        else:
            focus_items = [str(item).strip() for item in focus_instructions if str(item).strip()]
        if target_company:
            company_focus = f"目标公司：{target_company}"
            if company_focus not in focus_items:
                focus_items.append(company_focus)
        custom_instructions = interview_config.get("customInstructions")
        use_interview_memory = interview_config.get("useInterviewMemory")
        use_interview_memory = bool(use_interview_memory) if use_interview_memory is not None else None

        avoid_raw = interview_config.get("avoidInstructions")
        avoid_items = (
            [str(item).strip() for item in avoid_raw if str(item).strip()]
            if isinstance(avoid_raw, list)
            else []
        )
        competencies_raw = interview_config.get("competencies")
        competencies = (
            [item for item in competencies_raw if isinstance(item, dict)]
            if isinstance(competencies_raw, list)
            else []
        )
        if interview_type == "custom" and not competencies:
            names = [item[:40] for item in focus_items[:8]] or [str(custom_instructions or "自定义综合考察")[:40]]
            competencies = [
                {
                    "id": f"cust.{idx + 1}",
                    "name": name,
                    "category": "custom",
                    "required": True,
                    "questionStyle": "custom",
                    "rubric": ["证据具体", "过程清晰", "结果可验证"],
                    "probeHints": ["请结合一个具体场景说明", "当时你的判断依据是什么", "结果如何验证"],
                }
                for idx, name in enumerate(names)
            ]

        interview_request = InterviewRequest(
            action="start",
            candidate=profile,
            target_job_id=context.target_job_id or request.target_job_id,
            resume_text=resume_text,
            rounds=rounds,
            conversation_session_id=sid,
            interview_type=interview_type,
            focus_instructions=focus_items or None,
            avoid_instructions=avoid_items or None,
            custom_instructions=str(custom_instructions).strip() if custom_instructions else None,
            competencies=competencies or None,
            use_interview_memory=use_interview_memory,
        )
        resp = run_interview(interview_request)

        chat_metadata: dict[str, Any] = {
            "source": "chat",
            "deliveryMode": "chat_quick",
            "interviewType": interview_type,
            "useInterviewMemory": use_interview_memory if use_interview_memory is not None else True,
        }
        if target_company:
            chat_metadata["targetCompany"] = target_company
        if target_role:
            chat_metadata["targetRole"] = target_role
        saved = persist_interview(
            None,
            interview_request.target_job_id,
            resume_text,
            profile.model_dump(by_alias=True),
            resp,
            sid,
            metadata=chat_metadata,
        )
        backend_id = saved.get("sessionId")
        context.active_interview_session_id = backend_id if resp.status == "in_progress" else None

        context.add_user_message(msg)
        body = format_interview_for_chat_display(resp)
        context.add_assistant_message(body)
        return ChatResponse(
            session_id=context.session_id,
            message=body,
            interview=resp,
            trace=list(resp.trace),
            warnings=resp.warnings,
            interview_session_backend_id=backend_id,
        )

    def try_reply(self, request: ChatRequest, context: AgentContext) -> ChatResponse | None:
        """若当前对话绑定了进行中的 interview_session，将用户消息视为作答。"""
        aid = context.active_interview_session_id
        if aid is None:
            return None
        row = self._store.get_interview_session(aid)
        if not self._is_current_chat_quick_interview(row, context):
            context.active_interview_session_id = None
            return None

        msg = (request.message or "").strip()
        if not msg:
            return None

        if user_requests_exit_interview(msg):
            return self._handle_exit_interview(context, aid, row, msg)

        if msg in INTERVIEW_READY_ACK_PHRASES:
            cq = (row["current_question"] or "").strip()
            context.add_user_message(msg)
            if cq:
                out = f"好的。当前题目如下，请在下框写出你的**具体回答**（不要只发确认语）：\n\n{cq}\n\n——\n输入你的作答内容即可继续。"
            else:
                out = "好的，请在下框写出你对当前题目的具体回答。"
            context.add_assistant_message(out)
            return ChatResponse(session_id=context.session_id, message=out, trace=[])

        return self._handle_interview_answer(context, aid, row, msg)

    def _handle_exit_interview(self, context: AgentContext, aid: int, row: Any, msg: str) -> ChatResponse:
        store = self._store
        turns_before = list(store.get_interview_turns(aid))
        from ..workflows.interview import _count_substantive_candidate_answers, format_interview_for_chat_display, run_interview_early_exit_completion

        cand_n = _count_substantive_candidate_answers(turns_before)
        if cand_n > 0:
            try:
                target_role = self._target_role_from_row(row, context)
                merged_turns, resp, trace_steps = run_interview_early_exit_completion(
                    turns_before,
                    target_role,
                    row["resume_text"],
                    row["plan_summary"] or "",
                )
                payload = resp.model_dump(by_alias=True)
                plan_for_db = (payload.get("planSummary") or "").strip() or (row["plan_summary"] or "")
                store.update_interview_session(
                    aid,
                    status="completed",
                    plan_summary=plan_for_db,
                    current_question=None,
                    overall_score=payload.get("overallScore"),
                    turns=merged_turns,
                    reflection=payload.get("reflection"),
                )
                context.active_interview_session_id = None
                try:
                    sync_interview_result_to_context(context, aid, payload, merged_turns, add_message=False)
                except Exception:
                    logger.exception("chat.interview.exit_sync_failed session=%s interview=%s", context.session_id, aid)
                context.add_user_message(msg)
                body = format_interview_for_chat_display(resp)
                context.add_assistant_message(body)
                return ChatResponse(
                    session_id=context.session_id,
                    message=body,
                    interview=resp,
                    trace=trace_steps,
                    warnings=resp.warnings,
                    interview_session_backend_id=aid,
                )
            except Exception:
                logger.exception("chat.interview.exit_review_failed interview=%s", aid)

        context.active_interview_session_id = None
        try:
            store.mark_interview_session_abandoned(aid)
        except Exception:
            logger.exception("chat.interview.exit_mark_abandoned_failed interview=%s", aid)
        try:
            if context.session_id is not None:
                patch_conversation_active_interview(context.session_id, None)
        except Exception:
            logger.exception("chat.interview.exit_patch_conversation_failed session=%s", context.session_id)
        context.add_user_message(msg)
        out = "好的，已退出对话内模拟面试。需要匹配岗位、改简历或重新开始面试，直接说即可。"
        context.add_assistant_message(out)
        return ChatResponse(session_id=context.session_id, message=out, trace=[])

    def _handle_interview_answer(
        self,
        context: AgentContext,
        aid: int,
        row: Any,
        msg: str,
    ) -> ChatResponse:
        store = self._store
        turns_raw = list(store.get_interview_turns(aid))
        turns_raw.append({"speaker": "candidate", "content": msg, "score": None, "feedback": None})

        candidate = self._candidate_from_row(row, context)
        history = [InterviewTurn.model_validate(t) for t in turns_raw]
        from ..workflows.interview import format_interview_for_chat_display, interview_target_rounds_from_plan_summary, run_interview

        stored_plan = row["plan_summary"] or ""
        session_meta = self._interview_metadata(row)
        state_meta = session_meta.get("interview_state") or {}
        plan_spec_meta = state_meta.get("plan_spec") if isinstance(state_meta.get("plan_spec"), dict) else {}
        planned_rounds = interview_target_rounds_from_plan_summary(stored_plan)
        raw_target = plan_spec_meta.get("target_rounds")
        try:
            if raw_target is not None and int(raw_target) > 0:
                planned_rounds = max(1, min(20, int(raw_target)))
        except (TypeError, ValueError):
            pass
        interview_type = str(session_meta.get("interviewType") or session_meta.get("interview_type") or "simple")
        use_memory = session_meta.get("useInterviewMemory")
        resp = run_interview(
            InterviewRequest(
                action="reply",
                candidate=candidate,
                target_job_id=row["job_posting_id"],
                resume_text=row["resume_text"],
                rounds=planned_rounds,
                base_plan_summary=stored_plan,
                history=history,
                answer=msg,
                finish_after_answer=False,
                conversation_session_id=context.session_id,
                interview_session_id=aid,
                interview_type=interview_type,
                use_interview_memory=bool(use_memory) if use_memory is not None else True,
            )
        )
        payload = resp.model_dump(by_alias=True)
        merged_turns = turns_raw + payload.get("turns", [])
        out_status = payload.get("status") or "in_progress"
        plan_for_db = stored_plan or (payload.get("planSummary") or "").strip()
        store.update_interview_session(
            aid,
            status=out_status,
            plan_summary=plan_for_db,
            current_question=payload.get("nextQuestion"),
            overall_score=payload.get("overallScore"),
            turns=merged_turns,
            reflection=payload.get("reflection"),
        )

        if out_status == "completed":
            context.active_interview_session_id = None
            try:
                sync_interview_result_to_context(context, aid, payload, merged_turns, add_message=False)
            except Exception:
                logger.exception("chat.interview.sync_completed_failed session=%s interview=%s", context.session_id, aid)
        else:
            context.active_interview_session_id = aid

        context.add_user_message(msg)
        body = format_interview_for_chat_display(resp)
        context.add_assistant_message(body)
        trace_out = [TraceStep.model_validate(x) for x in (payload.get("trace") or []) if isinstance(x, dict)]
        return ChatResponse(
            session_id=context.session_id,
            message=body,
            interview=resp,
            trace=trace_out,
            warnings=resp.warnings,
            interview_session_backend_id=aid,
        )

    def _abandon_in_progress_interviews(self, conversation_session_id: int | None) -> None:
        if conversation_session_id is None:
            return
        while True:
            iid = self._store.find_active_chat_quick_interview_for_conversation(conversation_session_id)
            if iid is None:
                break
            self._store.mark_interview_session_abandoned(iid)

    @staticmethod
    def _interview_metadata(row: Any) -> dict[str, Any]:
        try:
            raw = row["metadata_json"]
        except (KeyError, IndexError, TypeError):
            raw = None
        if not raw:
            return {}
        try:
            metadata = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {}
        return metadata if isinstance(metadata, dict) else {}

    def _is_current_chat_quick_interview(self, row: Any, context: AgentContext) -> bool:
        if row is None or context.session_id is None:
            return False
        if row["status"] != "in_progress":
            return False
        if row["conversation_session_id"] != context.session_id:
            return False
        return self._interview_metadata(row).get("deliveryMode") == "chat_quick"

    @staticmethod
    def _confirmed_chat_quick_start(request: ChatRequest) -> bool:
        action = request.confirmed_action or {}
        return (
            isinstance(action, dict)
            and action.get("actionType") == "start_interview"
            and action.get("deliveryMode") == "chat_quick"
        )

    @staticmethod
    def _confirmed_interview_config(request: ChatRequest) -> dict[str, Any]:
        action = request.confirmed_action or {}
        if not isinstance(action, dict):
            return {}
        config = action.get("interviewConfig") or {}
        return config if isinstance(config, dict) else {}

    def _resolve_candidate_profile(self, request: ChatRequest, context: AgentContext) -> CandidateProfile | None:
        raw_candidate = context.candidate or (request.candidate.model_dump(by_alias=True) if request.candidate else None)
        if not raw_candidate:
            raw_candidate = self._store.profile_to_candidate(context.user_profile, latest_asset=None, portrait=context.portrait)
        elif isinstance(raw_candidate, dict) and not (
            str(raw_candidate.get("name") or "").strip() or str(raw_candidate.get("targetRole") or "").strip()
        ):
            rebuilt = self._store.profile_to_candidate(context.user_profile, latest_asset=None, portrait=context.portrait)
            if rebuilt:
                raw_candidate = {**rebuilt, **raw_candidate}
        if not raw_candidate:
            return None
        try:
            return CandidateProfile.model_validate(raw_candidate)
        except ValueError:
            merged = dict(raw_candidate)
            merged.setdefault("name", "同学")
            merged.setdefault("targetRole", str(merged.get("targetRole") or merged.get("target_role") or "").strip())
            try:
                return CandidateProfile.model_validate(merged)
            except ValueError:
                return CandidateProfile(
                    name=str(merged.get("name") or "同学").strip() or "同学",
                    targetRole=str(merged.get("targetRole") or "").strip(),
                    summary=(str(merged.get("summary") or "").strip() or None),
                    skills=[str(s).strip() for s in (merged.get("skills") or []) if str(s).strip()],
                    projects=[str(p).strip() for p in (merged.get("projects") or []) if str(p).strip()],
                )

    @staticmethod
    def _target_role_from_row(row: Any, context: AgentContext) -> str:
        cand_json = row["candidate_json"]
        tr = ""
        if cand_json:
            try:
                data = json.loads(cand_json)
                tr = (data.get("targetRole") or data.get("target_role") or "").strip()
            except (json.JSONDecodeError, TypeError):
                tr = ""
        if not tr and context.candidate:
            tr = str((context.candidate or {}).get("targetRole") or "").strip()
        return tr or "目标岗位"

    @staticmethod
    def _candidate_from_row(row: Any, context: AgentContext) -> CandidateProfile | None:
        cand_json = row["candidate_json"]
        if cand_json:
            try:
                return CandidateProfile.model_validate(json.loads(cand_json))
            except (json.JSONDecodeError, ValueError):
                pass
        if context.candidate:
            try:
                return CandidateProfile.model_validate(context.candidate)
            except ValueError:
                pass
        return None


def get_interview_chat_bridge() -> InterviewChatBridge:
    return InterviewChatBridge()
