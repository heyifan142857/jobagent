export type TraceStep = {
  step: string;
  status: 'completed' | 'warning' | 'fallback' | 'running' | 'pending';
  summary: string;
  toolCalls: string[];
  warnings: string[];
  metadata?: Record<string, unknown>;
};

export type ResumeSnapshot = {
  phase: 'parsed' | 'base' | 'targeted' | 'rewritten' | 'finalized';
  markdown?: string;
  title?: string;
  modificationCount?: number;
  typoFixCount?: number;
  structuredSummary?: {
    headline?: string;
    skills: number;
    education: number;
    projects: number;
    experience: number;
    internships: number;
  };
};

export type RuntimeStatus = {
  llmConfigured: boolean;
  llmModel: string;
  zizaiJobsEnabled: boolean;
  zizaiConfigured: boolean;
  zizaiMissing: boolean;
  zizaiProvider: string;
  zizaiApiBaseUrl: string;
};

export type MemoryConfig = {
  sharedMemory: boolean;
  profileWrite: boolean;
};

export type CandidateProfile = {
  id?: number;
  name: string;
  email?: string;
  phone?: string;
  targetRole: string;
  education?: string;
  experienceLevel?: string;
  summary?: string;
  skills: string[];
  projects: string[];
};

export type JobSummary = {
  id: string;
  title: string;
  company: string;
  city: string;
  jobType: string;
  skills: string[];
  educationRequirement: string;
  description: string;
  tags: string[];
  /** 职位详情页链接（外部岗位） */
  url?: string;
};

export type JobSnapshot = {
  title?: string;
  company?: string;
  summaryOrJD?: string;
  skills?: string[];
  jobRef?: { url?: string; canonicalJobId?: string; provider?: string; providerJobId?: string };
  source?: string;
  fetchedAt?: string;
};

export type MatchItem = {
  job: JobSummary;
  score: number;
  summary: string;
  strengths: string[];
  gapAnalysis: string[];
  jobRef?: JobSnapshot['jobRef'];
  jobSnapshot?: JobSnapshot | null;
};

export type MatchResponse = {
  candidateId: number;
  matches: MatchItem[];
  trace: TraceStep[];
  warnings: string[];
};

export type StructuredResume = {
  headline: string;
  summary: string;
  skills: string[];
  education: string[];
  projects: string[];
  experience: string[];
  internships: string[];
};

export type ResumeVariant = {
  title: string;
  markdown: string;
};

export type JobDescriptionAnalysis = {
  requiredSkills: string[];
  bonusSkills: string[];
  keywords: string[];
  responsibilities: string[];
};

export type ResumeGapAnalysis = {
  matched: string[];
  missing: string[];
  weakExpressions: string[];
  score: number | null;
};

export type ResumeModification = {
  original: string;
  optimized: string;
  reason: string;
  id?: string;
  section?: string;
  status?: 'accepted' | 'pending_review' | 'rejected' | 'needs_evidence';
  evidence?: string[];
  riskLevel?: 'low' | 'medium' | 'high';
  originalSentence?: string;
};

export type ResumeScoreBreakdown = {
  skillDetails?: Array<{
    skill: string;
    status: 'matched' | 'partial' | 'missing';
    evidenceSentences: string[];
    matchMethod: 'exact_skill' | 'project_context' | 'llm_inferred' | 'none';
    reason: string;
  }>;
  scoreBreakdown?: Record<string, number>;
};

export type ResumeReviewItem = {
  id: string;
  section: string;
  originalSentence: string;
  suggestedSentence: string;
  reason: string;
  status: 'accepted' | 'pending_review' | 'rejected' | 'needs_evidence';
  evidence: string[];
  riskLevel: 'low' | 'medium' | 'high';
  reviewType?: 'rewrite' | 'enrichment' | 'fact_check' | 'tone_check';
  index: number;
  currentIndex?: number;
  totalCount?: number;
  decision?: 'accept' | 'reject' | 'supplement' | null;
  supplementText?: string | null;
  originalText?: string;
  /** 原始文本段落，用于事实核验卡片"你的原文"展示 */
  addedClaims?: string[];
  /** AI 新增且未在原文找到的声明词列表（如 ["高并发", "并发"]） */
};

export type ResumeFactCheck = {
  bulletIndex: number;
  originalSentence: string;
  optimizedSentence: string;
  passed: boolean;
  riskLevel: string;
  evidenceFound: boolean;
  evidenceSnippets: string[];
  message: string;
  originalText?: string;
  /** 原始文本段落，用于事实核验卡片"你的原文"展示 */
  unverifiedSnippets?: string[];
  /** 未通过校验的声明值（如 ["高并发", "并发"]） */
};

