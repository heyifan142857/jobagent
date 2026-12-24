from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class InterviewCompetencySpec:
    """What the interview should assess for a single competency area."""

    id: str
    name: str
    category: str
    description: str | None = None
    source: str = "default"
    weight: float = 1.0
    required: bool = False
    question_style: str = "mixed"
    rubric: list[str] = field(default_factory=list)
    probe_hints: list[str] = field(default_factory=list)


@dataclass
class InterviewCompetencyState:
    """Runtime tracking for one competency during the interview."""

    spec_id: str
    status: str = "uncovered"
    evidence: list[str] = field(default_factory=list)
    score: int | None = None
    attempts: int = 0
    last_question: str | None = None


@dataclass
class InterviewPromptProfile:
    """How this interview type should ask questions and evaluate answers."""

    id: str
    name: str
    source: str = "builtin"
    tone: str = "专业友善"
    question_style: str = "mixed"
    focus_instructions: list[str] = field(default_factory=list)
    avoid_instructions: list[str] = field(default_factory=list)
    scoring_instructions: list[str] = field(default_factory=list)
    reflection_instructions: list[str] = field(default_factory=list)
    custom_instructions: str | None = None


@dataclass
class InterviewPlanSpec:
    """The configuration for one interview session."""

    id: str
    title: str
    interview_type: str
    target_role: str | None = None
    target_rounds: int = 7
    competencies: list[InterviewCompetencySpec] = field(default_factory=list)
    prompt_profile: InterviewPromptProfile | None = None
    user_instructions: str | None = None
    source: str = "default"


@dataclass
class TypeStrategy:
    """Centralized strategy config for one interview type."""

    label: str
    step_flow: list[str] = field(default_factory=list)
    question_constraints: list[str] = field(default_factory=list)
    scoring_focus: list[str] = field(default_factory=list)
    follow_up_policy: list[str] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    covered_criteria: str = ""
    depth_objectives: list[str] = field(default_factory=list)
    competencies: list[InterviewCompetencySpec] = field(default_factory=list)
    prompt_profile: InterviewPromptProfile | None = None
    llm_plan_guidance: str = ""
    prompting_extra: str = ""
    heuristic_score_keywords: list[str] = field(default_factory=list)


def _cid(suffix: str) -> str:
    return suffix


# ── centralized interview type strategy table ──────────────────────────────

