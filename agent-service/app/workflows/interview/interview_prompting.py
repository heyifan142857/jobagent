from __future__ import annotations

from .state import InterviewSessionState

_QUESTION_STYLE_GUIDANCE: dict[str, str] = {
    "mixed": "采用项目与技术混合追问，优先要求候选人给出具体经历、技术细节和结果证据。",
    "project": "采用项目深挖方式，围绕背景、个人职责、方案取舍、排障过程、指标结果连续追问。",
    "theory": "采用技术基础方式，围绕概念、原理、边界条件、典型应用和方案对比追问，避免只考背诵。",
    "behavioral": "采用行为面试方式，严格按 STAR 证据链追问情境、任务、行动、结果和复盘。",
    "scenario": "采用场景/系统设计方式，围绕需求澄清、约束假设、方案设计、权衡、扩展和故障处理追问。",
    "custom": "采用用户自定义面试方式，以自定义能力点和自定义指令为最高优先级，问题必须映射到当前自定义目标。",
}


def _style_guidance(state: InterviewSessionState) -> str:
    profile = state.plan_spec.prompt_profile
    style = getattr(profile, "question_style", None) or "mixed"
    base = _QUESTION_STYLE_GUIDANCE.get(style, _QUESTION_STYLE_GUIDANCE["mixed"])
    from .interview_plan import get_strategy

    strategy = get_strategy(state.plan_spec.interview_type)
    type_extra = strategy.prompting_extra
    return f"{base}{type_extra}"


def _step_strategy_block(state: InterviewSessionState) -> str:
    from .execution_plan import current_plan_step

    step = current_plan_step(state)
    if step is None or not step.metadata:
        return ""
    mt = step.metadata
    lines: list[str] = []
    if mt.get("interviewType"):
        lines.append(f"面试类型：{mt['interviewType']}")
    if mt.get("typePhase"):
        lines.append(f"当前阶段：{mt['typePhase']}")
    if mt.get("questionConstraints"):
        lines.append(f"问题约束：{'；'.join(mt['questionConstraints'])}")
    if mt.get("forbidden"):
        lines.append(f"禁止方向：{'；'.join(mt['forbidden'])}")
    if mt.get("scoringFocus"):
        lines.append(f"评分侧重：{'；'.join(mt['scoringFocus'])}")
    return "\n".join(lines)


_DEFAULT_FOLLOW_UP_SYSTEM = (
    "你是一名中文技术面试官，正在现场追问。只输出你要问的「那一个」完整追问句。"
    "**追问必须锚定候选人上一轮回答**：优先沿用对方提到的名词、项目、技术点、结论或数字往下钻；"
    "不要把题库参考当成脚本念，只有在回答信息不足、追问无从挂钩时，才把「递进追问参考」当作话题方向改写为一句追问。"
    "禁止：复述候选人刚才的回答、禁止「您在模拟面试中」「接下来我会根据您的回答」等任何旁白或过渡语。"
    "禁止提及「模拟」「系统」「下一轮」；就像真实会议室里直接开口问。"
    "禁止：岗位匹配结果、学习路线、RAG/向量检索辅导、换技术栈、内存优化建议、「是否准备好下一题」等**非本题提问**内容。"
    "禁止输出多段说教或多句并列；**只输出一道面试题**。"
    "若回答偏简略，可把参考中的「若回答偏简略」提示改写成一句追问；若回答已较具体，则追问应指向对方仍没说清的环节（权衡、取舍、异常、指标等）。"
)

_DEFAULT_OPENING_SYSTEM = (
    "你是一名中文技术面试官，正在现场口头提问。请只输出你要说的「那一个」完整问题。"
    "**第一问必须优先结合下方「简历锚点」**：从对方的技能、项目、实习/工作、教育背景中择一具体切入（可点到项目名或技术栈以体现针对性）；"
    "面经与题库仅作常见考法与语气参考，**禁止**生成与简历明显无关的泛泛问题。"
    "禁止大段背诵简历；禁止自我介绍你是谁；禁止「在模拟面试中」「接下来我会」等旁白或教学口吻。"
    "允许：一句简短寒暄后立即接问题（可选），但总输出不得超过两句且必须以问句结尾。"
)


