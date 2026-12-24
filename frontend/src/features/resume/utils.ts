import { type ResumeAsset, type ResumeReviewItem, type StructuredResume } from '@/lib/types';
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
export type GenerateOptions = {
  userSupplements?: Array<Record<string, string>>;
  structuredOverride?: StructuredResume;
  resumeTextOverride?: string;
};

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

// ── Inline Review Preview ────────────────────────────────────────────────

export function matchReviewToLines(
  lines: string[],
  items: ResumeReviewItem[],
): { lineToItems: Map<number, ResumeReviewItem[]>; unlocated: ResumeReviewItem[] } {
  const lineToItems = new Map<number, ResumeReviewItem[]>();
  const unlocated: ResumeReviewItem[] = [];
  const usedLines = new Set<number>();

  for (const item of items) {
    const original = item.originalSentence.trim();
    let foundIndex: number | null = null;

    // 1) Exact match on cleaned line
    for (let i = 0; i < lines.length; i++) {
      if (usedLines.has(i)) continue;
      const cleaned = lines[i].replace(/^[-*]\s*/, '').trim();
      if (cleaned === original) {
        foundIndex = i;
        break;
      }
    }

    // 2) Contains match
    if (foundIndex === null) {
      for (let i = 0; i < lines.length; i++) {
        if (usedLines.has(i)) continue;
        const cleaned = lines[i].replace(/^[-*]\s*/, '').trim();
        if (cleaned.includes(original) || original.includes(cleaned)) {
          foundIndex = i;
          break;
        }
      }
    }

    // 3) Normalized match (collapse whitespace, lowercase)
    if (foundIndex === null) {
      const normOriginal = original.replace(/\s+/g, ' ').toLowerCase();
      for (let i = 0; i < lines.length; i++) {
        if (usedLines.has(i)) continue;
        const normLine = lines[i]
          .replace(/^[-*]\s*/, '')
          .replace(/\s+/g, ' ')
          .toLowerCase();
        if (normLine.includes(normOriginal) || normOriginal.includes(normLine)) {
          foundIndex = i;
          break;
        }
      }
    }

    if (foundIndex !== null) {
      usedLines.add(foundIndex);
      const existing = lineToItems.get(foundIndex) ?? [];
      existing.push(item);
      lineToItems.set(foundIndex, existing);
    } else {
      unlocated.push(item);
    }
  }

  return { lineToItems, unlocated };
}
