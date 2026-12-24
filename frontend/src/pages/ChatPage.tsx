import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { DragEvent, HTMLAttributes, ReactNode } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Archive,
  ArrowRight,
  Bot,
  BriefcaseBusiness,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  ExternalLink,
  FileText,
  Loader2,
  MessageSquare,
  Pencil,
  Pin,
  RefreshCw,
  Send,
  Square,
  Sparkles,
  Target,
  ThumbsDown,
  Trash2,
  Upload,
  User,
  X,
} from 'lucide-react';

import {
  archiveChatSession,
  deleteAllChatSessions,
  deleteChatSession,
  exportResume,
  fetchChatSession,
  fetchChatSessions,
  fetchJobs,
  generateResumeStream,
  parseResumeUpload,
  rewriteReviewItem,
  sendChatStream,
  updateChatSession,
  fetchMemoryConfig,
  isAbortError,
  fetchPendingMemoryUpdates,
  updateMemoryConfig,
} from '../lib/api';
import { normalizeTargetRole } from '../lib/targetRole';
import { useChatContext, type MessageMeta } from '../lib/chatContext';
import { syncWorkflowStoresFromChatResume } from '../lib/syncWorkflowStoresFromChatResume';
import type {
  ChatAction,
  ChatSessionSummary,
  CitationSource,
  MatchItem,
  ResumeResponse,
  ResumeReviewDecision,
  ResumeReviewItem,
  ResumeUploadResponse,
} from '../lib/types';
import { cn, extractResumeSnapshot, finalizeTrace, upsertTraceStep } from '../lib/utils';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '../components/ui/card';
import { Input } from '../components/ui/input';
import { Textarea } from '../components/ui/textarea';
import { MatchListPageBar, MATCH_LIST_PAGE_SIZE, sliceMatchPage } from '../components/MatchListPageBar';
import { jobBasicsPreviewLines } from '../lib/jobTreatment';
import { MatchTreatmentDetailTrigger } from '../components/MatchTreatmentDetail';
import { ResumeLivePreview } from '../components/ResumeLivePreview';
import { TraceTimeline } from '../components/TraceTimeline';
import { SearchableSelect } from '../components/SearchableSelect';
import { SessionDrawer } from '../components/SessionDrawer';
import { PendingUpdateCard } from '../components/PendingUpdateCard';
import { VoiceInputButton } from '../components/VoiceInputButton';

type InterviewEntryChoice = {
  msg?: MessageMeta;
  prompt?: string;
  interviewConfig?: ChatAction['interviewConfig'];
};

type ConfirmedChatAction = {
  confirmationId?: string | null;
  actionType: string;
  deliveryMode?: 'chat_quick' | 'page_structured';
  interviewConfig?: ChatAction['interviewConfig'];
};

type ChatResumeReviewMeta = MessageMeta & {
  resumeReviewDecisions?: Record<string, 'accept' | 'reject' | 'supplement'>;
  resumeSupplementTexts?: Record<string, string>;
};

type InterviewRecommendationConfig = NonNullable<ChatAction['interviewConfig']>;
type InterviewRecommendationType = NonNullable<InterviewRecommendationConfig['interviewType']>;
type InterviewFlowExtra = {
  targetJobId?: string;
  matchedJob?: { id: string; title: string; company: string; city: string };
  targetRole?: string;
  interviewConfig?: ChatAction['interviewConfig'];
};

type MemoryUpdateItem = {
  id: number;
  path: string;
  sourceType: string;
  operation: string;
  reason: string;
  status: string;
  confidence?: number | null;
  newValue?: unknown;
  oldValue?: unknown;
  evidence?: string[];
  createdAt?: string;
};

const CHAT_INTERVIEW_MIN_ROUNDS = 3;
const CHAT_INTERVIEW_MAX_ROUNDS = 20;

const INTERVIEW_TYPE_LABELS: Record<InterviewRecommendationType, string> = {
  simple: '通用面试',
  project_deep_dive: '项目深挖',
  technical_basic: '技术基础',
  behavioral: '行为面试',
  system_design: '系统设计',
};

function interviewTypeLabel(type?: InterviewRecommendationConfig['interviewType']) {
  return type ? (INTERVIEW_TYPE_LABELS[type] ?? '通用面试') : '通用面试';
}

function clampChatInterviewRounds(value: unknown) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return 7;
  return Math.max(CHAT_INTERVIEW_MIN_ROUNDS, Math.min(CHAT_INTERVIEW_MAX_ROUNDS, Math.round(parsed)));
}

function normalizeInterviewConfig(config?: ChatAction['interviewConfig']): InterviewRecommendationConfig {
  return {
    ...(config ?? {}),
    interviewType: config?.interviewType ?? 'simple',
    rounds: clampChatInterviewRounds(config?.rounds ?? 7),
    focusInstructions: Array.isArray(config?.focusInstructions)
      ? config.focusInstructions.map((item) => String(item).trim()).filter(Boolean)
      : [],
    useInterviewMemory: config?.useInterviewMemory ?? true,
  };
}

function buildInterviewConfigFromMatch(item: MatchItem): InterviewRecommendationConfig {
  const skills = (item.job.skills ?? [])
    .map((skill) => String(skill).trim())
    .filter(Boolean)
    .slice(0, 5);
  const focusInstructions = [
    `目标岗位：${item.job.title}`,
    item.job.company ? `目标公司：${item.job.company}` : '',
    skills.length ? `岗位技能：${skills.join('、')}` : '',
  ].filter(Boolean);

  return {
    interviewType: 'project_deep_dive',
    rounds: 7,
    targetRole: item.job.title,
    targetCompany: item.job.company,
    focusInstructions,
    recommendationReason: '基于当前匹配岗位生成面试配置',
    useInterviewMemory: true,
  };
}

function createInterviewLaunchId(sessionId: number | null, prompt?: string) {
  const randomId =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  return `chat-${sessionId ?? 'new'}-${randomId}-${(prompt ?? '').slice(0, 24)}`;
}

function readNowMs() {
  return typeof performance !== 'undefined' ? performance.now() : Date.now();
}

const FLOW_LABELS: Record<string, { label: string; icon: typeof Target; path: string }> = {
  match_jobs: { label: '岗位匹配', icon: Target, path: '/match' },
  generate_resume: { label: '简历优化', icon: FileText, path: '/resume' },
  start_interview: { label: '模拟面试', icon: Sparkles, path: '/interview' },
  search_jobs: { label: '搜索岗位', icon: BriefcaseBusiness, path: '/match' },
  get_job_detail: { label: '查看岗位', icon: BriefcaseBusiness, path: '/match' },
  search_external_jobs: { label: '外部岗位', icon: BriefcaseBusiness, path: '/match' },
  fetch_job_jd: { label: '岗位 JD', icon: BriefcaseBusiness, path: '/match' },
};

/** 助手气泡内快捷按钮：始终用中文，避免后端仍返回英文 tool 描述 */
const SPECIALIST_LABELS: Record<string, string> = {
  match: '岗位匹配专员',
  resume: '简历优化专员',
  chat: '对话助手',
  orchestrator: '求职主控',
  research: '资料检索',
  memory: '上下文整理',
  workflow: '工作流执行',
};

const HANDOFF_MESSAGES: Record<string, string> = {
  handoff_resume: '请简历优化专员根据刚才的匹配结果，帮我优化简历',
  handoff_interview: '请针对刚才匹配的岗位，帮我开始模拟面试',
  handoff_match: '请岗位匹配专员帮我重新匹配岗位',
};

const ACTION_BUTTON_LABEL_ZH: Record<string, string> = {
  match_jobs: '岗位匹配',
  generate_resume: '简历优化',
  start_interview: '模拟面试',
  handoff_resume: '交给简历专员优化',
  handoff_interview: '开始模拟面试',
  handoff_match: '重新匹配岗位',
  search_jobs: '搜索本地岗位',
  search_external_jobs: '检索外部岗位',
  get_job_detail: '查看岗位详情',
  fetch_job_jd: '拉取岗位 JD',
  search_interview_experiences: '检索面经',
  search_interview_questions: '检索面试题库',
  read_portrait: '读取画像',
  web_search: '联网搜索',
};

function actionButtonLabel(action: ChatAction): string {
  if (action.actionType.startsWith('confirm_tool:')) {
    return action.description || '确认执行';
  }
  return ACTION_BUTTON_LABEL_ZH[action.actionType] ?? action.description;
}

const QUICK_PROMPTS = [
  { label: '帮我匹配适合的岗位', message: '我想看看哪些岗位适合我，帮我做岗位匹配', icon: Target },
  { label: '优化我的简历', message: '帮我优化一下简历，让表达更贴近目标岗位', icon: FileText },
  { label: '开始模拟面试', message: '我想练习面试，开始模拟面试吧', icon: Bot },
];

const CHAT_RUNNING_STEPS = [
  { step: 'agent.bootstrap', summary: '正在理解你的需求…' },
  { step: 'agent.plan', summary: '正在制定执行计划…' },
];

function hasRichMessageData(message: MessageMeta) {
  return Boolean(message.actions?.length || message.matchData || message.resumeData || message.interviewData);
}

function enrichAssistantMessage(message: MessageMeta, response: Awaited<ReturnType<typeof sendChatStream>>) {
  return {
    ...message,
    actions: response.actions,
    activeSpecialist: response.activeSpecialist ?? undefined,
    matchData: response.match ?? undefined,
    resumeData: response.resume ?? undefined,
    interviewData: response.interview ?? undefined,
    sources: response.sources ?? undefined,
  };
}

