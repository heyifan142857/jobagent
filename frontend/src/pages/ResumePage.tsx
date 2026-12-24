import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Archive,
  ArrowLeft,
  CheckCircle2,
  Download,
  Eye,
  FileText,
  Loader2,
  MessageSquare,
  RefreshCcw,
  Sparkles,
  ThumbsDown,
} from 'lucide-react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

import { FileDropzone } from '../components/FileDropzone';
import { SearchableSelect } from '../components/SearchableSelect';
import { SkillTagInput } from '../components/SkillTagInput';
import { ResumeLivePreview } from '../components/ResumeLivePreview';
import { TraceTimeline } from '../components/TraceTimeline';
import { useChatProfile, useWorkflowResumeSyncTick } from '../lib/chatContext';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/card';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Textarea } from '../components/ui/textarea';
import {
  archiveResumeAsset,
  exportResume,
  fetchExternalJobs,
  fetchJobs,
  fetchResumeAssets,
  generateResumeStream,
  parseResumeUpload,
  rewriteReviewItem,
  setDefaultResumeAsset,
} from '../lib/api';
import { readSessionState } from '../lib/sessionState';
import { readSessionFile, writeSessionFile } from '../lib/fileSession';
import {
  buildCandidateProfile,
  buildResumeText,
  getCompanyOptions,
  getRoleOptions,
  getSkillOptions,
} from '../lib/profile';
import { useSessionState } from '../lib/sessionState';
import { normalizeTargetRole } from '../lib/targetRole';
import type {
  JobSummary,
  ResumeAsset,
  ResumeResponse,
  ResumeReviewItem,
  ResumeSnapshot,
  ResumeUploadResponse,
  ResumeVariant,
  StructuredResume,
  TraceStep,
} from '../lib/types';
import { extractResumeSnapshot, uniqueValues, upsertTraceStep } from '../lib/utils';
import { cn } from '../lib/utils';
import { toDisplayString } from '../lib/utils';
const emptyStructuredResume: StructuredResume = {
  headline: '',
  summary: '',
  skills: [],
  education: [],
  projects: [],
  experience: [],
  internships: [],
};

type InputMode = 'upload' | 'manual';
const resumeUploadFileKey = 'jobagent:resume:selectedUploadFile';
type GenerateOptions = {
  userSupplements?: Array<Record<string, string>>;
  structuredOverride?: StructuredResume;
  resumeTextOverride?: string;
};

