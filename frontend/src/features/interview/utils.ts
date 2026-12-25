import { type InterviewResponse, type InterviewSessionSummary, type ResumeAsset } from '@/lib/types';
import { toDisplayString } from '@/lib/utils';

export type RecommendedInterviewType =
  'simple' | 'project_deep_dive' | 'technical_basic' | 'behavioral' | 'system_design';

export type ChatInterviewState = {
  fromChat?: boolean;
  fromResume?: boolean;
  reset?: boolean;
  chatSessionId?: number;
  targetRole?: string;
  resumeText?: string;
  skills?: string[];
  interviewData?: InterviewResponse;
  reportSessionId?: number;
  launchMode?: 'page_structured';
  originalPrompt?: string;
  interviewLaunchId?: string;
  recommendedInterviewType?: RecommendedInterviewType;
  recommendedInterviewReason?: string;
  recommendedRounds?: number;
  recommendedFocusInstructions?: string[];
  recommendedCustomInstructions?: string;
  recommendedTargetCompany?: string;
  recommendedUseInterviewMemory?: boolean;
  targetJobId?: string;
  matchedJob?: { id: string; title: string; company: string; city: string };
};

export const MIN_INTERVIEW_ROUNDS = 3;
export const MAX_INTERVIEW_ROUNDS = 20;

export function clampInterviewRounds(value: number) {
  if (!Number.isFinite(value)) return 5;
  return Math.max(MIN_INTERVIEW_ROUNDS, Math.min(MAX_INTERVIEW_ROUNDS, Math.round(value)));
}
export const interviewUploadFileKey = 'jobagent:interview:selectedUploadFile';
/** 从助手跳入面试页时缓存 chatSessionId，面试结束后用于清除助手侧「进行中」面试 */
export const CHAT_INTERVIEW_LINK_KEY = 'jobagent:interview:linkedChatSessionId';
export const interviewLaunchPromises = new Map<string, Promise<InterviewResponse>>();

export function launchSessionStorageKey(launchId: string) {
  return `jobagent:interview:launch:${launchId}:sessionId`;
}

export function resumeAssetTitle(asset: ResumeAsset): string {
  return (
    asset.title ||
    asset.fileName ||
    `${asset.sourceType === 'GENERATED_OPTIMIZED' ? '优化简历' : '历史简历'} #${asset.id}`
  );
}

export function resumeAssetBody(asset: ResumeAsset): string {
  return asset.renderedMarkdown || asset.originalContent || '';
}

export function interviewTitle(item: InterviewSessionSummary | InterviewResponse): string {
  return item.title || item.planSummary || `模拟面试 #${item.sessionId}`;
}

export function normalizeInterviewStatus(status: unknown): InterviewResponse['status'] {
  const normalized = toDisplayString(status).trim().toLowerCase().replace(/-/g, '_');
  if (['completed', 'complete', 'finished', 'done'].includes(normalized)) {
    return 'completed';
  }
  if (['abandoned', 'abandon', 'cancelled', 'canceled', 'closed'].includes(normalized)) {
    return 'abandoned';
  }
  return 'in_progress';
}

export function withNormalizedInterviewStatus<T extends { status: unknown }>(
  item: T,
): Omit<T, 'status'> & { status: InterviewResponse['status'] } {
  return { ...item, status: normalizeInterviewStatus(item.status) };
}

export function isInterviewInProgress(session: { status: unknown } | null | undefined): boolean {
  return Boolean(session) && normalizeInterviewStatus(session?.status) === 'in_progress';
}


export const INTERVIEW_TYPE_LABELS: Record<string, string> = {
  simple: '综合面试',
  project_deep_dive: '项目深挖',
  technical_basic: '技术基础',
  behavioral: '行为面试',
  system_design: '系统设计',
  custom: '自定义',
};