export type ResumeTypoCheck = {
  original: string;
  suggested: string;
  typoType: 'compatibility_char' | 'repeated' | 'spelling' | 'technical_name';
  autoFixed: boolean;
  needsConfirmation: boolean;
  message: string;
};

export type ResumeVagueCheck = {
  sentence: string;
  section: string;
  vaguenessType:
    | 'weak_verb'
    | 'no_metric'
    | 'cliche_self_assessment'
    | 'generic_skill_level'
    | 'missing_specifics'
    | 'generic_project';
  confidence: number;
  suggestionHint: string;
  lineIndex: number;
};

export type ResumeEnrichment = {
  original: string;
  enriched: string;
  fabricatedDetails: string[];
  reason: string;
  section: string;
  lineIndex: number;
  enrichmentId: string;
};

export type ResumeToneCheck = {
  sentence: string;
  section: string;
  toneType:
    | 'arrogant_comparison'
    | 'exaggerated_skill'
    | 'informal_filler'
    | 'unprofessional_judgment'
    | 'defensive_rationalization'
    | 'entitled_attitude'
    | 'self_aggrandizement';
  confidence: number;
  suggestionHint: string;
  lineIndex: number;
};

export type ResumeToneCorrection = {
  original: string;
  corrected: string;
  toneType: string;
  reason: string;
  section: string;
  lineIndex: number;
  correctionId: string;
};

export type ResumeUserInputRequest = {
  type: 'plan' | 'project_detail' | 'missing_project' | 'missing_evidence' | 'typo_confirmation';
  message: string;
  fields: string[];
  relatedItemId?: string | null;
  id?: string | null;
  question?: string | null;
  hint?: string | null;
  placeholder?: string | null;
  anchorText?: string | null;
  answerOptions?: string[];
  followUpPrompts?: string[];
  projectName?: string | null;
  projectIndex?: number | null;
  projectKey?: string | null;
};

export type ResumeClarification = {
  questionId: string;
  field: string;
  answer: string;
  projectKey?: string | null;
  projectName?: string | null;
  projectIndex?: number | null;
  originalText?: string | null;
  creative?: boolean;
};

export type ResumeReviewDecision = {
  itemId: string;
  decision: 'accept' | 'reject' | 'supplement';
  supplementText?: string;
};

export type RewriteReviewItemRequest = {
  reviewSessionId: string;
  itemId: string;
  supplementText: string;
};

export type RewriteReviewItemResponse = {
  reviewItem: ResumeReviewItem;
  trace: TraceStep[];
  warnings: string[];
};

export type ResumeResponse = {
  chatContext?: {
    targetRole: string;
    targetJobId?: string | null;
    jobSnapshot?: Record<string, unknown> | null;
    editInstructions?: string | null;
  } | null;
  candidateId: number;
  baseResumeAssetId: number;
  targetedResumeAssetId: number;
  optimizedResumeAssetId?: number | null;
  status?: 'needs_review' | 'needs_input' | 'completed';
  structuredResume: StructuredResume;
  baseResume: ResumeVariant;
  targetedResume: ResumeVariant;
  optimizedResume?: ResumeVariant | null;
  reviewPreviewResume?: ResumeVariant | null;
  jobDescription?: JobDescriptionAnalysis;
  gapAnalysis?: ResumeGapAnalysis;
  modifications?: ResumeModification[];
  atsKeywords?: string[];
  qualityChecks?: string[];
  suggestions: string[];
  trace: TraceStep[];
  warnings: string[];
  // ── Review workflow fields ──
  reviewItems?: ResumeReviewItem[];
  factChecks?: ResumeFactCheck[];
  typoChecks?: ResumeTypoCheck[];
  vagueChecks?: ResumeVagueCheck[];
  enrichments?: ResumeEnrichment[];
  toneChecks?: ResumeToneCheck[];
  toneCorrections?: ResumeToneCorrection[];
  scoreBreakdown?: ResumeScoreBreakdown | null;
  needsUserInput?: ResumeUserInputRequest[];
  reviewSessionId?: string | null;
  reviewPhase?: 'draft' | 'supplementary';
  optimizationPlan?: string[];
};

export type PendingMemoryUpdate = {
  id: number;
  userId: string;
  sessionId?: number | null;
  sourceType: string;
  operation: string;
  path: string;
  oldValue?: unknown;
  newValue?: unknown;
  reason: string;
  evidence: string[];
  confidence?: number | null;
  status: 'pending' | 'accepted' | 'rejected' | (string & {});
  decidedAt?: string | null;
  createdAt: string;
  updatedAt?: string | null;
};

export type UserProfileEvent = {
  id: number;
  eventId: string;
  userId: string;
  sessionId?: number | null;
  toolCallId?: string | null;
  operation: string;
  path: string;
  oldValue?: unknown;
  newValue?: unknown;
  reason: string;
  evidence: string[];
  confidence?: number | null;
  createdAt: string;
};

