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
