from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AppModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class CandidateProfile(AppModel):
    name: str
    email: str | None = None
    phone: str | None = None
    target_role: str = Field(alias="targetRole")
    education: str | None = None
    experience_level: str | None = Field(default=None, alias="experienceLevel")
    summary: str | None = None
    skills: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    preferred_city: str | None = Field(default=None, alias="preferredCity")


class TraceStep(AppModel):
    step: str
    status: Literal["completed", "warning", "fallback", "running"]
    summary: str
    tool_calls: list[str] = Field(default_factory=list, alias="toolCalls")
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class StructuredResume(AppModel):
    headline: str
    summary: str
    skills: list[str] = Field(default_factory=list)
    education: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    experience: list[str] = Field(default_factory=list)
    internships: list[str] = Field(default_factory=list)


class ResumeVariant(AppModel):
    title: str
    markdown: str


class JobDescriptionAnalysis(AppModel):
    required_skills: list[str] = Field(default_factory=list, alias="requiredSkills")
    bonus_skills: list[str] = Field(default_factory=list, alias="bonusSkills")
    keywords: list[str] = Field(default_factory=list)
    responsibilities: list[str] = Field(default_factory=list)


class ResumeGapAnalysis(AppModel):
    matched: list[str] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    weak_expressions: list[str] = Field(default_factory=list, alias="weakExpressions")
    score: int


class ResumeModification(AppModel):
    original: str
    optimized: str
    reason: str
    id: str = ""
    section: str = ""
    status: str = "pending_review"  # "accepted" | "pending_review" | "rejected" | "needs_evidence"
    evidence: list[str] = Field(default_factory=list)
    risk_level: str = Field(default="low", alias="riskLevel")  # "low" | "medium" | "high"
    original_sentence: str = Field(default="", alias="originalSentence")


class ResumeScoreBreakdown(AppModel):
    """结构化分数解释：技能命中明细 + 各维度分数贡献"""

    skill_details: list[dict[str, Any]] = Field(
        default_factory=list,
        alias="skillDetails",
        description="Each: {skill, status, evidenceSentences, matchMethod, reason}",
    )
    score_breakdown: dict[str, int] = Field(
        default_factory=dict,
        alias="scoreBreakdown",
        description='e.g. {"skillCoverage": 40, "projectRelevance": 20, "quantifiedResults": 10, "weakExpressions": -5, "structureCompleteness": 10}',
    )


class ResumeReviewItem(AppModel):
    """每条修改建议，供用户审阅"""

    id: str
    section: str  # "summary" | "project" | "internship" | "skill"
    original_sentence: str = Field(alias="originalSentence")
    suggested_sentence: str = Field(alias="suggestedSentence")
    reason: str
    status: str = "pending_review"  # "accepted" | "pending_review" | "rejected" | "needs_evidence"
    evidence: list[str] = Field(default_factory=list)
    risk_level: str = Field(default="low", alias="riskLevel")  # "low" | "medium" | "high"
    review_type: str = Field(default="rewrite", alias="reviewType")  # "rewrite" | "enrichment" | "fact_check"
    index: int = 0
    # ── Review pagination & decision tracking ──
    current_index: int = Field(default=0, alias="currentIndex")
    total_count: int = Field(default=0, alias="totalCount")
    decision: Literal["accept", "reject", "supplement"] | None = None
    supplement_text: str | None = Field(default=None, alias="supplementText")
    # ── Fact-check display fields ──
    original_text: str = Field(default="", alias="originalText")
    """原始文本段落，用于事实核验卡片"你的原文"展示"""
    added_claims: list[str] = Field(default_factory=list, alias="addedClaims")
    """AI 新增且未在原文找到的声明词列表（如 ["高并发", "并发"]）"""


class ResumeFactCheck(AppModel):
    """事实校验结果：优化后的每条 bullet 是否可映射到原文证据"""

    bullet_index: int = Field(alias="bulletIndex")
    original_sentence: str = Field(alias="originalSentence")
    optimized_sentence: str = Field(alias="optimizedSentence")
    passed: bool = True
    risk_level: str = Field(default="low", alias="riskLevel")
    evidence_found: bool = Field(default=True, alias="evidenceFound")
    evidence_snippets: list[str] = Field(default_factory=list, alias="evidenceSnippets")
    message: str = ""
    # ── Display fields for frontend diff view ──
    original_text: str = Field(default="", alias="originalText")
    """原始文本段落，用于事实核验卡片"你的原文"展示"""
    unverified_snippets: list[str] = Field(default_factory=list, alias="unverifiedSnippets")
    """未通过校验的声明值（如 ["高并发", "并发"]）"""