INTERVIEW_TYPE_STRATEGIES: dict[str, TypeStrategy] = {
    "simple": TypeStrategy(
        label="通用面试",
        step_flow=["技术基础考察", "项目经验深挖", "综合评估"],
        question_constraints=["直接提问，避免铺垫"],
        scoring_focus=["回答完整性", "核心要点覆盖度", "逻辑清晰度"],
        follow_up_policy=["追问回答中暴露的薄弱点", "尝试从另一个角度验证"],
        forbidden=["避免长篇评价", "避免教学口吻"],
        covered_criteria="回答覆盖了当前计划步的核心要点",
        depth_objectives=[],
        llm_plan_guidance="通用面试需要覆盖技术基础与项目经验，问题直接、短而聚焦。",
        prompting_extra="",
        heuristic_score_keywords=["项目", "project", "系统", "平台"],
    ),
    "project_deep_dive": TypeStrategy(
        label="项目深挖面试",
        step_flow=["项目背景与个人职责", "核心架构与方案", "技术决策与取舍", "难点与复盘", "结果与改进"],
        question_constraints=["必须绑定简历项目或用户回答中的项目事实", "不得脱离项目问泛泛八股"],
        scoring_focus=["技术深度", "决策逻辑", "量化表达", "个人贡献", "复盘能力"],
        follow_up_policy=["追问技术决策的原因与权衡", "追问量化指标和实际影响", "深挖异常处理和线上问题定位"],
        forbidden=["避免停留在表面概括", "避免泛泛而谈的理论问题", "脱离项目问八股"],
        covered_criteria="回答展示了个人职责、具体决策和量化结果",
        depth_objectives=[
            "项目背景、个人职责与关键约束",
            "核心架构、技术选型与替代方案",
            "关键技术决策的取舍依据",
            "线上问题、异常定位与验证方式",
            "量化结果、业务影响与复盘改进",
        ],
        llm_plan_guidance="项目深挖必须围绕项目背景、个人职责、架构、关键决策、排障、指标与复盘递进。",
        prompting_extra="本场是项目深挖，不要转成泛泛八股；每问都要落到项目事实、决策依据或结果指标。",
        heuristic_score_keywords=["项目", "project", "指标", "提升", "优化", "负责", "方案"],
    ),
    "technical_basic": TypeStrategy(
        label="技术基础面试",
        step_flow=["概念准确", "原理机制", "边界条件", "实践应用", "方案对比"],
        question_constraints=["必须问具体技术点", "不得泛泛问项目经历"],
        scoring_focus=["概念准确性", "原理深度", "边界意识", "实践连接"],
        follow_up_policy=["追问原理机制", "追问边界与异常场景"],
        forbidden=["只问介绍项目", "只问行为经历", "避免背诵式提问", "避免考察偏门冷知识"],
        covered_criteria="概念解释正确且提及边界条件",
        depth_objectives=[
            "核心概念与适用边界",
            "底层原理与关键机制",
            "典型场景中的实践应用",
            "异常情况、边界条件与排错",
            "方案对比、复杂度与工程取舍",
        ],
        llm_plan_guidance="技术基础必须围绕概念、原理、边界条件、实践应用和方案对比递进。",
        prompting_extra="本场是技术基础，不要只问经历概述；每问都要验证概念准确性、原理理解或实践边界。",
        heuristic_score_keywords=["原理", "机制", "边界", "场景", "对比", "因为", "所以"],
    ),
    "behavioral": TypeStrategy(
        label="行为面试",
        step_flow=["STAR情境与任务", "个人行动与推动", "冲突与阻力处理", "结果与指标", "复盘与学习"],
        question_constraints=["必须按 STAR 法则取证", "不得追问技术实现细节本身"],
        scoring_focus=["角色清晰", "行动具体", "协作冲突", "结果量化", "反思深度"],
        follow_up_policy=["追问具体角色与行动", "追问冲突处理过程", "追问结果与影响"],
        forbidden=["追问技术实现细节本身", "避免假大空的问题", "避免评价性语言"],
        covered_criteria="回答包含完整 STAR 证据链（情境、任务、行动、结果）",
        depth_objectives=[
            "STAR 情境与任务澄清",
            "个人行动、沟通方式与推动过程",
            "冲突、阻力或不确定性的处理",
            "结果、指标与他人反馈",
            "复盘学习与后续行为变化",
        ],
        llm_plan_guidance="行为面试必须按 STAR 证据链推进，重点看情境、任务、行动、结果、复盘。",
        prompting_extra="本场是行为面试，不要问技术实现细节本身；每问都要验证角色、行动、协作、冲突或结果。",
        heuristic_score_keywords=["角色", "负责", "推动", "沟通", "结果", "反思", "学习"],
    ),
    "system_design": TypeStrategy(
        label="系统设计面试",
        step_flow=["需求澄清与约束", "架构设计", "数据模型", "扩展性", "性能优化"],
        question_constraints=["必须是开放系统设计题或架构演进题", "不得只问某个 API 概念"],
        scoring_focus=["澄清能力", "架构拆分", "权衡意识", "容量估算", "容灾设计"],
        follow_up_policy=["追问约束假设", "追问架构权衡", "追问瓶颈识别"],
        forbidden=["避免直接给答案", "避免唯一正确解思维", "只问某个 API 概念"],
        covered_criteria="回答展示了对需求、约束、架构、数据和扩展性的综合考量",
        depth_objectives=[
            "需求澄清、约束与容量假设",
            "核心架构、模块职责与交互方式",
            "数据模型、存储选型与一致性权衡",
            "扩展性、可用性与故障隔离",
            "性能瓶颈、监控指标与演进路径",
        ],
        llm_plan_guidance="系统设计必须按需求澄清、容量假设、架构、数据、一致性、扩展性、可用性和瓶颈推进。",
        prompting_extra="本场是系统设计，不要问简历泛泛项目；每问都要推进需求、架构、数据、扩展、可用性或性能权衡。",
        heuristic_score_keywords=["需求", "架构", "扩展", "数据", "性能", "瓶颈", "权衡", "容灾"],
    ),
    "custom": TypeStrategy(
        label="自定义面试",
        step_flow=["按用户目标澄清场景", "深挖自定义能力点", "验证决策与过程", "结果与影响", "综合评估"],
        question_constraints=["必须映射到用户自定义能力点", "不得套用默认模板覆盖用户要求"],
        scoring_focus=["证据充分度", "具体性", "一致性", "按用户自定义评分标准"],
        follow_up_policy=["追问自定义能力点关键证据", "追问决策、取舍或过程"],
        forbidden=["避免套用默认通用技术面试模板", "避免偏离用户指定的考察范围"],
        covered_criteria="回答映射到了用户自定义能力点且提供了充分证据",
        depth_objectives=[
            "按用户自定义目标澄清具体场景",
            "围绕自定义能力点深挖关键证据",
            "结合用户要求追问决策、取舍或过程",
            "验证结果、影响与可复盘证据",
            "按自定义评分侧重点综合评估",
        ],
        llm_plan_guidance="自定义面试必须以用户提供的能力点、说明、评分标准和自定义指令为最高优先级，不要套用默认模板。",
        prompting_extra="本场是自定义面试，不要套用默认问题；用户自定义指令和能力点优先于题库与通用建议。",
        heuristic_score_keywords=["目标", "证据", "结果", "具体", "一致"],
    ),
}


