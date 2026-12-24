import { type ResumeAsset, type StructuredResume } from '@/lib/types';
import { toDisplayString } from '@/lib/utils';

export const emptyStructuredResume: StructuredResume = {
  headline: '',
  summary: '',
  skills: [],
  education: [],
  projects: [],
  experience: [],
  internships: [],
};

export type InputMode = 'upload' | 'manual';
export const resumeUploadFileKey = 'jobagent:resume:selectedUploadFile';
export function formatQualityCheck(item: unknown): string {
  if (typeof item === 'string') {
    const text = item.trim();
    const legacyMatch = text.match(/^\{\s*['"]type['"]:\s*['"]([^'"]+)['"],\s*['"]detail['"]:\s*['"](.+)['"]\s*\}$/);
    if (legacyMatch) {
      return `${legacyMatch[1]}：${legacyMatch[2]}`;
    }
    return text;
  }
  if (item && typeof item === 'object') {
    const record = item as Record<string, unknown>;
    const detail = record.detail ?? record.message ?? record.text ?? record.summary ?? record.check;
    const type = record.type ?? record.category;
    if (detail !== undefined && detail !== null && detail !== '') {
      const detailText = toDisplayString(detail);
      const typeText = toDisplayString(type);
      return typeText ? `${typeText}：${detailText}` : detailText;
    }
  }
  return '';
}

export function normalizeQualityChecks(items?: unknown[] | null): string[] {
  return (items ?? []).map(formatQualityCheck).filter(Boolean);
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