class ResumeTypoCheck(AppModel):
    """错别字/异常字形检测结果"""

    original: str
    suggested: str
    typo_type: str = Field(alias="typoType")  # "compatibility_char" | "repeated" | "spelling" | "technical_name"
    auto_fixed: bool = Field(default=False, alias="autoFixed")
    needs_confirmation: bool = Field(default=False, alias="needsConfirmation")
    message: str = ""


class ResumeVagueCheck(AppModel):
    """模糊/空泛表述检测结果 — 识别简历中缺乏具体细节的内容"""

    sentence: str
    section: str  # "project" | "internship" | "summary" | "skill" | "education"
    vagueness_type: str = Field(alias="vaguenessType")
    # "weak_verb" | "no_metric" | "cliche_self_assessment" |
    # "generic_skill_level" | "missing_specifics" | "generic_project"
    confidence: float  # 0.0-1.0 启发式/LLM 给出的置信度
    suggestion_hint: str = Field(default="", alias="suggestionHint")
    line_index: int = Field(default=0, alias="lineIndex")


class ResumeEnrichment(AppModel):
    """模糊表述的 AI 丰富化结果 — 含虚构细节，需要用户审阅确认"""

    original: str
    enriched: str
    fabricated_details: list[str] = Field(default_factory=list, alias="fabricatedDetails")
    # 每个元素描述一项虚构内容：指标数字、奖项名称、技术场景等
    reason: str = ""
    section: str = ""
    line_index: int = Field(default=0, alias="lineIndex")
    enrichment_id: str = Field(default="", alias="enrichmentId")


class ResumeToneCheck(AppModel):
    """自大/自夸/不专业语气检测结果 — 识别简历中不当的表述语气"""

    sentence: str
    section: str  # "project" | "internship" | "summary" | "skill" | "education"
    tone_type: str = Field(alias="toneType")
    # "arrogant_comparison" | "exaggerated_skill" | "informal_filler" |
    # "unprofessional_judgment" | "defensive_rationalization" |
    # "entitled_attitude" | "self_aggrandizement"
    confidence: float  # 0.0-1.0 启发式/LLM 给出的置信度
    suggestion_hint: str = Field(default="", alias="suggestionHint")
    line_index: int = Field(default=0, alias="lineIndex")


class ResumeToneCorrection(AppModel):
    """语气修正结果 — 将不当表述改写为专业、谦虚的版本"""

    original: str
    corrected: str
    tone_type: str = Field(alias="toneType")
    reason: str = ""
    section: str = ""
    line_index: int = Field(default=0, alias="lineIndex")
    correction_id: str = ""


class ResumeUserInputRequest(AppModel):
    """向用户请求补充信息"""

    request_type: str = Field(alias="type")
    message: str
    fields: list[str] = Field(default_factory=list)
    related_item_id: str | None = Field(default=None, alias="relatedItemId")
    id: str | None = None
    question: str | None = None
    hint: str | None = None
    placeholder: str | None = None
    anchor_text: str | None = Field(default=None, alias="anchorText")
    answer_options: list[str] = Field(default_factory=list, alias="answerOptions")
    follow_up_prompts: list[str] = Field(default_factory=list, alias="followUpPrompts")
    project_name: str | None = Field(default=None, alias="projectName")
    project_index: int | None = Field(default=None, alias="projectIndex")
    project_key: str | None = Field(default=None, alias="projectKey")


class ResumeClarification(AppModel):
    question_id: str = Field(alias="questionId")
    field: str = ""
    answer: str
    project_key: str | None = Field(default=None, alias="projectKey")
    project_name: str | None = Field(default=None, alias="projectName")
    project_index: int | None = Field(default=None, alias="projectIndex")
    original_text: str | None = Field(default=None, alias="originalText")
    creative: bool = False


class ResumeReviewDecision(AppModel):
    """用户对某条审阅项的决策"""

    item_id: str = Field(alias="itemId")
    decision: str  # "accept" | "reject" | "supplement"
    supplement_text: str | None = Field(default=None, alias="supplementText")


