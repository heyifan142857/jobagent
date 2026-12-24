import type { ResumeUploadPreviewResponse, ResumeUploadResponse, StructuredResume } from './types';
import { removeSessionFile } from './fileSession';
import { normalizeTargetRole } from './targetRole';

/** 与 useSessionState / HomePage、ResumePage 使用的 key 保持一致 */
export const WORKFLOW_STORE_KEYS = {
  startUploadPreview: 'jobagent:start:uploadPreview',
  startUploadedFileName: 'jobagent:start:uploadedFileName',
  startSelectedSkills: 'jobagent:start:selectedSkills',
  startInputMode: 'jobagent:start:inputMode',
  startTargetRole: 'jobagent:start:targetRole',
  resumeResumeText: 'jobagent:resume:resumeText',
  resumeStructured: 'jobagent:resume:structuredResume',
  resumeUploadedFileName: 'jobagent:resume:uploadedFileName',
  resumeInputMode: 'jobagent:resume:inputMode',
  resumeTargetRole: 'jobagent:resume:targetRole',
  matchTargetRole: 'jobagent:match:targetRole',
  matchManualResumeText: 'jobagent:match:manualResumeText',
  matchManualSummary: 'jobagent:match:manualSummary',
  matchManualProjects: 'jobagent:match:manualProjects',
  matchSelectedSkills: 'jobagent:match:selectedSkills',
  matchInputMode: 'jobagent:match:inputMode',
  interviewTargetRole: 'jobagent:interview:targetRole',
  interviewManualResumeText: 'jobagent:interview:manualResumeText',
  interviewManualSummary: 'jobagent:interview:manualSummary',
  interviewSelectedSkills: 'jobagent:interview:selectedSkills',
  interviewInputMode: 'jobagent:interview:inputMode',
  interviewUploadedFileName: 'jobagent:interview:uploadedFileName',
} as const;

const WORKFLOW_SESSION_PREFIXES = ['jobagent:start:', 'jobagent:resume:', 'jobagent:match:', 'jobagent:interview:'] as const;

/** 新对话时清空各工作流页 sessionStorage，避免仍显示上一份简历。 */
export function clearAllWorkflowSessionStorage(): void {
  try {
    const s = typeof sessionStorage !== 'undefined' ? sessionStorage : null;
    if (!s) {
      return;
    }
    const keys: string[] = [];
    for (let i = 0; i < s.length; i++) {
      const k = s.key(i);
      if (k && WORKFLOW_SESSION_PREFIXES.some((p) => k.startsWith(p))) {
        keys.push(k);
      }
    }
    keys.forEach((k) => s.removeItem(k));
  } catch {
    // ignore
  }
}

function skillSummaryLine(skills: string[]): string {
  const list = (skills ?? []).map((x) => String(x).trim()).filter(Boolean);
  return list.length ? `掌握 ${list.join('、')} 等技能` : '';
}

function manualSummaryFromStructured(sr: StructuredResume): string {
  const parts: string[] = [];
  if (sr.summary?.trim()) {
    parts.push(sr.summary.trim());
  }
  if (sr.headline?.trim()) {
    parts.push(sr.headline.trim());
  }
  const line = skillSummaryLine(sr.skills ?? []);
  if (line) {
    parts.push(line);
  }
  return parts.join('\n').trim();
}

const STALE_AFTER_CHAT_RESUME_KEYS = [
  'jobagent:start:matchResult',
  'jobagent:start:resumeResult',
  'jobagent:start:interviewResult',
  'jobagent:resume:generated',
  'jobagent:interview:session',
  'jobagent:interview:answer',
  'jobagent:match:result',
] as const;

/**
 * 对话内解析简历成功后，写入一键开始、简历优化、岗位匹配、模拟面试等页依赖的 sessionStorage。
 */
export function syncWorkflowStoresFromChatResume(
  result: ResumeUploadResponse,
  fileName: string,
  options?: { targetRoleHint?: string },
): void {
  try {
    const preview: ResumeUploadPreviewResponse = {
      extractedText: result.extractedText,
      structuredResume: result.structuredResume,
      trace: [],
      warnings: [],
    };
    const storage = typeof sessionStorage !== 'undefined' ? sessionStorage : null;
    if (!storage) {
      return;
    }
    for (const k of STALE_AFTER_CHAT_RESUME_KEYS) {
      storage.removeItem(k);
    }
    removeSessionFile('jobagent:start:selectedUploadFile');
    removeSessionFile('jobagent:resume:selectedUploadFile');
    removeSessionFile('jobagent:interview:selectedUploadFile');

    storage.setItem(WORKFLOW_STORE_KEYS.startUploadPreview, JSON.stringify(preview));
    storage.setItem(WORKFLOW_STORE_KEYS.startUploadedFileName, JSON.stringify(fileName));
    storage.setItem(WORKFLOW_STORE_KEYS.startSelectedSkills, JSON.stringify(result.structuredResume.skills ?? []));
    storage.setItem(WORKFLOW_STORE_KEYS.startInputMode, JSON.stringify('upload'));
    const roleRaw = options?.targetRoleHint?.trim();
    const role = roleRaw ? normalizeTargetRole(roleRaw) : undefined;
    if (role) {
      storage.setItem(WORKFLOW_STORE_KEYS.startTargetRole, JSON.stringify(role));
      storage.setItem(WORKFLOW_STORE_KEYS.resumeTargetRole, JSON.stringify(role));
      storage.setItem(WORKFLOW_STORE_KEYS.matchTargetRole, JSON.stringify(role));
      storage.setItem(WORKFLOW_STORE_KEYS.interviewTargetRole, JSON.stringify(role));
    }
    storage.setItem(WORKFLOW_STORE_KEYS.resumeResumeText, JSON.stringify(result.extractedText));
    storage.setItem(WORKFLOW_STORE_KEYS.resumeStructured, JSON.stringify(result.structuredResume));
    storage.setItem(WORKFLOW_STORE_KEYS.resumeUploadedFileName, JSON.stringify(fileName));
    storage.setItem(WORKFLOW_STORE_KEYS.resumeInputMode, JSON.stringify('manual'));

    const manualSummary = manualSummaryFromStructured(result.structuredResume);
    storage.setItem(WORKFLOW_STORE_KEYS.matchManualResumeText, JSON.stringify(result.extractedText));
    storage.setItem(WORKFLOW_STORE_KEYS.matchManualSummary, JSON.stringify(manualSummary));
    storage.setItem(WORKFLOW_STORE_KEYS.matchManualProjects, JSON.stringify(''));
    storage.setItem(WORKFLOW_STORE_KEYS.matchSelectedSkills, JSON.stringify(result.structuredResume.skills ?? []));
    storage.setItem(WORKFLOW_STORE_KEYS.matchInputMode, JSON.stringify('manual'));

    storage.setItem(WORKFLOW_STORE_KEYS.interviewManualResumeText, JSON.stringify(result.extractedText));
    storage.setItem(WORKFLOW_STORE_KEYS.interviewManualSummary, JSON.stringify(manualSummary));
    storage.setItem(WORKFLOW_STORE_KEYS.interviewSelectedSkills, JSON.stringify(result.structuredResume.skills ?? []));
    storage.setItem(WORKFLOW_STORE_KEYS.interviewInputMode, JSON.stringify('manual'));
    storage.setItem(WORKFLOW_STORE_KEYS.interviewUploadedFileName, JSON.stringify(fileName));
  } catch {
    // quota / private mode
  }
}
