import type { JobSummary, MatchItem } from './types';

/**
 * 从岗位快照 / JD 文本中解析【薪资】【福利】等区块（与后端自在/mock JD 格式一致）。
 */

export function parseJobJDBlocks(full: string): Record<string, string> {
  const text = (full || '').trim();
  const out: Record<string, string> = {};
  if (!text) return out;
  const re = /【([^】]+)】\s*([\s\S]*?)(?=【[^】]+】|$)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    const key = m[1].trim();
    const body = m[2].trim();
    if (key) out[key] = body;
  }
  return out;
}

/** 卡片上展示的待遇一行预览 */
export function salaryPreviewLine(full: string): string | null {
  const blocks = parseJobJDBlocks(full);
  const sal = blocks['薪资'];
  if (sal) {
    const first = sal.split(/\n/)[0]?.trim();
    if (first) return first.length > 80 ? `${first.slice(0, 77)}…` : first;
  }
  const fallback = full.match(/【薪资】\s*([^\n]+)/);
  if (fallback?.[1]) return fallback[1].trim().slice(0, 120);
  const kw = full.match(/(?:薪资|月薪|年薪)[：:\s]*([^\n]+)/i);
  return kw?.[1]?.trim().slice(0, 120) ?? null;
}

export function matchDetailUrl(job: { url?: string }, snapshot?: { jobRef?: { url?: string } } | null): string {
  const u = job.url?.trim();
  if (u) return u;
  const r = snapshot?.jobRef?.url?.trim();
  return r || '';
}

/** 卡片上展示的岗位基本信息（缺字段则跳过，不抛错） */
export function jobBasicsPreviewLines(item: MatchItem): string[] {
  const lines: string[] = [];
  const j: JobSummary = item.job;
  try {
    const city = j.city?.trim();
    if (city) lines.push(`地点：${city}`);
    const edu = j.educationRequirement?.trim();
    if (edu) lines.push(`学历要求：${edu}`);
    const skills = (j.skills || []).map((s) => String(s).trim()).filter(Boolean).slice(0, 8);
    if (skills.length) lines.push(`技能：${skills.join('、')}`);
    const desc = (j.description || '').trim();
    if (desc) {
      const first = desc.split(/\n+/)[0]?.trim() ?? '';
      if (first) lines.push(first.length > 120 ? `${first.slice(0, 117)}…` : first);
    }
  } catch {
    /* ignore */
  }
  return lines;
}