def get_strategy(interview_type: str) -> TypeStrategy:
    return INTERVIEW_TYPE_STRATEGIES.get(interview_type, INTERVIEW_TYPE_STRATEGIES["simple"])


_DEFAULT_PROMPT_PROFILES: dict[str, InterviewPromptProfile] = {
    "simple": InterviewPromptProfile(
        id="pp_simple",
        name="简洁通用",
        tone="专业友善",
        question_style="mixed",
        focus_instructions=["直接提问，避免铺垫"],
        avoid_instructions=["避免长篇评价", "避免教学口吻"],
        scoring_instructions=["按回答完整性评分，关注核心要点是否覆盖"],
        reflection_instructions=["指出1-2个主要薄弱点，给出具体改进方向"],
    ),
    "project_deep_dive": InterviewPromptProfile(
        id="pp_project",
        name="项目深挖",
        tone="专业细致",
        question_style="project",
        focus_instructions=[
            "追问技术决策的原因与权衡",
            "关注量化指标和实际影响",
            "深挖异常处理和线上问题定位",
        ],
        avoid_instructions=["避免停留在表面概括", "避免泛泛而谈的理论问题"],
        scoring_instructions=["重点考察技术深度、决策逻辑、量化表达"],
        reflection_instructions=["重点评估项目复盘能力和技术深度"],
    ),
    "technical_basic": InterviewPromptProfile(
        id="pp_tech_basic",
        name="技术基础",
        tone="严谨务实",
        question_style="theory",
        focus_instructions=[
            "从基础知识逐步递进到原理层面",
            "结合候选人回答中的具体技术点追问",
        ],
        avoid_instructions=["避免背诵式提问", "避免考察偏门冷知识"],
        scoring_instructions=["按知识准确性和深度评分"],
        reflection_instructions=["标注知识薄弱点，建议学习路径"],
    ),
    "behavioral": InterviewPromptProfile(
        id="pp_behavioral",
        name="行为面试",
        tone="温和引导",
        question_style="behavioral",
        focus_instructions=[
            "使用 STAR 法则提问（情境、任务、行动、结果）",
            "关注候选人在团队中的具体角色和贡献",
        ],
        avoid_instructions=["避免假大空的问题", "避免评价性语言"],
        scoring_instructions=["按具体性、角色明确性、结果量化程度评分"],
        reflection_instructions=["总结沟通和协作方面的提升点"],
    ),
    "system_design": InterviewPromptProfile(
        id="pp_sys_design",
        name="系统设计",
        tone="专业开放",
        question_style="scenario",
        focus_instructions=[
            "从需求澄清开始逐步深入架构",
            "关注扩展性、容错、一致性权衡",
        ],
        avoid_instructions=["避免直接给答案", "避免唯一正确解思维"],
        scoring_instructions=["按思路清晰度、权衡意识、扩展性考虑评分"],
        reflection_instructions=["指出设计思路中的盲区和遗漏点"],
    ),
    "custom": InterviewPromptProfile(
        id="pp_custom",
        name="自定义面试",
        tone="专业、严格遵循用户设定",
        question_style="custom",
        focus_instructions=[
            "以用户自定义能力点、考察说明和自定义指令为最高优先级",
            "每个问题都必须能明确映射到一个自定义能力点",
            "能力点较抽象时，先转化为可验证的具体经历、场景、决策或结果",
        ],
        avoid_instructions=[
            "避免套用默认通用技术面试模板",
            "避免偏离用户指定的考察范围",
        ],
        scoring_instructions=["按用户自定义能力点的证据充分度、具体性和一致性评分"],
        reflection_instructions=["围绕用户自定义能力点总结薄弱项和下一步练习方向"],
    ),
}