function hasCitationTokens(content?: string | null) {
  const text = String(content ?? '');
  return /\[\^\d+\]/.test(text) || /\[\[\^\d+\]\]\(/.test(text) || /(^|[^\]!])\[\d+\](?!\()/.test(text);
}

function shouldPreserveStreamingCitations(
  streamingContent: string,
  finalContent: string,
  sources?: Awaited<ReturnType<typeof sendChatStream>>['sources'],
) {
  return Boolean(sources?.length && hasCitationTokens(streamingContent) && !hasCitationTokens(finalContent));
}

function mergePreservedMessageMeta(serverMessages: MessageMeta[], localMessages: MessageMeta[]) {
  return serverMessages.map((serverMessage, index) => {
    const localMessage = localMessages[index];
    if (
      localMessage &&
      localMessage.role === serverMessage.role &&
      localMessage.content === serverMessage.content &&
      hasRichMessageData(localMessage)
    ) {
      return {
        ...serverMessage,
        actions: localMessage.actions,
        matchData: localMessage.matchData,
        resumeData: localMessage.resumeData,
        interviewData: localMessage.interviewData,
      };
    }
    return serverMessage;
  });
}

/** 从服务端 matchResult 重建富消息数据，直接挂到最近一条 assistant 消息上（不再依赖关键词匹配） */
function reconstructRichDataFromSession(
  messages: MessageMeta[],
  session: Awaited<ReturnType<typeof fetchChatSession>>,
): MessageMeta[] {
  const matchResult = session.matchResult ?? null;
  if (!matchResult || !matchResult.matches?.length) return messages;

  // 每个 session 最多保存一次 match_jobs 结果（tool_results 按工具名覆盖），
  // 直接挂到最近一条 assistant 消息上，避免关键词匹配漏掉。
  const enriched = messages.map((msg) => ({ ...msg }));

  for (let i = enriched.length - 1; i >= 0; i--) {
    const msg = enriched[i];
    if (msg.role === 'assistant' && !msg.matchData) {
      msg.matchData = matchResult;
      break;
    }
  }
  return enriched;
}

/** 从服务端 resumeResult 重建简历富消息数据，挂到最近一条没有 resumeData 的 assistant 消息上 */
function reconstructResumeDataFromSession(
  messages: MessageMeta[],
  session: Awaited<ReturnType<typeof fetchChatSession>>,
): MessageMeta[] {
  const resumeResult = session.resumeResult ?? null;
  if (!resumeResult || !resumeResult.structuredResume) return messages;

  const enriched = messages.map((msg) => ({ ...msg, actions: msg.actions ? [...msg.actions] : undefined }));

  for (let i = enriched.length - 1; i >= 0; i--) {
    const msg = enriched[i];
    if (msg.role === 'assistant' && !msg.resumeData) {
      msg.resumeData = resumeResult;
      // 同时补充动作按钮，使 resume 卡片和入口按钮可见
      if (!msg.actions?.some((a) => a.actionType === 'generate_resume')) {
        msg.actions = [...(msg.actions ?? []), { actionType: 'generate_resume', description: '简历优化' }];
      }
      break;
    }
  }
  return enriched;
}

/** 从服务端恢复专员徽章与 handoff 快捷按钮 */
function reconstructSpecialistFromSession(
  messages: MessageMeta[],
  session: Awaited<ReturnType<typeof fetchChatSession>>,
): MessageMeta[] {
  const specialist = session.activeSpecialist;
  const actions = session.suggestedActions;
  if (!specialist && !actions?.length) {
    return messages;
  }

  const enriched = messages.map((msg) => ({ ...msg, actions: msg.actions ? [...msg.actions] : undefined }));
  for (let i = enriched.length - 1; i >= 0; i--) {
    const msg = enriched[i];
    if (msg.role !== 'assistant') {
      continue;
    }
    if (specialist && !msg.activeSpecialist) {
      msg.activeSpecialist = specialist;
    }
    if (actions?.length && !msg.actions?.length) {
      msg.actions = actions;
    }
    break;
  }
  return enriched;
}

function isMeaningfulTargetRole(value?: string | null) {
  const text = String(value ?? '').trim();
  return (
    Boolean(text) &&
    !text.includes('性别:') &&
    !text.includes('出生年月') &&
    !text.includes('个人主⻚') &&
    text.length <= 60
  );
}

function normalizeProfileTargetRole(session: Awaited<ReturnType<typeof fetchChatSession>>) {
  const displayRole = isMeaningfulTargetRole(session.displayProfile?.targetRole)
    ? session.displayProfile?.targetRole
    : '';
  if (displayRole) {
    return normalizeTargetRole(displayRole);
  }
  return '';
}

function normalizeProfileSkills(session: Awaited<ReturnType<typeof fetchChatSession>>) {
  const source = session.displayProfile?.skills ?? [];
  return Array.from(new Set(source.map((skill) => String(skill).trim()).filter((skill) => skill.length > 0))).slice(
    0,
    12,
  );
}

function buildProfileFromSession(session: Awaited<ReturnType<typeof fetchChatSession>>) {
  const hasResumeBody = Boolean((session.resumeText ?? '').trim());
  return {
    name: session.displayProfile?.name || '',
    targetRole: normalizeProfileTargetRole(session),
    skills: normalizeProfileSkills(session),
    uploadFileName: session.displayProfile?.uploadFileName || undefined,
    resumeUploaded: Boolean(session.displayProfile?.resumeUploaded) || hasResumeBody,
  };
}

function hasMeaningfulProfile(profile: {
  name: string;
  targetRole: string;
  skills: string[];
  resumeUploaded: boolean;
}) {
  return Boolean(profile.name || profile.targetRole || profile.skills.length || profile.resumeUploaded);
}

export function ChatPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const {
    messages,
    setMessages,
    profile,
    setProfile,
    resumeText,
    setResumeText,
    sessionId,
    setSessionId,
    streamTrace,
    setStreamTrace,
    chatDurationMs,
    setChatDurationMs,
    loading,
    setLoading,
    uploadingResume,
    setUploadingResume,
    input,
    setInput,
    clearAll,
    bumpWorkflowResumeSync,
    agentPreferences,
    setAgentPreferences,
  } = useChatContext();

  const [jobs, setJobsList] = useState<{ id: string; title: string }[]>([]);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [sessionsError, setSessionsError] = useState('');
  const [editingSessionId, setEditingSessionId] = useState<number | null>(null);
  const [editingSessionTitle, setEditingSessionTitle] = useState('');
  const [savingSessionId, setSavingSessionId] = useState<number | null>(null);
  const [showSessionDrawer, setShowSessionDrawer] = useState(false);
  const [loadingSession, setLoadingSession] = useState(false);
  const [pendingMemoryUpdates, setPendingMemoryUpdates] = useState<MemoryUpdateItem[]>([]);
  const [pendingMemoryLoading, setPendingMemoryLoading] = useState(false);
  const [pendingMemoryError, setPendingMemoryError] = useState('');
  const [memoryConfigEnabled, setMemoryConfigEnabled] = useState(true);
  const [profileWriteEnabled, setProfileWriteEnabled] = useState(true);
  const [memoryConfigLoading, setMemoryConfigLoading] = useState(false);
  const [memoryConfigSaving, setMemoryConfigSaving] = useState(false);
  const [isDraggingResume, setIsDraggingResume] = useState(false);
  const [profileReady, setProfileReady] = useState(false);
  const [interviewEntryChoice, setInterviewEntryChoice] = useState<InterviewEntryChoice | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const chatStreamAbortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const roleOptions = useMemo(() => jobs.map((job) => ({ value: job.title, label: job.title })), [jobs]);

  const interviewResultInjected = useRef(false);
  const initialSessionLoaded = useRef(false);

  const refreshSessions = useCallback(async () => {
    setSessionsLoading(true);
    setSessionsError('');
    try {
      const fetched = await fetchChatSessions();
      setSessions(fetched);
      return fetched;
    } catch {
      setSessionsError('历史会话加载失败，请稍后重试。');
      return [];
    } finally {
      setSessionsLoading(false);
    }
  }, []);

  const refreshPendingMemoryUpdates = useCallback(async () => {
    setPendingMemoryLoading(true);
    setPendingMemoryError('');
    try {
      const fetched = await fetchPendingMemoryUpdates();
      setPendingMemoryUpdates(
        fetched.map((item) => ({
          id: item.id,
          path: item.path,
          sourceType: item.sourceType,
          operation: item.operation,
          reason: item.reason,
          status: item.status,
          confidence: item.confidence,
          newValue: item.newValue,
          oldValue: item.oldValue,
          evidence: item.evidence,
        })),
      );
    } catch {
      setPendingMemoryError('待确认记忆加载失败，请稍后重试。');
    } finally {
      setPendingMemoryLoading(false);
    }
  }, []);

  const refreshMemoryConfig = useCallback(async () => {
    setMemoryConfigLoading(true);
    try {
      const config = await fetchMemoryConfig();
      setMemoryConfigEnabled(config.sharedMemory);
      setProfileWriteEnabled(config.profileWrite);
    } catch {
      // ignore
    } finally {
      setMemoryConfigLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshMemoryConfig();
  }, [refreshMemoryConfig]);

  const applySession = useCallback(
    (
      session: Awaited<ReturnType<typeof fetchChatSession>>,
      options?: { preserveRichMessages?: boolean; preserveStreamTrace?: boolean },
    ) => {
      setSessionId(session.sessionId);
      const sessionMessages: MessageMeta[] = session.messages.map((m) => ({ role: m.role, content: m.content }));
      setMessages((prev) => {
        const merged = options?.preserveRichMessages
          ? mergePreservedMessageMeta(sessionMessages, prev)
          : sessionMessages;
        let result = reconstructRichDataFromSession(merged, session);
        result = reconstructResumeDataFromSession(result, session);
        result = reconstructSpecialistFromSession(result, session);
        return result;
      });
      setResumeText(session.resumeText ?? null);
      if (!options?.preserveStreamTrace) {
        setStreamTrace([]);
        setChatDurationMs(null);
      }
      setProfile(buildProfileFromSession(session));
      setMemoryConfigEnabled(session.memorySharingEnabled ?? true);
      setProfileWriteEnabled(session.profileWriteEnabled ?? true);
      if (session.agentPreferences?.crossSessionRetrievalEnabled !== undefined) {
        setAgentPreferences((prev) => ({
          ...prev,
          crossSessionRetrievalEnabled: session.agentPreferences!.crossSessionRetrievalEnabled,
        }));
      }
      setProfileReady(true);
    },
    [setAgentPreferences, setChatDurationMs, setMessages, setProfile, setResumeText, setSessionId, setStreamTrace],
  );

  const handleToggleMemoryConfig = useCallback(async () => {
    setMemoryConfigSaving(true);
    try {
      const nextSharedMemory = !memoryConfigEnabled;
      const next = await updateMemoryConfig({ sharedMemory: nextSharedMemory });
      setMemoryConfigEnabled(next.sharedMemory);
      setProfileWriteEnabled(next.profileWrite);
      if (sessionId) {
        const updated = await updateChatSession(sessionId, { memorySharingEnabled: nextSharedMemory });
        if ('memorySharingEnabled' in updated && typeof updated.memorySharingEnabled === 'boolean') {
          setMemoryConfigEnabled(updated.memorySharingEnabled);
        }
        const session = await fetchChatSession(sessionId);
        applySession(session, { preserveRichMessages: true, preserveStreamTrace: true });
      }
    } finally {
      setMemoryConfigSaving(false);
    }
  }, [applySession, memoryConfigEnabled, sessionId]);

  const handleToggleProfileWrite = useCallback(async () => {
    setMemoryConfigSaving(true);
    try {
      const nextProfileWrite = !profileWriteEnabled;
      const next = await updateMemoryConfig({ profileWrite: nextProfileWrite });
      setMemoryConfigEnabled(next.sharedMemory);
      setProfileWriteEnabled(next.profileWrite);
      if (sessionId) {
        const updated = await updateChatSession(sessionId, { profileWriteEnabled: nextProfileWrite });
        if ('profileWriteEnabled' in updated && typeof updated.profileWriteEnabled === 'boolean') {
          setProfileWriteEnabled(updated.profileWriteEnabled);
        }
        const session = await fetchChatSession(sessionId);
        applySession(session, { preserveRichMessages: true, preserveStreamTrace: true });
      }
    } finally {
      setMemoryConfigSaving(false);
    }
  }, [applySession, profileWriteEnabled, sessionId]);

  const visibleSessions = useMemo(() => {
    if (!sessionId || sessions.some((item) => item.id === sessionId)) {
      return sessions;
    }
    const firstUserMessage = messages.find((message) => message.role === 'user')?.content.trim();
    const latestAssistantMessage = [...messages]
      .reverse()
      .find((message) => message.role === 'assistant')
      ?.content.trim();
    return [
      {
        id: sessionId,
        candidateId: null,
        title: firstUserMessage ? firstUserMessage.slice(0, 36) : `Session ${sessionId}`,
        summary: latestAssistantMessage ? latestAssistantMessage.slice(0, 80) : '',
        archivedAt: null,
        pinnedAt: null,
        stage: null,
        tags: [],
        createdAt: '',
        updatedAt: '',
      },
      ...sessions,
    ];
  }, [messages, sessionId, sessions]);

  useEffect(() => {
    // 只在组件首次挂载时执行一次会话恢复，避免 loading/messages 变化时重复触发
    // 导致正在进行的会话被自动恢复逻辑覆盖为其他会话
    if (initialSessionLoaded.current) {
      return;
    }
    initialSessionLoaded.current = true;

    async function restoreLatestSession() {
      try {
        if (sessionId) {
          // 已有 sessionId：恢复该会话并拉取会话列表
          const [session] = await Promise.all([fetchChatSession(sessionId), refreshSessions()]);
          applySession(session, { preserveRichMessages: true, preserveStreamTrace: true });
          void refreshPendingMemoryUpdates();
          return;
        }
        if (messages.length > 0) {
          // 有消息但没有 sessionId（极少见）：只刷新会话列表
          void refreshSessions().finally(() => setProfileReady(true));
          return;
        }
        // 全空状态：自动加载最近一条历史会话
        const fetched = await refreshSessions();
        const target = fetched[0];
        if (!target) {
          setProfileReady(true);
          void refreshPendingMemoryUpdates();
          return;
        }
        const session = await fetchChatSession(target.id);
        applySession(session);
        void refreshPendingMemoryUpdates();
      } catch {
        setProfileReady(true);
        void refreshPendingMemoryUpdates();
      }
    }

    void restoreLatestSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []); // 故意空依赖：只在挂载时执行一次，防止 loading/sessionId 变化触发重复加载

  // 处理从子页面返回：只注入面试结果，不再自动继续
  useEffect(() => {
    const state = location.state as {
      fromChat?: boolean;
      interviewResult?: {
        status: string;
        overallScore: number | null;
        reflection?: { weakPoints: string[]; suggestions: string; nextFocus: string };
      };
    } | null;

    if (!state?.fromChat) {
      return;
    }

    if (state?.interviewResult && !interviewResultInjected.current) {
      interviewResultInjected.current = true;
      const result = state.interviewResult;
      const score = result.overallScore;
      const reflection = result.reflection;
      const parts = [score != null ? `模拟面试已完成，最终得分：${score}分。` : '模拟面试已结束（本轮无数值评分）。'];
      if (reflection) {
        if (reflection.weakPoints.length > 0) {
          parts.push(`薄弱点：${reflection.weakPoints.join('、')}`);
        }
        if (reflection.suggestions) {
          parts.push(`改进建议：${reflection.suggestions}`);
        }
      }
      setMessages((prev) => [...prev, { role: 'assistant', content: parts.join('\n') }]);
    }

    if (state?.interviewResult) {
      window.history.replaceState({}, '');
    }
  }, [location.state, setMessages]);

  const loadJobs = useCallback(async () => {
    if (jobs.length > 0) {
      return;
    }
    try {
      const fetched = await fetchJobs();
      setJobsList(fetched.map((j: { id: string; title: string }) => ({ id: j.id, title: j.title })));
    } catch {
      // ignore
    }
  }, [jobs]);

  async function handleUploadResume(file: File) {
    setUploadingResume(true);
    setMessages((prev) => [
      ...prev,
      {
        role: 'assistant',
        content: `正在解析「${file.name}」… 完成后即可直接说「帮我匹配岗位」或「优化简历」。`,
      },
    ]);
    try {
      const result: ResumeUploadResponse = await parseResumeUpload(file, profile.targetRole || undefined, sessionId, {
        quick: true,
      });
      if (result.sessionId) {
        setSessionId(result.sessionId);
        setProfile((prev) => ({
          ...prev,
          name: prev.name || '同学',
          uploadFileName: file.name,
          resumeUploaded: true,
        }));
        void fetchChatSession(result.sessionId)
          .then((session) => {
            const sessionProfile = buildProfileFromSession(session);
            setProfile((prev) => ({
              ...prev,
              name: sessionProfile.name || prev.name,
              targetRole: sessionProfile.targetRole,
              skills: sessionProfile.skills,
              uploadFileName: file.name,
              resumeUploaded: true,
            }));
          })
          .catch(() => undefined);
      } else {
        setProfile((prev) => ({
          ...prev,
          name: prev.name || '同学',
          uploadFileName: file.name,
          resumeUploaded: true,
        }));
      }
      void refreshSessions();
      void refreshPendingMemoryUpdates();
      setResumeText(result.extractedText);
      syncWorkflowStoresFromChatResume(result, file.name, {
        targetRoleHint: profile.targetRole?.trim() || undefined,
      });
      bumpWorkflowResumeSync();
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: `简历「${file.name}」已上传并解析成功，已更新当前会话画像；涉及长期画像的改动会先进入右侧“待确认记忆更新”，确认后才会写入长期档案。现在你可以告诉我想做什么了！`,
          actions: [
            { actionType: 'match_jobs', description: '帮我匹配适合的岗位' },
            { actionType: 'generate_resume', description: '优化我的简历' },
            { actionType: 'start_interview', description: '开始模拟面试' },
          ],
        },
      ]);
    } catch {
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', content: '简历上传失败，请稍后再试，或直接在下方描述你的情况。' },
      ]);
    } finally {
      setUploadingResume(false);
    }
  }

  async function handleSend(
    message?: string,
    options?: { bypassInterviewChoice?: boolean; confirmedAction?: ConfirmedChatAction },
  ) {
    const text = message ?? input.trim();
    if (!text || loading || loadingSession) {
      return;
    }
    setInput('');
    setMessages((prev) => [
      ...prev,
      { role: 'user', content: text },
      { role: 'assistant', content: '', streaming: true },
    ]);
    setLoading(true);
    setStreamTrace([]);
    setChatDurationMs(null);
    const startedAt = readNowMs();
    const abortController = new AbortController();
    chatStreamAbortRef.current = abortController;
    const updateStreamingAssistant = (updater: (message: MessageMeta) => MessageMeta) => {
      setMessages((prev) => {
        const next = [...prev];
        let targetIndex = -1;
        for (let index = next.length - 1; index >= 0; index -= 1) {
          if (next[index].role === 'assistant' && next[index].streaming) {
            targetIndex = index;
            break;
          }
        }
        if (targetIndex === -1) {
          for (let index = next.length - 1; index >= 0; index -= 1) {
            if (next[index].role === 'assistant') {
              targetIndex = index;
              break;
            }
          }
        }
        if (targetIndex === -1) {
          return prev;
        }
        next[targetIndex] = updater(next[targetIndex]);
        return next;
      });
    };

    try {
      const hasSidebarProfile = Boolean(profile.targetRole?.trim()) || profile.skills.length > 0;
      const response = await sendChatStream(
        {
          message: text,
          sessionId: sessionId ?? undefined,
          resumeText: resumeText ?? undefined,
          ...(hasSidebarProfile
            ? {
                candidate: {
                  name: profile.name?.trim() || '同学',
                  targetRole: normalizeTargetRole(profile.targetRole?.trim() || ''),
                  skills: profile.skills,
                  projects: [],
                  summary: resumeText ? resumeText.slice(0, 4000) : undefined,
                },
              }
            : {}),
          ...(options?.confirmedAction ? { confirmedAction: options.confirmedAction } : {}),
          crossSessionRetrievalEnabled: agentPreferences.crossSessionRetrievalEnabled,
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
          onDelta: (delta) => {
            if (!delta) {
              return;
            }
            updateStreamingAssistant((current) => ({
              ...current,
              content: `${current.content}${delta}`,
            }));
          },
          signal: abortController.signal,
        },
      );

      if (response.sessionId) {
        setSessionId(response.sessionId);
        void fetchChatSession(response.sessionId)
          .then((session) => {
            const sessionProfile = buildProfileFromSession(session);
            if (hasMeaningfulProfile(sessionProfile)) {
              setProfile((prev) => ({
                ...prev,
                ...sessionProfile,
              }));
            }
          })
          .catch(() => undefined);
      }

      setStreamTrace((current) => finalizeTrace(current, response.trace));
      // 在对话气泡中展示完整回复 + 内嵌操作按钮（不再自动跳转）
      updateStreamingAssistant((current) => {
        const finalContent = shouldPreserveStreamingCitations(current.content, response.message, response.sources)
          ? current.content
          : response.message;
        return enrichAssistantMessage({ role: 'assistant', content: finalContent, streaming: false }, response);
      });
      const assistantMessage = enrichAssistantMessage(
        { role: 'assistant', content: response.message, streaming: false },
        response,
      );
      const asksInterviewEntryChoice =
        response.actions.length === 1 && response.actions[0]?.actionType === 'start_interview' && !response.interview;
      if (asksInterviewEntryChoice && !options?.confirmedAction) {
        setInterviewEntryChoice({
          prompt: text,
          msg: assistantMessage,
          interviewConfig: response.actions[0].interviewConfig,
        });
      }
      void refreshSessions();
      void refreshPendingMemoryUpdates();
    } catch (error) {
      if (abortController.signal.aborted || isAbortError(error)) {
        updateStreamingAssistant((current) => ({
          ...current,
          content: current.content.trim() ? current.content : '已停止生成。',
          streaming: false,
        }));
      } else {
        updateStreamingAssistant(() => ({
          role: 'assistant',
          content: '抱歉，处理时出现了问题，请稍后再试。',
          streaming: false,
        }));
      }
    } finally {
      if (chatStreamAbortRef.current === abortController) {
        chatStreamAbortRef.current = null;
      }
      setChatDurationMs(readNowMs() - startedAt);
      setLoading(false);
      inputRef.current?.focus();
    }
  }

  function handleNewSession() {
    clearAll();
    setSessionId(null);
    setMessages([]);
    setStreamTrace([]);
    setChatDurationMs(null);
    inputRef.current?.focus();
  }

  async function handleRestoreSession(id: number) {
    if (loading || loadingSession) {
      return;
    }
    setLoadingSession(true);
    try {
      applySession(await fetchChatSession(id), { preserveRichMessages: true });
    } finally {
      setLoadingSession(false);
      inputRef.current?.focus();
    }
  }

  const cannotDeleteAll =
    loading || loadingSession || sessionsLoading || uploadingResume || savingSessionId !== null || !profileReady;

  async function handleDeleteAllSessions() {
    if (cannotDeleteAll) return;
    if (
      !window.confirm(
        '永久删除此工作区的所有会话（含置顶和归档）？进行中的关联面试将结束，简历、面试记录和长期记忆将保留。此操作无法撤销。',
      )
    )
      return;
    setLoadingSession(true);
    try {
      await deleteAllChatSessions();
      setSessions([]);
      setSessionsError('');
      setEditingSessionId(null);
      setInterviewEntryChoice(null);
      handleNewSession();
    } catch {
      setSessionsError('删除所有会话失败，请重试。');
    } finally {
      setLoadingSession(false);
    }
  }

  async function handleDeleteSession(id: number) {
    if (loading || loadingSession) {
      return;
    }
    setLoadingSession(true);
    try {
      await deleteChatSession(id);
      const fetched = await refreshSessions();
      if (id !== sessionId) {
        return;
      }
      const next = fetched.find((item) => item.id !== id);
      if (next) {
        applySession(await fetchChatSession(next.id));
      } else {
        clearAll();
        setSessionId(null);
        setMessages([]);
        setStreamTrace([]);
        setChatDurationMs(null);
      }
    } finally {
      setLoadingSession(false);
      inputRef.current?.focus();
    }
  }

  async function handleArchiveSession(id: number) {
    if (loading || loadingSession) {
      return;
    }
    setLoadingSession(true);
    try {
      await archiveChatSession(id);
      const fetched = await refreshSessions();
      if (id !== sessionId) {
        return;
      }
      const next = fetched.find((item) => item.id !== id);
      if (next) {
        applySession(await fetchChatSession(next.id));
      } else {
        clearAll();
        setSessionId(null);
        setMessages([]);
        setStreamTrace([]);
        setChatDurationMs(null);
      }
    } finally {
      setLoadingSession(false);
      inputRef.current?.focus();
    }
  }

  async function handleTogglePinSession(item: ChatSessionSummary) {
    if (loading || loadingSession || savingSessionId) {
      return;
    }
    setSavingSessionId(item.id);
    try {
      await updateChatSession(item.id, { pinned: !item.pinnedAt });
      void refreshSessions();
    } finally {
      setSavingSessionId(null);
    }
  }

  function beginRenameSession(item: ChatSessionSummary) {
    setEditingSessionId(item.id);
    setEditingSessionTitle(item.title || `Session ${item.id}`);
  }

  async function submitRenameSession(id: number) {
    const title = editingSessionTitle.trim();
    if (!title) {
      return;
    }
    setSavingSessionId(id);
    try {
      const updated = await updateChatSession(id, { title });
      setSessions((prev) => prev.map((item) => (item.id === id ? { ...item, ...updated } : item)));
      setEditingSessionId(null);
      setEditingSessionTitle('');
    } finally {
      setSavingSessionId(null);
    }
  }

  function handleAction(action: ChatAction, msg?: MessageMeta) {
    if (action.actionType === 'start_interview') {
      setInterviewEntryChoice({ msg, interviewConfig: action.interviewConfig });
      return;
    }
    if (action.actionType.startsWith('handoff_')) {
      void handleSend(HANDOFF_MESSAGES[action.actionType] ?? action.description);
      return;
    }
    if (action.actionType.startsWith('confirm_tool:')) {
      void handleSend(action.description || '确认执行', {
        confirmedAction: { actionType: action.actionType, confirmationId: action.confirmationId },
      });
      return;
    }
    const labels: Record<string, string> = {
      match_jobs: '帮我做岗位匹配',
      generate_resume: '帮我优化简历',
      search_jobs: '帮我搜索岗位',
      get_job_detail: '查看岗位详情',
    };
    void handleSend(labels[action.actionType] ?? action.description);
  }

  function buildFlowState(
    actionType: string,
    msg?: MessageMeta,
    interviewConfig?: ChatAction['interviewConfig'],
    flowExtra?: InterviewFlowExtra,
  ) {
    const effectiveInterviewConfig = interviewConfig ?? flowExtra?.interviewConfig;
    const state: Record<string, unknown> = { fromChat: true, reset: true };
    if (sessionId) {
      state.chatSessionId = sessionId;
    }
    if (profile.targetRole) {
      state.targetRole = profile.targetRole;
    }
    if (resumeText) {
      state.resumeText = resumeText;
    }
    if (profile.skills.length) {
      state.skills = profile.skills;
    }
    const dataSource: ChatResumeReviewMeta | undefined = msg;
    if (actionType === 'generate_resume' && dataSource?.resumeData) {
      state.resumeResult = dataSource.resumeData;
      if (dataSource.resumeReviewDecisions) {
        state.resumeReviewDecisions = dataSource.resumeReviewDecisions;
      }
      if (dataSource.resumeSupplementTexts) {
        state.resumeSupplementTexts = dataSource.resumeSupplementTexts;
      }
    }
    if (actionType === 'match_jobs' && dataSource?.matchData) {
      state.matchResult = dataSource.matchData;
    }
    if (actionType === 'start_interview' && dataSource?.interviewData) {
      state.interviewData = dataSource.interviewData;
    }
    if (actionType === 'start_interview' && effectiveInterviewConfig) {
      state.recommendedInterviewType = effectiveInterviewConfig.interviewType;
      state.recommendedInterviewReason = effectiveInterviewConfig.recommendationReason;
      state.recommendedRounds = effectiveInterviewConfig.rounds;
      state.recommendedFocusInstructions = effectiveInterviewConfig.focusInstructions;
      state.recommendedCustomInstructions = effectiveInterviewConfig.customInstructions;
      state.recommendedTargetCompany = effectiveInterviewConfig.targetCompany;
      state.recommendedUseInterviewMemory = effectiveInterviewConfig.useInterviewMemory ?? true;
      if (effectiveInterviewConfig.targetRole) {
        state.targetRole = effectiveInterviewConfig.targetRole;
      }
    }
    if (flowExtra?.targetJobId) {
      state.targetJobId = flowExtra.targetJobId;
    }
    if (flowExtra?.matchedJob) {
      state.matchedJob = flowExtra.matchedJob;
    }
    if (flowExtra?.targetRole) {
      state.targetRole = flowExtra.targetRole;
    }
    return state;
  }

  function clearFlowSessionState(actionType: string) {
    const prefixMap: Record<string, string> = {
      match_jobs: 'jobagent:match:',
      generate_resume: 'jobagent:resume:',
      start_interview: 'jobagent:interview:',
    };
    const prefix = prefixMap[actionType];
    if (prefix) {
      Object.keys(window.sessionStorage)
        .filter((k) => k.startsWith(prefix))
        .forEach((k) => window.sessionStorage.removeItem(k));
    }
  }

  function navigateToInterviewPage(
    msg?: MessageMeta,
    prompt?: string,
    interviewConfig?: ChatAction['interviewConfig'],
  ) {
    clearFlowSessionState('start_interview');
    const interviewLaunchId = createInterviewLaunchId(sessionId, prompt);
    void navigate('/interview', {
      state: {
        ...buildFlowState('start_interview', msg, interviewConfig),
        launchMode: 'page_structured',
        originalPrompt: prompt,
        interviewLaunchId,
      },
    });
  }

  function updateInterviewChoiceConfig(next: Partial<InterviewRecommendationConfig>) {
    setInterviewEntryChoice((current) => {
      if (!current) {
        return current;
      }
      return {
        ...current,
        interviewConfig: {
          ...normalizeInterviewConfig(current.interviewConfig),
          ...next,
        },
      };
    });
  }

  function handleChooseChatInterview() {
    const pending = interviewEntryChoice;
    setInterviewEntryChoice(null);
    if (pending?.msg?.interviewData) {
      inputRef.current?.focus();
      return;
    }
    void handleSend(pending?.prompt || '开始模拟面试', {
      bypassInterviewChoice: true,
      confirmedAction: {
        actionType: 'start_interview',
        deliveryMode: 'chat_quick',
        interviewConfig: normalizeInterviewConfig(pending?.interviewConfig),
      },
    });
  }

  function handleChooseInterviewPage() {
    const pending = interviewEntryChoice;
    setInterviewEntryChoice(null);
    navigateToInterviewPage(pending?.msg, pending?.prompt, normalizeInterviewConfig(pending?.interviewConfig));
  }

  function handleNavigateToFlow(actionType: string, msg?: MessageMeta, flowExtra?: InterviewFlowExtra) {
    if (actionType === 'start_interview') {
      if (flowExtra?.targetJobId) {
        clearFlowSessionState('start_interview');
        void navigate('/interview', {
          state: {
            ...buildFlowState('start_interview', msg, undefined, flowExtra),
            launchMode: 'page_structured',
          },
        });
        return;
      }
      const action = msg?.actions?.find((item) => item.actionType === 'start_interview');
      setInterviewEntryChoice({ msg, interviewConfig: action?.interviewConfig });
      return;
    }
    const flow = FLOW_LABELS[actionType];
    if (!flow) {
      return;
    }
    clearFlowSessionState(actionType);
    void navigate(flow.path, { state: buildFlowState(actionType, msg, undefined, flowExtra) });
  }

  function handleSelectRole(role: string) {
    setProfile((prev) => ({ ...prev, targetRole: normalizeTargetRole(role) }));
    setProfileReady(true);
  }

  function isDraggingFile(event: DragEvent<HTMLElement>) {
    return Array.from(event.dataTransfer.types).includes('Files');
  }

  function handleResumeDragOver(event: DragEvent<HTMLElement>) {
    if (!isDraggingFile(event) || uploadingResume) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    setIsDraggingResume(true);
  }

  function handleResumeDragLeave(event: DragEvent<HTMLElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setIsDraggingResume(false);
    }
  }

  function handleResumeDrop(event: DragEvent<HTMLElement>) {
    if (!isDraggingFile(event)) {
      return;
    }
    event.preventDefault();
    setIsDraggingResume(false);
    const file = event.dataTransfer.files?.[0];
    if (file) {
      void handleUploadResume(file);
    }
  }

  return (
    <div className="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
      <Card className="flex min-w-0 flex-col">
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 space-y-0 border-b border-slate-100 pb-3.5">
          <div className="min-w-0">
            <CardTitle>智能对话</CardTitle>
            {profileReady && (profile.targetRole || profile.skills?.length || profile.resumeUploaded) ? (
              <p className="mt-1 text-xs leading-5 text-slate-500">
                {profile.targetRole ? (
                  <span>
                    目标 <strong className="font-medium text-slate-700">{profile.targetRole}</strong>
                  </span>
                ) : (
                  '未设目标岗位'
                )}
                {profile.skills?.length ? ` · ${profile.skills.length} 项技能` : ''}
                {profile.resumeUploaded ? ' · 已上传简历' : ''}
              </p>
            ) : null}
          </div>
          <div className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1">
            <span className="mr-1 text-xs text-slate-500">共享记忆</span>
            <button
              type="button"
              className={cn(
                'flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium transition-colors disabled:opacity-50',
                memoryConfigEnabled ? 'bg-emerald-50 text-emerald-700' : 'text-slate-500 hover:bg-white',
              )}
              onClick={() => {
                void handleToggleMemoryConfig();
              }}
              disabled={memoryConfigLoading || memoryConfigSaving}
              title={
                memoryConfigEnabled
                  ? '跨对话读取长期档案：已开启，新会话会自动带入长期画像。点击关闭。'
                  : '跨对话读取长期档案：已关闭，新会话不会带入长期画像。点击开启。'
              }
            >
              <span className={cn('size-1.5 rounded-full', memoryConfigEnabled ? 'bg-emerald-500' : 'bg-slate-300')} />
              读取
            </button>
            <button
              type="button"
              className={cn(
                'flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium transition-colors disabled:opacity-50',
                profileWriteEnabled ? 'bg-emerald-50 text-emerald-700' : 'text-slate-500 hover:bg-white',
              )}
              onClick={() => {
                void handleToggleProfileWrite();
              }}
              disabled={memoryConfigLoading || memoryConfigSaving}
              title={
                profileWriteEnabled
                  ? '本会话沉淀长期记忆：已开启，上传简历会生成待确认更新。点击关闭。'
                  : '本会话沉淀长期记忆：已关闭，上传简历仅影响当前会话。点击开启。'
              }
            >
              <span className={cn('size-1.5 rounded-full', profileWriteEnabled ? 'bg-emerald-500' : 'bg-slate-300')} />
              沉淀
            </button>
          </div>
        </CardHeader>
        <CardContent
          className="relative flex min-w-0 flex-1 flex-col gap-3 pt-4"
          onDragEnter={handleResumeDragOver}
          onDragOver={handleResumeDragOver}
          onDragLeave={handleResumeDragLeave}
          onDrop={handleResumeDrop}
        >
          {isDraggingResume ? (
            <div className="pointer-events-none absolute inset-6 z-20 flex items-center justify-center rounded-2xl border border-dashed border-brand-400 bg-brand-50/95 px-6 text-center text-sm font-semibold text-brand-800 shadow-lg">
              松开即可上传简历文件
            </div>
          ) : null}
          <div
            className={cn(
              'flex min-h-[320px] max-h-[56vh] min-w-0 flex-1 flex-col space-y-4 overflow-y-auto overflow-x-hidden rounded-xl border border-slate-200/80 bg-slate-50/80 p-4 transition-colors',
              isDraggingResume && 'border-brand-400 bg-brand-50/80',
            )}
          >
            {messages.length === 0 && (
              <div className="my-auto flex flex-col items-center justify-center gap-4 py-10 text-center">
                <span className="flex size-12 items-center justify-center rounded-2xl bg-brand-50 text-brand-600 ring-1 ring-brand-100">
                  <Bot className="size-6" />
                </span>
                <div className="space-y-1.5">
                  <p className="text-base font-semibold text-slate-900">和求职助手聊一聊</p>
                  <p className="mx-auto max-w-sm text-sm leading-6 text-slate-500">
                    告诉我你想做什么，Agent 会自动识别意图并选择合适的工具帮你完成岗位匹配、简历优化或模拟面试。
                  </p>
                </div>
                <div className="mt-1 flex flex-wrap justify-center gap-2">
                  {QUICK_PROMPTS.map((prompt) => (
                    <button
                      key={prompt.label}
                      type="button"
                      className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition-colors hover:border-brand-300 hover:bg-brand-50 hover:text-brand-800 disabled:opacity-50"
                      onClick={() => {
                        if (prompt.label === '开始模拟面试') {
                          setInterviewEntryChoice({ prompt: prompt.message });
                          return;
                        }
                        void handleSend(prompt.message);
                      }}
                      disabled={loading}
                    >
                      <prompt.icon className="size-3.5 text-brand-600" />
                      {prompt.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((msg, idx) => (
              <MessageBubble
                key={idx}
                msg={msg}
                messageIndex={idx}
                loading={loading}
                sessionId={sessionId}
                resumeText={resumeText}
                profile={profile}
                onAction={handleAction}
                onNavigate={handleNavigateToFlow}
                onMessageUpdate={(index, updater) => {
                  setMessages((prev) => {
                    const next = [...prev];
                    if (index >= 0 && index < next.length) {
                      next[index] = updater(next[index]);
                    }
                    return next;
                  });
                }}
                onStreamTrace={(steps) =>
                  setStreamTrace((current) => {
                    const merged = [...current];
                    for (const step of steps) {
                      merged.push(step);
                    }
                    return merged;
                  })
                }
              />
            ))}
          </div>

          {interviewEntryChoice
            ? (() => {
                const config = normalizeInterviewConfig(interviewEntryChoice.interviewConfig);
                const focusText = config.focusInstructions?.join('\n') ?? '';
                return (
                  <div className="rounded-xl border border-amber-200 bg-amber-50/80 p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-semibold text-slate-950">选择面试练习方式</p>
                        <p className="mt-1 text-xs leading-5 text-slate-600">
                          Chat 内适合快速追问；面试专页适合查看历史、载入简历并继续完整练习。
                        </p>
                        <div className="mt-3 rounded-2xl border border-amber-200 bg-white/70 px-3 py-3 text-xs text-slate-700">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant="accent">已推荐：{interviewTypeLabel(config.interviewType)}</Badge>
                            {config.recommendationReason ? (
                              <span className="leading-5 text-slate-500">原因：{config.recommendationReason}</span>
                            ) : null}
                          </div>
                          <div className="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
                            <div>
                              <label htmlFor="chat-interview-type" className="text-xs font-medium text-slate-600">
                                面试类型
                              </label>
                              <select
                                id="chat-interview-type"
                                className="mt-1 h-9 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900"
                                value={config.interviewType}
                                onChange={(event) =>
                                  updateInterviewChoiceConfig({
                                    interviewType: event.target.value as InterviewRecommendationType,
                                  })
                                }
                              >
                                {Object.entries(INTERVIEW_TYPE_LABELS).map(([value, label]) => (
                                  <option key={value} value={value}>
                                    {label}
                                  </option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <span className="text-xs font-medium text-slate-600">轮数</span>
                              <div className="mt-1 flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-1">
                                <button
                                  type="button"
                                  className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                                  disabled={(config.rounds ?? 7) <= CHAT_INTERVIEW_MIN_ROUNDS}
                                  onClick={() =>
                                    updateInterviewChoiceConfig({
                                      rounds: clampChatInterviewRounds((config.rounds ?? 7) - 1),
                                    })
                                  }
                                >
                                  -
                                </button>
                                <span className="min-w-12 text-center text-sm font-semibold text-slate-900">
                                  {config.rounds} 轮
                                </span>
                                <button
                                  type="button"
                                  className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                                  disabled={(config.rounds ?? 7) >= CHAT_INTERVIEW_MAX_ROUNDS}
                                  onClick={() =>
                                    updateInterviewChoiceConfig({
                                      rounds: clampChatInterviewRounds((config.rounds ?? 7) + 1),
                                    })
                                  }
                                >
                                  +
                                </button>
                              </div>
                            </div>
                          </div>
                          <div className="mt-3">
                            <label htmlFor="chat-interview-focus" className="text-xs font-medium text-slate-600">
                              关注方向
                            </label>
                            <Textarea
                              id="chat-interview-focus"
                              className="mt-1 min-h-16 bg-white text-sm"
                              value={focusText}
                              onChange={(event) =>
                                updateInterviewChoiceConfig({
                                  focusInstructions: event.target.value
                                    .split('\n')
                                    .map((item) => item.trim())
                                    .filter(Boolean),
                                })
                              }
                            />
                          </div>
                          <label className="mt-3 flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-3 py-2">
                            <span>
                              <span className="block text-xs font-medium text-slate-700">使用长期记忆</span>
                              <span className="block text-xs leading-5 text-slate-500">
                                将历史薄弱点和最近简历用于定制本场面试
                              </span>
                            </span>
                            <input
                              type="checkbox"
                              className="size-4 accent-amber-500"
                              checked={config.useInterviewMemory ?? true}
                              onChange={(event) =>
                                updateInterviewChoiceConfig({ useInterviewMemory: event.target.checked })
                              }
                            />
                          </label>
                        </div>
                      </div>
                      <Button type="button" size="sm" variant="outline" onClick={() => setInterviewEntryChoice(null)}>
                        取消
                      </Button>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Button type="button" size="sm" onClick={handleChooseChatInterview} disabled={loading}>
                        <Bot className="size-3.5" />
                        {interviewEntryChoice.msg?.interviewData ? '继续在对话中回答' : '在对话中快速练习'}
                      </Button>
                      <Button type="button" size="sm" variant="secondary" onClick={handleChooseInterviewPage}>
                        <Sparkles className="size-3.5" />
                        进入面试专页
                      </Button>
                    </div>
                  </div>
                );
              })()
            : null}

          <form
            className="flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white p-1.5 shadow-sm transition-colors focus-within:border-brand-400 focus-within:ring-2 focus-within:ring-brand-500/15"
            onSubmit={(event) => {
              event.preventDefault();
              void handleSend();
            }}
          >
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="size-10 shrink-0 rounded-lg text-slate-500"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploadingResume}
              title="上传简历"
              aria-label="上传简历"
            >
              {uploadingResume ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.docx,.txt"
              className="sr-only"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) {
                  void handleUploadResume(file);
                }
                event.target.value = '';
              }}
            />
            <VoiceInputButton onTranscription={(text) => setInput((prev) => prev + text)} disabled={loading} />
            <Textarea
              ref={inputRef}
              placeholder={profile.resumeUploaded ? '简历已上传，直接说需求…' : '告诉我你想做什么…'}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault();
                  void handleSend();
                }
              }}
              className="min-h-10 flex-1 resize-none border-0 bg-transparent px-2 py-2 shadow-none focus:border-transparent focus:ring-0"
              rows={1}
            />
            {loading ? (
              <Button
                type="button"
                size="icon"
                variant="secondary"
                className="size-10 shrink-0 rounded-lg"
                onClick={() => chatStreamAbortRef.current?.abort()}
                title="停止生成"
                aria-label="停止生成"
              >
                <Square className="size-3.5" />
              </Button>
            ) : (
              <Button
                type="submit"
                size="icon"
                variant="accent"
                className="size-10 shrink-0 rounded-lg"
                disabled={!input.trim()}
                aria-label="发送消息"
              >
                <Send className="size-4" />
              </Button>
            )}
          </form>
        </CardContent>
      </Card>

      <div className="space-y-6">
        {/* Live resume preview — appears when resume workflow is active */}
        {(() => {
          const snapshot = extractResumeSnapshot(streamTrace);
          if (snapshot) {
            return <ResumeLivePreview snapshot={snapshot} isRunning={loading} />;
          }
          return null;
        })()}

        <Card>
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-sm">历史会话</CardTitle>
              <Button
                variant="outline"
                size="sm"
                className="h-8 gap-1.5 text-xs"
                onClick={handleNewSession}
                disabled={loadingSession || loading}
              >
                新会话
              </Button>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {sessionId ? (
              <p className="text-xs text-slate-500">当前 Session：{sessionId}</p>
            ) : (
              <p className="text-xs text-slate-500">新会话将在发送消息或上传文件后保存。</p>
            )}
            {sessionsError && visibleSessions.length > 0 && (
              <p role="alert" className="text-xs text-red-600">
                {sessionsError}
              </p>
            )}
            <div className="max-h-48 space-y-2 overflow-y-auto">
              {sessionsLoading && visibleSessions.length === 0 ? (
                <p className="text-xs text-slate-400">正在加载历史会话…</p>
              ) : sessionsError && visibleSessions.length === 0 ? (
                <p className="text-xs text-red-500">{sessionsError}</p>
              ) : visibleSessions.length === 0 ? (
                <p className="text-xs text-slate-400">暂无历史会话</p>
              ) : (
                visibleSessions.map((item) => {
                  const isEditing = editingSessionId === item.id;
                  const isBusy = loadingSession || loading || savingSessionId === item.id;
                  return (
                    <div
                      key={item.id}
                      className={cn(
                        'grid gap-2 rounded-lg border px-3 py-2 text-xs transition hover:bg-slate-50',
                        item.id === sessionId
                          ? 'border-amber-300 bg-amber-50 text-amber-950'
                          : 'border-slate-200 bg-white text-slate-600',
                      )}
                    >
                      {isEditing ? (
                        <div className="flex items-center gap-1.5">
                          <Input
                            className="h-8 min-w-0 flex-1 rounded-lg px-2 py-1 text-xs"
                            value={editingSessionTitle}
                            autoFocus
                            onChange={(event) => setEditingSessionTitle(event.target.value)}
                            onKeyDown={(event) => {
                              if (event.key === 'Enter') {
                                event.preventDefault();
                                void submitRenameSession(item.id);
                              }
                              if (event.key === 'Escape') {
                                setEditingSessionId(null);
                                setEditingSessionTitle('');
                              }
                            }}
                          />
                          <button
                            type="button"
                            className="rounded-md p-1.5 text-emerald-600 transition hover:bg-white disabled:opacity-50"
                            onClick={() => {
                              void submitRenameSession(item.id);
                            }}
                            disabled={isBusy || !editingSessionTitle.trim()}
                            title="保存名称"
                          >
                            <Check className="size-3.5" />
                          </button>
                          <button
                            type="button"
                            className="rounded-md p-1.5 text-slate-400 transition hover:bg-white hover:text-slate-700 disabled:opacity-50"
                            onClick={() => {
                              setEditingSessionId(null);
                              setEditingSessionTitle('');
                            }}
                            disabled={isBusy}
                            title="取消重命名"
                          >
                            <X className="size-3.5" />
                          </button>
                        </div>
                      ) : (
                        <div className="grid gap-2">
                          <button
                            type="button"
                            className="min-w-0 text-left"
                            onClick={() => {
                              void handleRestoreSession(item.id);
                            }}
                            disabled={loadingSession || loading}
                          >
                            <span className="flex min-w-0 items-center gap-1.5">
                              {item.pinnedAt ? <Pin className="size-3 shrink-0 fill-amber-400 text-amber-500" /> : null}
                              <span className="line-clamp-2 min-w-0 font-medium leading-5">
                                {item.title || `Session ${item.id}`}
                              </span>
                            </span>
                            {item.summary ? (
                              <span className="mt-1 block truncate text-slate-400">{item.summary}</span>
                            ) : null}
                          </button>
                          <div className="flex items-center justify-end gap-1 border-t border-slate-100 pt-1">
                            <button
                              type="button"
                              className={cn(
                                'rounded-md p-1 text-slate-400 transition hover:bg-white disabled:opacity-50',
                                item.pinnedAt ? 'text-amber-500 hover:text-amber-600' : 'hover:text-amber-600',
                              )}
                              onClick={() => {
                                void handleTogglePinSession(item);
                              }}
                              disabled={isBusy}
                              title={item.pinnedAt ? '取消置顶' : '置顶会话'}
                            >
                              <Pin className={cn('size-3.5', item.pinnedAt && 'fill-amber-400')} />
                            </button>
                            <button
                              type="button"
                              className="rounded-md p-1 text-slate-400 transition hover:bg-white hover:text-slate-700 disabled:opacity-50"
                              onClick={() => beginRenameSession(item)}
                              disabled={isBusy}
                              title="重命名会话"
                            >
                              <Pencil className="size-3.5" />
                            </button>
                            <button
                              type="button"
                              className="rounded-md p-1 text-slate-400 transition hover:bg-white hover:text-slate-700 disabled:opacity-50"
                              onClick={() => {
                                void handleArchiveSession(item.id);
                              }}
                              disabled={isBusy}
                              title="归档会话"
                            >
                              <Archive className="size-3.5" />
                            </button>
                            <button
                              type="button"
                              className="rounded-md p-1 text-slate-400 transition hover:bg-white hover:text-red-500 disabled:opacity-50"
                              onClick={() => {
                                void handleDeleteSession(item.id);
                              }}
                              disabled={isBusy}
                              title="删除会话"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
            <div className="mt-2 flex items-center justify-between">
              <Button
                variant="ghost"
                size="sm"
                className="text-xs text-slate-500"
                onClick={() => setShowSessionDrawer(true)}
              >
                查看全部 →
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="text-xs text-red-600 hover:bg-red-50 hover:text-red-700"
                disabled={cannotDeleteAll}
                onClick={handleDeleteAllSessions}
              >
                删除所有会话
              </Button>
            </div>
          </CardContent>
        </Card>

        {pendingMemoryUpdates.length > 0 || pendingMemoryError ? (
          <Card className="min-w-0 border-brand-200 bg-brand-50/40">
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-sm">待确认记忆更新</CardTitle>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    void refreshPendingMemoryUpdates();
                  }}
                  disabled={pendingMemoryLoading}
                >
                  刷新
                </Button>
              </div>
            </CardHeader>
            <CardContent className="min-w-0 space-y-3 text-xs text-slate-600">
              {pendingMemoryError ? <p className="text-red-500">{pendingMemoryError}</p> : null}
              {pendingMemoryUpdates.map((item) => (
                <PendingUpdateCard
                  key={item.id}
                  item={item as unknown as import('../lib/types').PendingMemoryUpdate}
                  compact
                  onDecided={() => {
                    void refreshPendingMemoryUpdates();
                  }}
                />
              ))}
            </CardContent>
          </Card>
        ) : null}

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">求职档案</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div>
              <p className="font-medium text-slate-950">目标岗位</p>
              {profile.targetRole ? (
                <div className="mt-1 flex items-center gap-2">
                  <Badge variant="accent">{profile.targetRole}</Badge>
                  <button
                    type="button"
                    className="text-xs text-slate-400 underline"
                    onClick={() => setProfile((p) => ({ ...p, targetRole: '' }))}
                  >
                    清除
                  </button>
                </div>
              ) : (
                <SearchableSelect
                  id="chat-role"
                  className="mt-1"
                  value=""
                  options={roleOptions}
                  placeholder="输入岗位关键词"
                  emptyMessage="没有匹配的岗位"
                  size="sm"
                  onOpen={() => {
                    void loadJobs();
                  }}
                  onChange={handleSelectRole}
                />
              )}
            </div>

            {profile.skills.length > 0 && (
              <div>
                <p className="font-medium text-slate-950">已识别技能</p>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {profile.skills.slice(0, 8).map((skill) => (
                    <Badge key={skill} variant="secondary">
                      {skill}
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            <div>
              <p className="font-medium text-slate-950">简历</p>
              <p className="text-xs text-slate-500">
                {profile.resumeUploaded
                  ? profile.uploadFileName
                    ? `已上传「${profile.uploadFileName}」`
                    : '已上传简历'
                  : '未上传，点击输入框旁按钮上传'}
              </p>
            </div>

            {messages.length > 0 && (
              <div>
                <p className="font-medium text-slate-950">对话轮数</p>
                <p className="text-xs text-slate-500">{messages.filter((m) => m.role === 'user').length} 轮</p>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">Agent 过程</CardTitle>
          </CardHeader>
          <CardContent>
            <TraceTimeline
              trace={streamTrace}
              expectedSteps={loading && streamTrace.length === 0 ? CHAT_RUNNING_STEPS : undefined}
              isRunning={loading}
              durationMs={chatDurationMs}
              emptyMessage="发送消息后，这里会实时显示 Agent 的思考与工具调用过程。"
            />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">Agent 能力</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {Object.entries(FLOW_LABELS).map(([key, flow]) => (
              <button
                key={key}
                type="button"
                className="flex w-full items-center gap-2.5 rounded-lg border border-slate-200 bg-slate-50/60 px-3 py-2.5 text-left transition-colors hover:border-brand-200 hover:bg-brand-50"
                onClick={() => {
                  if (key === 'start_interview') {
                    setInterviewEntryChoice({ prompt: '开始模拟面试' });
                    return;
                  }
                  handleNavigateToFlow(key);
                }}
              >
                <flow.icon className="size-4 shrink-0 text-brand-600" />
                <span className="font-medium text-slate-800">{flow.label}</span>
              </button>
            ))}
          </CardContent>
        </Card>
      </div>
      <SessionDrawer open={showSessionDrawer} onOpenChange={setShowSessionDrawer} />
    </div>
  );
}

function MatchResultsBubbleSection({
  matches,
  msg,
  onNavigate,
}: {
  matches: MatchItem[];
  msg: MessageMeta;
  onNavigate: (actionType: string, meta?: MessageMeta, flowExtra?: InterviewFlowExtra) => void;
}) {
  const [page, setPage] = useState(1);
  useEffect(() => {
    setPage(1);
  }, [matches]);
  const pageItems = useMemo(() => sliceMatchPage(matches, page, MATCH_LIST_PAGE_SIZE), [matches, page]);

  return (
    <div className="mt-3 space-y-1.5">
      <MatchListPageBar
        page={page}
        totalItems={matches.length}
        pageSize={MATCH_LIST_PAGE_SIZE}
        onPageChange={setPage}
      />
      {pageItems.map((item) => {
        const basics = jobBasicsPreviewLines(item);
        return (
          <div key={item.job.id} className="rounded-xl border border-slate-100 bg-slate-50 px-3 py-2 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-slate-900">{item.job.title}</span>
              <Badge variant="success">{item.score}分</Badge>
            </div>
            {[item.job.company, item.job.city].filter(Boolean).length > 0 ? (
              <p className="mt-0.5 text-[11px] text-slate-500">
                {[item.job.company, item.job.city].filter(Boolean).join(' · ')}
              </p>
            ) : null}
            <p className="mt-1 text-slate-500 line-clamp-1">{item.summary}</p>
            {basics.length > 0 ? (
              <div className="mt-1 space-y-0.5 text-[11px] leading-snug text-slate-600">
                {basics.slice(0, 2).map((line, idx) => (
                  <p key={idx} className="line-clamp-1">
                    {line}
                  </p>
                ))}
              </div>
            ) : null}
            <MatchTreatmentDetailTrigger item={item} variant="compact" />
            <Button
              size="sm"
              variant="outline"
              className="mt-2 gap-1.5 text-xs"
              onClick={() =>
                onNavigate('start_interview', msg, {
                  targetJobId: item.job.id,
                  targetRole: item.job.title,
                  matchedJob: {
                    id: item.job.id,
                    title: item.job.title,
                    company: item.job.company,
                    city: item.job.city,
                  },
                  interviewConfig: buildInterviewConfigFromMatch(item),
                })
              }
            >
              <Sparkles className="size-3" />
              用此岗位创建面试
            </Button>
          </div>
        );
      })}
      <div className="flex flex-wrap gap-2 pt-1">
        <Button size="sm" variant="outline" className="gap-1.5 text-xs" onClick={() => onNavigate('match_jobs', msg)}>
          <Target className="size-3" />
          查看匹配详情
        </Button>
        {matches[0] ? (
          <Button
            size="sm"
            variant="accent"
            className="gap-1.5 text-xs"
            onClick={() =>
              onNavigate('start_interview', msg, {
                targetJobId: matches[0].job.id,
                targetRole: matches[0].job.title,
                matchedJob: {
                  id: matches[0].job.id,
                  title: matches[0].job.title,
                  company: matches[0].job.company,
                  city: matches[0].job.city,
                },
                interviewConfig: buildInterviewConfigFromMatch(matches[0]),
              })
            }
          >
            <Sparkles className="size-3" />用 Top1 岗位创建面试
          </Button>
        ) : null}
      </div>
    </div>
  );
}

function ResumeReviewBubbleSection({
  msg,
  messageIndex,
  sessionId,
  resumeText,
  profile,
  onNavigate,
  onMessageUpdate,
  onStreamTrace,
}: {
  msg: MessageMeta;
  messageIndex: number;
  sessionId: number | null;
  resumeText: string | null;
  profile: { targetRole: string; skills: string[]; name: string };
  onNavigate: (actionType: string, meta?: MessageMeta) => void;
  onMessageUpdate: (index: number, updater: (msg: MessageMeta) => MessageMeta) => void;
  onStreamTrace: (steps: import('../lib/types').TraceStep[]) => void;
}) {
  const resumeData = msg.resumeData;
  const reviewItems: ResumeReviewItem[] = useMemo(() => resumeData?.reviewItems ?? [], [resumeData?.reviewItems]);
  const reviewSessionId = resumeData?.reviewSessionId ?? null;

  // ── Augment items with guaranteed-unique local keys ──
  // item.id is content-hash-based and may collide across items with similar text.
  // _localKey uses array index to guarantee uniqueness for all local state lookups.
  type LocalReviewItem = ResumeReviewItem & { _localKey: string };
  const withLocalKeys = useCallback((items: ResumeReviewItem[]): LocalReviewItem[] => {
    return items.map((item, idx) => ({
      ...item,
      _localKey: item.id ? `${idx}-${item.id}` : `${item.section}-${idx}`,
    }));
  }, []);

  // ── Review state ──
  const [decisions, setDecisions] = useState<Record<string, 'accept' | 'reject' | 'supplement'>>({});
  const [supplementTexts, setSupplementTexts] = useState<Record<string, string>>({});
  const [showSupplementInput, setShowSupplementInput] = useState<string | null>(null);
  const [rewritingItemId, setRewritingItemId] = useState<string | null>(null);
  const [finalizing, setFinalizing] = useState(false);
  const [finalizedResume, setFinalizedResume] = useState<ResumeResponse | null>(null);
  const [finalizeError, setFinalizeError] = useState('');
  const [collapsed, setCollapsed] = useState(false);

  // Build a local map of review items (so we can update suggestedSentence after rewrite)
  const [localItems, setLocalItems] = useState<LocalReviewItem[]>(() => withLocalKeys(reviewItems));

  // Sync local items when reviewItems change externally, preserving _localKey
  useEffect(() => {
    setLocalItems(withLocalKeys(reviewItems));
  }, [reviewItems, withLocalKeys]);

  const decidedCount = Object.keys(decisions).length;
  const totalCount = localItems.length;
  const allDecided =
    totalCount > 0 &&
    localItems.every((item) => {
      const d = decisions[item._localKey];
      return d === 'accept' || d === 'reject';
    });
  const progressPct = totalCount > 0 ? Math.round((decidedCount / totalCount) * 100) : 0;

  function sectionLabel(section: string, reviewType?: string) {
    if (reviewType === 'enrichment') return 'AI 丰富化';
    const map: Record<string, string> = {
      fact_check: '事实核验',
      project: '项目经历',
      internship: '实习经验',
      experience: '工作经历',
      summary: '个人简介',
      skill: '技能',
    };
    return map[section] ?? section;
  }

  function riskBadge(riskLevel: string, reviewType?: string) {
    if (reviewType === 'enrichment') return { cls: 'bg-purple-100 text-purple-700', label: '虚构详情' };
    if (riskLevel === 'high') return { cls: 'bg-red-100 text-red-700', label: '高风险' };
    if (riskLevel === 'medium') return { cls: 'bg-amber-100 text-amber-700', label: '中风险' };
    return { cls: 'bg-slate-100 text-slate-600', label: '低风险' };
  }

  // ── Decision handlers (use _localKey for local state, item.id for API) ──
  function handleAccept(localKey: string) {
    setDecisions((prev) => ({ ...prev, [localKey]: 'accept' }));
    setShowSupplementInput(null);
  }

  function handleReject(localKey: string) {
    setDecisions((prev) => ({ ...prev, [localKey]: 'reject' }));
    setShowSupplementInput(null);
  }

  function handleSupplementStart(localKey: string) {
    setDecisions((prev) => ({ ...prev, [localKey]: 'supplement' }));
    setShowSupplementInput(localKey);
  }

  async function handleSupplementSubmit(localKey: string, backendId: string) {
    const text = (supplementTexts[localKey] ?? '').trim();
    if (!text || !reviewSessionId) return;

    setRewritingItemId(localKey);
    try {
      const result = await rewriteReviewItem({
        reviewSessionId,
        itemId: backendId,
        supplementText: text,
      });
      const newItem = result.reviewItem;
      // Update local items with new suggestedSentence, match by _localKey
      setLocalItems((prev) =>
        prev.map((ri) => (ri._localKey === localKey ? { ...ri, ...newItem, _localKey: ri._localKey } : ri)),
      );
      // Clear decision so user must re-approve
      setDecisions((prev) => {
        const next = { ...prev };
        delete next[localKey];
        return next;
      });
      setShowSupplementInput(null);
      setSupplementTexts((prev) => {
        const next = { ...prev };
        delete next[localKey];
        return next;
      });
      // Update trace
      if (result.trace) {
        onStreamTrace(result.trace);
      }
    } catch (err) {
      console.error('rewriteReviewItem failed', err);
    } finally {
      setRewritingItemId(null);
    }
  }

  function handleUndoDecision(localKey: string) {
    setDecisions((prev) => {
      const next = { ...prev };
      delete next[localKey];
      return next;
    });
  }

  // ── Finalize handler ──
  async function handleFinalize() {
    if (!reviewSessionId || finalizing) return;

    // Build localKey → backendId mapping for sending decisions to API
    const localToBackend = new Map<string, string>();
    for (const item of localItems) {
      localToBackend.set(item._localKey, item.id);
    }

    const decisionEntries: ResumeReviewDecision[] = Object.entries(decisions)
      .filter(([, d]) => d === 'accept' || d === 'reject')
      .map(([localKey, decision]) => ({
        itemId: localToBackend.get(localKey) ?? localKey,
        decision: decision as 'accept' | 'reject',
      }));

    if (decisionEntries.length === 0) return;

    // Build backendId → decision map for carrying decisions across finalize rounds
    const decisionsByBackendId = new Map<string, 'accept' | 'reject' | 'supplement'>();
    for (const item of localItems) {
      const d = decisions[item._localKey];
      if (d && item.id) {
        decisionsByBackendId.set(item.id, d);
      }
    }

    setFinalizing(true);
    setFinalizeError('');

    try {
      const response = await generateResumeStream(
        {
          candidate: {
            name: profile.name || '同学',
            targetRole: profile.targetRole || '',
            skills: profile.skills,
            projects: [],
            summary: resumeText ? resumeText.slice(0, 4000) : undefined,
          },
          resumeText: resumeText ?? '',
          phase: 'finalize',
          reviewSessionId,
          reviewDecisions: decisionEntries,
          conversationSessionId: sessionId ?? undefined,
        },
        {
          onTraceStep: (step) => onStreamTrace([step]),
        },
      );

      if (response.status === 'completed') {
        setFinalizedResume(response);
        // Update the message with the final resume data
        onMessageUpdate(messageIndex, (current) => ({
          ...current,
          resumeData: response,
          actions: [...(current.actions ?? []).filter((a) => a.actionType !== 'generate_resume')],
        }));
      } else if (response.status === 'needs_review') {
        // New review items surfaced — carry over decisions by backend item.id
        const newItems = withLocalKeys(response.reviewItems ?? []);
        setLocalItems(newItems);
        setDecisions(() => {
          const kept: Record<string, 'accept' | 'reject' | 'supplement'> = {};
          for (const item of newItems) {
            const prevDecision = item.id ? decisionsByBackendId.get(item.id) : undefined;
            if (prevDecision) {
              kept[item._localKey] = prevDecision;
            }
          }
          return kept;
        });
        // Update the message with new review data
        onMessageUpdate(messageIndex, (current) => ({
          ...current,
          resumeData: response,
        }));
      }
    } catch (err) {
      setFinalizeError('终稿生成失败，请稍后重试。');
      console.error('finalize failed', err);
    } finally {
      setFinalizing(false);
    }
  }

  // ── Navigate to resume page with current state ──
  function navigateWithReviewState() {
    const meta: ChatResumeReviewMeta = {
      ...msg,
      resumeReviewDecisions: Object.fromEntries(
        Object.entries(decisions).filter(([, d]) => d === 'accept' || d === 'reject'),
      ),
      resumeSupplementTexts: supplementTexts,
    };
    onNavigate('generate_resume', meta);
  }

  // ── Rendered states ──

  // State: Finalized resume
  if (finalizedResume?.optimizedResume) {
    const opt = finalizedResume.optimizedResume;
    return (
      <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/70 p-3 text-xs">
        <p className="flex items-center gap-1.5 font-semibold text-emerald-800">
          <Check className="size-3.5" />
          简历优化完成
        </p>
        <div className="mt-2 max-h-48 overflow-hidden rounded-lg border border-emerald-100 bg-white p-2">
          <div className="chat-markdown text-[11px] leading-relaxed">
            <Markdown remarkPlugins={[remarkGfm]}>
              {opt.markdown.slice(0, 600) + (opt.markdown.length > 600 ? '\n\n…' : '')}
            </Markdown>
          </div>
        </div>
        {finalizedResume.suggestions?.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1">
            {finalizedResume.suggestions.slice(0, 3).map((s) => (
              <Badge key={s} variant="secondary">
                {s.slice(0, 30)}
              </Badge>
            ))}
          </div>
        )}
        <div className="mt-2 flex flex-wrap gap-2">
          <Button size="sm" variant="outline" className="gap-1 text-xs" onClick={navigateWithReviewState}>
            <FileText className="size-3" />
            查看简历详情
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="gap-1 text-xs"
            onClick={() => {
              void (async () => {
                try {
                  const { blob, fileName } = await exportResume({
                    title: opt.title,
                    markdown: opt.markdown,
                    format: 'DOCX',
                  });
                  const url = URL.createObjectURL(blob);
                  const a = document.createElement('a');
                  a.href = url;
                  a.download = fileName;
                  a.click();
                  URL.revokeObjectURL(url);
                } catch {
                  /* ignore */
                }
              })();
            }}
          >
            <Download className="size-3" />
            导出 DOCX
          </Button>
        </div>
      </div>
    );
  }

  // State: No review items (shouldn't happen in needs_review, but handle gracefully)
  if (totalCount === 0) {
    return (
      <div className="mt-3 rounded-xl bg-slate-50 p-3 text-xs">
        <p className="font-medium text-amber-700">
          {resumeData?.reviewPhase === 'supplementary' ? '补充核验：部分调整需要再次确认' : '简历草稿已生成'}
        </p>
        <p className="mt-1 text-slate-500">
          {resumeData?.targetedResume?.title ?? resumeData?.baseResume?.title ?? ''}
        </p>
        <Button size="sm" variant="default" className="mt-2 gap-1.5 text-xs" onClick={navigateWithReviewState}>
          <FileText className="size-3" />
          前往查看简历
        </Button>
      </div>
    );
  }

  // Main state: Review items
  return (
    <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50/70 p-3 text-xs">
      {/* Header */}
      <div className="flex items-center justify-between gap-2">
        <div>
          <p className="font-semibold text-amber-800">
            {resumeData?.reviewPhase === 'supplementary'
              ? '补充核验：部分调整需要再次确认'
              : '简历草稿已生成，需要审阅'}
          </p>
          <p className="mt-0.5 text-amber-600">
            {resumeData?.targetedResume?.title ?? resumeData?.baseResume?.title ?? ''}
          </p>
        </div>
        <button
          type="button"
          className="rounded-md p-1 text-amber-500 transition hover:bg-amber-100"
          onClick={() => setCollapsed(!collapsed)}
        >
          {collapsed ? <ChevronDown className="size-4" /> : <ChevronUp className="size-4" />}
        </button>
      </div>

      {/* Progress bar */}
      <div className="mt-2 flex items-center gap-2 text-[11px] text-amber-700">
        <span>
          已处理 {decidedCount}/{totalCount} 项
        </span>
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-amber-200">
          <div className="h-full rounded-full bg-amber-500 transition-all" style={{ width: `${progressPct}%` }} />
        </div>
        <span>{progressPct}%</span>
      </div>

      {/* Review item cards (collapsible) */}
      {!collapsed && (
        <div className="mt-2 space-y-2">
          {localItems.map((item) => {
            const decision = decisions[item._localKey];
            const isRewriting = rewritingItemId === item._localKey;
            const showSuppInput = showSupplementInput === item._localKey;
            const risk = riskBadge(item.riskLevel ?? 'low', item.reviewType);

            return (
              <div
                key={item._localKey}
                className={cn(
                  'rounded-lg border p-2.5 transition',
                  decision === 'accept' && 'border-emerald-200 bg-emerald-50/50',
                  decision === 'reject' && 'border-slate-200 bg-slate-50/70',
                  decision === 'supplement' && 'border-blue-200 bg-blue-50/50',
                  !decision && 'border-amber-200 bg-white',
                )}
              >
                {/* Top row: risk + section + decision status */}
                <div className="flex items-center gap-1.5">
                  <span className={cn('rounded px-1 py-0 text-[10px] font-medium', risk.cls)}>{risk.label}</span>
                  <span className="text-[10px] text-slate-400">{sectionLabel(item.section, item.reviewType)}</span>
                  {decision === 'accept' && (
                    <span className="ml-auto flex items-center gap-0.5 text-[10px] font-medium text-emerald-600">
                      <Check className="size-3" /> 已同意
                    </span>
                  )}
                  {decision === 'reject' && (
                    <span className="ml-auto flex items-center gap-0.5 text-[10px] font-medium text-slate-500">
                      <X className="size-3" /> 已拒绝
                    </span>
                  )}
                  {decision === 'supplement' && (
                    <span className="ml-auto flex items-center gap-0.5 text-[10px] font-medium text-blue-600">
                      <MessageSquare className="size-3" /> 补充中
                    </span>
                  )}
                </div>

                {/* Original sentence */}
                {item.reviewType === 'fact_check' ? (
                  <div className="mt-1.5 text-[11px] leading-relaxed">
                    <p className="font-medium text-slate-400">你的原文：</p>
                    <p className="mt-0.5 rounded bg-slate-50 p-1.5 text-slate-600">
                      {item.originalText || item.originalSentence}
                    </p>
                  </div>
                ) : (
                  <p className="mt-1.5 text-[11px] leading-relaxed text-slate-500">
                    <span className="font-medium text-slate-400">原文：</span>
                    {item.originalSentence}
                  </p>
                )}

                {/* Suggested sentence */}
                <div className="mt-1 rounded bg-white/70 p-1.5 text-[11px] leading-relaxed text-slate-800">
                  <span
                    className={cn(
                      'font-medium',
                      item.reviewType === 'enrichment'
                        ? 'text-purple-600'
                        : item.reviewType === 'fact_check'
                          ? 'text-amber-600'
                          : 'text-amber-600',
                    )}
                  >
                    {item.reviewType === 'enrichment'
                      ? 'AI 丰富化建议（含虚构内容）：'
                      : item.reviewType === 'fact_check'
                        ? 'AI 建议新增（需确认）：'
                        : '建议：'}
                  </span>
                  <span className="inline chat-markdown">
                    <Markdown
                      remarkPlugins={[remarkGfm]}
                      components={{
                        p: ({ children }) => <span>{children}</span>,
                        strong: ({ children }) => <span className="font-semibold text-brand-700">{children}</span>,
                        em: ({ children }) => <span className="italic text-blue-600">{children}</span>,
                      }}
                    >
                      {item.suggestedSentence}
                    </Markdown>
                  </span>
                </div>

                {/* Evidence / tags — fact_check gets diff-style tags; reason hidden for fact_check */}
                {item.reviewType === 'fact_check' ? (
                  <div className="mt-1 space-y-0.5">
                    {item.addedClaims && item.addedClaims.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        <span className="text-[10px] text-red-400">✚ 未找到证据：</span>
                        {item.addedClaims.slice(0, 5).map((c, i) => (
                          <span key={i} className="rounded bg-red-50 px-1.5 py-0 text-[10px] text-red-600">
                            {c}
                          </span>
                        ))}
                      </div>
                    )}
                    {item.evidence && item.evidence.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        <span className="text-[10px] text-emerald-500">✓ 原文证据：</span>
                        {item.evidence.slice(0, 3).map((ev, i) => (
                          <span key={i} className="rounded bg-emerald-100 px-1.5 py-0 text-[10px] text-emerald-700">
                            {ev.length > 40 ? ev.slice(0, 40) + '…' : ev}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ) : item.reviewType === 'enrichment' ? (
                  <p className="mt-1 text-[10px] leading-relaxed text-slate-400">{item.reason}</p>
                ) : (
                  <p className="mt-1 text-[10px] leading-relaxed text-slate-400">{item.reason}</p>
                )}

                {/* Evidence snippets / fabricated details (non-fact-check) */}
                {item.reviewType !== 'fact_check' && item.evidence?.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {item.reviewType === 'enrichment' ? (
                      <span className="text-[10px] text-purple-600">
                        ⚠ AI 虚构细节：{item.evidence.slice(0, 5).join('；')}
                      </span>
                    ) : (
                      item.evidence.slice(0, 3).map((ev, i) => (
                        <span key={i} className="rounded bg-emerald-100 px-1.5 py-0 text-[10px] text-emerald-700">
                          {ev.length > 40 ? ev.slice(0, 40) + '…' : ev}
                        </span>
                      ))
                    )}
                  </div>
                )}

                {/* Supplement input */}
                {showSuppInput && (
                  <div className="mt-2 rounded border border-blue-200 bg-white p-2">
                    <textarea
                      className="w-full resize-none rounded border border-slate-200 p-1.5 text-[11px] text-slate-800 placeholder:text-slate-400"
                      rows={3}
                      placeholder={
                        item.section === 'fact_check'
                          ? '请提供证据或上下文，帮助验证这条声明…'
                          : '请补充具体的技术细节、数据或背景…'
                      }
                      value={supplementTexts[item._localKey] ?? ''}
                      onChange={(e) => setSupplementTexts((prev) => ({ ...prev, [item._localKey]: e.target.value }))}
                      disabled={isRewriting}
                    />
                    <div className="mt-1.5 flex gap-1.5">
                      <Button
                        size="sm"
                        variant="default"
                        className="h-7 gap-1 text-[10px]"
                        onClick={() => handleSupplementSubmit(item._localKey, item.id)}
                        disabled={isRewriting || !(supplementTexts[item._localKey] ?? '').trim()}
                      >
                        {isRewriting ? <Loader2 className="size-3 animate-spin" /> : <RefreshCw className="size-3" />}
                        提交补充
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[10px]"
                        onClick={() => {
                          setShowSupplementInput(null);
                          handleUndoDecision(item._localKey);
                        }}
                        disabled={isRewriting}
                      >
                        取消
                      </Button>
                    </div>
                  </div>
                )}

                {/* Action buttons (only when no decision yet) */}
                {!decision && !showSuppInput && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 gap-1 border-emerald-200 text-[10px] text-emerald-700 hover:bg-emerald-50"
                      onClick={() => handleAccept(item._localKey)}
                      disabled={isRewriting || finalizing}
                    >
                      <Check className="size-3" />
                      同意
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 gap-1 border-red-200 text-[10px] text-red-600 hover:bg-red-50"
                      onClick={() => handleReject(item._localKey)}
                      disabled={isRewriting || finalizing}
                    >
                      <ThumbsDown className="size-3" />
                      拒绝
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 gap-1 border-blue-200 text-[10px] text-blue-600 hover:bg-blue-50"
                      onClick={() => handleSupplementStart(item._localKey)}
                      disabled={isRewriting || finalizing}
                    >
                      <MessageSquare className="size-3" />
                      {item.status === 'needs_evidence' ? '补充证据' : '补充说明'}
                    </Button>
                  </div>
                )}

                {/* Undo / change decision (when already decided and not in supplement mode) */}
                {decision && !showSuppInput && decision !== 'supplement' && (
                  <div className="mt-1.5 flex gap-1.5">
                    <button
                      type="button"
                      className="text-[10px] text-slate-400 underline transition hover:text-slate-600"
                      onClick={() => handleUndoDecision(item._localKey)}
                      disabled={finalizing}
                    >
                      撤回决定
                    </button>
                    {decision === 'reject' && (
                      <button
                        type="button"
                        className="text-[10px] text-blue-500 underline transition hover:text-blue-700"
                        onClick={() => handleSupplementStart(item._localKey)}
                        disabled={finalizing}
                      >
                        改为补充说明
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Action footer */}
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-amber-200 pt-2">
        <Button
          size="sm"
          variant="default"
          className="gap-1.5 text-xs"
          onClick={handleFinalize}
          disabled={!allDecided || finalizing}
        >
          {finalizing ? <Loader2 className="size-3 animate-spin" /> : <Check className="size-3" />}
          完成审阅并生成终稿
        </Button>
        <Button size="sm" variant="outline" className="gap-1 text-xs" onClick={navigateWithReviewState}>
          <FileText className="size-3" />
          进入简历优化页
        </Button>
        {finalizeError && <p className="text-[10px] text-red-500">{finalizeError}</p>}
        {!allDecided && totalCount > 0 && (
          <p className="text-[10px] text-amber-600">请处理全部 {totalCount} 项后生成终稿</p>
        )}
      </div>
    </div>
  );
}

function MessageBubble({
  msg,
  messageIndex,
  loading,
  sessionId,
  resumeText,
  profile,
  onAction,
  onNavigate,
  onMessageUpdate,
  onStreamTrace,
}: {
  msg: MessageMeta;
  messageIndex: number;
  loading: boolean;
  sessionId: number | null;
  resumeText: string | null;
  profile: { targetRole: string; skills: string[]; name: string };
  onAction: (action: ChatAction, meta?: MessageMeta) => void;
  onNavigate: (actionType: string, meta?: MessageMeta, flowExtra?: InterviewFlowExtra) => void;
  onMessageUpdate: (index: number, updater: (msg: MessageMeta) => MessageMeta) => void;
  onStreamTrace: (steps: import('../lib/types').TraceStep[]) => void;
}) {
  return (
    <div className={`flex min-w-0 gap-3 ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
      {msg.role === 'assistant' && (
        <span className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-brand-50 text-brand-700 ring-1 ring-brand-100">
          <Bot className="size-4" />
        </span>
      )}
      <div
        className={`min-w-0 max-w-[80%] overflow-hidden rounded-2xl px-4 py-3 text-sm leading-6 ${msg.role === 'user' ? 'rounded-br-md bg-slate-900 text-white' : 'rounded-bl-md border border-slate-200 bg-white text-slate-900 shadow-sm'}`}
      >
        {msg.role === 'assistant' ? (
          msg.content ? (
            <AssistantMarkdown content={msg.content} sources={msg.sources} />
          ) : msg.streaming ? (
            <Loader2 className="size-4 animate-spin text-slate-400" aria-label="正在生成回复" />
          ) : null
        ) : (
          <p className="whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{msg.content}</p>
        )}

        {msg.role === 'assistant' && msg.activeSpecialist ? (
          <Badge variant="secondary" className="mt-2 text-[10px] font-normal text-slate-600">
            {SPECIALIST_LABELS[msg.activeSpecialist] ?? msg.activeSpecialist}
          </Badge>
        ) : null}

        {msg.actions && msg.actions.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {msg.actions.map((action) => {
              const flow = FLOW_LABELS[action.actionType];
              return (
                <Button
                  key={action.actionType + action.description}
                  variant="outline"
                  size="sm"
                  className="gap-1.5 rounded-full border-slate-300 text-xs"
                  onClick={() => onAction(action, msg)}
                  disabled={loading}
                >
                  {flow ? <flow.icon className="size-3" /> : <ArrowRight className="size-3" />}
                  {actionButtonLabel(action)}
                </Button>
              );
            })}
          </div>
        )}

        {msg.matchData && msg.matchData.matches.length > 0 ? (
          <MatchResultsBubbleSection matches={msg.matchData.matches} msg={msg} onNavigate={onNavigate} />
        ) : null}

        {msg.resumeData &&
          (msg.resumeData.status === 'needs_review' ? (
            <ResumeReviewBubbleSection
              msg={msg}
              messageIndex={messageIndex}
              sessionId={sessionId}
              resumeText={resumeText}
              profile={profile}
              onNavigate={onNavigate}
              onMessageUpdate={onMessageUpdate}
              onStreamTrace={onStreamTrace}
            />
          ) : (
            <div className="mt-3 rounded-xl bg-slate-50 p-3 text-xs">
              <>
                <p className="font-medium text-slate-900">
                  {(msg.resumeData.optimizedResume ?? msg.resumeData.targetedResume).title}
                </p>
                <p className="mt-1 text-slate-500 line-clamp-2">
                  {(msg.resumeData.optimizedResume ?? msg.resumeData.targetedResume).markdown.slice(0, 150)}…
                </p>
                {msg.resumeData.suggestions.length > 0 && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {msg.resumeData.suggestions.slice(0, 3).map((s) => (
                      <Badge key={s} variant="secondary">
                        {s.slice(0, 20)}
                      </Badge>
                    ))}
                  </div>
                )}
                <Button
                  size="sm"
                  variant="outline"
                  className="mt-2 gap-1.5 text-xs"
                  onClick={() => onNavigate('generate_resume', msg)}
                >
                  <FileText className="size-3" />
                  查看简历详情
                </Button>
              </>
            </div>
          ))}
      </div>
      {msg.role === 'user' && (
        <span className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-slate-200 text-slate-600">
          <User className="size-4" />
        </span>
      )}
    </div>
  );
}

function CitationMarker({ sourceId, sources }: { sourceId: number; sources: CitationSource[] }) {
  const source = sources.find((s) => s.id === sourceId);
  if (!source) {
    return <sup>[{sourceId}]</sup>;
  }
  const location = source.url || [source.collection, source.section].filter(Boolean).join(' / ') || source.kind || '';

  return (
    <sup className="citation-marker group relative inline-block">
      {source.url ? (
        <a
          href={source.url}
          target="_blank"
          rel="noreferrer"
          className="citation-link"
          onClick={(e) => {
            e.preventDefault();
            if (source.url) {
              window.open(source.url, '_blank', 'noopener,noreferrer');
            }
          }}
        >
          [{sourceId}]
        </a>
      ) : (
        <span className="citation-link">[{sourceId}]</span>
      )}
      <span className="citation-tooltip">
        <span className="citation-tooltip-title">{source.title}</span>
        {location ? <span className="citation-tooltip-url">{location}</span> : null}
        {source.snippet && <span className="citation-tooltip-snippet">{source.snippet}</span>}
      </span>
    </sup>
  );
}

function AssistantMarkdown({ content, sources }: { content: string; sources?: CitationSource[] | null }) {
  const sourceItems = normalizeCitationSources(sources ?? []);
  const hasSources = sourceItems.length > 0;
  const renderedContent = hasSources ? normalizeCitationTokens(content, sourceItems) : content;
  const hasLinkedCitation = sourceItems.some(
    (source) => source.url && renderedContent.includes(`[${source.id}](#citation-${source.id})`),
  );
  const showSourceList = hasSources && !hasLinkedCitation;
  const markdownComponents = {
    a: ({ href, title, children }: { href?: string; title?: string; children?: ReactNode }) => {
      const citationId = parseCitationHref(href);
      if (citationId != null) {
        return <CitationMarker sourceId={citationId} sources={sourceItems} />;
      }
      return (
        <a href={href} title={title} target="_blank" rel="noreferrer" className="break-words [overflow-wrap:anywhere]">
          {children}
        </a>
      );
    },
    ...(hasSources
      ? {
          sup: ({ children, ...props }: HTMLAttributes<HTMLElement>) => {
            const text = extractReactText(children);
            const match = text.match(/^\[\^(\d+)\]$/);
            if (match) {
              return <CitationMarker sourceId={parseInt(match[1], 10)} sources={sourceItems} />;
            }
            return <sup {...props}>{children}</sup>;
          },
        }
      : {}),
  };

  return (
    <div className="chat-markdown min-w-0 max-w-full overflow-hidden break-words [overflow-wrap:anywhere]">
      <Markdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
        {renderedContent}
      </Markdown>
      {showSourceList ? <CitationSourcesList sources={sourceItems} /> : null}
    </div>
  );
}

function normalizeCitationSources(sources: CitationSource[]) {
  const used = new Set<number>();
  let nextId = 1;
  return sources.map((source) => {
    const rawId = Number(source.id);
    let id = Number.isFinite(rawId) && rawId > 0 ? rawId : 0;
    if (!id || used.has(id)) {
      while (used.has(nextId)) nextId += 1;
      id = nextId;
    }
    used.add(id);
    return {
      ...source,
      id,
      title: source.title || source.url || source.collection || source.kind || `来源 ${id}`,
    };
  });
}

function normalizeCitationTokens(content: string, sources: CitationSource[]) {
  const validIds = new Set(sources.map((source) => Number(source.id)).filter(Number.isFinite));
  const toCitationLink = (raw: string) => {
    const id = Number(raw);
    return validIds.has(id) ? `[${id}](#citation-${id})` : '';
  };

  return content
    .replace(/\[\[\^(\d+)\]\]\(<[^>]+>\)/g, (_match, id: string) => toCitationLink(id))
    .replace(/\[\^(\d+)\]/g, (_match, id: string) => toCitationLink(id))
    .replace(/(^|[^\]!])\[(\d+)\](?!\()/g, (_match, prefix: string, id: string) => `${prefix}${toCitationLink(id)}`);
}

function parseCitationHref(href?: string) {
  const match = href?.match(/^#citation-(\d+)$/);
  return match ? Number(match[1]) : null;
}

function sourceKey(source: CitationSource, index: number) {
  const parts = [
    source.id,
    source.kind,
    source.url,
    source.collection,
    source.documentId,
    source.chunkId,
    source.title,
    index,
  ]
    .map((item) => String(item ?? '').trim())
    .filter(Boolean);
  return parts.length ? parts.join('|') : `source-${index}`;
}

function CitationSourcesList({ sources }: { sources: CitationSource[] }) {
  return (
    <div className="mt-3 min-w-0 max-w-full overflow-hidden border-t border-slate-100 pt-3">
      <p className="text-xs font-semibold text-slate-500">参考来源</p>
      <div className="mt-2 space-y-2">
        {sources.map((source, index) => {
          const location =
            source.url ||
            [source.collection, source.section].filter(Boolean).join(' / ') ||
            source.kind ||
            'local source';
          const className =
            'flex min-w-0 max-w-full items-start gap-2 overflow-hidden rounded-lg border border-slate-100 bg-slate-50 px-2.5 py-2 text-xs text-slate-700 transition hover:border-brand-200 hover:bg-brand-50';
          const body = (
            <>
              <span className="mt-0.5 shrink-0 rounded bg-white px-1.5 py-0.5 font-semibold text-brand-700">
                {source.id}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium text-slate-900">{source.title || location}</span>
                <span className="mt-0.5 block truncate text-[11px] text-slate-500">{location}</span>
                {source.snippet && (
                  <span className="mt-1 line-clamp-2 block text-[11px] leading-4 text-slate-500">{source.snippet}</span>
                )}
              </span>
              {source.url ? <ExternalLink className="mt-0.5 size-3.5 shrink-0 text-slate-400" /> : null}
            </>
          );
          return source.url ? (
            <a key={sourceKey(source, index)} href={source.url} target="_blank" rel="noreferrer" className={className}>
              {body}
            </a>
          ) : (
            <div key={sourceKey(source, index)} className={className}>
              {body}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Safely extract plain text from React children (used for citation marker detection). */
function extractReactText(children: React.ReactNode): string {
  if (typeof children === 'string') return children;
  if (typeof children === 'number') return String(children);
  if (Array.isArray(children)) return children.map(extractReactText).join('');
  if (children && typeof children === 'object' && 'props' in children) {
    const element = children as { props?: { children?: React.ReactNode } };
    return extractReactText(element.props?.children);
  }
  return '';
}