class RewriteReviewItemRequest(AppModel):
    """补充说明即时改写请求"""

    review_session_id: str = Field(alias="reviewSessionId")
    item_id: str = Field(alias="itemId")
    supplement_text: str = Field(alias="supplementText")


class RewriteReviewItemResponse(AppModel):
    """补充说明即时改写响应"""

    review_item: ResumeReviewItem = Field(alias="reviewItem")
    trace: list[TraceStep] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class JobPosting(AppModel):
    id: str
    title: str
    company: str
    city: str
    job_type: str = Field(alias="jobType")
    skills: list[str]
    education_requirement: str = Field(alias="educationRequirement")
    description: str
    tags: list[str]


class MatchRequest(AppModel):
    candidate: CandidateProfile
    resume_text: str | None = Field(default=None, alias="resumeText")
    limit: int | None = 15
    conversation_session_id: int | None = Field(default=None, alias="conversationSessionId")
    use_external_jobs: bool = Field(default=True, alias="useExternalJobs")


class MatchItem(AppModel):
    job_id: str = Field(alias="jobId")
    score: int
    summary: str
    strengths: list[str]
    gap_analysis: list[str] = Field(alias="gapAnalysis")
    job_ref: dict[str, Any] | None = Field(default=None, alias="jobRef")
    job_snapshot: dict[str, Any] | None = Field(default=None, alias="jobSnapshot")
    profile_update_hints: list[dict[str, Any]] = Field(default_factory=list, alias="profileUpdateHints")


class MatchResponse(AppModel):
    matches: list[MatchItem]
    trace: list[TraceStep]
    warnings: list[str] = Field(default_factory=list)
    profile_update_hints: list[dict[str, Any]] = Field(default_factory=list, alias="profileUpdateHints")


class ResumeRequest(AppModel):
    candidate: CandidateProfile
    structured_resume: StructuredResume | None = Field(default=None, alias="structuredResume")
    target_job_id: str | None = Field(default=None, alias="targetJobId")
    target_company: str | None = Field(default=None, alias="targetCompany")
    resume_text: str | None = Field(default=None, alias="resumeText")
    job_snapshot: dict[str, Any] | None = Field(default=None, alias="jobSnapshot")
    conversation_session_id: int | None = Field(default=None, alias="conversationSessionId")
    resume_asset_id: int | None = Field(default=None, alias="resumeAssetId")
    structured_resume_edited: bool = Field(default=False, alias="structuredResumeEdited")
    review_decisions: list[ResumeReviewDecision] = Field(default_factory=list, alias="reviewDecisions")
    user_supplements: list[dict[str, Any]] = Field(default_factory=list, alias="userSupplements")
    plan_mode: Literal["off", "preview", "continue", "chat"] = Field(default="off", alias="planMode")
    auto_review: bool = Field(default=False, alias="autoReview")
    clarifications: list[ResumeClarification] = Field(default_factory=list)
    allow_creative: bool = Field(default=False, alias="allowCreative")
    edit_instructions: str | None = Field(default=None, alias="editInstructions")
    # ── Two-phase review workflow fields ──
    phase: Literal["draft", "finalize"] = "draft"
    review_session_id: str | None = Field(default=None, alias="reviewSessionId")


class ResumeChatContext(AppModel):
    target_role: str = Field(alias="targetRole")
    target_job_id: str | None = Field(default=None, alias="targetJobId")
    job_snapshot: dict[str, Any] | None = Field(default=None, alias="jobSnapshot")
    edit_instructions: str | None = Field(default=None, alias="editInstructions")