class InterviewPromptComposer:
    """Builds LLM prompts by combining profile instructions with dynamic interview data."""

    @staticmethod
    def compose_follow_up_system(state: InterviewSessionState) -> str:
        profile = state.plan_spec.prompt_profile
        if profile is None:
            return _DEFAULT_FOLLOW_UP_SYSTEM + "\n" + _style_guidance(state)
        tone = profile.tone or "专业"
        focus_lines = profile.focus_instructions or []
        avoid_lines = profile.avoid_instructions or []
        custom = profile.custom_instructions or ""

        step_strategy_info = _step_strategy_block(state)
        parts: list[str] = [
            f"你是一名中文技术面试官，语调{tone}。只输出你要问的「那一个」完整追问句。",
            f"本场提问策略：{_style_guidance(state)}",
            "当前计划步目标是最高优先级约束；题库、简历和上一轮回答只能作为素材，不能让问题偏离当前计划步。",
        ]

        if step_strategy_info:
            parts.append(step_strategy_info)

        if focus_lines:
            parts.append("追问要求：")
            parts.extend(f" - {line}" for line in focus_lines)

        base_avoid = [
            "禁止：复述候选人刚才的回答、禁止「您在模拟面试中」「接下来我会根据您的回答」等任何旁白或过渡语。",
            "禁止提及「模拟」「系统」「下一轮」；就像真实会议室里直接开口问。",
            "禁止：岗位匹配结果、学习路线、RAG/向量检索辅导、换技术栈、内存优化建议等非本题提问内容。",
            "禁止输出多段说教或多句并列；**只输出一道面试题**。",
        ]
        parts.extend(base_avoid)
        if avoid_lines:
            parts.append("额外禁止：")
            parts.extend(f" - {line}" for line in avoid_lines)

        if focus_lines:
            parts.append(
                "若回答偏简略，可把参考提示改写成一句追问；若回答已较具体，则追问应指向对方仍没说清的环节（权衡、取舍、异常、指标等）。"
            )

        if custom:
            parts.append(f"用户自定义要求（高优先级）：{custom}")

        return "\n".join(parts)

    @staticmethod
    def compose_follow_up_human(
        *,
        target_role: str,
        answer: str,
        conversational_context: str,
        resume_hint: str,
        follow_bank: str,
        knowledge_digest: str = "",
        forbid_block: str = "",
        current_competency_name: str | None = None,
        current_rubric: list[str] | None = None,
        current_probe_hints: list[str] | None = None,
        coverage_summary: str | None = None,
        plan_context_block: str = "",
    ) -> str:
        blocks: list[str] = []
        if plan_context_block:
            blocks.append(f"【当前计划步】\n{plan_context_block.strip()}")
        if current_competency_name:
            lines: list[str] = [f"【当前考察能力点】{current_competency_name}"]
            if current_rubric:
                lines.append(f"  评分标准：{'；'.join(current_rubric)}")
            if current_probe_hints:
                lines.append(f"  追问提示：{'；'.join(current_probe_hints)}")
            blocks.append("\n".join(lines))
        competency_block = ("\n\n".join(blocks) + "\n\n") if blocks else ""
        if coverage_summary:
            competency_block += f"【能力覆盖情况】{coverage_summary}\n\n"

        return (
            f"{competency_block}"
            f"目标岗位：{target_role}\n"
            f"候选人上一轮回答（追问必须与此挂钩，勿无视）：\n{answer[:600]}\n\n"
            f"近期对话：\n{conversational_context}"
            f"{resume_hint}\n"
            f"递进追问参考（仅在上述回答难以深挖时作备选话题；能挂钩时必须优先挂钩回答）：\n{follow_bank or '（无）'}\n"
            f"知识库考察素材（只用于你设计追问，禁止讲解或泄露参考答案）：\n{knowledge_digest or '（无）'}\n"
            "请生成下一个追问：必须同时贴合「当前计划步」和候选人上一轮回答，只输出问句本身。"
            f"{forbid_block}"
        )

    @staticmethod
    def compose_opening_system(state: InterviewSessionState, plan_step=None) -> str:
        profile = state.plan_spec.prompt_profile
        plan_block = ""
        step_strategy_info = _step_strategy_block(state)
        if plan_step is not None:
            plan_block = (
                f"【本场面试计划第一步】目标：{plan_step.objective}。"
                "第一题必须围绕该目标直接展开提问。简历锚点和题库信息只能作为素材，禁止偏离该目标。"
                "不要泛泛自我介绍；必须将问题聚焦在上述目标范围内。"
            )
            if step_strategy_info:
                plan_block += f"\n{step_strategy_info}"

        if profile is None:
            default = _DEFAULT_OPENING_SYSTEM
            if plan_block:
                return default + "\n\n" + _style_guidance(state) + "\n" + plan_block
            return default

        tone = profile.tone or "专业友善"
        focus_lines = profile.focus_instructions or []
        custom = profile.custom_instructions or ""

        parts: list[str] = [
            f"你是一名中文技术面试官，语调{tone}，正在现场口头提问。请只输出你要说的「那一个」完整问题。",
            f"本场提问策略：{_style_guidance(state)}",
        ]

        if step_strategy_info and not plan_block:
            parts.append(step_strategy_info)

        if plan_block:
            parts.append(plan_block)
        elif focus_lines:
            parts.append("第一问要求：")
            parts.extend(f" - {line}" for line in focus_lines)
        else:
            parts.append(
                "**第一问必须优先结合下方「简历锚点」**：从对方的技能、项目、实习/工作、教育背景中择一具体切入。"
            )

        parts.append(
            "面经与题库仅作常见考法与语气参考，**禁止**生成与简历明显无关的泛泛问题。"
        )
        parts.append(
            "禁止大段背诵简历；禁止自我介绍你是谁；禁止「在模拟面试中」「接下来我会」等旁白或教学口吻。"
        )
        parts.append(
            "允许：一句简短寒暄后立即接问题（可选），但总输出不得超过两句且必须以问句结尾。"
        )
        parts.append(
            "第一问只聚焦一个核心切入点，STAR 要素不要一次全问出来（背景、行动、结果留到后续追问），最多一个问号，主体问题不超过 80 字。"
        )

        if custom:
            parts.append(f"用户自定义要求（高优先级）：{custom}")

        return "\n".join(parts)

    @staticmethod
    def compose_opening_human(
        *,
        target_role: str,
        company_name: str,
        anchor_lines: list[str],
        experience_digest: str,
        bank_questions_excerpt: str,
        follow_digest: str,
        knowledge_digest: str = "",
        avoid_block: str = "",
    ) -> str:
        anchor_text = "\n".join(anchor_lines)
        return (
            f"目标公司：{company_name or '未指定'}\n"
            f"目标岗位：{target_role}\n\n"
            "【简历锚点（第一问必须挂钩此处，勿无视）】\n"
            f"{anchor_text}\n\n"
            "【岗位与业界参考（语气与常见方向；不得优先于简历锚点）】\n"
            f"参考面经摘录（mock）：\n{experience_digest or '（无）'}\n"
            f"题库问题示例（勿逐字照抄）：{bank_questions_excerpt or '（无）'}\n"
            f"题库递进追问参考（后续轮次可沿此深入，开场勿一次问完）：\n{follow_digest or '（无）'}\n\n"
            "【知识库考察素材（只作为出题依据，禁止向候选人讲解或暴露答案）】\n"
            f"{knowledge_digest or '（无）'}\n\n"
            f"{avoid_block}"
            "请生成第一个面试问题。"
        )

    @staticmethod
    def compose_scoring_system(state: InterviewSessionState) -> str:
        profile = state.plan_spec.prompt_profile
        scoring_hints = ""
        if profile and profile.scoring_instructions:
            scoring_hints = "\n".join(f" - {line}" for line in profile.scoring_instructions)
        else:
            scoring_hints = " - 关注回答完整性、量化表达和技术深度"

        type_scoring_lines: list[str] = []
        step_strategy_info = _step_strategy_block(state)
        if step_strategy_info:
            type_scoring_lines.append(step_strategy_info)
        covered_criteria = ""
        from .execution_plan import current_plan_step

        step = current_plan_step(state)
        if step and step.metadata.get("coveredCriteria"):
            covered_criteria = f"\ncovered 判断标准：{step.metadata['coveredCriteria']}（若回答满足此标准，covered 必须为 true）"
        type_extra = "\n".join(type_scoring_lines) if type_scoring_lines else ""
        if type_extra:
            type_extra += "\n"
        return (
            "你是一名资深中文现场面试官，刚听完候选人回答，要做简短口头点评（不是写报告）。\n"
            "输出严格 JSON，不要 markdown，不要额外解释。Schema:\n"
            '{"score":75,"feedback":"只用第二人称你，2-3个短句","covered":false,'
            '"missing_points":["缺失点"],"evidence_summary":"已观察到的证据","next_probe":"下一问最该追问什么"}\n'
            f"{type_extra}"
            f"covered 表示当前计划步是否已有足够证据；missing_points 最多 3 条；next_probe 要能直接指导下一问。{covered_criteria}\n"
            "score 必须是 0-100 的整数（90 以上优秀、75-89 良好、60-74 基本达标、40-59 明显不足、40 以下严重偏离），禁止用 0-10 或 1-5 量表。\n"
            "禁止：第三人称「您」「求职者」「候选人」；禁止「在模拟面试中」「刚才你介绍了」等整场复述或旁白；\n"
            "禁止复述简历或回答全文，只点评亮点与可改进点。\n"
            "进行中面试**禁止**：岗位匹配、推荐课程、学习路线、换技术栈、RAG/向量检索/大模型工程化等**知识辅导**；\n"
            "禁止复述或引用求职助手对话里与**本题回答无关**的背景做长篇引申；\n"
            "禁止「是否准备好下一题」「请回答下一题」等**流程元话语**（下一题由系统单独展示）。\n"
            f"评分侧重：\n{scoring_hints}\n"
            "除 JSON 外不要输出任何内容。"
        )

    @staticmethod
    def compose_scoring_human(
        *,
        target_role: str,
        answer: str,
        resume_hint: str,
        state: InterviewSessionState | None = None,
    ) -> str:
        plan_block = ""
        if state is not None and state.execution_plan is not None:
            from .execution_plan import current_plan_step

            step = current_plan_step(state)
            if step is not None:
                comp = next((c for c in state.plan_spec.competencies if c.id == step.competency_id), None)
                plan_block = (
                    f"当前计划步：第 {step.index + 1}/{state.execution_plan.target_rounds} 步\n"
                    f"计划目标：{step.objective}\n"
                    f"能力点：{comp.name if comp else step.competency_id}\n"
                    f"评分标准：{'；'.join(comp.rubric) if comp and comp.rubric else '按当前计划目标判断证据是否充分'}\n\n"
                )
        return (
            f"{plan_block}"
            f"目标岗位：{target_role}\n"
            f"候选人回答：{answer}{resume_hint}\n"
            "请按当前计划步判断是否覆盖，输出 JSON。"
        )

    @staticmethod
    def compose_decision_system(state: InterviewSessionState) -> str:
        return (
            "You are an autonomous technical interviewer. "
            "Decide whether to ask one more focused follow-up or end with a final review. "
            "除非用户明确要求结束，或已经完成足够轮数并覆盖主要能力点，否则不要提前结束。"
            "若回答很弱、含糊或「不知道」，应继续追问或换一种方式引导。"
            "Return valid JSON and no markdown."
        )

    @staticmethod
    def compose_decision_human(
        *,
        target_role: str,
        answers_rounds: int,
        target_rounds: int,
        current_question: str,
        answer: str,
        recent_history: str,
    ) -> str:
        return (
            "Decide the next interview step. Return strict JSON only.\n"
            'Schema: {"decision":"follow_up|finish","reason":"short reason"}\n\n'
            f"Target role: {target_role}\n"
            f"Current question: {current_question or ''}\n"
            f"Candidate answer: {answer or ''}\n"
            f"Answered rounds: {answers_rounds}/{target_rounds}\n"
            f"Recent history:\n{recent_history}\n\n"
            "Prefer follow_up when useful assessment signal is still missing. "
            "Choose finish only when the latest answer already gives enough evidence for a final review "
            "or continuing would be repetitive."
        )

    @staticmethod
    def compose_tool_decision_system(state: InterviewSessionState) -> str:
        return (
            "You are an autonomous interview agent planner. "
            "Use tools only when external question-bank grounding is useful. "
            "Return valid JSON and no markdown."
        )

    @staticmethod
    def compose_tool_decision_human(
        *,
        phase: str,
        target_role: str,
        company_name: str,
        current_question: str,
        answer: str,
        answered_rounds: int,
        plan_rounds: int,
        recent_history: str,
        available_tools_json: str,
    ) -> str:
        return (
            "Decide whether the interview agent should call a tool before asking the next follow-up.\n"
            "Return strict JSON only. Schema:\n"
            '{"action":"use_tools|skip_tools","reason":"short reason","tool_calls":[{"name":"search_interview_questions|search_interview_knowledge","reason":"why","arguments":{"query":"...","topic":"...","stage":"question","limit":8,"top_k":3}}]}\n\n'
            f"Phase: {phase}\n"
            f"Target role: {target_role}\n"
            f"Company: {company_name or ''}\n"
            f"Current question: {current_question or ''}\n"
            f"Candidate answer: {answer or ''}\n"
            f"Answered rounds: {answered_rounds}/{plan_rounds}\n"
            f"Recent history:\n{recent_history}\n\n"
            f"Available tools:\n{available_tools_json}"
        )

    @staticmethod
    def compose_reflection_system(state: InterviewSessionState) -> str:
        profile = state.plan_spec.prompt_profile
        reflection_hints = ""
        if profile and profile.reflection_instructions:
            reflection_hints = "复盘侧重：\n" + "\n".join(f" - {line}" for line in profile.reflection_instructions) + "\n\n"
        return (
            "你是一名资深中文面试复盘专家。请根据面试问答记录，输出三部分内容：\n"
            "1. 薄弱点：根据证据判断，没有明确薄弱点则写「（无）」\n"
            "2. 建议：1-2 句具体的改进建议\n"
            "3. 下一步：1 句话描述下次面试应该重点练习什么\n\n"
            "**薄弱点写作规则：**\n"
            "- 只写明确影响面试评价的问题（概念错误、关键证据缺失、项目贡献不清、系统设计缺少约束/权衡、行为面试缺少行动或结果等）。\n"
            "- 「可进一步优化」「表达可更精炼」「可以补充更多细节」属于建议，不属于薄弱点，不要写成薄弱点。\n"
            "- 如果整体表现良好或没有明确证据，薄弱点写「（无）」。\n"
            "- 不要为了凑数量强行制造薄弱点。\n\n"
            "**薄弱点结构化要求：**\n"
            "- 每个薄弱点必须单独一行，以「- 」开头。\n"
            "- 每个薄弱点必须是完整、可沉淀到长期画像的能力项，不能是被逗号截断的短语。\n"
            "- 每个薄弱点长度建议 8-28 个中文字符，表达为能力缺口，例如「量化结果表达不足」「个人贡献表述不明确」「架构权衡表达不足」。\n"
            "- 每个薄弱点后用冒号补充一句证据或表现，证据应来自本次回答，避免泛泛而谈。\n"
            "- 最多输出 2 个薄弱点；证据不足时宁可输出「（无）」。\n"
            "- 不要使用「回答还可以更好」「需要继续提升」「表达略显不足」这类笼统表述。\n\n"
            f"{reflection_hints}"
            "**本阶段为面试已全部结束后的复盘**，可将与目标岗位相关的可补强知识点（如 RAG、向量检索、工程化等）写在「建议」或「下一步」中；"
            "进行中口头点评阶段不应出现的长篇学习路线请放在此处简要概括。\n"
            "请严格按以下格式输出，不要有其他内容：\n"
            "弱点：\n"
            "- xxx：本次回答中的具体证据\n"
            "- xxx：本次回答中的具体证据\n"
            "建议：xxx\n"
            "下一步：xxx"
        )

    @staticmethod
    def compose_reflection_human(
        *,
        target_role: str,
        qa_text: str,
        resume_hint: str,
    ) -> str:
        return (
            f"目标岗位：{target_role}\n"
            f"面试问答记录：\n{qa_text}{resume_hint}\n"
            "请进行复盘分析。"
        )
