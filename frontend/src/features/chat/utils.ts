import { fetchChatSession, sendChatStream } from '@/lib/api';
import { normalizeTargetRole } from '@/lib/targetRole';
import type { MessageMeta } from '@/lib/chatContext';
import { type ChatAction, type MatchItem } from '@/lib/types';

import { Bot, BriefcaseBusiness, FileText, Sparkles, Target } from 'lucide-react';

export type InterviewEntryChoice = {
  msg?: MessageMeta;
  prompt?: string;
  interviewConfig?: ChatAction['interviewConfig'];
};

export type ConfirmedChatAction = {
  confirmationId?: string | null;
  actionType: string;
  deliveryMode?: 'chat_quick' | 'page_structured';
  interviewConfig?: ChatAction['interviewConfig'];
};

export type ChatResumeReviewMeta = MessageMeta & {
  resumeReviewDecisions?: Record<string, 'accept' | 'reject' | 'supplement'>;
  resumeSupplementTexts?: Record<string, string>;
};

export type InterviewRecommendationConfig = NonNullable<ChatAction['interviewConfig']>;
export type InterviewRecommendationType = NonNullable<InterviewRecommendationConfig['interviewType']>;
export type InterviewFlowExtra = {
  targetJobId?: string;
  matchedJob?: { id: string; title: string; company: string; city: string };
  targetRole?: string;
  interviewConfig?: ChatAction['interviewConfig'];
};

