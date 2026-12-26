"""Interactive mock interview sessions: instant question switching, background scoring, final report."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException

from ..agent.control import parse_json_object
from ..config import get_settings
from ..backend_store import get_backend_store
from ..db import ContextThreadPoolExecutor
from ..llm import NarrativeEngine, render_result
from ..models import CandidateProfile, InterviewReplyApiPayload, InterviewRequest, InterviewTurn, InterviewStartApiPayload
from ..tools import pick_interview_questions
from ..workflows.interview.agent import InterviewAgent
from ..workflows.interview.execution_plan import InterviewExecutionPlan, build_execution_plan
from ..workflows.interview.interview_plan import build_default_plan_spec
from ..workflows.interview.questioning import extract_single_question, opening_similar_to_any, pick_non_colliding_opening
from ..workflows.interview.reflection import build_reflexion_graph, review_answers_heuristic
from ..workflows.interview.scoring import score_answer_evaluation_with_llm, score_answer_heuristic
from ..workflows.interview.state import InterviewSessionState, _build_plan_spec, _restore_plan_spec
from ..workflows.interview.workflow import DEFAULT_INTERVIEW_ROUNDS, interview_target_rounds_from_plan_summary

logger = logging.getLogger(__name__)

_SCORER_EXECUTOR = ContextThreadPoolExecutor(max_workers=6, thread_name_prefix="interview-bg-score")
_AUX_EXECUTOR = ContextThreadPoolExecutor(max_workers=2, thread_name_prefix="interview-aux")
_META_LOCK = threading.Lock()
_LOCKS_GUARD = threading.Lock()
_SESSION_LOCKS: dict[int, threading.Lock] = {}
_TURN_LOCKS: dict[tuple[int, int], threading.Lock] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _session_lock(session_id: int) -> threading.Lock:
    with _LOCKS_GUARD:
        return _SESSION_LOCKS.setdefault(session_id, threading.Lock())


def _turn_lock(session_id: int, turn_index: int) -> threading.Lock:
    with _LOCKS_GUARD:
        return _TURN_LOCKS.setdefault((session_id, turn_index), threading.Lock())


def _parse_json_obj(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _update_meta(session_id: int, mutator) -> None:
    store = get_backend_store()
    with _META_LOCK:
        row = store.get_interview_session(session_id)
        if row is None:
            return
        meta = _parse_json_obj(row["metadata_json"])
        mutator(meta)
        store.update_interview_session_metadata(session_id, meta)


def _target_role(row: Any, meta: dict[str, Any] | None = None) -> str:
    meta = meta if meta is not None else _parse_json_obj(row["metadata_json"])
    istate = meta.get("interview_state") or {}
    plan_spec = istate.get("plan_spec") or {}
    if isinstance(plan_spec, dict) and plan_spec.get("target_role"):
        return str(plan_spec["target_role"])
    cand = _parse_json_obj(row["candidate_json"])
    return str(cand.get("targetRole") or cand.get("target_role") or "目标岗位")


def _target_rounds(row: Any, meta: dict[str, Any] | None = None) -> int:
    meta = meta if meta is not None else _parse_json_obj(row["metadata_json"])
    istate = meta.get("interview_state") or {}
    for candidate in (
        meta.get("targetRounds"),
        (istate.get("plan_spec") or {}).get("target_rounds") if isinstance(istate.get("plan_spec"), dict) else None,
        (istate.get("execution_plan") or {}).get("target_rounds") if isinstance(istate.get("execution_plan"), dict) else None,
    ):
        try:
            if candidate is not None and int(candidate) > 0:
                return max(1, min(20, int(candidate)))
        except (TypeError, ValueError):
            continue
    return interview_target_rounds_from_plan_summary(row["plan_summary"] or "")


def _ensure_istate(meta: dict[str, Any], row: Any) -> dict[str, Any]:
    raw = meta.get("interview_state")
    istate: dict[str, Any] = raw if isinstance(raw, dict) else {}
    meta["interview_state"] = istate
    target = _target_rounds(row, meta)
    if not isinstance(istate.get("plan_spec"), dict) or not istate["plan_spec"]:
        spec = build_default_plan_spec(str(meta.get("interviewType") or meta.get("interview_type") or "simple"), _target_role(row, meta), target)
        istate["plan_spec"] = asdict(spec)
    plan_spec = istate["plan_spec"]
    if not isinstance(istate.get("execution_plan"), dict) or not istate["execution_plan"].get("steps"):
        spec_obj = _restore_plan_spec({"plan_spec": plan_spec}) or build_default_plan_spec("simple", _target_role(row, meta), target)
        ep = build_execution_plan(spec_obj)
        if ep.steps:
            ep.steps[0].status = "active"
        istate["execution_plan"] = ep.to_dict()
    steps = istate["execution_plan"]["steps"]
    comps = plan_spec.get("competencies") if isinstance(plan_spec.get("competencies"), list) else []
    if not istate.get("competency_states"):
        istate["competency_states"] = [
            {"spec_id": c.get("id"), "status": "uncovered", "score": None, "attempts": 0, "last_question": None, "evidence": []}
            for c in comps if isinstance(c, dict)
        ]
        if istate["competency_states"]:
            istate["competency_states"][0]["status"] = "probing"
    istate.setdefault("competency_states", [])
    cur_step = steps[min(int(istate["execution_plan"].get("current_step_index") or 0), len(steps) - 1)]
    if not istate.get("current_competency_id"):
        istate["current_competency_id"] = cur_step.get("competency_id") or (comps[0].get("id") if comps and isinstance(comps[0], dict) else "competency.general")
    istate.setdefault("asked_questions", [])
    istate.setdefault("answered_rounds", 0)
    istate.setdefault("question_context_map", {})
    istate.setdefault("turn_evaluations", {})
    istate.setdefault("turn_question_map", {})
    istate.setdefault("resume_profile", {})
    istate.setdefault("reference_concepts", [])
    return istate


def _clean_turn_for_api(turn: dict[str, Any]) -> dict[str, Any]:
    t = dict(turn)
    if "duration_ms" not in t and "durationMs" in t:
        t["duration_ms"] = t.pop("durationMs")
    return InterviewTurn.model_validate(t).model_dump(by_alias=True)


def _candidate_count(turns: list[dict[str, Any]]) -> int:
    return sum(1 for t in turns if t.get("speaker") == "candidate" and str(t.get("content") or "").strip())


def _competency_name_for_step(plan_spec: dict[str, Any], step: dict[str, Any] | None) -> str:
    comps = plan_spec.get("competencies") if isinstance(plan_spec, dict) else None
    if isinstance(comps, list) and step:
        cid = step.get("competency_id")
        for c in comps:
            if isinstance(c, dict) and c.get("id") == cid and c.get("name"):
                return str(c["name"])
    if step and step.get("objective"):
        return str(step["objective"]).split(" — ")[0].strip()[:24]
    return "综合考察"


def _extract_resume_profile(agent: InterviewAgent, request: InterviewRequest) -> dict[str, Any]:
    try:
        context = agent.build_context(request)
        structured = agent.analyze_resume(context).structured_resume or {}
    except Exception as exc:
        logger.warning("interview.resume_profile_parse_failed error=%s", exc)
        structured = {}
    def _str_list(key: str, limit: int = 12) -> list[str]:
        vals = structured.get(key) or []
        if not isinstance(vals, list):
            return []
        return [str(v).strip() for v in vals[:limit] if str(v).strip()]
    projects = [
        p for p in _str_list("projects", 5)
        if not any(marker in p for marker in ("补充与你目标岗位最相关", "请补充项目", "建议补充项目"))
    ]
    return {
        "headline": str(structured.get("headline") or "").strip(),
        "summary": str(structured.get("summary") or "").strip(),
        "skills": _str_list("skills", 16),
        "projects": projects,
        "experience": _str_list("experience", 4),
        "internships": _str_list("internships", 4),
        "education": _str_list("education", 3),
    }


def _clean_reference_snippet(text: str) -> str:
    import re as _re
    s = _re.sub(r"[#*`]+", "", str(text or ""))
    s = _re.sub(r"\s+", " ", s).strip()
    return s[:170]


def _fetch_reference_concepts(query: str, top_k: int = 4) -> list[str]:
    try:
        from ..rag.retriever import search_knowledge

        res = search_knowledge(query=query or "后端面试基础", top_k=top_k)
        items = (res or {}).get("results") or []
        out: list[str] = []
        for it in items[:top_k]:
            if not isinstance(it, dict):
                continue
            raw = it.get("snippet") or it.get("content") or it.get("text") or ""
            clean = _clean_reference_snippet(raw)
            if len(clean) >= 20 and not any(clean[:40] in c for c in out):
                out.append(clean)
        return out[:top_k]
    except Exception as exc:
        logger.info("interview.rag_reference_skipped error=%s", exc)
        return []


def _background_refresh_reference_concepts(session_id: int, latest_answer: str) -> None:
    try:
        row = get_backend_store().get_interview_session(session_id)
        if row is None or row["status"] != "in_progress":
            return
        concepts = _fetch_reference_concepts(latest_answer[:200], top_k=4)
        if not concepts:
            return

        def _mut(m: dict[str, Any]) -> None:
            st = m.get("interview_state")
            if isinstance(st, dict):
                existing = list(st.get("reference_concepts") or [])
                merged = list(dict.fromkeys(concepts + existing))[:6]
                st["reference_concepts"] = merged

        _update_meta(session_id, _mut)
    except Exception as exc:
        logger.info("interview.reference_refresh_skipped error=%s", exc)


def _next_slot(istate: dict[str, Any], answered_count: int) -> tuple[int, dict[str, Any]]:
    ep = istate.get("execution_plan") or {}
    steps = ep.get("steps") if isinstance(ep.get("steps"), list) else []
    target = max(1, int(istate.get("plan_spec", {}).get("target_rounds") or 7))
    if not steps:
        return 0, {"competency_id": "", "objective": "核心能力与项目经验", "rubric": [], "probe_hints": []}
    idx = min(len(steps) - 1, (answered_count * len(steps)) // target)
    return idx, steps[idx] if isinstance(steps[idx], dict) else steps[0]


def _resume_block(resume_profile: dict[str, Any], resume_text: str | None) -> str:
    lines = []
    if resume_profile.get("headline"):
        lines.append(f"方向/标题：{resume_profile['headline']}")
    if resume_profile.get("summary"):
        lines.append(f"个人概述：{resume_profile['summary'][:240]}")
    if resume_profile.get("skills"):
        lines.append("技能栈：" + "、".join(resume_profile["skills"][:14]))
    if resume_profile.get("internships"):
        lines.append("实习/工作经历：" + "；".join(s[:200] for s in resume_profile["internships"][:3]))
    if resume_profile.get("experience") and not resume_profile.get("internships"):
        lines.append("工作经历：" + "；".join(s[:200] for s in resume_profile["experience"][:3]))
    if resume_profile.get("projects"):
        lines.append("简历项目（可点名引用）：")
        for p in resume_profile["projects"][:4]:
            lines.append(f" - {p[:280]}")
    if not lines and resume_text:
        return str(resume_text)[:1400]
    excerpt = (resume_text or "")[:1200]
    return "\n".join(lines) + (f"\n简历原文补充摘录：\n{excerpt}" if excerpt else "")


def _recent_qa_text(turns: list[dict[str, Any]], limit: int = 4) -> str:
    pairs: list[tuple[str, str]] = []
    last_q = None
    for t in turns:
        if t.get("speaker") == "agent" and t.get("score") is None and str(t.get("content") or "").strip():
            last_q = str(t["content"])
        elif t.get("speaker") == "candidate" and str(t.get("content") or "").strip():
            pairs.append((last_q or "（问题）", str(t["content"])))
    if not pairs:
        return "（这是第一轮作答）"
    out = []
    for q, a in pairs[-limit:]:
        out.append(f"问：{q}\n答：{a[:550]}")
    return "\n\n".join(out)


def _compose_adaptive_prompt(
    *,
    target_role: str,
    company: str | None,
    interview_type: str,
    resume_block_text: str,
    step_obj: str,
    rubric: list[str],
    hints: list[str],
    focus: list[str],
    avoid: list[str],
    custom: str,
    ref_concepts: list[str],
    recent_qa: str,
    latest_answer: str,
    asked_questions: list[str],
    comp_choices: list[str],
    extra_forbid: str = "",
) -> tuple[str, str]:
    from ..workflows.interview.interview_plan import get_strategy

    strategy = get_strategy(interview_type or "simple")
    constraints = "；".join(list(strategy.question_constraints or [])[:5])
    forbidden = "；".join(list(strategy.forbidden or [])[:5])
    sys_parts = [
        "你是一名资深中文现场面试官，正在和候选人进行一对一模拟面试。你刚听完候选人对上一题的回答，现在要自然地开口问下一个问题。",
        "核心原则：",
        "1. 【先听懂再追问】优先抓住候选人刚刚回答里提到的具体技术名词、选型理由、数字指标、异常现象或含糊之处往下钻，让他感到你确实在听他说了什么，而不是照脚本念下一题。",
        "2. 【结合简历】结合候选人简历里的真实项目名、实习经历或技术栈点名考察；若上一答已经把某个细节讲透，就换到下方建议的新考察方向，但仍须落在他的项目/经历语境里。",
        "3. 【严禁抽题感】不要像从题库或 RAG 里直接抽出一道标准题；禁止脱离候选人回答的教科书式空泛提问（如泛泛问某概念优缺点）。",
        "4. 【只问一个问题】只能输出一个完整问题句（最多一个问号），严禁用「以及」「另外」「同时」「并解释」串联多个子问题；口语自然，主体问题控制在 45～100 字。禁止点评回答、禁止给建议、禁止「很好/下一题」等旁白。",
    ]
    if constraints:
        sys_parts.append(f"本场提问约束：{constraints}")
    if forbidden:
        sys_parts.append(f"严禁方向：{forbidden}")
    sys_parts.append('competency_id 按本题提问的技术/方向考点本质选（例如问对账机制属于问题排查或技术决策，不要只因答案提到商家/运营就选团队协作）。只输出严格 JSON，不要 markdown：{"question":"问题全文","competency_id":"能力点id"}')

    ref_block = ""
    if ref_concepts:
        ref_block = "【领域知识参考考点】（仅供你判断专业深度与相关知识点，严禁照抄或改成原句，必须结合候选人回答重新组织）：\n" + "\n".join(
            f" - {c}" for c in ref_concepts[:4]
        )
    avoid_txt = "\n".join(f" - {q[:90]}" for q in asked_questions[-12:]) or "（暂无）"

    human = (
        f"目标岗位：{target_role}\n目标公司：{company or '未指定'}\n面试类型：{interview_type}\n"
        f"可选能力点（id: 名称）：{json.dumps(comp_choices, ensure_ascii=False)}\n"
        f"本场重点：{json.dumps(focus, ensure_ascii=False)}\n避免方向：{json.dumps(avoid, ensure_ascii=False)}\n用户自定义要求：{custom or '无'}\n\n"
        f"【候选人简历要点】\n{resume_block_text}\n\n"
        f"【本轮建议推进的考察方向】\n目标：{step_obj}\n评分要点参考：{'；'.join(rubric[:4]) or '按目标判断'}\n"
        f"可追问角度参考：{'；'.join(hints[:4]) or '结合项目细节'}\n"
        "（注意：这是方向参考，若候选人刚答中已有更值得深挖的具体线索，可优先顺答追问。）\n\n"
        f"{ref_block}\n\n【最近问答记录】\n{recent_qa}\n\n"
        f"【候选人刚刚的回答】（重点围绕它追问或承接）：\n{latest_answer[:2000]}\n\n"
        f"【已问过的问题，禁止重复或换说法复述】\n{avoid_txt}\n"
        f"{extra_forbid}"
    )
    return "\n".join(sys_parts), human


def _clean_generated_question(raw: str) -> str:
    import re as _re
    q = (raw or "").strip().strip("\"'「」").strip()
    q = _re.sub(r"^(面试官|下一题|问题|追问)\s*[:：]\s*", "", q).strip()
    return q


def _personalized_fallback_question(latest_answer: str, resume_profile: dict[str, Any], comp_name: str) -> str:
    import re as _re
    tech_candidates = _re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{2,18}", latest_answer or "")
    stop = {"the", "and", "for", "with", "this", "that", "our", "use", "used"}
    techs = []
    for w in tech_candidates:
        if w.lower() not in stop and w not in techs:
            techs.append(w)
    zh_techs = [k for k in ("缓存", "索引", "线程池", "锁", "事务", "幂等", "消息队列", "数据库", "超时", "重试", "分布式", "权限", "登录") if k in (latest_answer or "")]
    anchor = (techs[0] if techs else (zh_techs[0] if zh_techs else ""))
    project = ""
    for p in resume_profile.get("projects") or []:
        first = str(p).strip().split("：")[0].split(",")[0][:16]
        if first:
            project = first
            break
    if anchor and project:
        return f"你刚才在{project}里提到了{anchor}，当时具体是怎么设计和验证效果的？"
    if anchor:
        return f"你刚才提到{anchor}，能具体讲讲在这个场景下是怎么落地的，遇到什么坑？"
    if project:
        return f"回到你在{project}里的经历，围绕{comp_name}能讲一个你亲自解决过难题的具体例子吗？"
    return "结合你最近做过的一个具体项目，讲讲你在其中独立负责的技术难点和最终结果。"


def _generate_adaptive_question(
    *,
    row: Any,
    istate: dict[str, Any],
    turns: list[dict[str, Any]],
    latest_answer: str,
    answered_count: int,
    engine: NarrativeEngine | None = None,
) -> dict[str, Any]:
    plan_spec = istate.get("plan_spec") if isinstance(istate.get("plan_spec"), dict) else {}
    prompt_profile = plan_spec.get("prompt_profile") if isinstance(plan_spec.get("prompt_profile"), dict) else {}
    step_idx, step = _next_slot(istate, answered_count)
    comps = plan_spec.get("competencies") if isinstance(plan_spec.get("competencies"), list) else []
    comp_map = {str(c.get("id")): str(c.get("name") or c.get("id")) for c in comps if isinstance(c, dict)}
    comp_choices = [f"{cid}: {cname}" for cid, cname in comp_map.items()][:12]
    comp_name = _competency_name_for_step(plan_spec, step)

    rubric = list(step.get("rubric") or []) if step.get("rubric") else []
    if not rubric and step.get("competency_id"):
        for c in comps:
            if isinstance(c, dict) and c.get("id") == step.get("competency_id"):
                rubric = [str(x) for x in (c.get("rubric") or [])[:4]]

    asked_questions = list(istate.get("asked_questions") or [])
    focus = list(prompt_profile.get("focus_instructions") or []) or [str(x) for x in (istate.get("focus_instructions") or [])]
    resume_text = row["resume_text"]
    resume_block_text = _resume_block(istate.get("resume_profile") or {}, resume_text)
    meta_tmp = _parse_json_obj(row["metadata_json"])
    focus_items = focus or []
    avoid_items = [str(x).strip() for x in (prompt_profile.get("avoid_instructions") or []) if str(x).strip()]
    recent_qa = _recent_qa_text(turns, limit=4)

    llm_engine = engine
    if llm_engine is None:
        settings = get_settings()
        llm_engine = NarrativeEngine(timeout_override=min(float(settings.llm_timeout_seconds or 12.0), 12.0), retries_override=0)

    chosen_q = ""
    chosen_cid = str(step.get("competency_id") or "")
    for attempt in range(2):
        extra = ""
        if attempt == 1:
            extra = "\n【重要】你刚才生成的问题和已问题目过于相似，请换一个全新的切入角度（优先抓刚才回答里没展开的具体细节或简历中的另一处技术点），严禁复述旧题。\n"
        sys_p, hum_p = _compose_adaptive_prompt(
            target_role=_target_role(row, meta_tmp),
            company=str(meta_tmp.get("targetCompany") or "") or None,
            interview_type=str(plan_spec.get("interview_type") or "simple"),
            resume_block_text=resume_block_text,
            step_obj=str(step.get("objective") or comp_name),
            rubric=rubric,
            hints=[str(h) for h in (step.get("probe_hints") or [])] if step.get("probe_hints") else [],
            focus=focus_items,
            avoid=avoid_items,
            custom=str(prompt_profile.get("custom_instructions") or ""),
            ref_concepts=list(istate.get("reference_concepts") or []),
            recent_qa=recent_qa,
            latest_answer=latest_answer,
            asked_questions=asked_questions,
            comp_choices=comp_choices,
            extra_forbid=extra,
        )
        try:
            rr = render_result(llm_engine, system_message=sys_p, human_message=hum_p, fallback=lambda: "")
        except Exception as exc:
            logger.warning("interview.adaptive_question_error error=%s", exc)
            break
        parsed = parse_json_object(rr.text or "")
        cand_text = ""
        cid_raw = ""
        if isinstance(parsed, dict):
            cand_text = str(parsed.get("question") or "").strip()
            cid_raw = str(parsed.get("competency_id") or "").strip()
        if not cand_text:
            cand_text = extract_single_question(rr.text or "")
        cand_text = _clean_generated_question(cand_text)
        if len(cand_text) >= 8:
            if not opening_similar_to_any(cand_text, asked_questions):
                chosen_q = cand_text
                if cid_raw in comp_map:
                    chosen_cid = cid_raw
                break
            chosen_q = chosen_q or cand_text

    if not chosen_q or opening_similar_to_any(chosen_q, asked_questions):
        chosen_q = _personalized_fallback_question(latest_answer, istate.get("resume_profile") or {}, comp_name)
    if chosen_cid not in comp_map:
        chosen_cid = str(step.get("competency_id") or (next(iter(comp_map.keys()), "")))

    comp_name_out = comp_map.get(chosen_cid) or comp_name
    real_step_idx = step_idx
    ep = istate.get("execution_plan") or {}
    steps = ep.get("steps") if isinstance(ep.get("steps"), list) else []
    for idx, s in enumerate(steps):
        if isinstance(s, dict) and s.get("competency_id") == chosen_cid and abs(idx - step_idx) <= 1:
            real_step_idx = idx
            break
    return {
        "question": chosen_q,
        "competency_id": chosen_cid,
        "competency": comp_name_out,
        "step_index": real_step_idx,
    }


def _target_role_from_plan(plan_spec: dict[str, Any], payload: InterviewStartApiPayload) -> str:
    return str(plan_spec.get("target_role") or payload.candidate.targetRole or "目标岗位")


def start_interview_session(payload: InterviewStartApiPayload, trace_out: list[TraceStep] | None = None) -> dict[str, Any]:
    from ..api.interview_sync import existing_interview_for_launch
    from ..workflows.interview import get_interview_agent

    store = get_backend_store()
    meta_in = dict(payload.metadata or {})
    launch_existing = existing_interview_for_launch({"metadata": meta_in})
    if launch_existing is not None:
        return build_session_payload(launch_existing)

    candidate_dict = payload.candidate.model_dump(by_alias=True)
    candidate_id = store.save_candidate(candidate_dict)
    resume_asset_id = payload.resumeAssetId if isinstance(payload.resumeAssetId, int) else None
    rounds = payload.rounds if payload.rounds and payload.rounds > 0 else DEFAULT_INTERVIEW_ROUNDS
    rounds = max(1, min(20, int(rounds)))
    interview_type = payload.interviewType or "simple"
    use_memory = payload.useInterviewMemory

    request = InterviewRequest(
        action="start",
        candidate=CandidateProfile.model_validate(candidate_dict),
        targetJobId=payload.targetJobId,
        resumeText=payload.resumeText,
        rounds=rounds,
        avoidFirstQuestions=payload.avoidFirstQuestions,
        history=[],
        answer=None,
        finishAfterAnswer=False,
        conversationSessionId=payload.conversationSessionId or payload.chatSessionId or payload.sessionId,
        interviewType=interview_type,
        focusInstructions=payload.focusInstructions,
        avoidInstructions=payload.avoidInstructions,
        customInstructions=payload.customInstructions,
        competencies=payload.competencies,
        useInterviewMemory=use_memory,
    )
    agent = get_interview_agent()
    trace_steps: list[TraceStep] = []
    response = None
    resume_future = _AUX_EXECUTOR.submit(_extract_resume_profile, agent, request)
    for event, item in agent.iter_start_events(request):
        if event == "trace":
            trace_steps.append(item)
        elif event == "result":
            response = item
    assert response is not None
    if trace_out is not None:
        trace_out.extend(trace_steps)

    opening_q = (response.next_question or "").strip()
    plan_spec = response.plan_spec if isinstance(response.plan_spec, dict) else {}
    execution_plan = response.execution_plan if isinstance(response.execution_plan, dict) else {}
    current_step = response.current_plan_step if isinstance(response.current_plan_step, dict) else {}
    opening_comp_name = _competency_name_for_step(plan_spec, current_step)
    current_step_index = int(current_step.get("index") or 0)
    question_context_map = {
        opening_q: {
            "step_index": current_step_index,
            "competency": opening_comp_name,
            "competency_id": current_step.get("competency_id"),
        }
    }
    resume_profile = resume_future.result(timeout=10)
    skill_terms = list(resume_profile.get("skills") or [])[:5]
    rag_query = " ".join([_target_role_from_plan(plan_spec, payload), *skill_terms[:3]]).strip()
    ref_concepts = _fetch_reference_concepts(rag_query, top_k=4)
    comps = plan_spec.get("competencies") if isinstance(plan_spec.get("competencies"), list) else []
    competency_states = [
        {
            "spec_id": c.get("id"),
            "status": "probing" if idx == 0 else "uncovered",
            "score": None,
            "attempts": 0,
            "last_question": opening_q if idx == 0 else None,
            "evidence": [],
        }
        for idx, c in enumerate(comps)
        if isinstance(c, dict)
    ]

    istate = {
        "plan_spec": plan_spec,
        "execution_plan": execution_plan,
        "current_competency_id": current_step.get("competency_id") or (competency_states[0]["spec_id"] if competency_states else None),
        "competency_states": competency_states,
        "asked_questions": [opening_q],
        "answered_rounds": 0,
        "question_queue": [],
        "resume_profile": resume_profile,
        "reference_concepts": ref_concepts,
        "question_context_map": question_context_map,
        "turn_evaluations": {},
        "turn_question_map": {},
    }
    interview_metadata = {
        "source": meta_in.get("source") or "interview_page",
        "deliveryMode": meta_in.get("deliveryMode") or "page_structured",
        **meta_in,
        "interviewType": interview_type,
        "interview_type": plan_spec.get("interview_type") or interview_type,
        "useInterviewMemory": True if use_memory is None else bool(use_memory),
        "targetRounds": rounds,
        "startedAt": _now_iso(),
        "interview_state": istate,
    }

    conv_id = payload.conversationSessionId or payload.chatSessionId or payload.sessionId
    target_role_for_title = str(candidate_dict.get("targetRole") or plan_spec.get("target_role") or "模拟面试")
    session_id = store.create_interview_session(
        candidate_id=candidate_id,
        conversation_session_id=conv_id,
        resume_asset_id=resume_asset_id,
        target_job_id=payload.targetJobId,
        title=target_role_for_title,
        status="in_progress",
        plan_summary=response.plan_summary,
        current_question=opening_q,
        overall_score=None,
        resume_text=payload.resumeText,
        candidate=candidate_dict,
        turns=[{"speaker": "agent", "content": opening_q, "score": None, "feedback": None, "duration_ms": None}],
        reflection=None,
        metadata=interview_metadata,
    )
    out = build_session_payload(session_id)
    out["trace"] = [t.model_dump(by_alias=True) for t in trace_steps]
    return out


def _last_question_before(turns: list[dict[str, Any]], candidate_index: int) -> str:
    for i in range(candidate_index - 1, -1, -1):
        t = turns[i]
        if t.get("speaker") == "agent" and t.get("score") is None and str(t.get("content") or "").strip():
            return str(t["content"])
    return "当前面试题"


def _build_turn_scoring_state(row: Any, istate: dict[str, Any], question: str, answer: str) -> InterviewSessionState:
    plan_spec = _restore_plan_spec({"plan_spec": istate.get("plan_spec")}) or build_default_plan_spec(
        str(istate.get("plan_spec", {}).get("interview_type") or "simple") if isinstance(istate.get("plan_spec"), dict) else "simple",
        _target_role(row),
        _target_rounds(row),
    )
    ep_dict = istate.get("execution_plan") if isinstance(istate.get("execution_plan"), dict) else None
    execution_plan = InterviewExecutionPlan.from_dict(ep_dict) if ep_dict else None
    q_ctx = (istate.get("question_context_map") or {}).get(question) or {}
    step_index = q_ctx.get("step_index")
    if execution_plan is not None and isinstance(step_index, int) and 0 <= step_index < len(execution_plan.steps):
        execution_plan.current_step_index = step_index
        comp_id = execution_plan.steps[step_index].competency_id
    else:
        comp_id = q_ctx.get("competency_id") or q_ctx.get("competencyId") or istate.get("current_competency_id")
    comp_name = q_ctx.get("competency")
    comp_ids = {c.id: c.name for c in plan_spec.competencies}
    if q_ctx.get("competency_id") in comp_ids:
        comp_id = str(q_ctx["competency_id"])
    if comp_name in comp_ids.values():
        comp_id = next(c.id for c in plan_spec.competencies if c.name == comp_name)
    return InterviewSessionState(
        phase="scoring",
        plan_spec=plan_spec,
        competency_states=[],
        current_competency_id=comp_id,
        latest_answer=answer,
        asked_questions=list(istate.get("asked_questions") or []),
        answered_rounds=int(istate.get("answered_rounds") or 0),
        target_rounds=_target_rounds(row, {"interview_state": istate}),
        current_question=question,
        resume_text=row["resume_text"],
        execution_plan=execution_plan,
    )


def _compute_turn_eval(session_id: int, cand_idx: int, question: str, answer: str, *, require_in_progress: bool) -> dict[str, Any] | None:
    store = get_backend_store()
    with _turn_lock(session_id, cand_idx):
        row = store.get_interview_session(session_id)
        if row is None:
            return None
        if require_in_progress and row["status"] != "in_progress":
            return None
        meta = _parse_json_obj(row["metadata_json"])
        istate = meta.get("interview_state") or {}
        cached = (istate.get("turn_evaluations") or {}).get(str(cand_idx))
        if isinstance(cached, dict):
            return cached

        turns_now = store.get_interview_turns(session_id)
        if 0 <= cand_idx < len(turns_now) and turns_now[cand_idx].get("speaker") == "candidate":
            if turns_now[cand_idx].get("content") != answer:
                return None
        state = _build_turn_scoring_state(row, istate, question, answer)
        try:
            engine = NarrativeEngine(timeout_override=12.0, retries_override=0)
            ev = score_answer_evaluation_with_llm(engine, answer, _target_role(row), row["resume_text"], state=state)
            entry = {
                "score": int(ev.score),
                "feedback": ev.feedback or "",
                "evaluation": {
                    "covered": ev.covered,
                    "missingPoints": list(ev.missing_points or []),
                    "evidenceSummary": ev.evidence_summary,
                    "nextProbe": ev.next_probe,
                },
            }
        except Exception as exc:
            logger.warning("interview.background_score_failed session=%s turn=%s error=%s", session_id, cand_idx, exc)
            score, feedback = score_answer_heuristic(answer, state=state)
            entry = {
                "score": score,
                "feedback": feedback,
                "evaluation": {"covered": score >= 70, "missingPoints": [], "evidenceSummary": answer[:120], "nextProbe": None},
            }

        def _mut(m: dict[str, Any]) -> None:
            st = m.setdefault("interview_state", {})
            te = st.setdefault("turn_evaluations", {})
            te[str(cand_idx)] = entry

        _update_meta(session_id, _mut)
        return entry


def _background_score_safe(session_id: int, cand_idx: int, question: str, answer: str) -> None:
    try:
        _compute_turn_eval(session_id, cand_idx, question, answer, require_in_progress=True)
    except Exception as exc:
        logger.warning("interview.background_task_error session=%s error=%s", session_id, exc)


def reply_interview_session(
    session_id: int,
    payload: InterviewReplyApiPayload,
    *,
    sync_conversation: bool = True,
) -> dict[str, Any]:
    store = get_backend_store()
    answer_text = (payload.answer or "").strip()
    duration_ms = payload.answerDurationMs if isinstance(payload.answerDurationMs, int) and payload.answerDurationMs >= 0 else None

    with _session_lock(session_id):
        row = store.get_interview_session(session_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Interview session not found")
        if row["status"] != "in_progress":
            raise HTTPException(status_code=400, detail="Interview not in progress")
        if not answer_text:
            raise HTTPException(status_code=400, detail="Answer cannot be empty")

        turns = store.get_interview_turns(session_id)
        if turns and turns[-1].get("speaker") == "candidate" and turns[-1].get("content") == answer_text:
            # duplicate click retry protection
            answered_count = _candidate_count(turns)
            cand_idx = len(turns) - 1
            cand_question = _last_question_before(turns, cand_idx)
            meta = _parse_json_obj(row["metadata_json"])
            istate = _ensure_istate(meta, row)
            target_rounds = _target_rounds(row, meta)
            should_finish = bool(payload.finishAfterAnswer) or answered_count >= target_rounds
        else:
            turns.append({"speaker": "candidate", "content": answer_text, "score": None, "feedback": None, "duration_ms": duration_ms})
            cand_idx = len(turns) - 1
            cand_question = _last_question_before(turns, cand_idx)
            answered_count = _candidate_count(turns)
            meta = _parse_json_obj(row["metadata_json"])
            istate = _ensure_istate(meta, row)
            if not istate.get("resume_profile"):
                try:
                    from ..workflows.interview import get_interview_agent

                    ag = get_interview_agent()
                    req = InterviewRequest(
                        action="reply",
                        candidate=CandidateProfile.model_validate(_parse_json_obj(row["candidate_json"]) or {"name": "同学", "targetRole": _target_role(row)}),
                        resumeText=row["resume_text"],
                        rounds=_target_rounds(row, meta),
                    )
                    istate["resume_profile"] = _extract_resume_profile(ag, req)
                except Exception:
                    istate["resume_profile"] = {}

            target_rounds = _target_rounds(row, meta)
            should_finish = bool(payload.finishAfterAnswer) or answered_count >= target_rounds

            def _mut_candidate(m: dict[str, Any]) -> None:
                st = _ensure_istate(m, row)
                st["answered_rounds"] = answered_count
                st["turn_question_map"] = dict(st.get("turn_question_map") or {})
                st["turn_question_map"][str(cand_idx)] = cand_question

            _update_meta(session_id, _mut_candidate)
            store.update_interview_session(
                session_id,
                status="in_progress",
                plan_summary=row["plan_summary"] or "",
                current_question=row["current_question"],
                overall_score=None,
                turns=turns,
                reflection=None,
            )

    if should_finish:
        return finalize_interview_session(
            session_id,
            early_exit=False,
            conversation_session_id=payload.conversationSessionId or payload.chatSessionId,
            sync_conversation=sync_conversation,
        )

    # Score in background while next question is composed concurrently on main thread
    _SCORER_EXECUTOR.submit(_background_score_safe, session_id, cand_idx, cand_question, answer_text)
    if answered_count == 2:
        _AUX_EXECUTOR.submit(_background_refresh_reference_concepts, session_id, answer_text)

    row_now = store.get_interview_session(session_id)
    meta_now = _parse_json_obj(row_now["metadata_json"])
    istate_now = meta_now.get("interview_state") or {}
    q_info = _generate_adaptive_question(
        row=row_now,
        istate=istate_now,
        turns=turns,
        latest_answer=answer_text,
        answered_count=answered_count,
    )
    next_q = str(q_info["question"])

    with _session_lock(session_id):
        row_after = store.get_interview_session(session_id)
        if row_after is None or row_after["status"] != "in_progress":
            return build_session_payload(session_id)
        turns_after = store.get_interview_turns(session_id)
        if len(turns_after) != len(turns):
            # Another concurrent reply already advanced the session
            return build_session_payload(session_id)
        turns_after.append({"speaker": "agent", "content": next_q, "score": None, "feedback": None, "duration_ms": None})
        store.update_interview_session(
            session_id,
            status="in_progress",
            plan_summary=row_after["plan_summary"] or "",
            current_question=next_q,
            overall_score=None,
            turns=turns_after,
            reflection=None,
        )

        def _mut_q(m: dict[str, Any]) -> None:
            st = _ensure_istate(m, row_after)
            st["asked_questions"] = list(st.get("asked_questions") or []) + [next_q]
            qcm = dict(st.get("question_context_map") or {})
            qcm[next_q] = {
                "step_index": int(q_info.get("step_index") or 0),
                "competency": q_info.get("competency"),
                "competency_id": q_info.get("competency_id"),
            }
            st["question_context_map"] = qcm
            if q_info.get("competency_id"):
                st["current_competency_id"] = q_info["competency_id"]
            ep = st.get("execution_plan")
            if isinstance(ep, dict) and ep.get("steps"):
                ep["current_step_index"] = min(max(0, int(q_info.get("step_index") or 0)), len(ep["steps"]) - 1)

        _update_meta(session_id, _mut_q)

    return build_session_payload(session_id)


def _group_turns(raw_turns: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    last_q: str | None = None
    i = 0
    while i < len(raw_turns):
        t = raw_turns[i]
        if t.get("speaker") == "agent" and t.get("score") is None:
            if str(t.get("content") or "").strip():
                last_q = str(t["content"])
            i += 1
            continue
        if t.get("speaker") == "candidate":
            fb = None
            if i + 1 < len(raw_turns) and raw_turns[i + 1].get("speaker") == "agent" and raw_turns[i + 1].get("score") is not None:
                fb = raw_turns[i + 1]
            groups.append(
                {
                    "cand_idx": i,
                    "q": last_q or "（面试问题未记录）",
                    "a": str(t.get("content") or ""),
                    "duration_ms": t.get("duration_ms") if t.get("duration_ms") is not None else t.get("durationMs"),
                    "fb": fb,
                }
            )
            i += 2 if fb is not None else 1
            continue
        i += 1
    return groups


def _build_reflection_for_turns(turns_models: list[InterviewTurn], target_role: str, resume_text: str | None):
    try:
        graph = build_reflexion_graph()
        rg_state = graph.invoke(
            {
                "history": turns_models,
                "trace": [],
                "target_role": target_role,
                "resume_text": resume_text,
                "use_llm": True,
            }
        )
        return rg_state["reflection"]
    except Exception as exc:
        logger.warning("interview.reflection_failed error=%s", exc)
        return review_answers_heuristic(turns_models)


def finalize_interview_session(
    session_id: int,
    *,
    early_exit: bool = False,
    conversation_session_id: int | None = None,
    sync_conversation: bool = True,
) -> dict[str, Any]:
    store = get_backend_store()
    row = store.get_interview_session(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    if row["status"] == "completed" and row["reflection_json"]:
        if conversation_session_id is not None:
            _clear_conversation_binding(conversation_session_id)
        return build_session_payload(session_id)
    if row["status"] != "in_progress":
        raise HTTPException(status_code=400, detail="Interview not in progress")

    raw_turns = store.get_interview_turns(session_id)
    meta = _parse_json_obj(row["metadata_json"])
    istate = meta.get("interview_state") or {}
    turn_evals = dict(istate.get("turn_evaluations") or {})
    groups = _group_turns(raw_turns)

    to_score: list[dict[str, Any]] = []
    for g in groups:
        fb = g["fb"]
        if fb is not None and fb.get("score") is not None:
            ev = fb.get("evaluation") or {}
            g["resolved"] = {
                "score": int(fb["score"]),
                "feedback": fb.get("content") or "",
                "evaluation": {
                    "covered": ev.get("covered"),
                    "missingPoints": list(ev.get("missingPoints") or []),
                    "evidenceSummary": ev.get("evidenceSummary"),
                    "nextProbe": ev.get("nextProbe"),
                },
            }
            continue
        cached = turn_evals.get(str(g["cand_idx"]))
        if isinstance(cached, dict):
            g["resolved"] = cached
        else:
            to_score.append(g)

    if to_score:
        with ContextThreadPoolExecutor(max_workers=min(6, len(to_score)), thread_name_prefix="interview-final-score") as pool:
            futures = [
                pool.submit(_compute_turn_eval, session_id, g["cand_idx"], g["q"], g["a"], require_in_progress=False)
                for g in to_score
            ]
            for g, fut in zip(to_score, futures):
                entry = fut.result()
                if entry is not None:
                    g["resolved"] = entry

    merged_turns: list[dict[str, Any]] = []
    for g in groups:
        resolved = g.get("resolved")
        if resolved is None:
            score, feedback = score_answer_heuristic(g["a"])
            resolved = {
                "score": score,
                "feedback": feedback,
                "evaluation": {"covered": score >= 70, "missingPoints": [], "evidenceSummary": None, "nextProbe": None},
            }
        merged_turns.append({"speaker": "agent", "content": g["q"], "score": None, "feedback": None, "duration_ms": None})
        merged_turns.append({"speaker": "candidate", "content": g["a"], "score": None, "feedback": None, "duration_ms": g["duration_ms"]})
        merged_turns.append(
            {
                "speaker": "agent",
                "content": resolved["feedback"],
                "score": resolved["score"],
                "feedback": None,
                "evaluation": resolved["evaluation"],
                "duration_ms": None,
            }
        )

    scores = [int(f["score"]) for f in merged_turns if f["speaker"] == "agent" and f.get("score") is not None]
    overall_score = round(sum(scores) / len(scores)) if scores else None
    turns_models = [InterviewTurn.model_validate(t) for t in merged_turns]
    target_role = _target_role(row, meta)
    reflection = _build_reflection_for_turns(turns_models, target_role, row["resume_text"])
    reflection_dict = reflection.model_dump(by_alias=True)

    stored_plan = row["plan_summary"] or ""
    plan_for_db = f"{stored_plan} · 提前结束" if early_exit and stored_plan and "提前结束" not in stored_plan else (stored_plan or "面试已完成")

    def _mut(m: dict[str, Any]) -> None:
        m["finalizedAt"] = _now_iso()
        m["earlyExited"] = bool(early_exit)
        st = m.get("interview_state")
        if isinstance(st, dict):
            st.pop("turn_evaluations", None)

    _update_meta(session_id, _mut)
    store.update_interview_session(
        session_id,
        status="completed",
        plan_summary=plan_for_db,
        current_question=None,
        overall_score=overall_score,
        turns=merged_turns,
        reflection=reflection_dict,
    )

    conv_id = conversation_session_id or row["conversation_session_id"]
    out = build_session_payload(session_id)
    if sync_conversation:
        from ..backend_api import _sync_interview_result_to_conversation

        _clear_conversation_binding(conv_id)
        _sync_interview_result_to_conversation(conv_id, session_id, out, out["turns"])
    return out


def _clear_conversation_binding(conversation_session_id: int | None) -> None:
    if not conversation_session_id:
        return
    try:
        from ..api.interview_sync import patch_conversation_active_interview

        patch_conversation_active_interview(conversation_session_id, None)
    except Exception as exc:
        logger.warning("interview.clear_binding_failed error=%s", exc)


def early_exit_session(
    session_id: int,
    conversation_session_id: int | None = None,
    *,
    sync_conversation: bool = True,
) -> dict[str, Any]:
    store = get_backend_store()
    row = store.get_interview_session(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    if row["status"] != "in_progress":
        raise HTTPException(status_code=400, detail="Interview not in progress")

    conv_id = conversation_session_id or row["conversation_session_id"]
    raw_turns = store.get_interview_turns(session_id)
    if _candidate_count(raw_turns) == 0:
        store.mark_interview_session_abandoned(session_id)
        _clear_conversation_binding(conv_id)
        out = build_session_payload(session_id)
        out["warnings"] = ["没有可复盘的实质作答，面试已提前结束。"]
        return out

    return finalize_interview_session(
        session_id,
        early_exit=True,
        conversation_session_id=conv_id,
        sync_conversation=sync_conversation,
    )


def _coerce_ms(value: Any) -> int | None:
    try:
        if value is not None and int(value) >= 0:
            return int(value)
    except (TypeError, ValueError):
        pass
    return None


def _parse_dt_ms(raw: Any) -> float | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() * 1000
    except ValueError:
        return None


def build_interview_report(row: Any, turns: list[dict[str, Any]], reflection: dict[str, Any] | None, meta: dict[str, Any]) -> dict[str, Any]:
    istate = meta.get("interview_state") or {}
    q_ctx_map = istate.get("question_context_map") or {}
    groups = _group_turns(turns)
    items: list[dict[str, Any]] = []
    for idx, g in enumerate(groups):
        fb = g.get("fb") or {}
        ev = fb.get("evaluation") or {}
        q_text = g["q"]
        comp = (q_ctx_map.get(q_text) or {}).get("competency") or "综合表现"
        items.append(
            {
                "round": idx + 1,
                "question": q_text,
                "answer": g["a"],
                "score": fb.get("score"),
                "feedback": fb.get("content") or "",
                "durationMs": _coerce_ms(g.get("duration_ms")),
                "covered": ev.get("covered"),
                "missingPoints": list(ev.get("missingPoints") or []),
                "evidenceSummary": ev.get("evidenceSummary"),
                "nextProbe": ev.get("nextProbe"),
                "competency": str(comp),
            }
        )

    scored_items = [it for it in items if isinstance(it.get("score"), (int, float))]
    scores = [int(it["score"]) for it in scored_items]
    dims: list[dict[str, Any]] = []
    for it in items:
        name = it["competency"]
        existing = next((d for d in dims if d["name"] == name), None)
        if existing is None:
            dims.append({"name": name, "scores": [it["score"]] if it["score"] is not None else []})
        elif it["score"] is not None:
            existing["scores"].append(it["score"])
    dimensions = [
        {"name": d["name"], "score": round(sum(d["scores"]) / len(d["scores"])), "count": len(d["scores"])}
        for d in dims[:8]
        if d["scores"]
    ]

    durations = [int(it["durationMs"]) for it in items if it.get("durationMs") is not None]
    total_duration_ms = sum(durations) if durations else None
    if total_duration_ms is None:
        start_ms = _parse_dt_ms(meta.get("startedAt") or row["created_at"])
        end_ms = _parse_dt_ms(meta.get("finalizedAt") or row["updated_at"])
        if start_ms is not None and end_ms is not None and end_ms >= start_ms:
            total_duration_ms = int(end_ms - start_ms)

    overall = row["overall_score"]
    if overall is None and scores:
        overall = round(sum(scores) / len(scores))

    return {
        "overallScore": overall,
        "answeredCount": len(groups),
        "targetRounds": _target_rounds(row, meta),
        "avgScore": round(sum(scores) / len(scores)) if scores else None,
        "maxScore": max(scores) if scores else None,
        "minScore": min(scores) if scores else None,
        "totalDurationMs": total_duration_ms,
        "avgAnswerDurationMs": round(sum(durations) / len(durations)) if durations else None,
        "earlyExited": bool(meta.get("earlyExited")),
        "dimensions": dimensions,
        "scoreTrend": [
            {"round": it["round"], "score": it["score"], "durationMs": it["durationMs"]}
            for it in scored_items
        ],
        "items": items,
    }


def build_session_payload(session_id: int) -> dict[str, Any]:
    store = get_backend_store()
    row = store.get_interview_session(session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Interview session not found")
    reflection = json.loads(row["reflection_json"]) if row["reflection_json"] else None
    tags = json.loads(row["tags_json"]) if row["tags_json"] else []
    meta = _parse_json_obj(row["metadata_json"])
    raw_turns = store.get_interview_turns(session_id)
    api_turns = [_clean_turn_for_api(t) for t in raw_turns]
    report = build_interview_report(row, raw_turns, reflection, meta) if row["status"] == "completed" else None
    return {
        "sessionId": session_id,
        "candidateId": row["candidate_profile_id"],
        "resumeAssetId": row["resume_asset_id"],
        "conversationSessionId": row["conversation_session_id"],
        "targetJobId": row["job_posting_id"],
        "title": row["title"],
        "status": row["status"],
        "planSummary": row["plan_summary"] or "",
        "nextQuestion": row["current_question"] if row["status"] == "in_progress" else None,
        "overallScore": row["overall_score"] if row["status"] != "in_progress" else None,
        "turns": api_turns,
        "reflection": reflection,
        "tags": tags,
        "metadata": meta,
        "executionPlan": meta.get("interview_state", {}).get("execution_plan"),
        "currentPlanStep": None,
        "planSpec": meta.get("interview_state", {}).get("plan_spec"),
        "report": report,
        "archivedAt": row["archived_at"],
        "deletedAt": row["deleted_at"],
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "trace": [],
        "warnings": [],
    }
