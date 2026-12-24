import { useEffect, useMemo, useState } from 'react';
import { ExternalLink, Wallet } from 'lucide-react';

import { Button } from './ui/button';
import type { MatchItem } from '../lib/types';
import { jobBasicsPreviewLines, matchDetailUrl, parseJobJDBlocks, salaryPreviewLine } from '../lib/jobTreatment';

type Props = {
  item: MatchItem;
  /** compact：对话气泡内更小按钮 */
  variant?: 'default' | 'compact';
};

const SECTION_ORDER = ['薪资', '福利', '职责', '要求'] as const;

export function MatchTreatmentDetailTrigger({ item, variant = 'default' }: Props) {
  const [open, setOpen] = useState(false);
  const jdText = useMemo(
    () => item.jobSnapshot?.summaryOrJD ?? item.job.description ?? '',
    [item.job.description, item.jobSnapshot?.summaryOrJD],
  );
  const blocks = useMemo(() => parseJobJDBlocks(jdText), [jdText]);
  const preview = useMemo(() => salaryPreviewLine(jdText), [jdText]);
  const basics = useMemo(() => jobBasicsPreviewLines(item), [item]);
  const detailUrl = useMemo(() => matchDetailUrl(item.job, item.jobSnapshot ?? null), [item.job, item.jobSnapshot]);
  const isMockExternal = useMemo(
    () => (item.jobRef?.provider ?? item.jobSnapshot?.source ?? '') === 'mock-external',
    [item.jobRef?.provider, item.jobSnapshot?.source],
  );

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  const hasBody = Boolean(jdText.trim());
  const canOpen = hasBody || Boolean(detailUrl) || basics.length > 0;

  return (
    <>
      {basics.length > 0 ? (
        <div
          className={
            variant === 'compact'
              ? 'mt-1 space-y-0.5 text-[11px] leading-snug text-slate-600'
              : 'mt-3 space-y-1 text-sm leading-snug text-slate-600'
          }
        >
          {basics.slice(0, variant === 'compact' ? 2 : 5).map((line, idx) => (
            <p key={idx} className="line-clamp-2">
              {line}
            </p>
          ))}
        </div>
      ) : null}

      {preview ? (
        <p
          className={
            variant === 'compact'
              ? 'mt-1.5 text-[11px] leading-snug text-slate-500 line-clamp-2'
              : 'mt-3 text-sm leading-snug text-slate-600 line-clamp-2'
          }
        >
          <span className="font-medium text-slate-700">待遇预览：</span>
          {preview}
        </p>
      ) : null}

      <Button
        type="button"
        variant={variant === 'compact' ? 'outline' : 'secondary'}
        size={variant === 'compact' ? 'sm' : 'default'}
        className={
          variant === 'compact'
            ? 'mt-2 h-8 gap-1 rounded-lg border-slate-200 px-2 text-xs'
            : preview || basics.length
              ? 'mt-2 gap-1.5 rounded-xl'
              : 'mt-3 gap-1.5 rounded-xl'
        }
        onClick={() => setOpen(true)}
        disabled={!canOpen}
      >
        <Wallet className={variant === 'compact' ? 'size-3' : 'size-4'} />
        查看待遇详情
      </Button>

      {open ? (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/45 p-4 backdrop-blur-[2px]"
          role="presentation"
          onClick={() => setOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="treatment-dialog-title"
            className="max-h-[min(85vh,720px)] w-full max-w-lg overflow-hidden rounded-[28px] border border-slate-200 bg-white shadow-xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="border-b border-slate-100 px-6 py-4">
              <h2 id="treatment-dialog-title" className="text-lg font-semibold text-slate-950">
                {item.job.title}
              </h2>
              <p className="mt-1 text-sm text-slate-500">
                {item.job.company}
                {item.job.city ? ` · ${item.job.city}` : ''}
              </p>
              <p className="mt-2 text-sm font-medium text-emerald-700">匹配分 {item.score}</p>
            </div>

            <div className="max-h-[min(58vh,520px)] space-y-4 overflow-y-auto px-6 py-4">
              {basics.length > 0 ? (
                <section>
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">岗位概要</h3>
                  <div className="mt-1.5 space-y-1 text-sm leading-relaxed text-slate-700">
                    {basics.map((line, idx) => (
                      <p key={idx} className="whitespace-pre-wrap">
                        {line}
                      </p>
                    ))}
                  </div>
                </section>
              ) : null}

              {SECTION_ORDER.map((key) => {
                const content = blocks[key];
                if (!content?.trim()) return null;
                const isSalary = key === '薪资';
                return (
                  <section key={key}>
                    <h3 className={`text-xs font-semibold uppercase tracking-wide ${isSalary ? 'text-emerald-800' : 'text-slate-500'}`}>
                      {key}
                    </h3>
                    <p className={`mt-1.5 whitespace-pre-wrap text-sm leading-relaxed ${isSalary ? 'text-emerald-950' : 'text-slate-700'}`}>
                      {content.trim()}
                    </p>
                  </section>
                );
              })}

              {Object.keys(blocks).length === 0 && jdText.trim() ? (
                <section>
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">职位说明</h3>
                  <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">{jdText.trim()}</p>
                </section>
              ) : null}

              {!jdText.trim() && detailUrl ? (
                <p className="text-sm text-slate-600">暂无解析到的 JD 正文，请点击下方在招聘平台查看完整待遇与说明。</p>
              ) : null}

              {!jdText.trim() && !detailUrl && isMockExternal ? (
                <p className="text-sm text-amber-700">本次岗位信息由本地虚拟环境生成，非真实招聘信息。JD 内容仅供功能演示参考。</p>
              ) : null}

              {!jdText.trim() && !detailUrl && !isMockExternal ? (
                <p className="text-sm text-slate-500">暂无 JD 文本，请从来源平台查看完整信息。</p>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-6 py-4">
              {detailUrl ? (
                <a
                  href={detailUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 text-sm font-medium text-slate-900 underline-offset-4 hover:underline"
                >
                  <ExternalLink className="size-4" />
                  在招聘平台打开
                </a>
              ) : isMockExternal ? (
                <span className="text-xs text-amber-700">
                  ⚠ 本次岗位使用本地虚拟数据生成
                </span>
              ) : (
                <span />
              )}
              <Button type="button" variant="outline" onClick={() => setOpen(false)}>
                关闭
              </Button>
            </div>
          </div>
        </div>
      ) : null}
    </>
  );
}
