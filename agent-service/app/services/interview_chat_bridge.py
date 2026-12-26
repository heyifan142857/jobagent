"""Chat-embedded mock interview: instant question turns, hidden scoring, final report handoff."""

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
from ..backend_store import BackendStore, get_backend_store
from ..models import (
    CandidateInput,
    CandidateProfile,
    ChatAction,
    ChatRequest,
    ChatResponse,
    InterviewReplyApiPayload,
    InterviewStartApiPayload,
)
from .interview_session_service import (
    early_exit_session,
    reply_interview_session,
    start_interview_session,
)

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
    from ..agent.intent_gate import user_message_declines_interview

    if user_message_declines_interview(raw):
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
    if any(t.startswith(s) for s in starters) or any(
        raw.startswith(s) for s in starters
    ):
        return True
    if "重新开始" in t and "面试" in t and len(t) <= 48:
        return True
    if "模拟面试" in raw and any(
        x in raw for x in ("开始", "重新", "启动", "再来", "新开")
    ):
        return True
    if (
        len(t) <= 24
        and "面试" in t
        and any(t.startswith(p) for p in ("开始", "重新", "启动", "再来", "新开"))
    ):
        return True
    if raw.startswith("面试") and ("开始" in raw or "重新" in raw):
        return True
    return False


def _report_action(interview_session_id: int) -> ChatAction:
    return ChatAction(
        action_type="view_interview_report",
        description="查看完整报告（图表与逐题回顾）",
        interview_config={"interviewSessionId": interview_session_id},
    )


def _format_opening_message(out: dict[str, Any]) -> str:
    q = (out.get("nextQuestion") or "").strip()
    meta = out.get("metadata") or {}
    target = int(meta.get("targetRounds") or 7)
    return (
        f"好，我们开始模拟面试。本场共 {target} 题，我提问你作答，过程中不显示评分，结束后统一给你复盘报告。\n\n"
        f"**第 1 / {target} 题**\n{q}\n\n——\n请直接作答；想提前结束并生成报告时说「结束面试」即可。"
    )


def _format_running_question_message(out: dict[str, Any]) -> str:
    q = (out.get("nextQuestion") or "").strip()
    meta = out.get("metadata") or {}
    target = int(meta.get("targetRounds") or 7)
    turns = out.get("turns") or []
    answered = sum(1 for t in turns if t.get("speaker") == "candidate")
    next_no = min(target, answered + 1)
    return f"**第 {next_no} / {target} 题**\n{q}\n\n——\n继续作答即可；想提前结束时说「结束面试」。"