export type ResumeUploadResponse = {
  assetId: number | null;
  sessionId?: number | null;
  artifactId?: string;
  extractedText: string;
  structuredResume: StructuredResume;
  pendingUpdates?: PendingMemoryUpdate[];
  appliedProfileUpdates?: Array<Record<string, unknown>>;
  profileWriteEnabled?: boolean;
  trace: TraceStep[];
  warnings: string[];
  uploadTaskId?: string;
  persistStatus?: 'processing' | 'completed' | 'failed';
};

export type ResumeUploadPreviewResponse = {
  extractedText: string;
  structuredResume: StructuredResume;
  trace: TraceStep[];
  warnings: string[];
};

export type ResumeAsset = {
  id: number;
  candidateId?: number | null;
  sessionId?: number | null;
  targetJobId?: string | null;
  title?: string | null;
  targetRole?: string | null;
  sourceType?: string | null;
  fileName?: string | null;
  originalContent?: string | null;
  structuredContent?: StructuredResume | null;
  renderedMarkdown?: string | null;
  isDefault: boolean;
  archivedAt?: string | null;
  deletedAt?: string | null;
  createdAt: string;
  updatedAt?: string | null;
};

export type InterviewTurn = {
  speaker: 'agent' | 'candidate';
  content: string;
  score?: number | null;
  feedback?: string | null;
  durationMs?: number | null;
  evaluation?: {
    covered?: boolean | null;
    missingPoints?: string[];
    evidenceSummary?: string | null;
    nextProbe?: string | null;
  } | null;
};

export type InterviewReportItem = {
  round: number;
  question: string;
  answer: string;
  score?: number | null;
  feedback?: string | null;
  durationMs?: number | null;
  covered?: boolean | null;
  missingPoints?: string[];
  evidenceSummary?: string | null;
  nextProbe?: string | null;
  competency?: string;
};

export type InterviewReport = {
  overallScore?: number | null;
  answeredCount: number;
  targetRounds: number;
  avgScore?: number | null;
  maxScore?: number | null;
  minScore?: number | null;
  totalDurationMs?: number | null;
  avgAnswerDurationMs?: number | null;
  earlyExited?: boolean;
  dimensions: Array<{ name: string; score: number; count?: number }>;
  scoreTrend: Array<{ round: number; score: number; durationMs?: number | null }>;
  items: InterviewReportItem[];
};

export type Reflection = {
  weakPoints: string[];
  suggestions: string;
  nextFocus: string;
};

export type InterviewResponse = {
  sessionId: number;
  candidateId?: number | null;
  conversationSessionId?: number | null;
  resumeAssetId?: number | null;
  targetJobId?: string | null;
  title?: string | null;
  status: 'in_progress' | 'completed' | 'abandoned';
  planSummary: string;
  nextQuestion: string | null;
  overallScore: number | null;
  turns: InterviewTurn[];
  reflection?: Reflection | null;
  report?: InterviewReport | null;
  tags?: string[];
  metadata?: Record<string, unknown>;
  executionPlan?: Record<string, unknown>;
  archivedAt?: string | null;
  deletedAt?: string | null;
  createdAt?: string;
  updatedAt?: string | null;
  trace: TraceStep[];
  warnings: string[];
};

export type InterviewSessionSummary = Omit<InterviewResponse, 'turns' | 'trace' | 'warnings'> & {
  resumeText?: string | null;
  candidate?: CandidateProfile | Record<string, unknown> | null;
  metadata?: Record<string, unknown>;
};

export type OverviewResponse = {
  totalJobs: number;
  totalCandidates: number;
  totalInterviewSessions: number;
  recentMatches: MatchItem[];
};

export type WorkflowResponse = {
  candidateId: number;
  matchResults: MatchItem[];
  baseResume: ResumeVariant;
  targetedResume: ResumeVariant;
  optimizedResume?: ResumeVariant;
  interviewPlan: string;
  openingQuestion: string;
  trace: TraceStep[];
  warnings: string[];
};

export type PlannedTraceStep = {
  step: string;
  summary: string;
};

export type ChatAction = {
  confirmationId?: string | null;
  actionType: string;
  description: string;
  interviewConfig?: {
    interviewType?: 'simple' | 'project_deep_dive' | 'technical_basic' | 'behavioral' | 'system_design';
    interviewSessionId?: number;
    rounds?: number;
    focusInstructions?: string[];
    customInstructions?: string;
    recommendationReason?: string;
    targetCompany?: string;
    targetRole?: string;
    useInterviewMemory?: boolean;
  } | null;
};

