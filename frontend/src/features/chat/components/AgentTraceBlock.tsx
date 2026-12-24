import * as Collapsible from '@radix-ui/react-collapsible';
import { memo, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle,
  BookOpen,
  Brain,
  BriefcaseBusiness,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock3,
  Compass,
  Copy,
  Database,
  ExternalLink,
  FilePenLine,
  FileSearch,
  FileText,
  Gauge,
  GitBranch,
  Globe,
  Library,
  Link2,
  ListChecks,
  LoaderCircle,
  MessagesSquare,
  Search,
  ShieldCheck,
  Sparkles,
  Target,
  Terminal,
  WandSparkles,
  Workflow,
  Wrench,
  type LucideIcon,
} from 'lucide-react';

import { STEP_LABELS, TOOL_LABELS, TraceMetadata } from '@/components/TraceTimeline';
import type { TraceStep } from '@/lib/types';
import { cn, formatDuration } from '@/lib/utils';

export type TraceOutcome = 'completed' | 'stopped' | 'error';

type StepVisual = {
  icon: LucideIcon;
  toneClass: string;
  kindLabel: string;
};

const CATEGORY_VISUALS: Record<string, StepVisual> = {
  reasoning: { icon: Brain, toneClass: 'bg-violet-50 text-violet-600 ring-violet-100', kindLabel: '思考' },
  plan: { icon: ListChecks, toneClass: 'bg-indigo-50 text-indigo-600 ring-indigo-100', kindLabel: '规划' },
  memory: { icon: Database, toneClass: 'bg-sky-50 text-sky-600 ring-sky-100', kindLabel: '记忆' },
  knowledge: { icon: Library, toneClass: 'bg-indigo-50 text-indigo-600 ring-indigo-100', kindLabel: '检索' },
  web: { icon: Globe, toneClass: 'bg-cyan-50 text-cyan-600 ring-cyan-100', kindLabel: '网络' },
  job: { icon: BriefcaseBusiness, toneClass: 'bg-blue-50 text-blue-600 ring-blue-100', kindLabel: '岗位' },
  match: { icon: Target, toneClass: 'bg-brand-50 text-brand-600 ring-brand-100', kindLabel: '匹配' },
  resume: { icon: FilePenLine, toneClass: 'bg-orange-50 text-orange-600 ring-orange-100', kindLabel: '简历' },
  interview: { icon: MessagesSquare, toneClass: 'bg-purple-50 text-purple-600 ring-purple-100', kindLabel: '面试' },
  review: { icon: Gauge, toneClass: 'bg-emerald-50 text-emerald-600 ring-emerald-100', kindLabel: '评估' },
  workflow: { icon: Workflow, toneClass: 'bg-fuchsia-50 text-fuchsia-600 ring-fuchsia-100', kindLabel: '编排' },
  confirm: { icon: ShieldCheck, toneClass: 'bg-amber-50 text-amber-600 ring-amber-100', kindLabel: '确认' },
  answer: { icon: Sparkles, toneClass: 'bg-brand-50 text-brand-600 ring-brand-100', kindLabel: '回答' },
  tool: { icon: Wrench, toneClass: 'bg-slate-100 text-slate-600 ring-slate-200', kindLabel: '工具' },
};

