import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowLeft,
  Award,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Compass,
  Copy,
  Lightbulb,
  RotateCcw,
  Target,
  Timer,
  X,
} from 'lucide-react';
import type { InterviewResponse } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import {
  formatDurationMs,
  formatDurationText,
  normalizeInterviewReport,
  scoreTier,
  interviewTypeLabelOf,
} from '../utils';
import { DimensionBars, DurationBars, RadarChart, ScoreBars } from './ReportCharts';

type InterviewReportOverlayProps = {
  session: InterviewResponse;
  onClose: () => void;
  onRestart: () => void;
};

type FilterMode = 'all' | 'weak' | 'strong';

export function InterviewReportOverlay({ session, onClose, onRestart }: InterviewReportOverlayProps) {
  const report = useMemo(() => normalizeInterviewReport(session), [session]);
  const reflection = session.reflection ?? { weakPoints: [], suggestions: '', nextFocus: '' };
  const [filter, setFilter] = useState<FilterMode>('all');
  const [expanded, setExpanded] = useState<Set<number>>(() => new Set(report.items.length ? [1] : []));
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [onClose]);

  const interviewTypeLabel = interviewTypeLabelOf(session);
  const overallScore = report.overallScore ?? session.overallScore;
  const tier = scoreTier(overallScore);

  const isWeakItem = (item: { score?: number | null; covered?: boolean | null }) =>
    item.score != null ? item.score < 65 : item.covered === false;
  const weakCount = report.items.filter(isWeakItem).length;
  const strongCount = report.items.filter((i) => i.score != null && i.score >= 80).length;
  const filteredItems = report.items.filter((item) => {
    if (filter === 'weak') return isWeakItem(item);
    if (filter === 'strong') return item.score != null && item.score >= 80;
    return true;
  });

  const hasDuration = report.items.some((i) => i.durationMs != null);

  async function handleCopy() {
    const lines = [
      `# 模拟面试复盘（综合得分：${overallScore ?? '无'} 分）`,
      reflection.weakPoints.length ? `薄弱点：${reflection.weakPoints.join('、')}` : '',
      reflection.suggestions ? `改进建议：${reflection.suggestions}` : '',
      reflection.nextFocus ? `下一步重点：${reflection.nextFocus}` : '',
      '',
      ...report.items.map(
        (item) =>
          `## 第 ${item.round} 题（${item.score ?? '-'} 分）\n问：${item.question}\n答：${item.answer}\n点评：${item.feedback || '-'}`,
      ),
    ].filter(Boolean);
    try {
      await navigator.clipboard?.writeText(lines.join('\n'));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  }

  function toggleItem(round: number) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(round)) next.delete(round);
      else next.add(round);
      return next;
    });
  }

  const circumference = 2 * Math.PI * 74;
  const scoreRatio = overallScore != null ? Math.max(0, Math.min(100, overallScore)) / 100 : 0;

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="面试复盘报告"
      className="fixed inset-0 z-50 flex flex-col bg-[var(--paper-well)] text-[var(--ink)]"
    >
      <header className="relative z-10 flex flex-wrap items-center justify-between gap-3 border-b border-slate-200/70 bg-white/85 px-4 py-3.5 backdrop-blur-md sm:px-6">
        <div className="flex items-center gap-3">
          <Button type="button" variant="ghost" size="sm" onClick={onClose} className="-ml-2">
            <ArrowLeft className="size-4" />
            返回
          </Button>
          <div className="hidden h-6 w-px bg-slate-200 sm:block" />
          <div className="flex items-center gap-2.5">
            <div className="grid size-9 place-items-center rounded-xl bg-amber-500 text-slate-950 shadow-sm">
              <Award className="size-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-base font-semibold tracking-tight text-slate-950">面试复盘</h2>
                <span className="text-xs text-slate-400">综合报告</span>
              </div>
              <p className="text-xs text-slate-500">
                {session.title || '模拟面试'} · {interviewTypeLabel} · {report.answeredCount} 题
              </p>
            </div>
          </div>
          {report.earlyExited ? (
            <span className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-medium text-amber-800">提前结束</span>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" variant="outline" size="sm" onClick={() => void handleCopy()}>
            {copied ? <Check className="size-4 text-emerald-600" /> : <Copy className="size-4" />}
            {copied ? '已复制' : '复制复盘摘要'}
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={onRestart}>
            <RotateCcw className="size-4" />
            再来一场
          </Button>
          <button
            type="button"
            aria-label="关闭报告"
            onClick={onClose}
            className="grid size-8 place-items-center rounded-lg text-slate-500 transition hover:bg-slate-100 hover:text-slate-900"
          >
            <X className="size-4" />
          </button>
        </div>
      </header>

      <div className="relative z-10 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-6xl space-y-6 px-4 py-7 sm:px-6">
          <div className="grid gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
            <section className="flex flex-col items-center justify-center rounded-3xl border border-slate-200/80 bg-white p-6 shadow-sm">
              <p className="self-start text-xs font-medium tracking-wide text-slate-400">综合评分</p>
              <div className="relative mt-2 flex items-center justify-center">
                <svg width="168" height="168" viewBox="0 0 168 168" className="-rotate-90">
                  <defs>
                    <linearGradient id="reportScoreRing" x1="0%" y1="0%" x2="100%" y2="100%">
                      <stop offset="0%" stopColor="#fbbf24" />
                      <stop offset="100%" stopColor={tier.hex} />
                    </linearGradient>
                  </defs>
                  <circle cx="84" cy="84" r="74" fill="none" stroke="#f1f5f9" strokeWidth="11" />
                  <circle
                    cx="84"
                    cy="84"
                    r="74"
                    fill="none"
                    stroke="url(#reportScoreRing)"
                    strokeWidth="11"
                    strokeLinecap="round"
                    strokeDasharray={`${scoreRatio * circumference} ${circumference}`}
                  />
                </svg>
                <div className="absolute inset-0 flex flex-col items-center justify-center">
                  <span className="text-5xl font-bold tracking-tight text-slate-950">{overallScore ?? '--'}</span>
                  <span className="mt-1 text-xs text-slate-400">满分 100</span>
                </div>
              </div>
              <span className={cn('mt-3 rounded-full px-3 py-1 text-xs font-semibold', tier.bg, tier.text)}>
                {tier.label}
              </span>
            </section>

            <section className="grid content-start gap-5 rounded-3xl border border-slate-200/80 bg-white p-6 shadow-sm">
              <div>
                <div className="mb-2.5 flex items-center gap-2 text-sm font-semibold text-slate-900">
                  <Target className="size-4 text-amber-600" />
                  薄弱点
                </div>
                {reflection.weakPoints.length ? (
                  <div className="flex flex-wrap gap-2">
                    {reflection.weakPoints.map((item) => (
                      <span
                        key={item}
                        className="rounded-full border border-amber-200/80 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-900"
                      >
                        {item}
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="flex items-center gap-1.5 text-sm text-emerald-700">
                    <CheckCircle2 className="size-4" />
                    本次没有发现明显薄弱点，继续保持。
                  </p>
                )}
              </div>

              {reflection.suggestions ? (
                <div>
                  <div className="mb-1.5 flex items-center gap-2 text-sm font-semibold text-slate-900">
                    <Lightbulb className="size-4 text-amber-600" />
                    改进建议
                  </div>
                  <p className="text-sm leading-7 text-slate-600">{reflection.suggestions}</p>
                </div>
              ) : null}

              {reflection.nextFocus ? (
                <div className="rounded-[4px] border border-amber-200 bg-amber-50 p-4">
                  <div className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-amber-800">
                    <Compass className="size-3.5" />
                    下一步重点
                  </div>
                  <p className="text-sm leading-6 text-slate-800">{reflection.nextFocus}</p>
                </div>
              ) : null}
            </section>
          </div>

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            {[
              {
                icon: Target,
                label: '完成题数',
                value: `${report.answeredCount} / ${report.targetRounds}`,
                hint: report.earlyExited ? '提前结束，不足目标题数' : '按本场设定完成',
              },
              {
                icon: Clock,
                label: '面试总用时',
                value: formatDurationMs(report.totalDurationMs),
                hint: '累计作答时间',
              },
              {
                icon: Timer,
                label: '平均单题用时',
                value: formatDurationText(report.avgAnswerDurationMs),
                hint: '每题思考与表达节奏',
              },
              {
                icon: Award,
                label: '最高 / 最低分',
                value:
                  report.maxScore != null && report.minScore != null ? `${report.maxScore} / ${report.minScore}` : '--',
                hint: '各题得分区间',
              },
            ].map((card) => {
              const Icon = card.icon;
              return (
                <div key={card.label} className="rounded-2xl border border-slate-200/80 bg-white p-4 shadow-sm">
                  <div className="flex items-center gap-2 text-xs font-medium text-slate-500">
                    <span className="grid size-7 place-items-center rounded-lg bg-slate-100 text-slate-600">
                      <Icon className="size-3.5" />
                    </span>
                    {card.label}
                  </div>
                  <p className="mt-3 text-2xl font-bold tracking-tight text-slate-950 tabular-nums">{card.value}</p>
                  <p className="mt-1 text-[11px] text-slate-400">{card.hint}</p>
                </div>
              );
            })}
          </div>

          <div className="grid gap-5 lg:grid-cols-2 xl:grid-cols-3">
            <section className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm">
              <h3 className="text-sm font-semibold text-slate-900">能力维度分布</h3>
              <p className="mb-3 text-xs text-slate-400">按各考察方向的平均得分汇总</p>
              {report.dimensions.length >= 3 ? (
                <RadarChart dimensions={report.dimensions} />
              ) : report.dimensions.length > 0 ? (
                <DimensionBars dimensions={report.dimensions} />
              ) : (
                <p className="py-16 text-center text-xs text-slate-400">暂无维度得分数据</p>
              )}
            </section>

            <section className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm">
              <h3 className="text-sm font-semibold text-slate-900">各题得分走势</h3>
              <p className="mb-3 text-xs text-slate-400">观察答题状态的变化与均分线</p>
              {report.scoreTrend.length ? (
                <ScoreBars data={report.scoreTrend} average={report.avgScore} />
              ) : (
                <p className="py-16 text-center text-xs text-slate-400">暂无单题得分数据</p>
              )}
            </section>

            <section className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm lg:col-span-2 xl:col-span-1">
              <h3 className="text-sm font-semibold text-slate-900">答题用时分布</h3>
              <p className="mb-3 text-xs text-slate-400">对比每题用时长短，找到耗时过久的题目</p>
              {hasDuration && report.scoreTrend.length ? (
                <DurationBars
                  data={report.items
                    .filter((i): i is typeof i & { durationMs: number } => i.durationMs != null)
                    .map((i) => ({ round: i.round, durationMs: i.durationMs }))}
                  avgMs={report.avgAnswerDurationMs}
                />
              ) : (
                <p className="py-16 text-center text-xs leading-6 text-slate-400">本次记录未包含单题用时数据</p>
              )}
            </section>
          </div>

          <section className="overflow-hidden rounded-3xl border border-slate-200/80 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 p-5 sm:px-6">
              <div>
                <h3 className="text-base font-semibold text-slate-950">逐题回顾</h3>
                <p className="mt-0.5 text-xs text-slate-400">查看完整问答、单题点评与可补充角度</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex rounded-xl bg-slate-100 p-1">
                  {[
                    { key: 'all', label: `全部 ${report.items.length}` },
                    { key: 'weak', label: `待加强 ${weakCount}` },
                    { key: 'strong', label: `表现较好 ${strongCount}` },
                  ].map((tab) => (
                    <button
                      key={tab.key}
                      type="button"
                      onClick={() => setFilter(tab.key as FilterMode)}
                      className={cn(
                        'rounded-lg px-3 py-1.5 text-xs font-medium transition',
                        filter === tab.key
                          ? 'bg-white text-slate-950 shadow-sm'
                          : 'text-slate-500 hover:text-slate-800',
                      )}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="text-xs"
                  onClick={() =>
                    setExpanded((prev) =>
                      prev.size === report.items.length ? new Set() : new Set(report.items.map((i) => i.round)),
                    )
                  }
                >
                  {expanded.size === report.items.length ? '全部收起' : '全部展开'}
                </Button>
              </div>
            </div>

            <div className="divide-y divide-slate-100 border-t border-slate-100">
              {filteredItems.map((item) => {
                const open = expanded.has(item.round);
                const itemTier = scoreTier(item.score);
                return (
                  <article key={item.round} className="min-w-0">
                    <button
                      type="button"
                      onClick={() => toggleItem(item.round)}
                      className="flex w-full items-center gap-3 px-4 py-4 text-left transition hover:bg-slate-50/80 sm:px-6"
                    >
                      <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-slate-100 text-xs font-bold text-slate-700">
                        {String(item.round).padStart(2, '0')}
                      </span>
                      <p className="min-w-0 flex-1 truncate text-sm font-medium text-slate-900">{item.question}</p>
                      <div className="flex shrink-0 items-center gap-2">
                        {item.durationMs != null ? (
                          <span className="hidden items-center gap-1 rounded-full bg-slate-100 px-2.5 py-1 text-[11px] text-slate-500 sm:inline-flex">
                            <Clock className="size-3" />
                            {formatDurationText(item.durationMs)}
                          </span>
                        ) : null}
                        <span className={cn('rounded-full px-2.5 py-1 text-xs font-bold', itemTier.bg, itemTier.text)}>
                          {item.score != null ? `${item.score} 分` : '未评分'}
                        </span>
                        <ChevronDown
                          className={cn('size-4 text-slate-400 transition-transform', open && 'rotate-180')}
                        />
                      </div>
                    </button>

                    {open ? (
                      <div className="space-y-3.5 bg-slate-50/50 px-4 pb-5 pt-1 sm:px-6">
                        <div className="rounded-2xl border border-slate-200/80 bg-white p-4">
                          <p className="mb-1.5 text-xs font-semibold text-slate-400">面试官问题</p>
                          <p className="text-sm leading-7 text-slate-800">{item.question}</p>
                        </div>
                        <div className="rounded-2xl border border-amber-100 bg-amber-50/35 p-4">
                          <div className="mb-1.5 flex items-center justify-between">
                            <p className="text-xs font-semibold text-amber-800">你的回答</p>
                            {item.durationMs != null ? (
                              <span className="text-[11px] text-amber-700/70">
                                用时 {formatDurationText(item.durationMs)}
                              </span>
                            ) : null}
                          </div>
                          <p className="whitespace-pre-wrap break-words text-sm leading-7 text-slate-700">
                            {item.answer}
                          </p>
                        </div>
                        <div className="space-y-3 rounded-2xl border border-slate-200/80 bg-white p-4">
                          <div className="flex items-center justify-between gap-2">
                            <p className="text-xs font-semibold text-slate-500">点评与建议</p>
                            <span
                              className={cn(
                                'rounded-full px-2.5 py-0.5 text-xs font-semibold',
                                itemTier.bg,
                                itemTier.text,
                              )}
                            >
                              {item.score != null ? `${item.score} 分 · ${itemTier.label}` : '未评分'}
                            </span>
                          </div>
                          {item.feedback ? <p className="text-sm leading-7 text-slate-700">{item.feedback}</p> : null}
                          {item.missingPoints && item.missingPoints.length ? (
                            <div className="flex flex-wrap gap-1.5 pt-1">
                              {item.missingPoints.map((mp) => (
                                <span
                                  key={mp}
                                  className="rounded-lg bg-rose-50 px-2.5 py-1 text-[11px] font-medium text-rose-700"
                                >
                                  可补充：{mp}
                                </span>
                              ))}
                            </div>
                          ) : null}
                          {item.nextProbe ? (
                            <p className="rounded-xl bg-slate-50 px-3 py-2 text-xs leading-6 text-slate-600">
                              <span className="font-semibold text-slate-700">建议补充角度：</span>
                              {item.nextProbe}
                            </p>
                          ) : null}
                        </div>
                      </div>
                    ) : null}
                  </article>
                );
              })}
              {filteredItems.length === 0 ? (
                <p className="px-6 py-10 text-center text-xs text-slate-400">该筛选条件下暂无题目</p>
              ) : null}
            </div>
          </section>
        </div>
      </div>
    </div>,
    document.body,
  );
}