export type MemoryUpdateItem = {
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

export const CHAT_INTERVIEW_MIN_ROUNDS = 3;
export const CHAT_INTERVIEW_MAX_ROUNDS = 20;

export const INTERVIEW_TYPE_LABELS: Record<InterviewRecommendationType, string> = {
  simple: '通用面试',
  project_deep_dive: '项目深挖',
  technical_basic: '技术基础',
  behavioral: '行为面试',
  system_design: '系统设计',
};

export function interviewTypeLabel(type?: InterviewRecommendationConfig['interviewType']) {
  return type ? (INTERVIEW_TYPE_LABELS[type] ?? '通用面试') : '通用面试';
}

export function clampChatInterviewRounds(value: unknown) {
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return 7;
  return Math.max(CHAT_INTERVIEW_MIN_ROUNDS, Math.min(CHAT_INTERVIEW_MAX_ROUNDS, Math.round(parsed)));
}

export function normalizeInterviewConfig(config?: ChatAction['interviewConfig']): InterviewRecommendationConfig {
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

export function buildInterviewConfigFromMatch(item: MatchItem): InterviewRecommendationConfig {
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

export function createInterviewLaunchId(sessionId: number | null, prompt?: string) {
  const randomId =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : `${Date.now()}-${Math.random().toString(36).slice(2)}`;
  return `chat-${sessionId ?? 'new'}-${randomId}-${(prompt ?? '').slice(0, 24)}`;
}

export function readNowMs() {
  return typeof performance !== 'undefined' ? performance.now() : Date.now();
}

export function formatSessionTime(iso?: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const now = new Date();
  const hours = String(date.getHours()).padStart(2, '0');
  const minutes = String(date.getMinutes()).padStart(2, '0');
  const sameDay =
    date.getFullYear() === now.getFullYear() && date.getMonth() === now.getMonth() && date.getDate() === now.getDate();
  if (sameDay) return `${hours}:${minutes}`;
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${month}-${day} ${hours}:${minutes}`;
}

export const FLOW_LABELS: Record<string, { label: string; icon: typeof Target; path: string }> = {
  match_jobs: { label: '岗位匹配', icon: Target, path: '/match' },
  generate_resume: { label: '简历优化', icon: FileText, path: '/resume' },
  start_interview: { label: '模拟面试', icon: Sparkles, path: '/interview' },
  search_jobs: { label: '搜索岗位', icon: BriefcaseBusiness, path: '/match' },
  get_job_detail: { label: '查看岗位', icon: BriefcaseBusiness, path: '/match' },
  search_external_jobs: { label: '外部岗位', icon: BriefcaseBusiness, path: '/match' },
  fetch_job_jd: { label: '岗位 JD', icon: BriefcaseBusiness, path: '/match' },
};

/** 助手气泡内快捷按钮：始终用中文，避免后端仍返回英文 tool 描述 */
export const SPECIALIST_LABELS: Record<string, string> = {
  match: '岗位匹配专员',
  resume: '简历优化专员',
  chat: '对话助手',
  orchestrator: '求职主控',
  research: '资料检索',
  memory: '上下文整理',
  workflow: '工作流执行',
};

export const HANDOFF_MESSAGES: Record<string, string> = {
  handoff_resume: '请简历优化专员根据刚才的匹配结果，帮我优化简历',
  handoff_interview: '请针对刚才匹配的岗位，帮我开始模拟面试',
  handoff_match: '请岗位匹配专员帮我重新匹配岗位',
};

export const ACTION_BUTTON_LABEL_ZH: Record<string, string> = {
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

export function actionButtonLabel(action: ChatAction): string {
  if (action.actionType.startsWith('confirm_tool:')) {
    return action.description || '确认执行';
  }
  return ACTION_BUTTON_LABEL_ZH[action.actionType] ?? action.description;
}

export const QUICK_PROMPTS = [
  { label: '帮我匹配适合的岗位', message: '我想看看哪些岗位适合我，帮我做岗位匹配', icon: Target },
  { label: '优化我的简历', message: '帮我优化一下简历，让表达更贴近目标岗位', icon: FileText },
  { label: '开始模拟面试', message: '我想练习面试，开始模拟面试吧', icon: Bot },
];

export const CHAT_RUNNING_STEPS = [
  { step: 'agent.bootstrap', summary: '正在理解你的需求…' },
  { step: 'agent.plan', summary: '正在制定执行计划…' },
];

export function hasRichMessageData(message: MessageMeta) {
  return Boolean(message.actions?.length || message.matchData || message.resumeData || message.interviewData);
}

export function enrichAssistantMessage(message: MessageMeta, response: Awaited<ReturnType<typeof sendChatStream>>) {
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

export function hasCitationTokens(content?: string | null) {
  const text = String(content ?? '');
  return /\[\^\d+\]/.test(text) || /\[\[\^\d+\]\]\(/.test(text) || /(^|[^\]!])\[\d+\](?!\()/.test(text);
}

export function shouldPreserveStreamingCitations(
  streamingContent: string,
  finalContent: string,
  sources?: Awaited<ReturnType<typeof sendChatStream>>['sources'],
) {
  return Boolean(sources?.length && hasCitationTokens(streamingContent) && !hasCitationTokens(finalContent));
}

export function mergePreservedMessageMeta(serverMessages: MessageMeta[], localMessages: MessageMeta[]) {
  return serverMessages.map((serverMessage, index) => {
    const localMessage = localMessages[index];
    if (
      localMessage &&
      localMessage.role === serverMessage.role &&
      localMessage.content === serverMessage.content &&
      (hasRichMessageData(localMessage) ||
        Boolean(localMessage.trace?.length) ||
        (localMessage.traceDurationMs !== undefined && localMessage.traceDurationMs !== null))
    ) {
      return {
        ...serverMessage,
        actions: localMessage.actions,
        matchData: localMessage.matchData,
        resumeData: localMessage.resumeData,
        interviewData: localMessage.interviewData,
        trace: localMessage.trace,
        traceDurationMs: localMessage.traceDurationMs,
        traceStartedAt: localMessage.traceStartedAt,
        traceOutcome: localMessage.traceOutcome,
      };
    }
    return serverMessage;
  });
}

/** 从服务端 matchResult 重建富消息数据，直接挂到最近一条 assistant 消息上（不再依赖关键词匹配） */
export function reconstructRichDataFromSession(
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
export function reconstructResumeDataFromSession(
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
export function reconstructSpecialistFromSession(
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

export function isMeaningfulTargetRole(value?: string | null) {
  const text = String(value ?? '').trim();
  return (
    Boolean(text) &&
    !text.includes('性别:') &&
    !text.includes('出生年月') &&
    !text.includes('个人主⻚') &&
    text.length <= 60
  );
}

export function normalizeProfileTargetRole(session: Awaited<ReturnType<typeof fetchChatSession>>) {
  const displayRole = isMeaningfulTargetRole(session.displayProfile?.targetRole)
    ? session.displayProfile?.targetRole
    : '';
  if (displayRole) {
    return normalizeTargetRole(displayRole);
  }
  return '';
}

export function normalizeProfileSkills(session: Awaited<ReturnType<typeof fetchChatSession>>) {
  const source = session.displayProfile?.skills ?? [];
  return Array.from(new Set(source.map((skill) => String(skill).trim()).filter((skill) => skill.length > 0))).slice(
    0,
    12,
  );
}

export function buildProfileFromSession(session: Awaited<ReturnType<typeof fetchChatSession>>) {
  const hasResumeBody = Boolean((session.resumeText ?? '').trim());
  return {
    name: session.displayProfile?.name || '',
    targetRole: normalizeProfileTargetRole(session),
    skills: normalizeProfileSkills(session),
    uploadFileName: session.displayProfile?.uploadFileName || undefined,
    resumeUploaded: Boolean(session.displayProfile?.resumeUploaded) || hasResumeBody,
  };
}

export function hasMeaningfulProfile(profile: {
  name: string;
  targetRole: string;
  skills: string[];
  resumeUploaded: boolean;
}) {
  return Boolean(profile.name || profile.targetRole || profile.skills.length || profile.resumeUploaded);
}
