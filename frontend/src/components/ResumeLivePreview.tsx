import { FileText, Loader2 } from 'lucide-react';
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
  rewritten: '改写稿',
  finalized: '终稿',
};

export function ResumeLivePreview({ snapshot, isRunning, className }: ResumeLivePreviewProps) {
  if (!snapshot && !isRunning) return null;
  const summary = snapshot?.structuredSummary;
  const stats = summary && [
    ['技能', summary.skills],
    ['教育', summary.education],
    ['项目', summary.projects],
    ['经历', (summary.experience || 0) + (summary.internships || 0)],
  ];
  const final = snapshot?.phase === 'finalized';
  return (
    <section
      aria-label="简历预览"
      className={cn(
        'min-w-0 overflow-hidden rounded-2xl border border-slate-200 bg-white text-slate-800 shadow-xs dark:border-slate-800 dark:bg-slate-900 dark:text-slate-100',
        className,
      )}
    >
      <header className="flex items-center gap-2.5 border-b border-slate-100 px-4 py-3 dark:border-slate-800">
        <span className="rounded-lg bg-brand-50 p-2 text-brand-700 dark:bg-brand-500/15 dark:text-brand-300">
          <FileText className="size-4" />
        </span>
        <h3 className="min-w-0 flex-1 truncate text-sm font-semibold" title={snapshot?.title}>
          {snapshot?.title || '简历预览'}
        </h3>
        <span
          role="status"
          className={cn(
            'flex shrink-0 items-center gap-1 rounded-full px-2 py-1 text-xs',
            final
              ? 'bg-emerald-50 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300'
              : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300',
          )}
        >
          {isRunning && <Loader2 className="size-3 animate-spin" />}
          {snapshot ? PHASE_LABEL[snapshot.phase] || snapshot.phase : '解析中'}
        </span>
      </header>
      {!snapshot ? (
        <div className="animate-pulse space-y-3 p-5">
          {['w-2/3', 'w-full', 'w-5/6', 'w-3/4'].map((width) => (
            <div key={width} className={cn('h-3 rounded bg-slate-100 dark:bg-slate-800', width)} />
          ))}
        </div>
      ) : snapshot.phase === 'parsed' && stats ? (
        <div className="p-4">
          {summary?.headline && <p className="mb-3 break-words text-sm font-medium">{summary.headline}</p>}
          <dl className="grid grid-cols-2 gap-2">
            {stats.map(([label, count]) => (
              <div key={label} className="rounded-xl bg-slate-50 px-3 py-2 dark:bg-slate-800">
                <dt className="text-xs text-slate-500 dark:text-slate-400">{label}</dt>
                <dd className="text-lg font-semibold tabular-nums">{count}</dd>
              </div>
            ))}
          </dl>
        </div>
      ) : snapshot.markdown ? (
        <div className="max-h-[58vh] overflow-auto bg-slate-50 p-3 dark:bg-slate-950/30" tabIndex={0}>
          <div className="resume-preview min-w-0 rounded-lg border border-slate-200/80 bg-white p-4 text-xs leading-6 text-slate-700 shadow-xs [overflow-wrap:anywhere] dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 [&_h2]:border-b [&_h2]:border-slate-200 [&_h2]:pb-1 [&_h2]:text-brand-700 dark:[&_h2]:border-slate-700 dark:[&_h2]:text-brand-300">
            <Markdown remarkPlugins={[remarkGfm]}>{snapshot.markdown}</Markdown>
          </div>
        </div>
      ) : null}
      {snapshot && (snapshot.modificationCount != null || !!snapshot.typoFixCount) && (
        <footer className="flex gap-3 border-t border-slate-100 px-4 py-2 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400">
          {snapshot.modificationCount != null && <span>{snapshot.modificationCount} 处修改</span>}
          {!!snapshot.typoFixCount && <span>{snapshot.typoFixCount} 处纠错</span>}
        </footer>
      )}
    </section>
  );
}
