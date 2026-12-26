from __future__ import annotations

import json
from typing import Any

from ..agent.control import parse_json_object
from ..backend_store import get_backend_store
from ..config import get_settings
from ..llm import NarrativeEngine, render_result
from ..models import InterviewRequest
from ..workflows.interview.agent import InterviewAgent
from ..workflows.interview.questioning import (
    extract_single_question,
    opening_similar_to_any,
)
from .interview_state import _parse_json_obj, _target_role, _update_meta, logger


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
        p
        for p in _str_list("projects", 5)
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
    sys_parts.append(
        'competency_id 按本题提问的技术/方向考点本质选（例如问对账机制属于问题排查或技术决策，不要只因答案提到商家/运营就选团队协作）。只输出严格 JSON，不要 markdown：{"question":"问题全文","competency_id":"能力点id"}'
    )

    ref_block = ""
    if ref_concepts:
        ref_block = (
            "【领域知识参考考点】（仅供你判断专业深度与相关知识点，严禁照抄或改成原句，必须结合候选人回答重新组织）：\n"
            + "\n".join(f" - {c}" for c in ref_concepts[:4])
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


def _personalized_fallback_question(
    latest_answer: str, resume_profile: dict[str, Any], comp_name: str
) -> str:
    import re as _re

    tech_candidates = _re.findall(r"[A-Za-z][A-Za-z0-9+#.-]{2,18}", latest_answer or "")
    stop = {"the", "and", "for", "with", "this", "that", "our", "use", "used"}
    techs = []
    for w in tech_candidates:
        if w.lower() not in stop and w not in techs:
            techs.append(w)
    zh_techs = [
        k
        for k in (
            "缓存",
            "索引",
            "线程池",
            "锁",
            "事务",
            "幂等",
            "消息队列",
            "数据库",
            "超时",
            "重试",
            "分布式",
            "权限",
            "登录",
        )
        if k in (latest_answer or "")
    ]
    anchor = techs[0] if techs else (zh_techs[0] if zh_techs else "")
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
    prompt_profile = (
        plan_spec.get("prompt_profile") if isinstance(plan_spec.get("prompt_profile"), dict) else {}
    )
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
    focus = list(prompt_profile.get("focus_instructions") or []) or [
        str(x) for x in (istate.get("focus_instructions") or [])
    ]
    resume_text = row["resume_text"]
    resume_block_text = _resume_block(istate.get("resume_profile") or {}, resume_text)
    meta_tmp = _parse_json_obj(row["metadata_json"])
    focus_items = focus or []
    avoid_items = [str(x).strip() for x in (prompt_profile.get("avoid_instructions") or []) if str(x).strip()]
    recent_qa = _recent_qa_text(turns, limit=4)

    llm_engine = engine
    if llm_engine is None:
        settings = get_settings()
        llm_engine = NarrativeEngine(
            timeout_override=min(float(settings.llm_timeout_seconds or 12.0), 12.0), retries_override=0
        )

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
        chosen_q = _personalized_fallback_question(
            latest_answer, istate.get("resume_profile") or {}, comp_name
        )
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