def _format_completed_message(out: dict[str, Any]) -> str:
    report = out.get("report") or {}
    refl = out.get("reflection") or {}
    score = out.get("overallScore")
    answered = int(
        report.get("answeredCount")
        or sum(1 for t in (out.get("turns") or []) if t.get("speaker") == "candidate")
    )
    lines: list[str] = []
    head = (
        f"【模拟面试结束】综合得分：**{score} 分**"
        if score is not None
        else "【模拟面试结束】"
    )
    lines.append(f"{head}（完成 {answered} 题）")
    weak_points = [
        str(w).strip() for w in (refl.get("weakPoints") or []) if str(w).strip()
    ]
    if weak_points:
        lines.append("薄弱点：" + "、".join(weak_points))
    if (refl.get("suggestions") or "").strip():
        lines.append("改进建议：" + str(refl["suggestions"]).strip())
    if (refl.get("nextFocus") or "").strip():
        lines.append("下一步重点：" + str(refl["nextFocus"]).strip())
    lines.append("点击下方按钮查看能力雷达图、得分与用时分布，以及逐题点评和回顾。")
    return "\n".join(lines)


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

    def try_force_start(
        self, request: ChatRequest, context: AgentContext
    ) -> ChatResponse | None:
        """用户确认在对话中快速面试后，立即开一场即时切题的面试。"""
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

        profile = self._resolve_candidate_profile(request, context)
        if profile is None:
            return None

        from ..workflows.interview import DEFAULT_INTERVIEW_ROUNDS

        resume_text = (
            context.resume_text or request.resume_text or context.active_resume_text()
        )
        interview_config = self._confirmed_interview_config(request)
        interview_type = (
            str(interview_config.get("interviewType") or "simple").strip() or "simple"
        )
        try:
            rounds = int(interview_config.get("rounds") or DEFAULT_INTERVIEW_ROUNDS)
        except (TypeError, ValueError):
            rounds = DEFAULT_INTERVIEW_ROUNDS
        rounds = max(3, min(20, rounds))
        target_role = str(interview_config.get("targetRole") or "").strip()
        target_company = str(interview_config.get("targetCompany") or "").strip()
        effective_role = target_role or profile.target_role or "目标岗位"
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

        focus_raw = interview_config.get("focusInstructions")
        focus_items = (
            [str(item).strip() for item in focus_raw if str(item).strip()]
            if isinstance(focus_raw, list)
            else []
        )
        if target_company:
            company_focus = f"目标公司：{target_company}"
            if company_focus not in focus_items:
                focus_items.append(company_focus)
        avoid_raw = interview_config.get("avoidInstructions")
        avoid_items = (
            [str(item).strip() for item in avoid_raw if str(item).strip()]
            if isinstance(avoid_raw, list)
            else []
        )
        custom_instructions = (
            str(interview_config.get("customInstructions") or "").strip() or None
        )
        use_memory_raw = interview_config.get("useInterviewMemory")
        use_interview_memory = (
            bool(use_memory_raw) if use_memory_raw is not None else None
        )

        competencies_raw = interview_config.get("competencies")
        competencies = (
            [c for c in competencies_raw if isinstance(c, dict)]
            if isinstance(competencies_raw, list)
            else []
        )
        if interview_type == "custom" and not competencies:
            names = [item[:40] for item in focus_items[:8]] or [
                (custom_instructions or "自定义综合考察")[:40]
            ]
            competencies = [
                {
                    "id": f"cust.{idx + 1}",
                    "name": name,
                    "category": "custom",
                    "required": True,
                    "questionStyle": "custom",
                    "rubric": ["证据具体", "过程清晰", "结果可验证"],
                    "probeHints": [
                        "请结合一个具体场景说明",
                        "当时你的判断依据是什么",
                        "结果如何验证",
                    ],
                }
                for idx, name in enumerate(names)
            ]

        candidate_dict = profile.model_dump(by_alias=True)
        candidate_dict["targetRole"] = effective_role
        start_payload = InterviewStartApiPayload(
            candidate=CandidateInput(
                name=profile.name or "同学", targetRole=effective_role
            ),
            targetJobId=context.target_job_id or request.target_job_id,
            resumeText=resume_text,
            rounds=rounds,
            conversationSessionId=sid,
            interviewType=interview_type,
            focusInstructions=focus_items or None,
            avoidInstructions=avoid_items or None,
            customInstructions=custom_instructions,
            competencies=competencies or None,
            useInterviewMemory=use_interview_memory,
            metadata={
                "source": "chat",
                "deliveryMode": "chat_quick",
                "interviewType": interview_type,
                "useInterviewMemory": use_interview_memory
                if use_interview_memory is not None
                else True,
                **({"targetCompany": target_company} if target_company else {}),
                **({"targetRole": effective_role} if effective_role else {}),
            },
        )
        out = start_interview_session(start_payload)
        iid = int(out["sessionId"])
        context.active_interview_session_id = iid

        body = _format_opening_message(out)
        context.add_user_message(msg)
        context.add_assistant_message(body)
        return ChatResponse(
            session_id=context.session_id,
            message=body,
            interview=None,
            trace=[],
            warnings=out.get("warnings") or [],
            interview_session_backend_id=None,
        )

    def try_reply(
        self, request: ChatRequest, context: AgentContext
    ) -> ChatResponse | None:
        """若当前对话绑定了进行中的 chat_quick 面试，将用户消息作为作答即时切题。"""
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
            out = early_exit_session(aid, context.session_id, sync_conversation=False)
            context.add_user_message(msg)
            if out.get("status") == "completed":
                self._sync_completion_into_context(context, aid, out)
                context.active_interview_session_id = None
                body = _format_completed_message(out)
                context.add_assistant_message(body)
                return ChatResponse(
                    session_id=context.session_id,
                    message=body,
                    actions=[_report_action(aid)],
                    trace=[],
                    warnings=out.get("warnings") or [],
                )
            context.active_interview_session_id = None
            out_msg = "好的，已结束本场模拟面试（尚无实质作答，未生成评分）。想重新练一场或聊聊岗位，随时告诉我。"
            context.add_assistant_message(out_msg)
            return ChatResponse(
                session_id=context.session_id, message=out_msg, trace=[]
            )

        if msg in INTERVIEW_READY_ACK_PHRASES:
            cq = (row["current_question"] or "").strip()
            context.add_user_message(msg)
            out_msg = (
                f"当前题目如下，请直接写下你的回答：\n\n{cq}\n\n——\n输入作答即可进入下一题。"
                if cq
                else "请直接写下你对当前题目的回答。"
            )
            context.add_assistant_message(out_msg)
            return ChatResponse(
                session_id=context.session_id, message=out_msg, trace=[]
            )

        out = reply_interview_session(
            aid,
            InterviewReplyApiPayload(
                answer=msg, conversationSessionId=context.session_id
            ),
            sync_conversation=False,
        )
        context.add_user_message(msg)
        if out.get("status") == "completed":
            self._sync_completion_into_context(context, aid, out)
            context.active_interview_session_id = None
            body = _format_completed_message(out)
            context.add_assistant_message(body)
            return ChatResponse(
                session_id=context.session_id,
                message=body,
                actions=[_report_action(aid)],
                trace=[],
                warnings=out.get("warnings") or [],
            )

        context.active_interview_session_id = aid
        body = _format_running_question_message(out)
        context.add_assistant_message(body)
        return ChatResponse(
            session_id=context.session_id,
            message=body,
            trace=[],
            warnings=out.get("warnings") or [],
        )

    @staticmethod
    def _sync_completion_into_context(
        context: AgentContext, aid: int, out: dict[str, Any]
    ) -> None:
        context.active_interview_session_id = None
        try:
            from ..api.interview_sync import sync_interview_result_to_context

            sync_interview_result_to_context(
                context, aid, out, out.get("turns") or [], add_message=False
            )
        except Exception:
            logger.exception("chat.interview.sync_context_failed interview=%s", aid)

    def _abandon_in_progress_interviews(
        self, conversation_session_id: int | None
    ) -> None:
        if conversation_session_id is None:
            return
        while True:
            iid = self._store.find_active_chat_quick_interview_for_conversation(
                conversation_session_id
            )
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

    def _resolve_candidate_profile(
        self, request: ChatRequest, context: AgentContext
    ) -> CandidateProfile | None:
        raw_candidate = context.candidate or (
            request.candidate.model_dump(by_alias=True) if request.candidate else None
        )
        if not raw_candidate:
            raw_candidate = self._store.profile_to_candidate(
                context.user_profile, latest_asset=None, portrait=context.portrait
            )
        elif isinstance(raw_candidate, dict) and not (
            str(raw_candidate.get("name") or "").strip()
            or str(raw_candidate.get("targetRole") or "").strip()
        ):
            rebuilt = self._store.profile_to_candidate(
                context.user_profile, latest_asset=None, portrait=context.portrait
            )
            if rebuilt:
                raw_candidate = {**rebuilt, **raw_candidate}
        if not raw_candidate:
            return None
        try:
            return CandidateProfile.model_validate(raw_candidate)
        except ValueError:
            merged = dict(raw_candidate)
            merged.setdefault("name", "同学")
            merged.setdefault(
                "targetRole",
                str(
                    merged.get("targetRole") or merged.get("target_role") or ""
                ).strip(),
            )
            try:
                return CandidateProfile.model_validate(merged)
            except ValueError:
                return CandidateProfile(
                    name=str(merged.get("name") or "同学").strip() or "同学",
                    targetRole=str(merged.get("targetRole") or "").strip(),
                    summary=(str(merged.get("summary") or "").strip() or None),
                    skills=[
                        str(s).strip()
                        for s in (merged.get("skills") or [])
                        if str(s).strip()
                    ],
                    projects=[
                        str(p).strip()
                        for p in (merged.get("projects") or [])
                        if str(p).strip()
                    ],
                )


def get_interview_chat_bridge() -> InterviewChatBridge:
    return InterviewChatBridge()
