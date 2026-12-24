from __future__ import annotations

import re
from typing import Any

from .control import parse_json_object


_LIST_PATHS = frozenset({
    "basicInfo.education",
    "careerGoals.targetRoles",
    "careerGoals.targetCompanies",
    "careerGoals.preferredCities",
    "careerGoals.preferredIndustries",
    "skills",
    "strengths",
    "weaknesses",
    "resumeIssues",
})

_SCALAR_PATHS = frozenset({
    "basicInfo.name",
    "memorySummary",
})

_SUPPORTED_PATHS = _LIST_PATHS | _SCALAR_PATHS


def message_requests_profile_update(message: str) -> bool:
    text = str(message or "").strip()
    if not text:
        return False
    lowered = text.lower()
    profile_markers = (
        "画像",
        "用户画像",
        "长期画像",
        "个人档案",
        "长期记忆",
        "记住",
        "记录下来",
        "保存到档案",
        "加入记忆",
        "加入长期记忆",
    )
    update_markers = (
        "更新",
        "改成",
        "设置",
        "设为",
        "记住",
        "记录",
        "保存",
        "加入",
        "写入",
    )
    return any(marker in lowered for marker in profile_markers) and any(
        marker in lowered for marker in update_markers
    )


def infer_profile_update_arguments(
    message: str,
    *,
    session_id: int | None = None,
    engine: Any | None = None,
    context_summary: str = "",
    recent_messages: list[dict[str, Any]] | None = None,
    working_memory: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    text = str(message or "").strip()
    if not text:
        return None

    evidence = [text[:240]]
    common: dict[str, Any] = {
        "operation": "merge",
        "reason": "用户明确要求更新长期画像。",
        "evidence": evidence,
        "confidence": 0.9,
    }
    if session_id is not None:
        common["session_id"] = session_id

    contextual_company = _contextual_target_company(
        working_memory=working_memory,
        recent_messages=recent_messages,
    )
    if contextual_company and (
        _is_generic_profile_update_request(text)
        or _message_mentions_company_update(text)
        or _message_refers_to_prior_job_company(text)
    ):
        return {
            **common,
            "path": "careerGoals.targetCompanies",
            "new_value": [contextual_company],
            "reason": "Update the current context company into long-term profile.",
            "confidence": 0.86,
        }

    llm_args = _infer_profile_update_arguments_with_llm(
        text,
        common=common,
        engine=engine,
        context_summary=context_summary,
        recent_messages=recent_messages,
        working_memory=working_memory,
    )
    if llm_args is not None:
        return llm_args

    if _is_generic_profile_update_request(text):
        if contextual_company and _generic_update_prefers_company(text, working_memory):
            return {
                **common,
                "path": "careerGoals.targetCompanies",
                "new_value": [contextual_company],
                "reason": "Update the current context company into long-term profile.",
                "confidence": 0.84,
            }
        contextual_role = _contextual_target_role(
            working_memory=working_memory,
            recent_messages=recent_messages,
        )
        if contextual_role:
            return {
                **common,
                "path": "careerGoals.targetRoles",
                "new_value": [contextual_role],
                "reason": "用户要求把当前会话关注的岗位方向更新到长期画像。",
                "confidence": 0.82,
            }

    name = _extract_scalar_after_markers(text, ("姓名", "名字", "称呼"))
    if not name:
        name = _extract_name(text)
    if name:
        return {
            **common,
            "operation": "update",
            "path": "basicInfo.name",
            "new_value": name[:40],
        }

    education = _extract_list_after_markers(text, ("学历", "教育经历", "教育背景", "学校"))
    if education:
        return {
            **common,
            "operation": "update",
            "path": "basicInfo.education",
            "new_value": education[:6],
        }

    target_role = _extract_target_role(text)
    if target_role:
        return {
            **common,
            "path": "careerGoals.targetRoles",
            "new_value": [target_role],
        }

    companies = _extract_list_after_markers(text, ("目标公司", "意向公司", "偏好公司", "公司偏好", "想去的公司"))
    if not companies and _message_mentions_company_update(text):
        company = _contextual_target_company(
            working_memory=working_memory,
            recent_messages=recent_messages,
        )
        companies = [company] if company else []
    if companies:
        return {
            **common,
            "path": "careerGoals.targetCompanies",
            "new_value": companies[:12],
        }

    cities = _extract_list_after_markers(text, ("期望城市", "偏好城市", "目标城市", "城市偏好"))
    if not cities:
        city = _extract_city_from_work_location(text)
        cities = [city] if city else []
    if cities:
        return {
            **common,
            "path": "careerGoals.preferredCities",
            "new_value": cities,
        }

    industries = _extract_list_after_markers(text, ("目标行业", "意向行业", "偏好行业", "行业偏好"))
    if industries:
        return {
            **common,
            "path": "careerGoals.preferredIndustries",
            "new_value": industries[:12],
        }

    skills = _extract_skills(text)
    if skills:
        return {
            **common,
            "path": "skills",
            "new_value": skills,
        }

    strengths = _extract_list_after_markers(text, ("优势", "强项", "亮点", "擅长点"))
    if strengths:
        return {
            **common,
            "path": "strengths",
            "new_value": strengths[:12],
        }

    weaknesses = _extract_list_after_markers(text, ("弱点", "短板", "不足", "薄弱点"))
    if weaknesses:
        return {
            **common,
            "path": "weaknesses",
            "new_value": weaknesses[:12],
        }

    resume_issues = _extract_list_after_markers(text, ("简历问题", "简历短板", "简历不足", "简历待优化"))
    if resume_issues:
        return {
            **common,
            "path": "resumeIssues",
            "new_value": resume_issues[:12],
        }

    summary = _extract_memory_summary(text)
    if summary:
        return {
            **common,
            "operation": "update",
            "path": "memorySummary",
            "new_value": summary,
        }

    if _should_fallback_to_memory_summary(text):
        fallback_summary = _extract_profile_payload(text)
        if fallback_summary:
            return {
                **common,
                "operation": "update",
                "path": "memorySummary",
                "new_value": fallback_summary,
                "confidence": 0.75,
            }

    return None


def _infer_profile_update_arguments_with_llm(
    text: str,
    *,
    common: dict[str, Any],
    engine: Any | None,
    context_summary: str = "",
    recent_messages: list[dict[str, Any]] | None = None,
    working_memory: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if engine is None or getattr(engine, "mode", None) != "llm":
        return None
    recent_lines: list[str] = []
    for item in (recent_messages or [])[-8:]:
        role = str(item.get("role") or "").strip()
        content = str(item.get("content") or "").strip()
        if role and content:
            recent_lines.append(f"{role}: {content[:300]}")
    prompt = (
        "请把用户的画像更新请求转换成一个待确认的结构化更新。\n"
        "只输出 JSON object，不要输出解释。\n"
        "字段：supported(boolean), operation('merge'|'update'), path, new_value, confidence(0-1), reason。\n"
        "可用 path：\n"
        "- basicInfo.name：姓名/称呼，字符串\n"
        "- basicInfo.education：学历、学校、教育经历，字符串数组\n"
        "- careerGoals.targetRoles：目标岗位、岗位画像、求职方向、想找的岗位，字符串数组\n"
        "- careerGoals.targetCompanies：目标公司、意向公司、偏好公司，字符串数组\n"
        "- careerGoals.preferredCities：期望城市、工作城市，字符串数组\n"
        "- careerGoals.preferredIndustries：目标行业、意向行业，字符串数组\n"
        "- skills：技能、技术栈、会/熟悉/掌握的能力，字符串数组\n"
        "- strengths：优势、强项、亮点，字符串数组\n"
        "- weaknesses：弱点、短板、不足，字符串数组\n"
        "- resumeIssues：简历问题、简历短板，字符串数组\n"
        "- memorySummary：只有无法归入以上字段的稳定个人事实才使用，字符串\n"
        "要求：\n"
        "1. 用户说“岗位画像/岗位方向”时优先映射到 careerGoals.targetRoles。\n"
        "2. 不要把可以结构化的岗位、技能、城市、公司、行业默认塞进 memorySummary。\n"
        "3. 如果当前消息只说“更新画像”，必须结合最近对话和 working_memory 判断用户想保存的上一条稳定信息。\n"
        "4. 只有最近上下文仍不能确定要保存什么时，supported=false。\n"
        "上下文摘要：\n"
        f"{context_summary[:1200] or '(none)'}\n\n"
        "Working memory JSON-like：\n"
        f"{working_memory or {}}\n\n"
        "最近对话：\n"
        f"{chr(10).join(recent_lines) or '(none)'}\n\n"
        "当前用户消息：\n"
        f"{text}"
    )
    raw = engine.render(
        system_message="You classify user profile update requests into a strict JSON schema.",
        human_message=prompt,
        fallback=lambda: "",
    )
    parsed = parse_json_object(raw)
    if not isinstance(parsed, dict):
        return None
    if parsed.get("supported") is False:
        return None
    path = str(parsed.get("path") or "").strip()
    if path not in _SUPPORTED_PATHS:
        return None
    operation = str(parsed.get("operation") or "").strip()
    if operation not in {"merge", "update"}:
        operation = "update" if path in _SCALAR_PATHS else "merge"
    new_value = _normalize_new_value(path, parsed.get("new_value"))
    if new_value is None:
        return None
    try:
        confidence = float(parsed.get("confidence", common.get("confidence", 0.85)))
    except (TypeError, ValueError):
        confidence = float(common.get("confidence", 0.85))
    confidence = max(0.0, min(1.0, confidence))
    if confidence < 0.6:
        return None
    return {
        **common,
        "operation": operation,
        "path": path,
        "new_value": new_value,
        "reason": str(parsed.get("reason") or common.get("reason") or "用户明确要求更新长期画像。")[:160],
        "confidence": round(confidence, 2),
    }


def _normalize_new_value(path: str, raw_value: Any) -> Any:
    if path in _LIST_PATHS:
        if isinstance(raw_value, list):
            values = raw_value
        elif isinstance(raw_value, str):
            values = re.split(r"[、,，/]|和|以及", raw_value)
        else:
            return None
        cleaned = [_clean_value(str(value)) for value in values]
        cleaned = [value for value in cleaned if 1 <= len(value) <= 80]
        return cleaned[:12] if cleaned else None
    if path in _SCALAR_PATHS:
        if isinstance(raw_value, list):
            raw_value = "；".join(str(value) for value in raw_value if str(value).strip())
        value = _clean_value(str(raw_value or ""))
        if not value:
            return None
        return value[:180]
    return None


def _extract_target_role(text: str) -> str:
    patterns = (
        r"(?:目标岗位|求职目标|求职方向|目标职位|岗位目标|岗位画像|岗位方向|职业方向)\s*(?:是|为|设为|设置为|更新为|改成|:|：)\s*([^，。；;!\n]+)",
        r"(?:更新|设置|设为|改成)\s*(?:我的)?(?:岗位画像|岗位方向|职业方向)\s*(?:为|成|:|：)?\s*([^，。；;!\n]+)",
        r"(?:我想找|我想应聘|希望找|想找|准备找|打算找)\s*([^，。；;!\n]+?)(?:岗位|职位|工作)?(?:[，。；;!\n]|$)",
        r"(?:我想关注|想关注|关注)\s*([^，。；;!\n]+?)(?:岗位|职位|工作|方向)?(?:[，。；;!\n]|$)",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            role = _clean_value(match.group(1))
            role = re.sub(r"(?:岗位|职位|工作)$", "", role).strip()
            if role:
                return role[:60]
    return ""


def _extract_skills(text: str) -> list[str]:
    values = _extract_list_after_markers(text, ("擅长", "熟悉", "掌握", "会", "技能是", "技能"))
    return [v for v in values if 1 <= len(v) <= 40][:12]


def _extract_scalar_after_markers(text: str, markers: tuple[str, ...]) -> str:
    values = _extract_list_after_markers(text, markers)
    return values[0] if values else ""


def _extract_name(text: str) -> str:
    patterns = (
        r"(?:我叫|我是|本人叫|名字叫)\s*([^，。；;!\n]{1,40})",
        r"(?:记住|记录|保存)\s*(?:我叫|我的名字是|我的名字叫)\s*([^，。；;!\n]{1,40})",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            value = _clean_value(match.group(1))
            if value:
                return value
    return ""


def _extract_list_after_markers(text: str, markers: tuple[str, ...]) -> list[str]:
    for marker in markers:
        idx = text.find(marker)
        if idx < 0:
            continue
        raw = text[idx + len(marker):]
        raw = re.sub(r"^(?:是|为|有|包括|包含|设为|设置为|更新为|改成|:|：)\s*", "", raw).strip()
        raw = re.split(r"[。；;!\n]", raw, maxsplit=1)[0]
        items = [
            _clean_value(part)
            for part in re.split(r"[、,，/]|和|以及", raw)
        ]
        return [item for item in items if item]
    return []


def _extract_city_from_work_location(text: str) -> str:
    match = re.search(r"(?:想在|希望在|期望在)\s*([^，。；;!\n]{2,20}?)(?:工作|发展|求职|就业)", text)
    return _clean_value(match.group(1)) if match else ""


def _extract_memory_summary(text: str) -> str:
    patterns = (
        r"(?:加入长期记忆|加入记忆|记住|记录下来|保存到档案|写入画像)\s*(?:[:：])?\s*(.+)$",
        r"(?:更新长期记忆|更新长期画像)\s*(?:[:：])\s*(.+)$",
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            value = _clean_value(match.group(1))
            if value and len(value) <= 180:
                return value
    return ""


def _should_fallback_to_memory_summary(text: str) -> bool:
    memory_markers = ("长期记忆", "加入记忆", "加入长期记忆", "记住", "记录下来", "保存到档案")
    return any(marker in text for marker in memory_markers)


def _is_generic_profile_update_request(text: str) -> bool:
    value = str(text or "").strip()
    value = re.sub(r"^(?:请|帮我|麻烦)?\s*", "", value)
    value = re.sub(r"^(?:把|将)?\s*(?:我的)?(?:用户画像|长期画像|画像|个人档案)\s*", "", value)
    value = re.sub(r"^(?:更新|保存|写入|记录|加入|同步|刷新)\s*", "", value)
    value = re.sub(r"(?:到|进|至)?\s*(?:我的)?(?:用户画像|长期画像|画像|个人档案)\s*$", "", value)
    value = value.strip(" ：:，,。；;!！")
    return value == ""


def _contextual_target_role(
    *,
    working_memory: dict[str, Any] | None,
    recent_messages: list[dict[str, Any]] | None,
) -> str:
    wm = working_memory or {}
    role = str(wm.get("targetRole") or wm.get("sessionTargetRole") or "").strip()
    if role:
        return role[:60]
    for item in reversed(recent_messages or []):
        if item.get("role") != "user":
            continue
        content = str(item.get("content") or "").strip()
        if not content or _is_generic_profile_update_request(content):
            continue
        role = _extract_target_role(content)
        if role:
            return role[:60]
    return ""


def _contextual_target_company(
    *,
    working_memory: dict[str, Any] | None,
    recent_messages: list[dict[str, Any]] | None,
) -> str:
    wm = working_memory or {}
    top_job = wm.get("topMatchedJob") if isinstance(wm.get("topMatchedJob"), dict) else {}
    active_ref = wm.get("activeJobRef") if isinstance(wm.get("activeJobRef"), dict) else {}
    company = str(
        wm.get("activeCompany")
        or (top_job or {}).get("company")
        or (active_ref or {}).get("company")
        or ""
    ).strip()
    if company:
        return company[:80]
    last_result = wm.get("lastStageResult") if isinstance(wm.get("lastStageResult"), dict) else {}
    last_top = last_result.get("topMatchedJob") if isinstance(last_result.get("topMatchedJob"), dict) else {}
    company = str((last_result or {}).get("company") or (last_top or {}).get("company") or "").strip()
    if company:
        return company[:80]
    stage_results = wm.get("stageResults")
    if isinstance(stage_results, list):
        for item in reversed(stage_results):
            if not isinstance(item, dict):
                continue
            top = item.get("topMatchedJob") if isinstance(item.get("topMatchedJob"), dict) else {}
            company = str(item.get("company") or (top or {}).get("company") or "").strip()
            if company:
                return company[:80]
    for item in reversed(recent_messages or []):
        content = str(item.get("content") or "").strip()
        if not content:
            continue
        companies = _extract_list_after_markers(content, ("目标公司", "意向公司", "偏好公司", "公司偏好"))
        if companies:
            return companies[0][:80]
    return ""


def _message_mentions_company_update(text: str) -> bool:
    value = str(text or "")
    return any(marker in value for marker in ("公司", "该公司", "这家公司", "这个公司", "目标企业", "意向企业"))


def _message_refers_to_prior_job_company(text: str) -> bool:
    value = str(text or "").lower()
    markers = (
        "top company",
        "first company",
        "matched company",
        "top matched",
        "排名第一",
        "第一名",
        "首个",
        "匹配结果",
        "匹配岗位",
        "该岗位",
        "这个岗位",
        "刚才",
        "上一步",
    )
    return any(marker in value for marker in markers)


def _generic_update_prefers_company(text: str, working_memory: dict[str, Any] | None) -> bool:
    if _message_mentions_company_update(text):
        return True
    wm = working_memory or {}
    last = wm.get("lastStageResult") if isinstance(wm.get("lastStageResult"), dict) else {}
    return bool(wm.get("activeCompany") or (last or {}).get("company"))


def _extract_profile_payload(text: str) -> str:
    value = str(text or "").strip()
    value = re.sub(
        r"^(?:请|帮我|麻烦)?\s*(?:把|将)?\s*(?:这条信息|这段信息|以下信息)?\s*"
        r"(?:更新到|更新进|更新|写入|加入|保存到|记录到|放到)?\s*"
        r"(?:我的)?(?:用户画像|长期画像|画像|个人档案|长期记忆|记忆)\s*(?:中|里)?\s*[:：,，]?\s*",
        "",
        value,
    ).strip()
    value = re.sub(
        r"^(?:请|帮我|麻烦)?\s*(?:记住|记录下来|保存下来|加入记忆|加入长期记忆)\s*[:：,，]?\s*",
        "",
        value,
    ).strip()
    value = _clean_value(value)
    if not value or value == text:
        return ""
    if len(value) > 180:
        return ""
    return value


def _clean_value(value: str) -> str:
    value = str(value or "").strip()
    value = re.sub(r"^(?:我|我的|本人|自己)\s*", "", value)
    value = value.strip(" ：:，,。；;!！")
    return value.strip()