export type AgentToolInfo = {
  name: string;
  displayName: string;
  description: string;
  category: string;
  risk: 'low' | 'medium' | 'high' | (string & {});
  tags: string[];
  llmExposed: boolean;
  requiresConfirmation: boolean;
  enabled: boolean;
};

export type RagCollectionInfo = {
  name: string;
  enabled: boolean;
  isDefault: boolean;
  documentCount: number;
  description?: string;
  topics?: string[];
  source?: string;
  kind?: string;
  metadata: Record<string, unknown>;
};

export type RagImportTask = {
  taskId: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | (string & {});
  collectionName: string;
  sourceType: 'upload' | 'url' | (string & {});
  totalItems: number;
  processedItems: number;
  documentCount: number;
  chunkCount: number;
  error?: string | null;
  createdAt: string;
  updatedAt: string;
};

export type ChatMessage = {
  role: 'user' | 'assistant';
  content: string;
};

export type CitationSource = {
  id: number;
  title: string;
  url?: string;
  snippet?: string;
  kind?: string;
  collection?: string;
  section?: string;
  documentId?: string;
  chunkId?: string;
  metadata?: Record<string, unknown>;
};

export type ChatResponse = {
  sessionId?: number | null;
  message: string;
  actions: ChatAction[];
  activeSpecialist?: 'match' | 'resume' | 'chat' | 'orchestrator' | (string & {}) | null;
  match: MatchResponse | null;
  resume: ResumeResponse | null;
  interview: InterviewResponse | null;
  /** 对话内追问时后端已更新的 interview_session 主键，可忽略 */
  interviewSessionBackendId?: number | null;
  trace: TraceStep[];
  warnings: string[];
  /** Citation sources from web search, fetched pages, or RAG knowledge retrieval. */
  sources?: CitationSource[] | null;
};

export type ChatSessionSummary = {
  id: number;
  candidateId?: number | null;
  title: string;
  summary: string;
  archivedAt?: string | null;
  pinnedAt?: string | null;
  stage?: string | null;
  tags?: string[];
  createdAt: string;
  updatedAt: string;
  memorySharingEnabled?: boolean;
  profileWriteEnabled?: boolean;
};

export type InterviewWeakPointStatus = 'active' | 'improving' | 'resolved' | 'stale' | 'dismissed';

export interface InterviewWeakPointItem {
  id: string;
  label: string;
  status: InterviewWeakPointStatus;
  severity?: 'low' | 'medium' | 'high';
  confidence?: number;
  evidenceCount?: number;
  firstSeenAt?: string;
  lastSeenAt?: string;
  lastImprovedAt?: string | null;
  evidence?: Array<{
    source: string;
    sessionId?: number;
    summary: string;
    score?: number;
    createdAt?: string;
  }>;
}

export type UserProfile = {
  userId: string;
  basicInfo: {
    name: string;
    education: string[];
    experienceLevel: string;
  };
  careerGoals: {
    targetRoles: string[];
    targetCompanies: string[];
    preferredCities: string[];
    preferredIndustries: string[];
  };
  skills: string[];
  strengths: string[];
  weaknesses: string[];
  interviewWeakPoints: string[];
  interviewWeakPointItems?: InterviewWeakPointItem[];
  resumeIssues: string[];
  memorySummary: string;
  memorySummaryStructured?: Record<string, unknown>;
  sourceMap?: Record<string, unknown>;
  updatedAt?: string | null;
};

export type ChatSessionDetail = ChatSessionSummary & {
  sessionId: number;
  messages: ChatMessage[];
  profile?: CandidateProfile | UserProfile | null;
  userProfile?: UserProfile | null;
  displayProfile?: {
    candidateId?: number | null;
    sessionId?: number | null;
    name: string;
    targetRole: string;
    skills: string[];
    resumeUploaded: boolean;
    uploadFileName?: string | null;
    memorySummary: string;
  } | null;
  resumeText?: string | null;
  activeResumeAssetId?: number | null;
  resumeBindingMode?: 'auto' | 'manual' | 'none';
  artifacts?: Array<Record<string, unknown>>;
  activeArtifacts?: Record<string, string>;
  targetJobId?: string | null;
  memorySharingEnabled?: boolean;
  profileWriteEnabled?: boolean;
  completedWorkflows: string[];
  matchResult?: MatchResponse | null;
  resumeResult?: ResumeResponse | null;
  portrait?: {
    candidateId?: number | null;
    sessionId?: number | null;
    summary: string;
    skills: string[];
    strengths: string[];
    weakPoints: string[];
    targetRoles: string[];
  } | null;
  targetRole?: string | null;
  activeSpecialist?: ChatResponse['activeSpecialist'];
  suggestedActions?: ChatAction[];
  agentPreferences?: {
    crossSessionRetrievalEnabled: boolean;
  };
};
