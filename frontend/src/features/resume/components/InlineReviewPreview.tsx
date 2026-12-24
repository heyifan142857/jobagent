import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { type ResumeReviewItem } from '@/lib/types';
import { cn } from '@/lib/utils';
import { matchReviewToLines } from '@/features/resume/utils';

import { useMemo } from 'react';
import { CheckCircle2, Loader2, MessageSquare, ThumbsDown } from 'lucide-react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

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

export function InlineReviewPreview({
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