class ResumeResponse(AppModel):
    chat_context: ResumeChatContext | None = Field(default=None, alias="chatContext")
    status: Literal["needs_review", "needs_input", "completed"] = "completed"
    structured_resume: StructuredResume = Field(alias="structuredResume")
    base_resume: ResumeVariant = Field(alias="baseResume")
    targeted_resume: ResumeVariant = Field(alias="targetedResume")
    optimized_resume: ResumeVariant | None = Field(default=None, alias="optimizedResume")
    job_description: JobDescriptionAnalysis = Field(alias="jobDescription")
    gap_analysis: ResumeGapAnalysis = Field(alias="gapAnalysis")
    modifications: list[ResumeModification] = Field(default_factory=list)
    ats_keywords: list[str] = Field(default_factory=list, alias="atsKeywords")
    quality_checks: list[str] = Field(default_factory=list, alias="qualityChecks")
    suggestions: list[str]
    trace: list[TraceStep]
    warnings: list[str] = Field(default_factory=list)
    # ── New fields for multi-version + review workflow ──
    review_items: list[ResumeReviewItem] = Field(default_factory=list, alias="reviewItems")
    fact_checks: list[ResumeFactCheck] = Field(default_factory=list, alias="factChecks")
    typo_checks: list[ResumeTypoCheck] = Field(default_factory=list, alias="typoChecks")
    vague_checks: list[ResumeVagueCheck] = Field(default_factory=list, alias="vagueChecks")
    enrichments: list[ResumeEnrichment] = Field(default_factory=list)
    tone_checks: list[ResumeToneCheck] = Field(default_factory=list, alias="toneChecks")
    tone_corrections: list[ResumeToneCorrection] = Field(default_factory=list, alias="toneCorrections")
    score_breakdown: ResumeScoreBreakdown | None = Field(default=None, alias="scoreBreakdown")
    needs_user_input: list[ResumeUserInputRequest] = Field(default_factory=list, alias="needsUserInput")
    review_preview_resume: ResumeVariant | None = Field(default=None, alias="reviewPreviewResume")
    review_session_id: str | None = Field(default=None, alias="reviewSessionId")
    review_phase: Literal["draft", "supplementary"] = Field(default="draft", alias="reviewPhase")
    optimization_plan: list[str] = Field(default_factory=list, alias="optimizationPlan")


class InterviewTurn(AppModel):
    speaker: Literal["agent", "candidate"]
    content: str
    score: int | None = None
    feedback: str | None = None
    evaluation: dict[str, Any] | None = None
    duration_ms: int | None = Field(default=None, alias="durationMs")


class Reflection(AppModel):
    weak_points: list[str] = Field(alias="weakPoints")
    suggestions: str
    next_focus: str = Field(alias="nextFocus")


class InterviewEarlyExitRequest(AppModel):
    """供 /agent/interview/early-exit 使用：在已有作答轮次上生成点评与复盘。"""

    turns: list[dict[str, Any]]
    target_role: str = Field(alias="targetRole")
    resume_text: str | None = Field(default=None, alias="resumeText")
    plan_summary: str = Field(default="", alias="planSummary")


class InterviewRequest(AppModel):
    action: Literal["start", "reply"]
    candidate: CandidateProfile | None = None
    target_job_id: str | None = Field(default=None, alias="targetJobId")
    resume_text: str | None = Field(default=None, alias="resumeText")
    rounds: int | None = 7
    # 与 session 中已记录的开场题合并，避免连续多场面试第一问重复
    avoid_first_questions: list[str] | None = Field(default=None, alias="avoidFirstQuestions")
    history: list[InterviewTurn] = Field(default_factory=list)
    answer: str | None = None
    finish_after_answer: bool = Field(default=False, alias="finishAfterAnswer")
    conversation_session_id: int | None = Field(default=None, alias="conversationSessionId")
    # reply：开场时写入的「共 N 轮」等，勿被追问轮次摘要覆盖 DB；用于解析目标轮数与展示
    base_plan_summary: str | None = Field(default=None, alias="basePlanSummary")
    interview_type: str = Field(default="simple", alias="interviewType")
    focus_instructions: list[str] | None = Field(default=None, alias="focusInstructions")
    avoid_instructions: list[str] | None = Field(default=None, alias="avoidInstructions")
    custom_instructions: str | None = Field(default=None, alias="customInstructions")
    competencies: list[dict[str, Any]] | None = Field(default=None, alias="competencies")
    interview_session_id: int | None = Field(default=None, alias="interviewSessionId")
    use_interview_memory: bool | None = Field(default=None, alias="useInterviewMemory")