function formatQualityCheck(item: unknown): string {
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

function normalizeQualityChecks(items?: unknown[] | null): string[] {
  return (items ?? []).map(formatQualityCheck).filter(Boolean);
}

function resumeAssetTitle(asset: ResumeAsset): string {
  return (
    asset.title ||
    asset.fileName ||
    `${asset.sourceType === 'GENERATED_OPTIMIZED' ? '优化简历' : '历史简历'} #${asset.id}`
  );
}

function resumeAssetBody(asset: ResumeAsset): string {
  return asset.renderedMarkdown || asset.originalContent || '';
}

// ── Inline Review Preview ────────────────────────────────────────────────

function matchReviewToLines(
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

type InlineReviewPreviewProps = {
  baseMarkdown: string;
  reviewItems: ResumeReviewItem[];
  decisions: Record<string, 'accept' | 'reject' | 'supplement'>;
  supplementTexts: Record<string, string>;
  supplementInputItem: string | null;
  rewritingItemId: string | null;
  disabled: boolean;
  onDecision: (itemId: string, decision: 'accept' | 'reject' | 'supplement') => void;
  onRewriteSupplement: (itemId: string) => void;
  onShowSupplementInput: (itemId: string | null) => void;
  onSupplementTextChange: (itemId: string, text: string) => void;
};

function InlineReviewPreview({
  baseMarkdown,
  reviewItems,
  decisions,
  supplementTexts,
  supplementInputItem,
  rewritingItemId,
  disabled,
  onDecision,
  onRewriteSupplement,
  onShowSupplementInput,
  onSupplementTextChange,
}: InlineReviewPreviewProps) {
  const lines = useMemo(() => baseMarkdown.split('\n'), [baseMarkdown]);
  const { lineToItems, unlocated } = useMemo(() => matchReviewToLines(lines, reviewItems), [lines, reviewItems]);

  // Build derived lines with accept decisions applied
  const derivedLines = useMemo(() => {
    const result = [...lines];
    for (const [lineIdx, items] of lineToItems) {
      for (const item of items) {
        const decision = decisions[item.id];
        if (decision === 'accept') {
          const prefix = result[lineIdx].match(/^(\s*[-*]\s*)/)?.[1] ?? '';
          result[lineIdx] = `${prefix}${item.suggestedSentence}`;
        }
      }
    }
    return result;
  }, [lines, lineToItems, decisions]);

  function riskBadgeVariant(risk: string, reviewType?: string) {
    if (reviewType === 'enrichment') return 'accent' as const;
    if (risk === 'high' || risk === 'medium') return 'warning' as const;
    return 'secondary' as const;
  }

  function riskLabel(risk: string, reviewType?: string) {
    if (reviewType === 'enrichment') return '虚构详情';
    if (risk === 'high') return '高风险';
    if (risk === 'medium') return '中风险';
    return '建议';
  }

  // Render: markdown chunks interspersed with review tags
  const rendered = useMemo(() => {
    const elements: React.ReactNode[] = [];
    // Find all line indices that have review items
    const reviewLineIndices = new Set(lineToItems.keys());

    let markdownBuffer: string[] = [];
    let keyCounter = 0;

    function flushMarkdownBuffer() {
      if (markdownBuffer.length > 0) {
        const mdText = markdownBuffer.join('\n');
        elements.push(
          <div
            key={`md-${keyCounter++}`}
            className="resume-preview resume-preview-dark text-sm leading-6 text-white/82"
          >
            <Markdown remarkPlugins={[remarkGfm]}>{mdText}</Markdown>
          </div>,
        );
        markdownBuffer = [];
      }
    }

    for (let i = 0; i < derivedLines.length; i++) {
      if (reviewLineIndices.has(i)) {
        // Flush accumulated markdown buffer before review tag
        flushMarkdownBuffer();

        // Render this matched line as its own markdown block with highlight
        const singleLine = derivedLines[i];
        if (singleLine.trim()) {
          elements.push(
            <div
              key={`md-line-${i}`}
              className="resume-preview-dark -mx-2 rounded-md border border-amber-400/25 bg-amber-400/8 px-2 py-0.5 text-sm leading-6 text-white/82"
            >
              <Markdown remarkPlugins={[remarkGfm]}>{singleLine}</Markdown>
            </div>,
          );
        } else {
          elements.push(<div key={`blank-${i}`} className="h-3" />);
        }

        // Render review tags for this line
        const itemsAtLine = lineToItems.get(i)!;
        for (const item of itemsAtLine) {
          const decision = decisions[item.id];
          const isSupplementInput = supplementInputItem === item.id;
          const isRewriting = rewritingItemId === item.id;
          elements.push(
            <ReviewTag
              key={`tag-${item.id}`}
              item={item}
              decision={decision}
              supplementText={supplementTexts[item.id]}
              showSupplementInput={isSupplementInput}
              isRewriting={isRewriting}
              disabled={disabled}
              onDecision={(d) => onDecision(item.id, d)}
              onRewriteSupplement={() => onRewriteSupplement(item.id)}
              onShowSupplementInput={(show) => onShowSupplementInput(show ? item.id : null)}
              onSupplementTextChange={(text) => onSupplementTextChange(item.id, text)}
              riskBadgeVariant={riskBadgeVariant}
              riskLabel={riskLabel}
            />,
          );
        }
      } else {
        markdownBuffer.push(derivedLines[i]);
      }
    }

    // Flush remaining markdown
    flushMarkdownBuffer();

    // Unlocated items at the bottom
    if (unlocated.length > 0) {
      elements.push(
        <div
          key="unlocated-header"
          className="mt-3 rounded-lg border border-dashed border-amber-400/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-300"
        >
          ⚠ 以下审阅项未能精确定位到原文，请手动核对：
        </div>,
      );
      for (const item of unlocated) {
        const decision = decisions[item.id];
        const isSupplementInput = supplementInputItem === item.id;
        const isRewriting = rewritingItemId === item.id;
        elements.push(
          <ReviewTag
            key={`tag-unloc-${item.id}`}
            item={item}
            decision={decision}
            supplementText={supplementTexts[item.id]}
            showSupplementInput={isSupplementInput}
            isRewriting={isRewriting}
            disabled={disabled}
            onDecision={(d) => onDecision(item.id, d)}
            onRewriteSupplement={() => onRewriteSupplement(item.id)}
            onShowSupplementInput={(show) => onShowSupplementInput(show ? item.id : null)}
            onSupplementTextChange={(text) => onSupplementTextChange(item.id, text)}
            riskBadgeVariant={riskBadgeVariant}
            riskLabel={riskLabel}
            showOriginal
          />,
        );
      }
    }

    return elements;
  }, [
    derivedLines,
    lineToItems,
    decisions,
    supplementTexts,
    supplementInputItem,
    rewritingItemId,
    disabled,
    unlocated,
    onDecision,
    onRewriteSupplement,
    onShowSupplementInput,
    onSupplementTextChange,
  ]);

  return <div className="text-sm">{rendered}</div>;
}

// ── Review Tag (inline, inside preview) ──

type ReviewTagProps = {
  item: ResumeReviewItem;
  decision?: 'accept' | 'reject' | 'supplement';
  supplementText?: string;
  showSupplementInput: boolean;
  isRewriting: boolean;
  disabled: boolean;
  showOriginal?: boolean;
  onDecision: (decision: 'accept' | 'reject' | 'supplement') => void;
  onRewriteSupplement: () => void;
  onShowSupplementInput: (show: boolean) => void;
  onSupplementTextChange: (text: string) => void;
  riskBadgeVariant: (risk: string, reviewType?: string) => 'warning' | 'secondary' | 'success' | 'accent' | 'default';
  riskLabel: (risk: string, reviewType?: string) => string;
};

function ReviewTag({
  item,
  decision,
  supplementText,
  showSupplementInput,
  isRewriting,
  disabled,
  showOriginal,
  onDecision,
  onRewriteSupplement,
  onShowSupplementInput,
  onSupplementTextChange,
  riskBadgeVariant,
  riskLabel,
}: ReviewTagProps) {
  const isDisabled = disabled || isRewriting;

  return (
    <div
      className={cn(
        'my-2 ml-4 min-w-0 rounded-xl border p-3 text-xs',
        decision === 'accept'
          ? 'border-emerald-400/40 bg-emerald-500/10'
          : decision === 'reject'
            ? 'border-slate-400/40 bg-slate-500/10'
            : decision === 'supplement'
              ? 'border-blue-400/40 bg-blue-500/10'
              : 'border-amber-400/40 bg-amber-500/10',
      )}
    >
      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <Badge variant={riskBadgeVariant(item.riskLevel, item.reviewType)} className="shrink-0 text-[10px]">
            {riskLabel(item.riskLevel, item.reviewType)}
          </Badge>
          {item.reviewType === 'enrichment' && (
            <Badge
              variant="accent"
              className="shrink-0 text-[10px] bg-purple-500/20 text-purple-300 border-purple-400/30"
            >
              AI 丰富化
            </Badge>
          )}
          <span className="min-w-0 break-words text-white/50">
            {item.reviewType === 'enrichment'
              ? '内容丰富化'
              : item.section === 'project'
                ? '项目'
                : item.section === 'internship'
                  ? '实习'
                  : item.section === 'fact_check'
                    ? '事实校验'
                    : '摘要'}
          </span>
        </div>
        {isRewriting ? (
          <span className="inline-flex min-w-0 items-center gap-1 text-xs text-blue-400">
            <Loader2 className="size-3 animate-spin" />
            改写中…
          </span>
        ) : decision ? (
          <span
            className={cn(
              'min-w-0 break-words text-xs font-medium',
              decision === 'accept' ? 'text-emerald-400' : decision === 'reject' ? 'text-slate-400' : 'text-blue-400',
            )}
          >
            {decision === 'accept' ? '✓ 已同意' : decision === 'reject' ? '✗ 已拒绝' : '📝 已补充'}
          </span>
        ) : null}
      </div>

      {showOriginal || item.reviewType === 'fact_check' ? (
        <div className="mb-2 min-w-0 rounded-lg bg-white/5 p-2">
          <p className="text-[10px] text-white/40">{item.reviewType === 'fact_check' ? '你的原文' : '原文'}</p>
          <p className="break-words text-white/70">
            {item.reviewType === 'fact_check'
              ? item.originalText || '（AI 新增内容，原文无可对应表述）'
              : item.originalSentence}
          </p>
        </div>
      ) : null}

      <div className="mb-1.5 min-w-0 rounded-lg bg-white/5 p-2">
        <p
          className={cn(
            'text-[10px]',
            item.reviewType === 'enrichment'
              ? 'text-purple-300/70'
              : item.reviewType === 'fact_check'
                ? 'text-amber-300/70'
                : 'text-blue-300/70',
          )}
        >
          {item.reviewType === 'enrichment'
            ? 'AI 丰富化建议（含虚构内容）'
            : item.reviewType === 'fact_check'
              ? 'AI 建议新增（需确认）'
              : '建议修改'}
        </p>
        <div className="min-w-0 text-sm font-medium leading-relaxed text-white/90 [&_em]:text-blue-300 [&_strong]:text-amber-300">
          <Markdown remarkPlugins={[remarkGfm]}>{item.suggestedSentence}</Markdown>
        </div>
      </div>

      {item.reviewType === 'fact_check' ? (
        <div className="mb-1.5 space-y-0.5">
          {item.addedClaims && item.addedClaims.length > 0 && (
            <div className="flex flex-wrap gap-1">
              <span className="text-[10px] text-red-400">✚ 未找到证据：</span>
              {item.addedClaims.slice(0, 5).map((c, i) => (
                <span key={i} className="rounded bg-red-400/20 px-1.5 py-0 text-[10px] text-red-300">
                  {c}
                </span>
              ))}
            </div>
          )}
          {item.evidence && item.evidence.length > 0 && (
            <div className="flex flex-wrap gap-1">
              <span className="text-[10px] text-emerald-400">✓ 原文证据：</span>
              {item.evidence.slice(0, 3).map((ev, i) => (
                <span key={i} className="rounded bg-emerald-400/20 px-1.5 py-0 text-[10px] text-emerald-300">
                  {ev.length > 40 ? ev.slice(0, 40) + '…' : ev}
                </span>
              ))}
            </div>
          )}
        </div>
      ) : (
        <p className="mb-1 break-words text-white/50">原因：{item.reason}</p>
      )}

      {item.reviewType !== 'fact_check' && item.evidence?.length > 0 ? (
        item.reviewType === 'enrichment' ? (
          <p className="mb-1.5 break-words text-[10px] text-purple-400/70">
            ⚠ AI 虚构细节：{item.evidence.slice(0, 5).join('；')}
          </p>
        ) : (
          <p className="mb-1.5 break-words text-[10px] text-emerald-400/70">
            证据：{item.evidence.slice(0, 2).join('；')}
          </p>
        )
      ) : null}

      {decision === 'supplement' && supplementText ? (
        <div className="mb-1.5 min-w-0 rounded-lg border border-blue-400/30 bg-blue-500/10 p-2">
          <p className="text-[10px] text-blue-300/70">补充说明</p>
          <p className="break-words text-white/80">{supplementText}</p>
        </div>
      ) : null}

      {showSupplementInput ? (
        <div className="space-y-2 mb-1.5">
          <Textarea
            className="min-h-[60px] resize-y rounded-lg border-white/20 bg-white/10 text-white placeholder:text-white/40 text-xs"
            placeholder="请补充可验证的真实经历、技术细节或量化结果…"
            value={supplementText ?? ''}
            onChange={(e) => onSupplementTextChange(e.target.value)}
            disabled={isDisabled}
          />
          <div className="flex gap-2">
            <Button
              size="sm"
              variant="default"
              className="min-w-0"
              onClick={onRewriteSupplement}
              disabled={isDisabled || !supplementText?.trim()}
            >
              {isRewriting ? '正在改写…' : '提交补充'}
            </Button>
            <Button
              size="sm"
              variant="outline"
              className="min-w-0 bg-white/5 text-white/70 hover:bg-white/10"
              onClick={() => onShowSupplementInput(false)}
              disabled={isDisabled}
            >
              取消
            </Button>
          </div>
        </div>
      ) : null}

      {!decision && !isRewriting ? (
        <div className="flex flex-wrap gap-1.5 mt-1.5">
          <Button
            size="sm"
            variant="default"
            className="h-7 text-[11px] gap-1 bg-emerald-600 hover:bg-emerald-700"
            onClick={() => onDecision('accept')}
            disabled={isDisabled}
          >
            <CheckCircle2 className="size-3" />
            同意
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="h-7 text-[11px] gap-1 bg-white/5 text-white/70 hover:bg-white/10 border-white/20"
            onClick={() => onDecision('reject')}
            disabled={isDisabled}
          >
            <ThumbsDown className="size-3" />
            拒绝
          </Button>
          <Button
            size="sm"
            variant="secondary"
            className="h-7 text-[11px] gap-1"
            onClick={() => onDecision('supplement')}
            disabled={isDisabled}
          >
            <MessageSquare className="size-3" />
            {item.status === 'needs_evidence' ? '补充证据' : '补充说明'}
          </Button>
        </div>
      ) : isRewriting ? (
        <div className="flex flex-wrap gap-1.5 mt-1.5">
          <span className="inline-flex items-center gap-2 py-1 text-[11px] text-blue-400">
            <Loader2 className="size-3 animate-spin" />
            正在根据补充说明重新生成建议…
          </span>
        </div>
      ) : (
        <div className="flex flex-wrap gap-1.5 mt-1.5">
          {decision === 'reject' ? (
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-[11px] gap-1 bg-white/5 text-white/70 hover:bg-white/10 border-white/20"
              onClick={() => onShowSupplementInput(true)}
              disabled={isDisabled}
            >
              <MessageSquare className="size-3" />
              改为补充说明
            </Button>
          ) : null}
          <Button
            size="sm"
            variant="ghost"
            className="h-7 text-[11px] text-white/50 hover:text-white/80"
            onClick={() => onDecision(decision === 'accept' ? 'reject' : 'accept')}
            disabled={isDisabled}
          >
            {decision === 'accept' ? '撤回（改为拒绝）' : decision === 'reject' ? '撤回（改为同意）' : '修改决策'}
          </Button>
        </div>
      )}
    </div>
  );
}

export function ResumePage() {
  const location = useLocation();
  const navigate = useNavigate();
  const fromChatState = location.state as {
    fromChat?: boolean;
    reset?: boolean;
    targetRole?: string;
    resumeText?: string;
    skills?: string[];
    resumeResult?: ResumeResponse;
    resumeReviewDecisions?: Record<string, 'accept' | 'reject' | 'supplement'>;
    resumeSupplementTexts?: Record<string, string>;
  } | null;
  const { profile: chatProfile, resumeText: chatResumeText } = useChatProfile();
  const workflowResumeSyncTick = useWorkflowResumeSyncTick();

  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [externalJobs, setExternalJobs] = useState<JobSummary[]>([]);
  const [targetRole, setTargetRole] = useSessionState(
    'jobagent:resume:targetRole',
    fromChatState?.targetRole ?? chatProfile.targetRole ?? '',
  );
  const [targetCompany, setTargetCompany] = useSessionState('jobagent:resume:targetCompany', '');
  const [targetRoleQuery, setTargetRoleQuery] = useState('');
  const [targetCompanyQuery, setTargetCompanyQuery] = useState('');
  const [targetJobId, setTargetJobId] = useSessionState('jobagent:resume:targetJobId', '');
  const [structuredResume, setStructuredResume] = useSessionState<StructuredResume>(
    'jobagent:resume:structuredResume',
    emptyStructuredResume,
  );
  const [resumeText, setResumeText] = useSessionState(
    'jobagent:resume:resumeText',
    fromChatState?.resumeText ?? chatResumeText ?? '',
  );
  const [uploadedFileName, setUploadedFileName] = useSessionState('jobagent:resume:uploadedFileName', '');
  const [uploadResult, setUploadResult] = useState<ResumeUploadResponse | null>(null);
  const [inputMode, setInputMode] = useSessionState<InputMode>(
    'jobagent:resume:inputMode',
    fromChatState?.resumeText || chatResumeText ? 'manual' : 'upload',
  );
  const [generated, setGenerated] = useSessionState<ResumeResponse | null>('jobagent:resume:generated', null);
  const [loadingUpload, setLoadingUpload] = useState(false);
  const [loadingGenerate, setLoadingGenerate] = useState(false);
  const [loadingExport, setLoadingExport] = useState<string | null>(null);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [streamTrace, setStreamTrace] = useState<TraceStep[]>([]);
  const [editedMarkdown, setEditedMarkdown] = useSessionState('jobagent:resume:editedMarkdown', '');
  const [isEditing, setIsEditing] = useState(false);
  const [selectedUploadFile, setSelectedUploadFile] = useState<File | null>(() => readSessionFile(resumeUploadFileKey));
  const [resumeAssets, setResumeAssets] = useState<ResumeAsset[]>([]);
  const [assetsLoading, setAssetsLoading] = useState(false);
  const [assetActionId, setAssetActionId] = useState<number | null>(null);
  const [selectedResumeAssetId, setSelectedResumeAssetId] = useState<number | null>(null);
  // ── Review workflow state ──
  const [selectedVariant, setSelectedVariant] = useState<'base' | 'targeted' | 'optimized'>('optimized');
  const [reviewDecisions, setReviewDecisions] = useSessionState<Record<string, 'accept' | 'reject' | 'supplement'>>(
    'jobagent:resume:reviewDecisions',
    {},
  );
  const [supplementTexts, setSupplementTexts] = useSessionState<Record<string, string>>(
    'jobagent:resume:supplementTexts',
    {},
  );
  const [showSupplementInput, setShowSupplementInput] = useState<string | null>(null);
  const [missingProjectData, setMissingProjectData] = useState<Record<string, string>>({});
  const finalizeStartedRef = useRef(false);
  const handleFinalizeRef = useRef<(() => Promise<void>) | null>(null);
  const [finalizeStatusMessage, setFinalizeStatusMessage] = useState<string | null>(null);
  const [finalizeLoading, setFinalizeLoading] = useState(false);
  const [reviewSessionId, setReviewSessionId] = useSessionState<string | null>('jobagent:resume:reviewSessionId', null);
  const [rewritingItemId, setRewritingItemId] = useState<string | null>(null);
  const [liveSnapshot, setLiveSnapshot] = useState<ResumeSnapshot | null>(null);

  useEffect(() => {
    fetchJobs()
      .then(setJobs)
      .catch(() => setJobs([]));
  }, []);

  useEffect(() => {
    const query = targetCompanyQuery.trim() || targetRoleQuery.trim() || targetCompany.trim() || targetRole.trim();
    if (!query) {
      setExternalJobs([]);
      return;
    }
    const timer = window.setTimeout(() => {
      fetchExternalJobs(query, 12)
        .then((result) => setExternalJobs(result.jobs))
        .catch(() => setExternalJobs([]));
    }, 350);
    return () => window.clearTimeout(timer);
  }, [targetCompany, targetCompanyQuery, targetRole, targetRoleQuery]);

  const refreshResumeAssets = useCallback(async () => {
    setAssetsLoading(true);
    try {
      setResumeAssets(await fetchResumeAssets({ limit: 20 }));
    } catch {
      setResumeAssets([]);
    } finally {
      setAssetsLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshResumeAssets();
  }, [refreshResumeAssets]);

  /** 对话内上传简历后写入 sessionStorage；已挂载时靠 tick 同步结构化字段 */
  useEffect(() => {
    if (workflowResumeSyncTick === 0) {
      return;
    }
    const text = readSessionState<string>('jobagent:resume:resumeText', '');
    const sr = readSessionState<StructuredResume>('jobagent:resume:structuredResume', emptyStructuredResume);
    if (!text.trim() && !sr.skills?.length && !(sr.summary ?? '').trim() && !(sr.headline ?? '').trim()) {
      return;
    }
    setResumeText(text);
    setStructuredResume(sr);
    setUploadedFileName(readSessionState('jobagent:resume:uploadedFileName', ''));
    setInputMode(readSessionState<InputMode>('jobagent:resume:inputMode', 'manual'));
    const tr = readSessionState<string>('jobagent:resume:targetRole', '');
    if (tr.trim()) {
      setTargetRole(normalizeTargetRole(tr));
    }
    setUploadResult(null);
    setSelectedUploadFile(null);
  }, [setInputMode, setResumeText, setStructuredResume, setTargetRole, setUploadedFileName, workflowResumeSyncTick]);

  // 从 Chat 页面跳入并携带简历结果时，直接展示
  useEffect(() => {
    if (fromChatState?.fromChat && fromChatState.resumeResult) {
      const r = fromChatState.resumeResult;
      const restoredDecisions = fromChatState.resumeReviewDecisions ?? {};
      setGenerated(r);
      setStreamTrace(r.trace ?? []);
      setReviewSessionId(r.reviewSessionId ?? null);
      setSelectedVariant(r.status === 'completed' ? 'optimized' : 'targeted');
      setReviewDecisions(restoredDecisions);
      setSupplementTexts(fromChatState.resumeSupplementTexts ?? {});
      const md = r.optimizedResume?.markdown ?? r.targetedResume?.markdown ?? r.baseResume?.markdown ?? '';
      setEditedMarkdown(md);
    }
  }, [
    fromChatState?.fromChat,
    fromChatState?.resumeResult,
    fromChatState?.resumeReviewDecisions,
    fromChatState?.resumeSupplementTexts,
    setEditedMarkdown,
    setGenerated,
    setReviewDecisions,
    setReviewSessionId,
    setSupplementTexts,
  ]);

  // 从 Chat 重新跳入时，重置非持久化状态
  useEffect(() => {
    if (fromChatState?.reset) {
      setUploadResult(null);
      setSelectedUploadFile(null);
      setError(null);
      setStreamTrace([]);
      setDurationMs(null);
      setLoadingUpload(false);
      setLoadingGenerate(false);
      setLoadingExport(null);
      setIsEditing(false);
    }
  }, [fromChatState?.reset]);

  const selectableJobs = useMemo(() => {
    const seen = new Set<string>();
    return [...externalJobs, ...jobs].filter((job) => {
      const key = `${job.company}|${job.title}|${job.city}`;
      if (seen.has(key)) {
        return false;
      }
      seen.add(key);
      return true;
    });
  }, [externalJobs, jobs]);
  const roleOptions = useMemo(() => getRoleOptions(selectableJobs), [selectableJobs]);
  const companyOptions = useMemo(() => getCompanyOptions(selectableJobs, targetRole), [selectableJobs, targetRole]);
  const skillOptions = useMemo(() => getSkillOptions(selectableJobs, targetRole), [selectableJobs, targetRole]);
  const projectExperienceText = useMemo(
    () => uniqueValues([...(structuredResume.projects ?? []), ...(structuredResume.experience ?? [])]).join('\n'),
    [structuredResume.experience, structuredResume.projects],
  );
  const resumeInputText = useMemo(() => buildResumeText(resumeText, structuredResume), [resumeText, structuredResume]);

  function updateStructured<K extends keyof StructuredResume>(key: K, value: StructuredResume[K]) {
    setStructuredResume((current) => ({ ...current, [key]: value }));
  }

  function updateProjectExperience(value: string) {
    const nextItems = value
      .split('\n')
      .map((item) => item.trim())
      .filter(Boolean);
    setStructuredResume((current) => ({
      ...current,
      projects: nextItems,
      experience: [],
    }));
  }

  function handleUpload(file: File) {
    setError(null);
    setSelectedUploadFile(file);
    setUploadedFileName(file.name);
    writeSessionFile(resumeUploadFileKey, file);
    setUploadResult(null);
    setResumeText('');
    setStructuredResume(emptyStructuredResume);
    setSelectedResumeAssetId(null);
  }

  function applyResumeAsset(asset: ResumeAsset) {
    const body = resumeAssetBody(asset);
    if (!body.trim()) {
      setError('这条历史简历没有可用正文。');
      return;
    }
    setError(null);
    setInputMode('manual');
    setSelectedUploadFile(null);
    setUploadedFileName(asset.fileName || resumeAssetTitle(asset));
    setResumeText(body);
    if (asset.structuredContent) {
      setStructuredResume(asset.structuredContent);
    }
    const role = normalizeTargetRole(asset.targetRole || targetRole);
    if (role) {
      setTargetRole(role);
    }
    setUploadResult(null);
    setSelectedResumeAssetId(asset.id);
  }

  async function handleSetDefaultAsset(assetId: number) {
    setAssetActionId(assetId);
    setError(null);
    try {
      await setDefaultResumeAsset(assetId);
      await refreshResumeAssets();
    } catch (assetError) {
      setError(assetError instanceof Error ? assetError.message : '设置默认简历失败。');
    } finally {
      setAssetActionId(null);
    }
  }

  async function handleArchiveAsset(assetId: number) {
    setAssetActionId(assetId);
    setError(null);
    try {
      await archiveResumeAsset(assetId);
      if (selectedResumeAssetId === assetId) {
        setSelectedResumeAssetId(null);
      }
      await refreshResumeAssets();
    } catch (assetError) {
      setError(assetError instanceof Error ? assetError.message : '归档简历失败。');
    } finally {
      setAssetActionId(null);
    }
  }

  async function handleGenerate(options: GenerateOptions = {}) {
    if (!targetRole) {
      setError('请选择目标岗位。');
      return;
    }
    if (inputMode === 'upload' && !selectedUploadFile) {
      setError('请先上传简历文件。');
      return;
    }
    if (inputMode === 'manual' && !resumeInputText.trim()) {
      setError(
        inputMode === 'manual'
          ? '请至少填写标题、摘要、教育、技能、项目或实习经历中的一项。'
          : '请先上传简历，或切换到手动填写补充简历内容。',
      );
      return;
    }

    setError(null);
    setGenerated(null);
    setStreamTrace([]);
    setLiveSnapshot(null);
    setLoadingGenerate(true);
    setReviewDecisions({});
    setSupplementTexts({});
    finalizeStartedRef.current = false;
    setFinalizeStatusMessage(null);
    const startedAt = performance.now();

    try {
      let nextResumeText = options.resumeTextOverride ?? resumeInputText;
      const nextStructured = options.structuredOverride ?? structuredResume;
      let nextAssetId = selectedResumeAssetId;
      if (inputMode === 'upload' && selectedUploadFile) {
        setLoadingUpload(true);
        const uploadResponse = await parseResumeUpload(selectedUploadFile, targetRole);
        setUploadResult(uploadResponse);
        setResumeText(uploadResponse.extractedText);
        setSelectedResumeAssetId(uploadResponse.assetId);
        nextAssetId = uploadResponse.assetId;
        nextResumeText = uploadResponse.extractedText;
      }
      const response = await generateResumeStream(
        {
          candidate: buildCandidateProfile({
            targetRole,
            structuredResume: nextStructured,
            resumeText: nextResumeText,
            skills: nextStructured.skills,
          }),
          structuredResume: inputMode === 'manual' || options.structuredOverride ? nextStructured : null,
          structuredResumeEdited: inputMode === 'manual' || Boolean(options.structuredOverride),
          resumeAssetId: nextAssetId ?? undefined,
          userSupplements: options.userSupplements ?? undefined,
          targetJobId: targetCompany ? null : targetJobId || null,
          targetCompany: targetCompany || null,
          resumeText: nextResumeText,
          phase: 'draft',
        },
        {
          onTraceStep: (step) => {
            setStreamTrace((current) => {
              const next = upsertTraceStep(current, step);
              const snapshot = extractResumeSnapshot(next);
              if (snapshot) setLiveSnapshot(snapshot);
              return next;
            });
          },
        },
      );
      setGenerated(response);
      setStructuredResume(response.structuredResume);
      setStreamTrace(response.trace);
      setDurationMs(performance.now() - startedAt);
      if (response.reviewSessionId) {
        setReviewSessionId(response.reviewSessionId);
      }
      // In draft phase, use targeted resume for preview (no optimized yet)
      const md =
        response.optimizedResume?.markdown ?? response.targetedResume?.markdown ?? response.baseResume?.markdown ?? '';
      setEditedMarkdown(md);
      // Default to targeted tab in draft mode (optimized is not available)
      if (response.status === 'needs_review' || response.status === 'needs_input') {
        setSelectedVariant('targeted');
      }
      void refreshResumeAssets();
    } catch (resumeError) {
      setDurationMs(performance.now() - startedAt);
      setError(resumeError instanceof Error ? resumeError.message : '简历生成失败，请稍后重试。');
    } finally {
      setLoadingUpload(false);
      setLoadingGenerate(false);
    }
  }

  async function handleFinalize() {
    if (!reviewSessionId) {
      setError('缺少草稿会话 ID，请重新生成草稿。');
      return;
    }
    setError(null);
    setFinalizeLoading(true);
    setFinalizeStatusMessage('正在调整格式、事实校验与错别字检查…');
    try {
      // Only send accept/reject decisions — supplement items have been rewritten
      // via the rewrite API and should be re-decided by the user
      const currentItemIds = new Set((generated?.reviewItems ?? []).map((item) => item.id));
      const decisions: { itemId: string; decision: 'accept' | 'reject' | 'supplement'; supplementText?: string }[] = [];
      for (const [itemId, decision] of Object.entries(reviewDecisions)) {
        if (!currentItemIds.has(itemId)) {
          continue;
        }
        if (decision === 'supplement') {
          // Skip: supplement items should have been rewritten and re-decided
          continue;
        }
        decisions.push({
          itemId,
          decision,
        });
      }
      const response = await generateResumeStream(
        {
          candidate: buildCandidateProfile({
            targetRole,
            structuredResume,
            resumeText: resumeInputText,
            skills: structuredResume.skills,
          }),
          structuredResume: inputMode === 'manual' ? structuredResume : null,
          resumeAssetId: selectedResumeAssetId ?? undefined,
          targetJobId: targetCompany ? null : targetJobId || null,
          targetCompany: targetCompany || null,
          resumeText: resumeInputText,
          phase: 'finalize',
          reviewSessionId,
          reviewDecisions: decisions,
        },
        {
          onTraceStep: (step) => {
            setStreamTrace((current) => {
              const next = upsertTraceStep(current, step);
              const snapshot = extractResumeSnapshot(next);
              if (snapshot) setLiveSnapshot(snapshot);
              return next;
            });
          },
        },
      );
      setGenerated(response);
      setStreamTrace(response.trace);
      if (response.status === 'completed') {
        setSelectedVariant('optimized');
        const md = response.optimizedResume?.markdown ?? response.targetedResume?.markdown ?? '';
        setEditedMarkdown(md);
        setFinalizeStatusMessage(null);
      } else if (response.status === 'needs_review') {
        // New review items returned (e.g. fact check failures) — reset ref so user can process them
        finalizeStartedRef.current = false;
        setFinalizeStatusMessage(null);
        // Keep existing decisions for items that were already processed
      }
      void refreshResumeAssets();
    } catch (finalizeError) {
      setError(finalizeError instanceof Error ? finalizeError.message : '终稿生成失败，请稍后重试。');
      finalizeStartedRef.current = false;
    } finally {
      setFinalizeLoading(false);
    }
  }

  useEffect(() => {
    handleFinalizeRef.current = handleFinalize;
  });

  // ── Auto-finalize: when all review items have decisions, trigger finalize ──
  useEffect(() => {
    if (!generated || generated.status === 'completed' || generated.status === 'needs_input') return;
    if (finalizeStartedRef.current) return;
    const items = generated.reviewItems ?? [];
    if (items.length === 0) return;
    const allDecided = items.every((item) => {
      const decision = reviewDecisions[item.id];
      return decision === 'accept' || decision === 'reject';
    });
    if (allDecided) {
      finalizeStartedRef.current = true;
      // Use setTimeout to avoid state update during render
      const timer = setTimeout(() => {
        void handleFinalizeRef.current?.();
      }, 0);
      return () => clearTimeout(timer);
    }
  }, [reviewDecisions, generated]);

  async function handleExport(
    title: string,
    markdown: string,
    format: 'DOCX' | 'PDF',
    variant: 'base' | 'targeted' | 'optimized',
  ) {
    const exportKey = `${variant}-${format}`;
    setError(null);
    setLoadingExport(exportKey);
    try {
      const { blob, fileName } = await exportResume({ title, markdown, format });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = fileName;
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (exportError) {
      setError(exportError instanceof Error ? exportError.message : '简历导出失败，请稍后重试。');
    } finally {
      setLoadingExport(null);
    }
  }

  const gapAnalysis = generated?.gapAnalysis;
  const modifications = generated?.modifications ?? [];
  const atsKeywords = generated?.atsKeywords ?? [];
  const qualityChecks = useMemo(() => normalizeQualityChecks(generated?.qualityChecks), [generated?.qualityChecks]);
  const reviewItems = generated?.reviewItems ?? [];
  const factChecks = generated?.factChecks ?? [];
  const typoChecks = generated?.typoChecks ?? [];
  const needsUserInput = generated?.needsUserInput ?? [];
  const scoreBreakdown = generated?.scoreBreakdown ?? null;

  function currentVariant(): ResumeVariant | null {
    if (!generated) return null;
    if (selectedVariant === 'base') return generated.baseResume ?? null;
    if (selectedVariant === 'targeted') return generated.targetedResume ?? null;
    return generated.optimizedResume ?? generated.targetedResume ?? generated.baseResume ?? null;
  }

  const currentResume = currentVariant();
  const exportMarkdown =
    selectedVariant === 'optimized'
      ? editedMarkdown || (currentResume?.markdown ?? '')
      : (currentResume?.markdown ?? '');

  const unhandledNeedsEvidence = reviewItems.filter((i) => i.status === 'needs_evidence').length;

  function handleReviewDecision(itemId: string, decision: 'accept' | 'reject' | 'supplement') {
    if (decision === 'supplement') {
      // Supplement opens the input but does NOT set a terminal decision
      setShowSupplementInput(itemId);
      return;
    }
    setReviewDecisions((prev) => ({ ...prev, [itemId]: decision }));
    setShowSupplementInput(null);
  }

  async function handleRewriteSupplement(itemId: string) {
    if (!reviewSessionId) {
      setError('缺少草稿会话 ID，请重新生成草稿。');
      return;
    }
    const supplementText = supplementTexts[itemId]?.trim();
    if (!supplementText) {
      setError('请填写补充说明。');
      return;
    }

    setRewritingItemId(itemId);
    setError(null);
    try {
      const result = await rewriteReviewItem({
        reviewSessionId,
        itemId,
        supplementText,
      });
      if (result.trace?.length) {
        setStreamTrace((current) => result.trace.reduce((next, step) => upsertTraceStep(next, step), current));
      }

      // Update the review item in the generated response with the new suggestedSentence
      if (generated?.reviewItems) {
        const updatedItems = generated.reviewItems.map((item) =>
          item.id === itemId
            ? {
                ...item,
                suggestedSentence: result.reviewItem.suggestedSentence,
                status: 'pending_review' as const,
                decision: null,
                supplementText,
              }
            : item,
        );
        setGenerated({ ...generated, reviewItems: updatedItems });
      }

      // Clear the decision so user must re-decide (accept/reject)
      setReviewDecisions((prev) => {
        const next = { ...prev };
        delete next[itemId];
        return next;
      });
      setShowSupplementInput(null);
    } catch (rewriteError) {
      setError(rewriteError instanceof Error ? rewriteError.message : '补充说明改写失败，请稍后重试。');
    } finally {
      setRewritingItemId(null);
    }
  }

  function handleMissingProjectField(field: string, value: string) {
    setMissingProjectData((prev) => ({ ...prev, [field]: value }));
  }

  async function handleMissingProjectSubmit() {
    const projectLine = [
      missingProjectData.projectName,
      missingProjectData.techStack ? `技术栈：${missingProjectData.techStack}` : '',
      missingProjectData.responsibilities ? `职责：${missingProjectData.responsibilities}` : '',
      missingProjectData.results ? `结果：${missingProjectData.results}` : '',
    ]
      .filter(Boolean)
      .join('；');
    if (!projectLine.trim()) {
      setError('请至少补充项目名称或项目职责。');
      return;
    }
    const nextStructured = {
      ...structuredResume,
      projects: uniqueValues([...(structuredResume.projects ?? []), projectLine]),
    };
    const nextResumeText = [resumeInputText, projectLine].filter(Boolean).join('\n');
    setStructuredResume(nextStructured);
    setResumeText(nextResumeText);
    await handleGenerate({
      structuredOverride: nextStructured,
      resumeTextOverride: nextResumeText,
      userSupplements: [{ type: 'missing_project', ...missingProjectData }],
    });
  }

  // ── Needs user input: missing project ──
  if (generated && needsUserInput.length > 0 && needsUserInput.some((n) => n.type === 'missing_project')) {
    const missingReq = needsUserInput.find((n) => n.type === 'missing_project')!;
    // Keep the historical left/right ratio; minmax(0, …) prevents the preview column from being widened by long resume content.
    return (
      <div className="grid min-w-0 gap-6 xl:grid-cols-[minmax(0,1.08fr)_minmax(0,0.92fr)]">
        <div className="grid min-w-0 gap-6">
          <Card>
            <CardHeader>
              <CardTitle>简历优化</CardTitle>
              <CardDescription>{missingReq.message}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              <div className="space-y-3">
                <Label>项目名称</Label>
                <Input
                  placeholder="例如：在线商城系统"
                  value={missingProjectData.projectName ?? ''}
                  onChange={(e) => handleMissingProjectField('projectName', e.target.value)}
                />
              </div>
              <div className="space-y-3">
                <Label>技术栈</Label>
                <Input
                  placeholder="例如：Spring Boot, React, PostgreSQL"
                  value={missingProjectData.techStack ?? ''}
                  onChange={(e) => handleMissingProjectField('techStack', e.target.value)}
                />
              </div>
              <div className="space-y-3">
                <Label>个人职责</Label>
                <Textarea
                  placeholder="描述你在项目中的具体职责和贡献"
                  value={missingProjectData.responsibilities ?? ''}
                  onChange={(e) => handleMissingProjectField('responsibilities', e.target.value)}
                />
              </div>
              <div className="space-y-3">
                <Label>可验证结果</Label>
                <Textarea
                  placeholder="描述项目成果、指标或业务收益（可选）"
                  value={missingProjectData.results ?? ''}
                  onChange={(e) => handleMissingProjectField('results', e.target.value)}
                />
              </div>
              <Button size="lg" onClick={() => void handleMissingProjectSubmit()}>
                提交补充后重新生成
              </Button>
            </CardContent>
          </Card>
        </div>
        <Card className="min-w-0">
          <CardHeader>
            <CardTitle>基础版简历</CardTitle>
            <CardDescription>缺项目信息，以上为当前版本。</CardDescription>
          </CardHeader>
          <CardContent className="min-w-0">
            {generated.baseResume?.markdown ? (
              <div className="resume-preview min-w-0 text-sm leading-6">
                <Markdown>{generated.baseResume.markdown}</Markdown>
              </div>
            ) : (
              <p className="text-sm text-slate-500">暂无内容</p>
            )}
          </CardContent>
        </Card>
      </div>
    );
  }

  const variantTabClass = (variant: 'base' | 'targeted' | 'optimized') =>
    cn(
      'rounded-xl px-4 py-2 text-sm font-medium transition-colors',
      selectedVariant === variant ? 'bg-slate-900 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200',
    );

  // Layout contract: left form stays slightly wider than the right result column. Do not replace this with equal 1fr columns.
  return (
    <div className="grid min-w-0 gap-6 xl:grid-cols-[minmax(0,1.08fr)_minmax(0,0.92fr)]">
      <div className="grid min-w-0 gap-6">
        <Card>
          <CardHeader>
            <CardTitle>简历优化</CardTitle>
            <CardDescription>上传简历自动提取，或直接手动填写关键内容，再生成一版可投递的优化简历。</CardDescription>
          </CardHeader>
          <CardContent className="space-y-6">
            <div className="grid gap-5 md:grid-cols-2">
              <div className="space-y-3">
                <Label htmlFor="resume-role">目标岗位</Label>
                <SearchableSelect
                  id="resume-role"
                  value={targetRole}
                  options={roleOptions}
                  placeholder="输入岗位关键词搜索"
                  emptyMessage="没有匹配的岗位"
                  allowCustomValue
                  onInputChange={setTargetRoleQuery}
                  onChange={(nextRole) => {
                    setTargetRole(normalizeTargetRole(nextRole));
                    setTargetRoleQuery('');
                    setTargetJobId('');
                  }}
                />
              </div>

              <div className="space-y-3">
                <Label htmlFor="resume-company">目标公司</Label>
                <SearchableSelect
                  id="resume-company"
                  value={targetCompany}
                  options={companyOptions}
                  placeholder={targetRole ? '输入目标公司搜索' : '输入公司后可反查岗位'}
                  emptyMessage={targetRole ? '没有匹配的公司，可直接输入' : '没有匹配的公司'}
                  allowCustomValue
                  onInputChange={setTargetCompanyQuery}
                  onChange={(nextCompany) => {
                    setTargetCompany(nextCompany);
                    setTargetCompanyQuery('');
                    setTargetJobId('');
                  }}
                />
              </div>
            </div>

            <div className="space-y-3">
              <Label>填写方式</Label>
              <div className="flex w-fit flex-wrap rounded-lg bg-slate-100 p-1">
                <button
                  type="button"
                  className={
                    inputMode === 'upload'
                      ? 'rounded-md bg-white px-3 py-1.5 text-sm font-medium text-slate-900 shadow-sm'
                      : 'rounded-md px-3 py-1.5 text-sm font-medium text-slate-600 hover:text-slate-900'
                  }
                  onClick={() => {
                    setInputMode('upload');
                    setError(null);
                  }}
                >
                  上传简历
                </button>
                <button
                  type="button"
                  className={
                    inputMode === 'manual'
                      ? 'rounded-md bg-white px-3 py-1.5 text-sm font-medium text-slate-900 shadow-sm'
                      : 'rounded-md px-3 py-1.5 text-sm font-medium text-slate-600 hover:text-slate-900'
                  }
                  onClick={() => {
                    setInputMode('manual');
                    setError(null);
                  }}
                >
                  手动填写
                </button>
              </div>
            </div>

            {inputMode === 'upload' ? (
              <FileDropzone
                id="resume-upload"
                label="上传简历"
                fileName={uploadedFileName}
                loading={loadingUpload}
                helperText={undefined}
                onFile={(file) => {
                  handleUpload(file);
                }}
                onError={setError}
              />
            ) : null}

            {error ? <div className="rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div> : null}

            <section className="rounded-xl border border-slate-200 bg-slate-50/80 p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold text-slate-950">历史简历</p>
                  <p className="mt-1 text-xs text-slate-500">可载入已上传或已生成的简历版本。</p>
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => void refreshResumeAssets()}
                  disabled={assetsLoading}
                >
                  <RefreshCcw className="size-4" />
                  {assetsLoading ? '刷新中' : '刷新'}
                </Button>
              </div>
              <div className="mt-4 grid max-h-80 gap-2 overflow-y-auto pr-1">
                {resumeAssets.length ? (
                  resumeAssets.map((asset) => (
                    <div
                      key={asset.id}
                      className={cn(
                        'grid gap-3 rounded-2xl border bg-white p-3 md:grid-cols-[1fr_auto]',
                        selectedResumeAssetId === asset.id ? 'border-amber-300 bg-amber-50/60' : 'border-slate-200',
                      )}
                    >
                      <button type="button" className="min-w-0 text-left" onClick={() => applyResumeAsset(asset)}>
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="truncate text-sm font-medium text-slate-900">{resumeAssetTitle(asset)}</p>
                          {asset.isDefault ? <Badge variant="success">默认</Badge> : null}
                          <Badge variant="secondary">
                            {asset.sourceType === 'GENERATED_OPTIMIZED' ? '优化版' : '上传'}
                          </Badge>
                        </div>
                        <p className="mt-1 line-clamp-1 text-xs text-slate-500">
                          {asset.targetRole ||
                            asset.targetJobId ||
                            (asset.createdAt ? `创建于 ${asset.createdAt.slice(0, 10)}` : '历史版本')}
                        </p>
                      </button>
                      <div className="flex items-center gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => void handleSetDefaultAsset(asset.id)}
                          disabled={assetActionId === asset.id || asset.isDefault}
                          title="设为默认简历"
                        >
                          <CheckCircle2 className="size-4" />
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => void handleArchiveAsset(asset.id)}
                          disabled={assetActionId === asset.id}
                          title="归档简历"
                        >
                          <Archive className="size-4" />
                        </Button>
                      </div>
                    </div>
                  ))
                ) : (
                  <p className="rounded-2xl border border-dashed border-slate-200 bg-white px-3 py-4 text-sm text-slate-400">
                    {assetsLoading ? '正在加载历史简历…' : '暂无历史简历'}
                  </p>
                )}
              </div>
            </section>

            {inputMode === 'manual' ? (
              <>
                <div className="grid gap-5 md:grid-cols-2">
                  <div className="space-y-3">
                    <Label htmlFor="resume-headline">标题</Label>
                    <Input
                      id="resume-headline"
                      placeholder="例如：前端开发 / AI 应用方向学生"
                      value={structuredResume.headline}
                      onChange={(event) => updateStructured('headline', event.target.value)}
                    />
                  </div>

                  <div className="space-y-3">
                    <Label htmlFor="resume-education">教育背景</Label>
                    <Input
                      id="resume-education"
                      placeholder="例如：软件工程本科在读"
                      value={structuredResume.education[0] ?? ''}
                      onChange={(event) =>
                        updateStructured('education', event.target.value ? [event.target.value] : [])
                      }
                    />
                  </div>
                </div>

                <div className="space-y-3">
                  <Label htmlFor="resume-summary">摘要</Label>
                  <Textarea
                    id="resume-summary"
                    placeholder="你最想在简历开头突出什么？"
                    value={structuredResume.summary}
                    onChange={(event) => updateStructured('summary', event.target.value)}
                  />
                </div>

                <SkillTagInput
                  label="技能标签"
                  hint="手动填写时也可以直接添加技能标签"
                  value={structuredResume.skills}
                  suggestions={skillOptions}
                  onChange={(nextValue) => updateStructured('skills', nextValue)}
                />

                <div className="space-y-3">
                  <Label htmlFor="resume-projects">项目经历与亮点</Label>
                  <Textarea
                    id="resume-projects"
                    placeholder="每行写一个项目、职责、成果或亮点，例如：面试助手原型，负责接口实现和工具调用。"
                    value={projectExperienceText}
                    onChange={(event) => updateProjectExperience(event.target.value)}
                  />
                </div>

                <div className="space-y-3">
                  <Label htmlFor="resume-internships">实习经历</Label>
                  <Textarea
                    id="resume-internships"
                    placeholder="每行写一段实习经历，例如：在某公司参与后台管理系统开发，负责接口联调与页面优化。"
                    value={(structuredResume.internships ?? []).join('\n')}
                    onChange={(event) =>
                      updateStructured(
                        'internships',
                        event.target.value
                          .split('\n')
                          .map((item) => item.trim())
                          .filter(Boolean),
                      )
                    }
                  />
                </div>
              </>
            ) : null}

            {uploadResult?.warnings.length ? (
              <div className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                {uploadResult.warnings.join('；')}
              </div>
            ) : null}

            <div className="flex flex-wrap gap-3">
              <Button size="lg" onClick={() => void handleGenerate()} disabled={loadingUpload || loadingGenerate}>
                <Sparkles className="size-4" />
                {loadingGenerate ? '正在生成简历…' : '生成优化简历'}
              </Button>
            </div>
          </CardContent>
        </Card>

        <TraceTimeline
          trace={streamTrace}
          isRunning={loadingGenerate}
          durationMs={durationMs}
          emptyMessage={loadingGenerate ? '正在等待服务端返回实时进度…' : '生成简历后，这里会实时显示处理进度。'}
        />
      </div>

      {/* The result card must be allowed to shrink inside its grid track; otherwise long final resumes can stretch the whole page. */}
      <Card className="min-w-0 self-start">
        <CardHeader>
          <CardTitle>生成结果</CardTitle>
          <CardDescription>基础版→定制版→优化版，逐版审阅后可导出投递。</CardDescription>
        </CardHeader>
        <CardContent className="grid min-w-0 gap-4">
          {!generated && loadingGenerate ? (
            <ResumeLivePreview snapshot={liveSnapshot} isRunning={true} />
          ) : generated && currentResume ? (
            <>
              {/* ── Draft mode: inline review preview (no tabs, no export) ── */}
              {generated.status === 'needs_review' ? (
                <article className="min-w-0 rounded-2xl border border-slate-200 bg-slate-950 p-5 text-white">
                  <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                    <div className="min-w-0">
                      <p className="break-words text-lg font-semibold">{generated.baseResume.title}</p>
                      {generated.reviewPhase === 'supplementary' ? (
                        <p className="text-xs text-white/40 mt-0.5">补充核验：请在正文中确认修改建议</p>
                      ) : (
                        <p className="text-xs text-white/40 mt-0.5">基础清洗版 · 请在正文中逐条审阅修改建议</p>
                      )}
                    </div>
                    <Badge variant="accent">{generated.reviewPhase === 'supplementary' ? '补充核验' : '待审阅'}</Badge>
                  </div>

                  {finalizeLoading && finalizeStatusMessage ? (
                    <div className="flex flex-col items-center justify-center py-16 gap-3">
                      <Loader2 className="size-6 animate-spin text-white/70" />
                      <p className="text-sm text-white/70">{finalizeStatusMessage}</p>
                      <p className="text-xs text-white/40">请稍候，这可能需要几秒钟…</p>
                    </div>
                  ) : null}

                  <div className={cn('min-w-0', finalizeLoading ? 'opacity-30 pointer-events-none select-none' : '')}>
                    <InlineReviewPreview
                      baseMarkdown={generated.reviewPreviewResume?.markdown ?? generated.baseResume.markdown}
                      reviewItems={reviewItems}
                      decisions={reviewDecisions}
                      supplementTexts={supplementTexts}
                      supplementInputItem={showSupplementInput}
                      rewritingItemId={rewritingItemId}
                      disabled={finalizeLoading}
                      onDecision={handleReviewDecision}
                      onRewriteSupplement={handleRewriteSupplement}
                      onShowSupplementInput={setShowSupplementInput}
                      onSupplementTextChange={(itemId, text) =>
                        setSupplementTexts((prev) => ({ ...prev, [itemId]: text }))
                      }
                    />
                  </div>

                  {/* Progress footer */}
                  {(() => {
                    const currentItemIds = new Set(reviewItems.map((i) => i.id));
                    const currentDecisions = Object.entries(reviewDecisions).filter(
                      ([id, decision]) => currentItemIds.has(id) && (decision === 'accept' || decision === 'reject'),
                    );
                    const processedCount = currentDecisions.length;
                    const pendingCount = reviewItems.filter((i) => {
                      const decision = reviewDecisions[i.id];
                      return decision !== 'accept' && decision !== 'reject';
                    }).length;
                    return (
                      <div className="mt-4 flex min-w-0 flex-wrap items-center gap-3 border-t border-white/10 pt-4 text-xs">
                        <span className="rounded-full bg-amber-400/20 px-2 py-0.5 font-medium text-amber-300">
                          {pendingCount} 条待审
                        </span>
                        <span className="text-white/50">
                          {processedCount}/{reviewItems.length} 已处理
                        </span>
                        {processedCount > 0 ? (
                          <div className="h-1.5 w-32 max-w-full rounded-full bg-white/10 sm:ml-auto">
                            <div
                              className="h-full rounded-full bg-emerald-500 transition-all"
                              style={{
                                width: `${Math.round((processedCount / Math.max(reviewItems.length, 1)) * 100)}%`,
                              }}
                            />
                          </div>
                        ) : null}
                        {finalizeLoading ? null : (
                          <span className="min-w-0 break-words text-white/40 sm:ml-auto">
                            {pendingCount === 0 ? '所有项已处理，正在自动生成终稿…' : '全部处理后自动生成终稿'}
                          </span>
                        )}
                      </div>
                    );
                  })()}
                </article>
              ) : (
                <>
                  {/* ── Completed mode: three tabs ── */}
                  <div className="flex min-w-0 flex-wrap gap-2">
                    <button className={variantTabClass('base')} onClick={() => setSelectedVariant('base')}>
                      基础版
                    </button>
                    <button className={variantTabClass('targeted')} onClick={() => setSelectedVariant('targeted')}>
                      定制版
                    </button>
                    {generated.status === 'completed' || generated.optimizedResume ? (
                      <button className={variantTabClass('optimized')} onClick={() => setSelectedVariant('optimized')}>
                        优化版
                      </button>
                    ) : (
                      <span className="inline-flex max-w-full flex-wrap items-center rounded-full bg-slate-100 px-3 py-1.5 text-sm font-medium text-slate-400">
                        优化版 <span className="ml-1 text-xs">（审阅后生成）</span>
                      </span>
                    )}
                  </div>

                  {/* ── Completed mode: resume preview ── */}
                  <article className="min-w-0 rounded-2xl border border-slate-200 bg-slate-950 p-5 text-white">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <p className="min-w-0 break-words text-lg font-semibold">{currentResume.title}</p>
                      <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
                        <Badge variant="accent">
                          {selectedVariant === 'base' ? '基础' : selectedVariant === 'targeted' ? '定制' : '优化'}版
                        </Badge>
                        <Button
                          type="button"
                          size="sm"
                          variant={isEditing ? 'secondary' : 'outline'}
                          className={cn(!isEditing && 'bg-white/10 text-white hover:bg-white/20 hover:text-white')}
                          onClick={() => setIsEditing((v) => !v)}
                        >
                          {isEditing ? <Eye className="size-4" /> : <FileText className="size-4" />}
                          {isEditing ? '预览' : '编辑'}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          onClick={() =>
                            void handleExport(currentResume.title, exportMarkdown, 'DOCX', selectedVariant)
                          }
                          disabled={loadingExport !== null}
                        >
                          <Download className="size-4" />
                          {loadingExport === `${selectedVariant}-DOCX` ? '导出中…' : 'DOCX'}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          onClick={() => void handleExport(currentResume.title, exportMarkdown, 'PDF', selectedVariant)}
                          disabled={loadingExport !== null}
                        >
                          <Download className="size-4" />
                          {loadingExport === `${selectedVariant}-PDF` ? '导出中…' : 'PDF'}
                        </Button>
                      </div>
                    </div>
                    {isEditing ? (
                      <Textarea
                        className="mt-4 min-h-[320px] flex-1 resize-y rounded-2xl border-white/20 bg-white/10 text-white placeholder:text-white/40"
                        value={editedMarkdown}
                        onChange={(e) => setEditedMarkdown(e.target.value)}
                      />
                    ) : (
                      <div className="resume-preview resume-preview-dark mt-4 min-w-0 text-sm leading-6 text-white/82">
                        <Markdown>{exportMarkdown}</Markdown>
                      </div>
                    )}
                  </article>
                </>
              )}

              {/* ── 匹配分析 + 分数解释 ── */}
              {gapAnalysis ? (
                <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5">
                  <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
                    <p className="text-sm font-semibold text-slate-950">匹配分析</p>
                    <div className="flex min-w-0 flex-wrap items-center gap-2">
                      {gapAnalysis.score !== null ? <Badge variant="success">匹配度 {gapAnalysis.score}%</Badge> : null}
                    </div>
                  </div>
                  <div className="mt-4 grid min-w-0 gap-4 md:grid-cols-[repeat(3,minmax(0,1fr))]">
                    <div className="min-w-0">
                      <p className="text-xs font-medium text-slate-500">已匹配</p>
                      <div className="mt-2 flex min-w-0 flex-wrap gap-2">
                        {gapAnalysis.matched.length ? (
                          gapAnalysis.matched.map((item) => (
                            <Badge key={item} variant="secondary" className="max-w-full break-words">
                              {item}
                            </Badge>
                          ))
                        ) : (
                          <span className="text-sm text-slate-400">暂无</span>
                        )}
                      </div>
                    </div>
                    <div className="min-w-0">
                      <p className="text-xs font-medium text-slate-500">缺失项</p>
                      <div className="mt-2 flex min-w-0 flex-wrap gap-2">
                        {gapAnalysis.missing.length ? (
                          gapAnalysis.missing.map((item) => (
                            <Badge key={item} variant="secondary" className="max-w-full break-words">
                              {item}
                            </Badge>
                          ))
                        ) : (
                          <span className="text-sm text-slate-400">暂无</span>
                        )}
                      </div>
                    </div>
                    <div className="min-w-0">
                      <p className="text-xs font-medium text-slate-500">弱表达</p>
                      <div className="mt-2 min-w-0 space-y-2 text-sm leading-5 text-slate-600">
                        {gapAnalysis.weakExpressions.length ? (
                          gapAnalysis.weakExpressions.slice(0, 3).map((item) => (
                            <p key={item} className="break-words">
                              {item}
                            </p>
                          ))
                        ) : (
                          <p className="text-slate-400">暂无明显弱表达</p>
                        )}
                      </div>
                    </div>
                  </div>
                  {/* Score Breakdown */}
                  {scoreBreakdown?.skillDetails && scoreBreakdown.skillDetails.length > 0 ? (
                    <div className="mt-4 min-w-0 border-t border-slate-100 pt-4">
                      <p className="mb-2 text-xs font-semibold text-slate-700">技能命中明细</p>
                      <div className="grid min-w-0 gap-2 text-sm">
                        {scoreBreakdown.skillDetails.slice(0, 10).map((sd) => (
                          <div key={sd.skill} className="flex min-w-0 items-start gap-2 rounded-xl bg-slate-50 p-2">
                            <Badge variant={sd.status === 'matched' ? 'success' : 'secondary'} className="shrink-0">
                              {sd.status === 'matched' ? '✓' : '✗'}
                            </Badge>
                            <div className="min-w-0">
                              <p className="break-words font-medium text-slate-900">{sd.skill}</p>
                              {sd.evidenceSentences?.length > 0 ? (
                                <p className="mt-0.5 text-xs text-slate-500 line-clamp-2">
                                  证据：{sd.evidenceSentences[0]}
                                </p>
                              ) : null}
                              <p className="mt-0.5 break-words text-xs text-slate-400">{sd.reason}</p>
                            </div>
                          </div>
                        ))}
                      </div>
                      {scoreBreakdown.scoreBreakdown ? (
                        <div className="mt-3 flex min-w-0 flex-wrap gap-2 text-xs text-slate-500">
                          {Object.entries(scoreBreakdown.scoreBreakdown).map(([key, val]) => (
                            <span key={key} className="max-w-full break-words rounded-lg bg-slate-100 px-2 py-1">
                              {key === 'skillCoverage'
                                ? '技能覆盖'
                                : key === 'projectRelevance'
                                  ? '项目相关'
                                  : key === 'quantifiedResults'
                                    ? '量化结果'
                                    : key === 'weakExpressions'
                                      ? '弱表达'
                                      : '结构完整性'}
                              ：{val > 0 ? '+' : ''}
                              {val}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  ) : null}
                </article>
              ) : null}

              {/* When status is completed, show review items summary with decisions */}
              {reviewItems.length > 0 && generated.status === 'completed' ? (
                <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5">
                  <p className="text-sm font-semibold text-slate-950">审阅决策汇总（{reviewItems.length} 条）</p>
                  <div className="mt-3 grid min-w-0 gap-2">
                    {reviewItems.map((item) => {
                      const decision = reviewDecisions[item.id] ?? item.decision;
                      return (
                        <div
                          key={item.id}
                          className="flex min-w-0 items-start gap-2 rounded-xl bg-slate-50 p-3 text-sm"
                        >
                          <span className="mt-0.5 shrink-0">
                            {decision === 'accept'
                              ? '✅'
                              : decision === 'reject'
                                ? '❌'
                                : decision === 'supplement'
                                  ? '📝'
                                  : '⏳'}
                          </span>
                          <div className="min-w-0">
                            <p className="truncate font-medium text-slate-900">{item.suggestedSentence}</p>
                            <p className="break-words text-xs text-slate-500">{item.reason}</p>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </article>
              ) : null}

              {/* ── 修改内容 ── */}
              {modifications.length ? (
                <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5">
                  <p className="text-sm font-semibold text-slate-950">修改内容</p>
                  <div className="mt-4 grid min-w-0 gap-3">
                    {modifications.slice(0, 5).map((item) => (
                      <div
                        key={`${item.original}-${item.optimized}`}
                        className="min-w-0 rounded-2xl bg-slate-50 p-4 text-sm leading-6"
                      >
                        <p className="break-words text-slate-500">原句：{item.original}</p>
                        <p className="mt-1 break-words font-medium text-slate-900">优化：{item.optimized}</p>
                        <p className="mt-1 break-words text-xs text-slate-500">{item.reason}</p>
                      </div>
                    ))}
                  </div>
                </article>
              ) : null}

              {/* ── 最终校验（结构化） ── */}
              {qualityChecks.length > 0 || factChecks.length > 0 || typoChecks.length > 0 ? (
                <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5">
                  <p className="text-sm font-semibold text-slate-950">最终校验</p>

                  {/* Fact checks */}
                  {factChecks.filter((fc) => !fc.passed).length > 0 ? (
                    <div className="mt-3 min-w-0">
                      <p className="mb-2 text-xs font-medium text-rose-600">事实风险</p>
                      {factChecks
                        .filter((fc) => !fc.passed)
                        .map((fc, idx) => (
                          <div key={idx} className="mb-2 min-w-0 rounded-xl bg-rose-50 p-3 text-sm text-rose-800">
                            <p className="break-words">句子：{fc.optimizedSentence}</p>
                            <p className="mt-0.5 break-words text-xs text-rose-600">{fc.message}</p>
                          </div>
                        ))}
                    </div>
                  ) : null}

                  {/* Typo checks */}
                  {typoChecks.filter((tc) => tc.needsConfirmation).length > 0 ? (
                    <div className="mt-3 min-w-0">
                      <p className="mb-2 text-xs font-medium text-amber-600">待确认错别字</p>
                      {typoChecks
                        .filter((tc) => tc.needsConfirmation)
                        .map((tc, idx) => (
                          <div
                            key={idx}
                            className="mb-2 min-w-0 break-words rounded-xl bg-amber-50 p-3 text-sm text-amber-800"
                          >
                            {tc.message}
                          </div>
                        ))}
                    </div>
                  ) : null}

                  {typoChecks.filter((tc) => tc.autoFixed).length > 0 ? (
                    <div className="mt-3 min-w-0">
                      <p className="mb-2 text-xs font-medium text-emerald-600">已自动修复</p>
                      <div className="flex min-w-0 flex-wrap gap-2">
                        {typoChecks
                          .filter((tc) => tc.autoFixed)
                          .slice(0, 5)
                          .map((tc, idx) => (
                            <Badge key={idx} variant="secondary" className="max-w-full break-words">
                              {tc.message}
                            </Badge>
                          ))}
                      </div>
                    </div>
                  ) : null}

                  {/* Quality checks (string compat) */}
                  {qualityChecks.length > 0 ? (
                    <div className="mt-3 min-w-0 space-y-2 text-sm leading-6 text-slate-600">
                      {qualityChecks.map((item, index) => (
                        <p key={`${index}-${item}`} className="break-words">
                          {item}
                        </p>
                      ))}
                    </div>
                  ) : null}
                </article>
              ) : null}

              {/* ── AI 建议 / ATS ── */}
              <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5">
                <p className="text-sm font-semibold text-slate-950">AI 进一步建议</p>
                <div className="mt-4 flex min-w-0 flex-wrap gap-2">
                  {generated.suggestions.map((item) => (
                    <Badge key={item} variant="secondary" className="max-w-full break-words">
                      {item}
                    </Badge>
                  ))}
                </div>
              </article>

              {atsKeywords.length ? (
                <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5">
                  <p className="text-sm font-semibold text-slate-950">ATS 关键词</p>
                  <div className="mt-4 flex min-w-0 flex-wrap gap-2">
                    {atsKeywords.map((item) => (
                      <Badge key={item} variant="secondary" className="max-w-full break-words">
                        {item}
                      </Badge>
                    ))}
                  </div>
                </article>
              ) : null}

              {generated.warnings.length ? (
                <div className="min-w-0 break-words rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                  {generated.warnings.join('；')}
                </div>
              ) : null}

              {unhandledNeedsEvidence > 0 && selectedVariant === 'optimized' ? (
                <div className="min-w-0 break-words rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-800">
                  有 {unhandledNeedsEvidence} 条优化内容暂无原文证据，导出前请审阅并补充或拒绝。
                </div>
              ) : null}

              {fromChatState?.fromChat && generated ? (
                <Button
                  size="lg"
                  variant="accent"
                  className="max-w-full whitespace-normal"
                  onClick={() => navigate('/chat', { state: { fromChat: true } })}
                >
                  <ArrowLeft className="size-4" />
                  返回对话继续
                </Button>
              ) : null}
            </>
          ) : (
            <div className="flex min-h-[520px] min-w-0 items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-8 text-center text-sm leading-6 text-slate-500">
              上传简历或手动填写目标方向后，这里会展示优化后的完整简历和修改说明。
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
