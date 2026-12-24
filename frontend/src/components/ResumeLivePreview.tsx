import { FileText, Loader2, Sparkles } from 'lucide-react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

import type { ResumeSnapshot } from '../lib/types';
import { cn } from '../lib/utils';

type ResumeLivePreviewProps = {
  snapshot: ResumeSnapshot | null;
  isRunning: boolean;
  className?: string;
};

const PHASE_LABEL: Record<string, string> = {
  parsed: '已解析',
  base: '基础版',
  targeted: '定制版',
  rewritten: '优化中',
  finalized: '终稿',
};

const PHASE_BADGE_CLASS: Record<string, string> = {
  parsed: 'bg-sky-600',
  base: 'bg-slate-600',
  targeted: 'bg-indigo-600',
  rewritten: 'bg-amber-600',
  finalized: 'bg-emerald-600',
};

export function ResumeLivePreview({ snapshot, isRunning, className }: ResumeLivePreviewProps) {
  if (!snapshot && !isRunning) {
    return null;
  }

  return (
    <div className={cn('flex min-w-0 flex-col rounded-[28px] border border-slate-200 bg-slate-950 text-white', className)}>
      {/* Header */}
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-2 px-5 pt-4 pb-2">
        <div className="flex min-w-0 items-center gap-2">
          <FileText className="size-4 shrink-0 text-white/60" />
          <p className="truncate text-sm font-semibold">
            {snapshot?.title || '简历预览'}
          </p>
        </div>
        {isRunning && (
          <div className="flex min-w-0 shrink-0 items-center gap-1.5">
            <Loader2 className="size-3.5 animate-spin text-white/60" />
            <span className="min-w-0 break-words text-xs text-white/50">
              {snapshot ? PHASE_LABEL[snapshot.phase] || '处理中' : '解析中…'}
            </span>
          </div>
        )}
        {!isRunning && snapshot && (
          <span className={cn(
            'shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium',
            PHASE_BADGE_CLASS[snapshot.phase] || 'bg-slate-600',
          )}>
            {PHASE_LABEL[snapshot.phase] || snapshot.phase}
          </span>
        )}
      </div>

      {/* Content area — fills available vertical space */}
      <div className="min-w-0 px-5 pb-4">
        {!snapshot ? (
          /* Skeleton loading state */
          <div className="min-w-0 space-y-3 py-2 animate-pulse">
            <div className="h-3 w-3/4 rounded bg-white/10" />
            <div className="h-3 w-full rounded bg-white/10" />
            <div className="h-3 w-5/6 rounded bg-white/10" />
            <div className="h-3 w-2/3 rounded bg-white/10" />
            <div className="mt-4 space-y-2">
              <div className="h-2 w-full rounded bg-white/5" />
              <div className="h-2 w-4/5 rounded bg-white/5" />
              <div className="h-2 w-3/4 rounded bg-white/5" />
            </div>
          </div>
        ) : snapshot.phase === 'parsed' && snapshot.structuredSummary ? (
          /* Parsed state: show structured summary */
          <div className="min-w-0 space-y-3 py-1">
            {snapshot.structuredSummary.headline && (
              <div className="min-w-0">
                <p className="text-[10px] uppercase tracking-wider text-white/40">标题</p>
                <p className="break-words text-sm font-medium text-white/90">{snapshot.structuredSummary.headline}</p>
              </div>
            )}
            <div className="grid min-w-0 grid-cols-[repeat(2,minmax(0,1fr))] gap-3">
              <div className="min-w-0 rounded-xl bg-white/5 px-3 py-2">
                <p className="break-words text-lg font-semibold text-white">{snapshot.structuredSummary.skills}</p>
                <p className="text-[10px] text-white/40">技能</p>
              </div>
              <div className="min-w-0 rounded-xl bg-white/5 px-3 py-2">
                <p className="break-words text-lg font-semibold text-white">{snapshot.structuredSummary.education}</p>
                <p className="text-[10px] text-white/40">教育</p>
              </div>
              <div className="min-w-0 rounded-xl bg-white/5 px-3 py-2">
                <p className="break-words text-lg font-semibold text-white">{snapshot.structuredSummary.projects}</p>
                <p className="text-[10px] text-white/40">项目</p>
              </div>
              <div className="min-w-0 rounded-xl bg-white/5 px-3 py-2">
                <p className="break-words text-lg font-semibold text-white">
                  {(snapshot.structuredSummary.experience || 0) + (snapshot.structuredSummary.internships || 0)}
                </p>
                <p className="text-[10px] text-white/40">经历</p>
              </div>
            </div>
            <div className="flex min-w-0 items-center gap-2 pt-2">
              <Sparkles className="size-3.5 text-amber-400" />
              <p className="min-w-0 break-words text-xs text-white/50">正在生成简历内容…</p>
            </div>
          </div>
        ) : snapshot.markdown ? (
          /* Markdown preview for base/targeted/rewritten/finalized phases */
          <div className="resume-preview resume-preview-dark min-w-0 text-xs leading-relaxed text-white/85">
            <Markdown remarkPlugins={[remarkGfm]}>
              {snapshot.markdown}
            </Markdown>
          </div>
        ) : null}
      </div>

      {/* Footer stats */}
      {snapshot && (
        <div className="flex min-w-0 flex-wrap items-center gap-3 border-t border-white/10 px-5 py-2 text-[10px] text-white/40">
          {snapshot.modificationCount != null && (
            <span className="max-w-full break-words">{snapshot.modificationCount} 处修改</span>
          )}
          {snapshot.typoFixCount != null && snapshot.typoFixCount > 0 && (
            <span className="max-w-full break-words">{snapshot.typoFixCount} 处纠错</span>
          )}
          {snapshot.phase === 'parsed' && (
            <span className="max-w-full break-words">正在生成…</span>
          )}
        </div>
      )}
    </div>
  );
}