function resolveStepVisual(item: TraceStep): StepVisual {
  const key = `${item.step} ${(item.toolCalls ?? []).join(' ')}`.toLowerCase();
  if (key.includes('confirm') || item.step.includes('approval')) return CATEGORY_VISUALS.confirm;
  if (key.includes('web_search') || key.includes('fetch_webpage') || key.includes('fetch_job_jd')) {
    return CATEGORY_VISUALS.web;
  }
  if (key.includes('knowledge') || key.includes('bank_search')) return CATEGORY_VISUALS.knowledge;
  if (
    key.includes('memory') ||
    key.includes('portrait') ||
    key.includes('profile') ||
    key.includes('history_retrieval')
  ) {
    return CATEGORY_VISUALS.memory;
  }
  if (key.includes('workflow') || key.includes('handoff') || key.includes('specialist') || key.includes('router')) {
    return CATEGORY_VISUALS.workflow;
  }
  if (
    key.includes('reflexion') ||
    key.includes('evaluate') ||
    key.includes('fact_check') ||
    key.includes('tone_check')
  ) {
    return CATEGORY_VISUALS.review;
  }
  if (key.includes('interview')) return CATEGORY_VISUALS.interview;
  if (key.includes('resume') || key.includes('ats') || key.includes('rewrite')) {
    if (key.includes('parse') || key.includes('preview') || key.includes('read_')) {
      return { icon: FileText, toneClass: 'bg-orange-50 text-orange-600 ring-orange-100', kindLabel: '简历' };
    }
    return key.includes('generate') || key.includes('rewrite') || key.includes('render') || key.includes('review')
      ? { icon: WandSparkles, toneClass: 'bg-orange-50 text-orange-600 ring-orange-100', kindLabel: '简历' }
      : CATEGORY_VISUALS.resume;
  }
  if (key.includes('search_jobs') || key.includes('job_detail') || key.includes('search_external')) {
    return { icon: FileSearch, toneClass: 'bg-blue-50 text-blue-600 ring-blue-100', kindLabel: '岗位' };
  }
  if (key.includes('score_match') || key.includes('gap_analysis') || key.includes('match'))
    return CATEGORY_VISUALS.match;
  if (key.includes('answer')) return CATEGORY_VISUALS.answer;
  if (key.includes('plan')) return CATEGORY_VISUALS.plan;
  if (key.includes('intent') || key.includes('bootstrap') || key.includes('think') || key.includes('observe')) {
    if (key.includes('intent'))
      return { icon: Compass, toneClass: 'bg-violet-50 text-violet-600 ring-violet-100', kindLabel: '意图' };
    return CATEGORY_VISUALS.reasoning;
  }
  if (item.step.startsWith('agent.tool.')) return CATEGORY_VISUALS.tool;
  return { ...CATEGORY_VISUALS.tool, icon: GitBranch, kindLabel: '步骤' };
}

function resolveToolIcon(tool: string): LucideIcon {
  const name = tool.toLowerCase();
  if (name.includes('web_search')) return Globe;
  if (name.includes('fetch_') || name.includes('webpage')) return Link2;
  if (name.includes('search') || name.includes('query')) return Search;
  if (name.includes('job') || name.includes('match')) return BriefcaseBusiness;
  if (name.includes('resume')) return FilePenLine;
  if (name.includes('interview')) return MessagesSquare;
  if (name.includes('profile') || name.includes('portrait') || name.includes('memory')) return Database;
  if (name.includes('knowledge') || name.includes('read')) return BookOpen;
  if (name.includes('apply') || name.includes('commit')) return ShieldCheck;
  return Terminal;
}

function stepTitle(item: TraceStep): string {
  const label = STEP_LABELS[item.step];
  if (label) return label;
  const tool = item.toolCalls?.[0];
  if (tool && TOOL_LABELS[tool]) return TOOL_LABELS[tool];
  const tail = item.step.split('.').filter(Boolean).pop() ?? item.step;
  return tail.replace(/_/g, ' ');
}

export function getCompactMetaPills(
  metadata?: Record<string, unknown>,
): Array<{ key: string; text: string; mono?: boolean }> {
  if (!metadata) return [];
  const pills: Array<{ key: string; text: string; mono?: boolean }> = [];
  const query = typeof metadata.query === 'string' ? metadata.query.trim() : '';
  if (query) pills.push({ key: 'query', text: query, mono: true });
  if (typeof metadata.resultCount === 'number') {
    pills.push({ key: 'count', text: metadata.resultCount > 0 ? `${metadata.resultCount} 条结果` : '0 结果' });
  }
  if (typeof metadata.statusCode === 'number')
    pills.push({ key: 'http', text: `HTTP ${metadata.statusCode}`, mono: true });
  if (typeof metadata.contentLength === 'number') pills.push({ key: 'len', text: `${metadata.contentLength} 字` });
  if (typeof metadata.score === 'number') pills.push({ key: 'score', text: `${metadata.score} 分` });
  if (typeof metadata.coverage === 'number') {
    pills.push({ key: 'coverage', text: `覆盖 ${Math.round(metadata.coverage * 100)}%` });
  }
  if (typeof metadata.decisionSource === 'string' && metadata.decisionSource) {
    const source = metadata.decisionSource;
    pills.push({
      key: 'decision',
      text: source === 'llm' ? 'LLM' : source === 'fallback' ? '启发式' : source,
    });
  }
  const questionBank = metadata.questionBank;
  if (questionBank && typeof questionBank === 'object' && 'hitCount' in questionBank) {
    const hits = Number((questionBank as { hitCount?: unknown }).hitCount);
    if (Number.isFinite(hits)) pills.push({ key: 'bank', text: `题库命中 ${hits}` });
  }
  return pills.slice(0, 4);
}

