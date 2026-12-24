import type { ResumeUploadPreviewResponse, ResumeUploadResponse, StructuredResume } from './types';
import { removeSessionFile } from './fileSession';
import { normalizeTargetRole } from './targetRole';
import { applySessionStateChanges, listSessionStateKeys, removeSessionStates } from './sessionState';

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

const WORKFLOW_SESSION_PREFIXES = [
  'jobagent:start:',
  'jobagent:resume:',
  'jobagent:match:',
  'jobagent:interview:',
] as const;

export function clearAllWorkflowSessionStorage(): void {
  try {
    const keys = listSessionStateKeys().filter((key) =>
      WORKFLOW_SESSION_PREFIXES.some((prefix) => key.startsWith(prefix)),
    );
    removeSessionStates(keys);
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
    const skills = result.structuredResume.skills ?? [];

    removeSessionFile('jobagent:start:selectedUploadFile');
    removeSessionFile('jobagent:resume:selectedUploadFile');
    removeSessionFile('jobagent:interview:selectedUploadFile');

    const patch: Record<string, unknown> = {
      [WORKFLOW_STORE_KEYS.startUploadPreview]: preview,
      [WORKFLOW_STORE_KEYS.startUploadedFileName]: fileName,
      [WORKFLOW_STORE_KEYS.startSelectedSkills]: skills,
      [WORKFLOW_STORE_KEYS.startInputMode]: 'upload',
      [WORKFLOW_STORE_KEYS.resumeResumeText]: result.extractedText,
      [WORKFLOW_STORE_KEYS.resumeStructured]: result.structuredResume,
      [WORKFLOW_STORE_KEYS.resumeUploadedFileName]: fileName,
      [WORKFLOW_STORE_KEYS.resumeInputMode]: 'manual',
      [WORKFLOW_STORE_KEYS.matchManualResumeText]: result.extractedText,
      [WORKFLOW_STORE_KEYS.matchManualSummary]: manualSummaryFromStructured(result.structuredResume),
      [WORKFLOW_STORE_KEYS.matchManualProjects]: '',
      [WORKFLOW_STORE_KEYS.matchSelectedSkills]: skills,
      [WORKFLOW_STORE_KEYS.matchInputMode]: 'manual',
      [WORKFLOW_STORE_KEYS.interviewManualResumeText]: result.extractedText,
      [WORKFLOW_STORE_KEYS.interviewManualSummary]: manualSummaryFromStructured(result.structuredResume),
      [WORKFLOW_STORE_KEYS.interviewSelectedSkills]: skills,
      [WORKFLOW_STORE_KEYS.interviewInputMode]: 'manual',
      [WORKFLOW_STORE_KEYS.interviewUploadedFileName]: fileName,
    };

    const roleRaw = options?.targetRoleHint?.trim();
    const role = roleRaw ? normalizeTargetRole(roleRaw) : undefined;
    if (role) {
      patch[WORKFLOW_STORE_KEYS.startTargetRole] = role;
      patch[WORKFLOW_STORE_KEYS.resumeTargetRole] = role;
      patch[WORKFLOW_STORE_KEYS.matchTargetRole] = role;
      patch[WORKFLOW_STORE_KEYS.interviewTargetRole] = role;
    }

    applySessionStateChanges(patch, STALE_AFTER_CHAT_RESUME_KEYS);
  } catch {
    // ignore
  }
}