class InterviewResponse(AppModel):
    status: Literal["in_progress", "completed"]
    plan_summary: str = Field(alias="planSummary")
    next_question: str | None = Field(alias="nextQuestion")
    overall_score: int = Field(alias="overallScore")
    turns: list[InterviewTurn]
    reflection: Reflection | None = None
    trace: list[TraceStep]
    warnings: list[str] = Field(default_factory=list)
    execution_plan: dict[str, Any] | None = Field(default=None, alias="executionPlan")
    current_plan_step: dict[str, Any] | None = Field(default=None, alias="currentPlanStep")
    plan_spec: dict[str, Any] | None = Field(default=None, alias="planSpec")


class WorkflowRequest(AppModel):
    candidate: CandidateProfile
    resume_text: str | None = Field(default=None, alias="resumeText")
    target_job_id: str | None = Field(default=None, alias="targetJobId")
    conversation_session_id: int | None = Field(default=None, alias="conversationSessionId")


class WorkflowResponse(AppModel):
    match: MatchResponse
    resume: ResumeResponse
    interview: InterviewResponse
    trace: list[TraceStep]
    warnings: list[str] = Field(default_factory=list)


class ChatMessage(AppModel):
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(AppModel):
    message: str
    history: list[ChatMessage] = Field(default_factory=list)
    candidate: CandidateProfile | None = None
    resume_text: str | None = Field(default=None, alias="resumeText")
    target_job_id: str | None = Field(default=None, alias="targetJobId")
    session_id: int | None = Field(default=None, alias="sessionId")
    confirmed_action: dict[str, Any] | None = Field(default=None, alias="confirmedAction")
    cross_session_retrieval_enabled: bool | None = Field(default=None, alias="crossSessionRetrievalEnabled")


class ChatAction(AppModel):
    confirmation_id: str | None = Field(default=None, alias="confirmationId")
    action_type: str = Field(alias="actionType")
    description: str
    interview_config: dict[str, Any] | None = Field(default=None, alias="interviewConfig")


class ChatResponse(AppModel):
    session_id: int | None = Field(default=None, alias="sessionId")
    message: str
    actions: list[ChatAction] = Field(default_factory=list)
    match: MatchResponse | None = None
    resume: ResumeResponse | None = None
    interview: InterviewResponse | None = None
    active_specialist: str | None = Field(default=None, alias="activeSpecialist")
    trace: list[TraceStep] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    # 对话内面试追问：已写入 interview_session 表时使用，避免 _chat_response 重复 create
    interview_session_backend_id: int | None = Field(default=None, alias="interviewSessionBackendId")
    # 联网搜索来源列表，每条包含 {id, title, url, snippet}
    sources: list[dict] | None = Field(default=None)


# ── Backend API payload models ──────────────────────────────────────────
# These models represent the raw JSON the frontend sends to the /api/* routes.
# Previously the routes accepted `dict[str, Any]`, bypassing all Pydantic
# validation at the API boundary.


class CandidateInput(AppModel):
    """Raw candidate object from the frontend (name and targetRole are required)."""
    name: str
    targetRole: str = Field(alias="targetRole")
    email: str | None = None
    phone: str | None = None
    education: str | None = None
    experienceLevel: str | None = Field(default=None, alias="experienceLevel")
    summary: str | None = None
    skills: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    preferredCity: str | None = None


class MatchApiPayload(AppModel):
    """POST /api/jobs/match, /api/jobs/match/stream"""
    candidate: CandidateInput
    resumeText: str | None = Field(default=None, alias="resumeText")
    limit: int = 5
    conversationSessionId: int | None = Field(default=None, alias="conversationSessionId")
    chatSessionId: int | None = Field(default=None, alias="chatSessionId")
    sessionId: int | None = Field(default=None, alias="sessionId")