export function formatLiveDuration(elapsedMs: number): string {
  if (!Number.isFinite(elapsedMs) || elapsedMs <= 0) return '0.0s';
  const seconds = elapsedMs / 1000;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const mins = Math.floor(seconds / 60);
  return `${mins}m ${Math.floor(seconds % 60)}s`;
}

function latestRunningStep(trace: TraceStep[]): TraceStep | undefined {
  for (let i = trace.length - 1; i >= 0; i -= 1) {
    if (trace[i].status === 'running') return trace[i];
  }
  return trace[trace.length - 1];
}

function useElapsedMs(isRunning: boolean, startedAt?: number): number {
  const fallbackStartRef = useRef(0);
  const [elapsedMs, setElapsedMs] = useState(0);

  useEffect(() => {
    if (!isRunning) {
      setElapsedMs(0);
      return undefined;
    }
    if (!startedAt) {
      fallbackStartRef.current = Date.now();
    }
    const tick = () => setElapsedMs(Date.now() - (startedAt || fallbackStartRef.current));
    tick();
    const intervalId = window.setInterval(tick, 100);
    return () => window.clearInterval(intervalId);
  }, [isRunning, startedAt]);

  return elapsedMs;
}

function StatusMiniIcon({ status }: { status: TraceStep['status'] }) {
  if (status === 'running') return <LoaderCircle className="size-2.5 animate-spin text-brand-600" />;
  if (status === 'warning' || status === 'fallback') return <AlertTriangle className="size-2.5 text-amber-600" />;
  if (status === 'completed') return <Check className="size-2.5 stroke-[3] text-emerald-600" />;
  return <span className="size-1 rounded-full bg-slate-300" />;
}

export type AgentTraceBlockProps = {
  trace: TraceStep[];
  isRunning?: boolean;
  durationMs?: number | null;
  startedAt?: number;
  outcome?: TraceOutcome;
  autoCollapse?: boolean;
};