_DEFAULT_COMPETENCIES: dict[str, list[InterviewCompetencySpec]] = {
    "simple": [
        InterviewCompetencySpec(
            id=_cid("simple.tech"), name="技术基础", category="technical",
            description="核心岗位技能和基础知识掌握程度", required=True,
            question_style="mixed", weight=0.5,
            rubric=["概念准确", "原理理解", "实践应用"],
        ),
        InterviewCompetencySpec(
            id=_cid("simple.project"), name="项目经验", category="project",
            description="项目中承担的角色、技术决策和成果", required=True,
            question_style="project", weight=0.5,
            rubric=["项目复杂度", "个人贡献", "成果量化"],
        ),
    ],
    "project_deep_dive": [
        InterviewCompetencySpec(
            id=_cid("project.arch"), name="项目架构", category="technical",
            description="系统架构设计和技术选型", required=True,
            question_style="project", weight=0.30,
            rubric=["架构合理性", "技术选型依据", "扩展性考虑"],
            probe_hints=["当时还有哪些备选方案？", "如果规模扩大10倍会怎么调整？"],
        ),
        InterviewCompetencySpec(
            id=_cid("project.decision"), name="技术决策", category="technical",
            description="关键技术决策的原因和权衡", required=True,
            question_style="scenario", weight=0.20,
            rubric=["决策逻辑", "权衡分析", "风险意识"],
        ),
        InterviewCompetencySpec(
            id=_cid("project.debug"), name="问题排查", category="technical",
            description="线上问题定位、异常处理和排查能力", required=True,
            question_style="project", weight=0.25,
            rubric=["定位方法", "根因分析", "修复验证"],
            probe_hints=["当时怎么发现这个问题的？", "有没有更早发现的方法？"],
        ),
        InterviewCompetencySpec(
            id=_cid("project.metrics"), name="量化成果", category="project",
            description="成果的量化表达和业务理解", required=True,
            question_style="behavioral", weight=0.15,
            rubric=["指标明确", "前后对比", "业务价值"],
        ),
        InterviewCompetencySpec(
            id=_cid("project.team"), name="团队协作", category="behavioral",
            description="跨团队协作和沟通", required=False,
            question_style="behavioral", weight=0.10,
            rubric=["角色定位", "冲突处理", "推动能力"],
        ),
    ],
    "technical_basic": [
        InterviewCompetencySpec(
            id=_cid("tech.foundation"), name="基础知识", category="technical",
            description="计算机基础：网络、操作系统、数据库等", required=True,
            question_style="theory", weight=0.40,
            rubric=["概念理解", "原理掌握", "关联分析"],
        ),
        InterviewCompetencySpec(
            id=_cid("tech.coding"), name="编程能力", category="technical",
            description="编程语言特性和工程实践", required=True,
            question_style="mixed", weight=0.30,
            rubric=["语言特性", "代码质量", "设计模式"],
        ),
        InterviewCompetencySpec(
            id=_cid("tech.algo"), name="算法思维", category="technical",
            description="算法设计与复杂度分析", required=True,
            question_style="theory", weight=0.20,
            rubric=["思路清晰", "复杂度正确", "边界考虑"],
        ),
        InterviewCompetencySpec(
            id=_cid("tech.apply"), name="项目应用", category="project",
            description="将基础能力应用到实际项目", required=False,
            question_style="project", weight=0.10,
            rubric=["实际场景", "方案结合", "落地效果"],
        ),
    ],
    "behavioral": [
        InterviewCompetencySpec(
            id=_cid("behavioral.teamwork"), name="团队协作", category="behavioral",
            description="在团队中的角色、贡献和冲突处理", required=True,
            question_style="behavioral", weight=0.30,
            rubric=["角色明确", "贡献具体", "冲突处理"],
        ),
        InterviewCompetencySpec(
            id=_cid("behavioral.comm"), name="沟通表达", category="behavioral",
            description="跨角色沟通和技术表达", required=True,
            question_style="behavioral", weight=0.25,
            rubric=["逻辑清晰", "技术表达", "受众意识"],
        ),
        InterviewCompetencySpec(
            id=_cid("behavioral.problem"), name="问题解决", category="behavioral",
            description="面对模糊问题时的分析和解决方式", required=True,
            question_style="scenario", weight=0.25,
            rubric=["拆解能力", "方案完整性", "执行力"],
        ),
        InterviewCompetencySpec(
            id=_cid("behavioral.career"), name="职业规划", category="behavioral",
            description="职业目标和成长路径的思考", required=True,
            question_style="behavioral", weight=0.20,
            rubric=["目标清晰", "路径合理", "自我认知"],
        ),
    ],
    "system_design": [
        InterviewCompetencySpec(
            id=_cid("sys_design.arch"), name="系统架构", category="technical",
            description="宏观架构设计和组件划分", required=True,
            question_style="scenario", weight=0.30,
            rubric=["组件划分", "职责清晰", "交互方式"],
        ),
        InterviewCompetencySpec(
            id=_cid("sys_design.scale"), name="扩展性设计", category="technical",
            description="高并发、大流量场景下的扩展方案", required=True,
            question_style="scenario", weight=0.25,
            rubric=["扩展策略", "瓶颈识别", "演进路径"],
            probe_hints=["如果QPS再翻倍呢？", "这个方案的单点在哪？"],
        ),
        InterviewCompetencySpec(
            id=_cid("sys_design.data"), name="数据设计", category="technical",
            description="数据模型、存储选型和一致性设计", required=True,
            question_style="scenario", weight=0.20,
            rubric=["模型合理", "存储选型", "一致性权衡"],
        ),
        InterviewCompetencySpec(
            id=_cid("sys_design.perf"), name="性能优化", category="technical",
            description="性能瓶颈分析和优化策略", required=True,
            question_style="scenario", weight=0.25,
            rubric=["瓶颈定位", "优化方案", "效果验证"],
        ),
    ],
    "custom": [],
}