class ResumeApiPayload(AppModel):
    """POST /api/resumes/generate, /api/resumes/generate/stream"""
    candidate: CandidateInput
    structuredResume: dict[str, Any] | None = Field(default=None, alias="structuredResume")
    targetJobId: str | None = Field(default=None, alias="targetJobId")
    targetCompany: str | None = Field(default=None, alias="targetCompany")
    resumeText: str | None = Field(default=None, alias="resumeText")
    jobSnapshot: dict[str, Any] | None = Field(default=None, alias="jobSnapshot")
    conversationSessionId: int | None = Field(default=None, alias="conversationSessionId")
    chatSessionId: int | None = Field(default=None, alias="chatSessionId")
    sessionId: int | None = Field(default=None, alias="sessionId")
    # ── New fields for review workflow ──
    resumeAssetId: int | None = Field(default=None, alias="resumeAssetId")
    structuredResumeEdited: bool = Field(default=False, alias="structuredResumeEdited")
    reviewDecisions: list[ResumeReviewDecision] | None = Field(default=None, alias="reviewDecisions")
    userSupplements: list[dict[str, Any]] | None = Field(default=None, alias="userSupplements")
    plan_mode: Literal["off", "preview", "continue"] = Field(default="off", alias="planMode")
    autoReview: bool = Field(default=False, alias="autoReview")
    clarifications: list[ResumeClarification] = Field(default_factory=list)
    editInstructions: str | None = Field(default=None, alias="editInstructions")
    # ── Two-phase review workflow fields ──
    phase: Literal["draft", "finalize"] = "draft"
    reviewSessionId: str | None = Field(default=None, alias="reviewSessionId")


class InterviewStartApiPayload(AppModel):
    """POST /api/interviews/start, /api/interviews/start/stream"""
    candidate: CandidateInput
    targetJobId: str | None = Field(default=None, alias="targetJobId")
    resumeText: str | None = Field(default=None, alias="resumeText")
    rounds: int = 7
    avoidFirstQuestions: list[str] | None = Field(default=None, alias="avoidFirstQuestions")
    conversationSessionId: int | None = Field(default=None, alias="conversationSessionId")
    chatSessionId: int | None = Field(default=None, alias="chatSessionId")
    sessionId: int | None = Field(default=None, alias="sessionId")
    resumeAssetId: int | None = Field(default=None, alias="resumeAssetId")
    metadata: dict[str, Any] | None = None
    interviewType: str = Field(default="simple", alias="interviewType")
    focusInstructions: list[str] | None = Field(default=None, alias="focusInstructions")
    avoidInstructions: list[str] | None = Field(default=None, alias="avoidInstructions")
    customInstructions: str | None = Field(default=None, alias="customInstructions")
    competencies: list[dict[str, Any]] | None = Field(default=None, alias="competencies")
    useInterviewMemory: bool | None = Field(default=None, alias="useInterviewMemory")


class InterviewReplyApiPayload(AppModel):
    """POST /api/interviews/{id}/reply, /api/interviews/{id}/reply/stream"""
    answer: str = ""
    finishAfterAnswer: bool = Field(default=False, alias="finishAfterAnswer")
    plannedRounds: int | None = Field(default=None, alias="plannedRounds")
    rounds: int | None = None
    answerDurationMs: int | None = Field(default=None, alias="answerDurationMs")
    conversationSessionId: int | None = Field(default=None, alias="conversationSessionId")
    chatSessionId: int | None = Field(default=None, alias="chatSessionId")


class InterviewEarlyExitApiPayload(AppModel):
    """POST /api/interviews/{id}/early-exit"""
    conversationSessionId: int | None = Field(default=None, alias="conversationSessionId")
    chatSessionId: int | None = Field(default=None, alias="chatSessionId")


class FullCycleApiPayload(AppModel):
    """POST /api/full-cycle, /api/full-cycle/stream"""
    candidate: CandidateInput
    resumeText: str | None = Field(default=None, alias="resumeText")
    targetJobId: str | None = Field(default=None, alias="targetJobId")
    conversationSessionId: int | None = Field(default=None, alias="conversationSessionId")
    chatSessionId: int | None = Field(default=None, alias="chatSessionId")
    sessionId: int | None = Field(default=None, alias="sessionId")


class UpdateResumeApiPayload(AppModel):
    """PATCH /api/resumes/{id}"""
    title: str | None = None
    markdown: str | None = None
    targetRole: str | None = Field(default=None, alias="targetRole")
    target_role: str | None = None


class UpdateInterviewApiPayload(AppModel):
    """PATCH /api/interviews/{id}"""
    title: str | None = None
    tags: list[str] | None = None


class ExportResumeApiPayload(AppModel):
    """POST /api/resumes/{id}/export"""
    format: str = "docx"
    pdf_font: Literal["sans", "wenkai"] = Field("sans", alias="pdfFont")
    pdf_size: Literal[10, 11, 12] | None = Field(None, alias="pdfSize")
    pdf_margin: Literal[12, 18, 24] = Field(18, alias="pdfMargin")
    title: str = ""
    markdown: str = ""