export const AgentTraceBlock = memo(function AgentTraceBlock({
  trace,
  isRunning = false,
  durationMs,
  startedAt,
  outcome = 'completed',
  autoCollapse = true,
}: AgentTraceBlockProps) {
  const [open, setOpen] = useState(isRunning);
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const wasRunningRef = useRef(isRunning);
  const contentRef = useRef<HTMLDivElement>(null);
  const elapsedMs = useElapsedMs(isRunning, startedAt);

  useEffect(() => {
    if (isRunning) {
      wasRunningRef.current = true;
      setOpen(true);
      return undefined;
    }
    if (!wasRunningRef.current) {
      return undefined;
    }
    wasRunningRef.current = false;
    if (!autoCollapse) {
      setOpen(true);
      return undefined;
    }
    const timeoutId = window.setTimeout(() => setOpen(false), 380);
    return () => window.clearTimeout(timeoutId);
  }, [autoCollapse, isRunning]);

  const activeStep = useMemo(() => latestRunningStep(trace), [trace]);

  useEffect(() => {
    if (!open || !isRunning || !contentRef.current) return;
    const activeNode = contentRef.current.querySelector<HTMLElement>('[data-active-step="true"]');
    activeNode?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  }, [isRunning, open, trace.length]);

  const stats = useMemo(() => {
    let toolCalls = 0;
    let warnings = 0;
    for (const item of trace) {
      toolCalls += item.toolCalls?.length ?? 0;
      warnings += item.warnings?.length ?? 0;
    }
    return { toolCalls, warnings };
  }, [trace]);

  const headerTitle = isRunning
    ? 'Agent 正在执行'
    : outcome === 'stopped'
      ? `已停止生成 · 耗时 ${formatDuration(durationMs)}`
      : outcome === 'error'
        ? `执行中断 · 耗时 ${formatDuration(durationMs)}`
        : `处理耗时 ${formatDuration(durationMs)}`;

  const headerSubtitle = isRunning
    ? activeStep?.summary?.trim() || '正在理解上下文并规划执行步骤'
    : trace.length > 0
      ? `${trace.length} 个执行步骤${stats.toolCalls ? ` · ${stats.toolCalls} 次工具调用` : ''}，点击展开轨迹`
      : '本轮直接生成回复，点击展开详情';

  function toggleStep(key: string) {
    setExpandedSteps((current) => ({ ...current, [key]: !current[key] }));
  }

  async function copyStep(key: string, text: string) {
    try {
      await navigator.clipboard?.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => {
        setCopiedKey((current) => (current === key ? null : current));
      }, 1400);
    } catch {
      // Clipboard access may be unavailable in non-secure contexts.
    }
  }

  return (
    <Collapsible.Root
      open={open}
      onOpenChange={setOpen}
      data-running={isRunning ? 'true' : 'false'}
      className={cn(
        'relative w-full min-w-0 overflow-hidden rounded-xl border bg-white/95 text-left shadow-xs transition-[border-color,box-shadow,background-color] duration-300',
        isRunning
          ? 'agent-live-glow border-brand-200 bg-gradient-to-b from-brand-50/35 via-white to-white'
          : open
            ? 'border-slate-200 bg-white'
            : 'border-slate-200/80 bg-slate-50/70 hover:border-brand-200 hover:bg-brand-50/25',
      )}
    >
      {isRunning ? (
        <div className="h-0.5 w-full overflow-hidden bg-brand-100/60" aria-hidden="true">
          <div className="agent-progress-bar h-full w-1/3 rounded-full bg-gradient-to-r from-brand-300 via-amber-400 to-sky-400" />
        </div>
      ) : null}

      <Collapsible.Trigger className="group flex w-full min-w-0 items-center gap-3 px-3.5 py-2.5 text-left transition-colors duration-200 hover:bg-brand-50/25 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-brand-400/50">
        <span
          className={cn(
            'relative flex size-8 shrink-0 items-center justify-center rounded-lg ring-1 transition-colors duration-300',
            isRunning
              ? 'bg-brand-50 text-brand-600 ring-brand-200/80'
              : outcome === 'error'
                ? 'bg-rose-50 text-rose-600 ring-rose-100'
                : outcome === 'stopped'
                  ? 'bg-amber-50 text-amber-600 ring-amber-100'
                  : 'bg-emerald-50 text-emerald-600 ring-emerald-100',
          )}
        >
          {isRunning ? (
            <>
              <span
                className="absolute inset-0 animate-ping rounded-lg bg-brand-400/20"
                style={{ animationDuration: '2.2s' }}
                aria-hidden="true"
              />
              <Sparkles className="relative size-4 animate-pulse" />
            </>
          ) : outcome === 'completed' ? (
            <CheckCircle2 className="size-4" />
          ) : (
            <Clock3 className="size-4" />
          )}
        </span>

        <span className="min-w-0 flex-1">
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <span className={cn('text-xs font-semibold text-slate-900', isRunning && 'agent-shimmer-text')}>
              {headerTitle}
            </span>
            {stats.warnings > 0 ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 ring-1 ring-inset ring-amber-200/70">
                <AlertTriangle className="size-2.5" />
                {stats.warnings}
              </span>
            ) : null}
            {!isRunning && stats.toolCalls > 0 ? (
              <span className="inline-flex items-center gap-1 rounded-md bg-slate-100 px-1.5 py-0.5 font-mono text-[10px] text-slate-500">
                <Terminal className="size-2.5" />
                {stats.toolCalls}
              </span>
            ) : null}
          </span>
          <span className="mt-0.5 block truncate text-[11px] text-slate-500" title={headerSubtitle}>
            {headerSubtitle}
          </span>
        </span>

        <span className="flex shrink-0 items-center gap-2">
          {isRunning ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-white px-2 py-0.5 font-mono text-[11px] text-brand-700 tabular-nums ring-1 ring-brand-200/80 shadow-xs">
              <Clock3 className="size-3" />
              {formatLiveDuration(elapsedMs)}
            </span>
          ) : null}
          <ChevronDown
            className={cn(
              'size-4 text-slate-400 transition-transform duration-300 ease-out group-hover:text-slate-600',
              open && 'rotate-180',
            )}
          />
        </span>
      </Collapsible.Trigger>

      <Collapsible.Content className="collapsible-content overflow-hidden">
        <div className="border-t border-slate-100 bg-slate-50/45 px-3 pb-3 pt-2.5">
          <div className="mb-2 flex items-center justify-between gap-2 px-1 font-mono text-[10px] text-slate-400">
            <span className="inline-flex items-center gap-1.5">
              <Workflow className="size-3" />
              AGENT TRACE
            </span>
            <span className="tabular-nums">
              {trace.length} steps · {stats.toolCalls} tools
            </span>
          </div>

          {isRunning && trace.length === 0 ? (
            <div className="rounded-xl border border-dashed border-brand-200 bg-white/80 px-3 py-3">
              <div className="flex items-center gap-2.5 text-xs">
                <span className="flex size-7 items-center justify-center rounded-lg bg-brand-50 text-brand-600">
                  <LoaderCircle className="size-3.5 animate-spin" />
                </span>
                <span className="agent-shimmer-text font-medium">正在理解你的需求并准备工具…</span>
              </div>
              <div className="mt-3 space-y-2 pl-9" aria-hidden="true">
                <div className="h-2 w-3/5 animate-pulse rounded-full bg-slate-100" />
                <div className="h-2 w-2/5 animate-pulse rounded-full bg-slate-100 [animation-delay:150ms]" />
              </div>
            </div>
          ) : trace.length === 0 ? (
            <p className="rounded-xl bg-white/80 px-3 py-2.5 text-xs text-slate-500">
              本轮未调用工具，模型直接给出了回复。
            </p>
          ) : (
            <div ref={contentRef} className="max-h-[360px] min-w-0 overflow-y-auto overflow-x-hidden pr-1">
              <ol className="relative space-y-1">
                <span
                  className="agent-rail-line pointer-events-none absolute bottom-4 left-[19px] top-4 w-px origin-top bg-gradient-to-b from-brand-200 via-slate-200 to-slate-200/40"
                  aria-hidden="true"
                />
                {trace.map((item, index) => {
                  const visual = resolveStepVisual(item);
                  const Icon = visual.icon;
                  const rowKey = `${index}-${item.step}`;
                  const detailKey = `detail-${rowKey}`;
                  const expanded = Boolean(expandedSteps[detailKey]);
                  const tools = item.toolCalls ?? [];
                  const warnings = item.warnings ?? [];
                  const metaPills = getCompactMetaPills(item.metadata);
                  const isActive = isRunning && (item.status === 'running' || item === activeStep);
                  const summary = item.summary?.trim();

                  return (
                    <li
                      key={rowKey}
                      data-active-step={isActive ? 'true' : 'false'}
                      className="ja-step-item relative min-w-0 pl-11"
                      style={{ animationDelay: `${Math.min(index, 12) * 28}ms` }}
                    >
                      <span
                        className={cn(
                          'absolute left-1 top-2 flex size-7 items-center justify-center rounded-lg ring-1 transition-transform duration-300',
                          visual.toneClass,
                          isActive && 'scale-105 ring-brand-300 shadow-sm shadow-brand-200/60',
                        )}
                      >
                        <Icon className={cn('size-3.5', isActive && 'animate-pulse')} />
                        <span className="absolute -bottom-1 -right-1 flex size-4 items-center justify-center rounded-full bg-white ring-1 ring-slate-200/80 shadow-xs">
                          <StatusMiniIcon status={item.status} />
                        </span>
                      </span>

                      <div
                        className={cn(
                          'group min-w-0 rounded-xl border px-3 py-2 transition-[background-color,border-color,box-shadow] duration-300',
                          isActive
                            ? 'border-brand-200/90 bg-brand-50/55 shadow-xs shadow-brand-100/50'
                            : item.status === 'warning'
                              ? 'border-amber-200/60 bg-amber-50/35'
                              : 'border-transparent bg-white/75 hover:border-slate-200/80 hover:bg-white',
                        )}
                      >
                        <div className="flex min-w-0 items-start justify-between gap-2">
                          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
                            <span className="shrink-0 rounded bg-slate-100/90 px-1.5 py-0.5 text-[10px] font-medium text-slate-500">
                              {visual.kindLabel}
                            </span>
                            <span
                              className={cn(
                                'min-w-0 text-xs font-medium text-slate-800 [overflow-wrap:anywhere]',
                                isActive && 'agent-shimmer-text',
                              )}
                            >
                              {stepTitle(item)}
                            </span>
                            {item.status === 'pending' ? (
                              <span className="text-[10px] text-slate-400">等待中</span>
                            ) : item.status === 'fallback' ? (
                              <span className="text-[10px] text-amber-600">启发式</span>
                            ) : null}
                          </div>

                          <div className="flex shrink-0 items-center gap-0.5 opacity-70 transition-opacity duration-200 focus-within:opacity-100 group-hover:opacity-100">
                            <button
                              type="button"
                              onClick={() => void copyStep(rowKey, summary || stepTitle(item))}
                              className="rounded-md p-1 text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700"
                              aria-label={copiedKey === rowKey ? '已复制步骤摘要' : '复制步骤摘要'}
                              title="复制摘要"
                            >
                              {copiedKey === rowKey ? (
                                <Check className="size-3 text-emerald-600" />
                              ) : (
                                <Copy className="size-3" />
                              )}
                            </button>
                            <button
                              type="button"
                              onClick={() => toggleStep(detailKey)}
                              aria-expanded={expanded}
                              className="inline-flex items-center gap-0.5 rounded-md px-1 py-1 text-[10px] text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700"
                            >
                              <span>详情</span>
                              <ChevronRight
                                className={cn('size-3 transition-transform duration-200', expanded && 'rotate-90')}
                              />
                            </button>
                          </div>
                        </div>

                        {summary ? (
                          <p
                            className={cn(
                              'mt-1 text-xs leading-5 text-slate-600 [overflow-wrap:anywhere]',
                              !expanded && 'line-clamp-2',
                              isActive && 'text-brand-900/80',
                            )}
                          >
                            {summary}
                          </p>
                        ) : null}

                        {tools.length || metaPills.length ? (
                          <div className="mt-1.5 flex min-w-0 flex-wrap items-center gap-1.5">
                            {tools.map((tool) => {
                              const ToolIcon = resolveToolIcon(tool);
                              return (
                                <button
                                  key={tool}
                                  type="button"
                                  onClick={() => toggleStep(detailKey)}
                                  title={`查看工具调用：${tool}`}
                                  className="inline-flex max-w-full items-center gap-1 rounded-md border border-slate-200/80 bg-slate-50 px-1.5 py-0.5 text-[10px] text-slate-600 transition-all duration-200 hover:border-brand-200 hover:bg-brand-50 hover:text-brand-700"
                                >
                                  <ToolIcon className="size-2.5 shrink-0 text-brand-600" />
                                  <span className="truncate">{TOOL_LABELS[tool] ?? tool}</span>
                                </button>
                              );
                            })}
                            {metaPills.map((pill) => (
                              <span
                                key={pill.key}
                                className={cn(
                                  'inline-block max-w-44 truncate rounded-md bg-slate-100/75 px-1.5 py-0.5 text-[10px] text-slate-500',
                                  pill.mono && 'font-mono',
                                )}
                                title={pill.text}
                              >
                                {pill.key === 'query' ? `「${pill.text}」` : pill.text}
                              </span>
                            ))}
                          </div>
                        ) : null}

                        {warnings.length ? (
                          <div className="mt-1.5 flex items-start gap-1.5 rounded-lg bg-amber-50 px-2 py-1.5 text-[11px] leading-4 text-amber-800 [overflow-wrap:anywhere]">
                            <AlertTriangle className="mt-0.5 size-3 shrink-0 text-amber-500" />
                            <span>{warnings.join('；')}</span>
                          </div>
                        ) : null}

                        {expanded ? (
                          <div className="ja-detail-in mt-2 space-y-2 rounded-lg border border-slate-200/70 bg-slate-50/90 p-2.5 font-mono text-[10px] text-slate-500">
                            <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                              <span className="inline-flex items-center gap-1 text-slate-400">
                                <Terminal className="size-2.5" />
                                step
                              </span>
                              <span className="text-slate-700 [overflow-wrap:anywhere]">{item.step}</span>
                              <span className="ml-auto rounded bg-white px-1.5 py-0.5 text-slate-500 ring-1 ring-slate-200/70">
                                {item.status}
                              </span>
                            </div>
                            {tools.length ? (
                              <div className="flex flex-wrap gap-1">
                                {tools.map((tool) => (
                                  <span
                                    key={tool}
                                    className="rounded bg-white px-1.5 py-0.5 text-slate-600 ring-1 ring-slate-200/70"
                                  >
                                    {tool}()
                                  </span>
                                ))}
                              </div>
                            ) : null}
                            {item.metadata?.url && typeof item.metadata.url === 'string' ? (
                              <a
                                href={item.metadata.url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex max-w-full items-center gap-1 break-all font-sans text-amber-700 hover:underline"
                              >
                                <ExternalLink className="size-3 shrink-0" />
                                {item.metadata.url}
                              </a>
                            ) : null}
                            <TraceMetadata metadata={item.metadata} compact />
                          </div>
                        ) : null}
                      </div>
                    </li>
                  );
                })}
              </ol>
            </div>
          )}
        </div>
      </Collapsible.Content>
    </Collapsible.Root>
  );
});