def build_default_plan_spec(
    interview_type: str,
    target_role: str,
    target_rounds: int,
) -> InterviewPlanSpec:
    strategy = get_strategy(interview_type)
    effective_type = interview_type if interview_type in _DEFAULT_COMPETENCIES else "simple"
    profile = _DEFAULT_PROMPT_PROFILES.get(effective_type)

    competencies = [
        InterviewCompetencySpec(
            id=c.id,
            name=c.name,
            category=c.category,
            description=c.description,
            source=c.source,
            weight=c.weight,
            required=c.required,
            question_style=c.question_style,
            rubric=list(c.rubric),
            probe_hints=list(c.probe_hints),
        )
        for c in _DEFAULT_COMPETENCIES.get(effective_type, [])
    ]

    return InterviewPlanSpec(
        id=_cid("plan"),
        title=f"{target_role} · {strategy.label}",
        interview_type=effective_type,
        target_role=target_role,
        target_rounds=target_rounds,
        competencies=competencies,
        prompt_profile=profile,
        source="default",
    )


def build_custom_plan_spec(
    target_role: str,
    target_rounds: int,
    competencies: list[dict],
) -> InterviewPlanSpec:
    specs = [
        InterviewCompetencySpec(
            id=_cid(c.get("id") or f"custom.{c.get('name', f'comp_{i}')}"),
            name=c.get("name", f"能力点{i+1}"),
            category=c.get("category", "technical"),
            description=c.get("description"),
            source="user",
            weight=float(c.get("weight", 1.0)),
            required=c.get("required", True),
            question_style=c.get("questionStyle", "mixed"),
            rubric=c.get("rubric", []),
            probe_hints=c.get("probeHints", []),
        )
        for i, c in enumerate(competencies)
    ]
    return InterviewPlanSpec(
        id=_cid("plan"),
        title=f"{target_role} · 自定义面试",
        interview_type="custom",
        target_role=target_role,
        target_rounds=target_rounds,
        competencies=specs,
        prompt_profile=_DEFAULT_PROMPT_PROFILES.get("custom"),
        source="user",
    )