export function formatDurationMs(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return '--:--';
  const totalSeconds = Math.floor(ms / 1000);
  const h = Math.floor(totalSeconds / 3600);
  const m = Math.floor((totalSeconds % 3600) / 60);
  const s = totalSeconds % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

export function formatDurationText(ms: number | null | undefined): string {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return '--';
  const sec = Math.round(ms / 1000);
  if (sec < 60) return `${sec} 秒`;
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return s ? `${m} 分 ${s} 秒` : `${m} 分`;
}

export function scoreTier(score: number | null | undefined): {
  label: string;
  text: string;
  bg: string;
  hex: string;
  stroke: string;
} {
  if (score == null) return { label: '未评分', text: 'text-slate-600', bg: 'bg-slate-100', hex: '#94a3b8', stroke: '#94a3b8' };
  if (score >= 80) return { label: '表现优秀', text: 'text-emerald-700', bg: 'bg-emerald-100', hex: '#10b981', stroke: '#10b981' };
  if (score >= 60) return { label: '基本达标', text: 'text-amber-700', bg: 'bg-amber-100', hex: '#f59e0b', stroke: '#f59e0b' };
  return { label: '需要加强', text: 'text-rose-700', bg: 'bg-rose-100', hex: '#f43f5e', stroke: '#f43f5e' };
}

export function targetRoundsOf(session: InterviewResponse): number {
  const meta = session.metadata?.targetRounds;
  if (typeof meta === 'number' && meta > 0) return Math.min(20, Math.round(meta));
  const match = (session.planSummary || '').match(/共\s*(\d+)\s*轮/);
  if (match) return Math.max(1, Math.min(20, Number(match[1])));
  return 7;
}

export function pairTranscript(turns: InterviewResponse['turns']) {
  const pairs: Array<{ question: string; answer: string; durationMs?: number | null }> = [];
  let lastQuestion: string | null = null;
  for (const t of turns) {
    if (t.speaker === 'agent' && t.score == null && (t.content || '').trim()) {
      lastQuestion = t.content.trim();
    } else if (t.speaker === 'candidate') {
      pairs.push({ question: lastQuestion || '（面试问题）', answer: t.content || '', durationMs: t.durationMs });
    }
  }
  return pairs;
}

export function normalizeInterviewReport(session: InterviewResponse) {
  if (session.report) return session.report;
  const questions = pairTranscript(session.turns);
  const items = questions.map((pair, idx) => {
    const answerIdx = session.turns.findIndex((t, i) => t.speaker === 'candidate' && t.content === pair.answer && i >= idx);
    const fb = session.turns.slice(Math.max(0, answerIdx + 1)).find((t) => t.speaker === 'agent' && t.score != null);
    return {
      round: idx + 1,
      question: pair.question,
      answer: pair.answer,
      score: fb?.score ?? null,
      feedback: fb?.content ?? '',
      durationMs: pair.durationMs ?? null,
      covered: fb?.evaluation?.covered ?? null,
      missingPoints: fb?.evaluation?.missingPoints ?? [],
      evidenceSummary: fb?.evaluation?.evidenceSummary ?? null,
      nextProbe: fb?.evaluation?.nextProbe ?? null,
      competency: '综合表现',
    };
  });
  const scores = items.map((i) => i.score).filter((s): s is number => typeof s === 'number');
  const durations = items.map((i) => i.durationMs).filter((d): d is number => typeof d === 'number');
  return {
    overallScore: session.overallScore ?? (scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : null),
    answeredCount: items.length,
    targetRounds: targetRoundsOf(session),
    avgScore: scores.length ? Math.round(scores.reduce((a, b) => a + b, 0) / scores.length) : null,
    maxScore: scores.length ? Math.max(...scores) : null,
    minScore: scores.length ? Math.min(...scores) : null,
    totalDurationMs: durations.length ? durations.reduce((a, b) => a + b, 0) : null,
    avgAnswerDurationMs: durations.length ? Math.round(durations.reduce((a, b) => a + b, 0) / durations.length) : null,
    earlyExited: false,
    dimensions: scores.length ? [{ name: '综合表现', score: Math.round(scores.reduce((a, b) => a + b, 0) / scores.length), count: scores.length }] : [],
    scoreTrend: items.filter((i): i is typeof i & { score: number } => typeof i.score === 'number').map((i) => ({ round: i.round, score: i.score, durationMs: i.durationMs })),
    items,
  };
}


export function interviewTypeLabelOf(session: InterviewResponse): string {
  const raw = session.metadata?.interviewType;
  const key = typeof raw === "string" ? raw : "simple";
  return INTERVIEW_TYPE_LABELS[key] || "模拟面试";
}
