import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Clock, Keyboard, Loader2, MessageSquare, Minimize2, Send, Sparkles, StopCircle, User } from 'lucide-react';
import type { InterviewResponse } from '@/lib/types';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { VoiceInputButton } from '@/components/VoiceInputButton';
import { formatDurationMs, formatDurationText, pairTranscript, targetRoundsOf, interviewTypeLabelOf } from '../utils';

type InterviewRoomOverlayProps = {
  session: InterviewResponse;
  submitting: boolean;
  finishing: boolean;
  onSubmitAnswer: (text: string, durationMs: number, finishAfter: boolean) => Promise<boolean>;
  onEarlyExit: () => void;
  onMinimize: () => void;
  errorMessage?: string | null;
};

const FINISH_LINES = ['正在汇总你的作答与用时数据', '正在逐题分析得分与可补充点', '正在生成薄弱点与下一步建议'];

function secondsClock(totalSeconds: number): string {
  const s = Math.max(0, totalSeconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(sec)}` : `${pad(m)}:${pad(sec)}`;
}

export function InterviewRoomOverlay({
  session,
  submitting,
  finishing,
  onSubmitAnswer,
  onEarlyExit,
  onMinimize,
  errorMessage,
}: InterviewRoomOverlayProps) {
  const [answer, setAnswer] = useState('');
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [confirmExit, setConfirmExit] = useState(false);
  const [pendingAnswer, setPendingAnswer] = useState<{ text: string; durationMs: number } | null>(null);
  const [finishLineIdx, setFinishLineIdx] = useState(0);

  const [startedAt] = useState(() => Date.now());
  const [questionStartedAt, setQuestionStartedAt] = useState(() => Date.now());
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const pairs = useMemo(() => pairTranscript(session.turns), [session.turns]);
  const answeredCount = pairs.length;
  const targetRounds = targetRoundsOf(session);
  const currentNo = Math.min(targetRounds, answeredCount + 1);
  const isLastQuestion = currentNo >= targetRounds;
  const currentQuestion = (session.nextQuestion || '').trim() || '请听下一题。';
  const questionKey = `${session.sessionId}:${answeredCount}:${currentQuestion}`;

  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    setQuestionStartedAt(Date.now());
    setNowMs(Date.now());
    setAnswer('');
    setPendingAnswer(null);
    bottomRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' });
    const timer = window.setTimeout(() => textareaRef.current?.focus(), 80);
    return () => window.clearTimeout(timer);
  }, [questionKey]);

  useEffect(() => {
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, []);

  useEffect(() => {
    if (!finishing) return;
    const timer = window.setInterval(() => setFinishLineIdx((v) => (v + 1) % FINISH_LINES.length), 1200);
    return () => window.clearInterval(timer);
  }, [finishing]);

  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (confirmExit) setConfirmExit(false);
        else onMinimize();
      }
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [confirmExit, onMinimize]);

  async function submit(finishAfter: boolean) {
    const text = answer.trim();
    if (!text || submitting || finishing || pendingAnswer) return;
    const durationMs = Math.max(500, Date.now() - questionStartedAt);
    setPendingAnswer({ text, durationMs });
    const ok = await onSubmitAnswer(text, durationMs, finishAfter || isLastQuestion);
    if (ok) setAnswer('');
    setPendingAnswer(null);
  }

  const overallSeconds = Math.floor((nowMs - startedAt) / 1000);
  const questionSeconds = Math.floor((nowMs - questionStartedAt) / 1000);
  const progressPct = Math.max(4, Math.min(100, Math.round((answeredCount / targetRounds) * 100)));
  const typeLabel = interviewTypeLabelOf(session);

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label="模拟面试间"
      className="fixed inset-0 z-50 flex flex-col bg-[var(--paper-well)] text-[var(--ink)]"
    >
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top_right,rgba(251,191,36,0.12),transparent_45%),radial-gradient(ellipse_at_bottom_left,rgba(251,191,36,0.06),transparent_40%)]" />

      <header className="relative z-10 border-b border-slate-200/70 bg-white/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="grid size-9 place-items-center rounded-xl bg-amber-500 text-slate-950 shadow-sm">
              <MessageSquare className="size-4.5" />
            </span>
            <div>
              <p className="text-sm font-semibold text-slate-950">模拟面试间</p>
              <p className="text-xs text-slate-500">
                {session.title || '模拟面试'} · {typeLabel}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 sm:gap-3">
            <div className="flex items-center gap-2 rounded-xl border border-slate-200/80 bg-white px-3 py-1.5 text-xs font-medium text-slate-700">
              <span className="size-1.5 animate-pulse rounded-full bg-emerald-500" />
              <Clock className="size-3.5 text-slate-400" />
              <span className="font-semibold tabular-nums text-slate-900">{secondsClock(overallSeconds)}</span>
              <span className="hidden text-[11px] font-normal text-slate-400 sm:inline">总时长</span>
            </div>

            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={onMinimize}
              title="暂时收起面试间，可在历史记录中继续"
            >
              <Minimize2 className="size-4" />
              收起
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={() => setConfirmExit(true)}>
              <StopCircle className="size-4 text-rose-500" />
              结束面试
            </Button>
          </div>
        </div>
        <div className="h-1 w-full bg-slate-100">
          <div
            className="h-full bg-gradient-to-r from-amber-400 to-amber-500 transition-all duration-500"
            style={{ width: `${progressPct}%` }}
          />
        </div>
      </header>

      <main className="relative z-10 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-3xl px-4 pb-8 pt-6 sm:px-6">
          <div className="mb-6 flex items-center justify-between text-xs font-medium text-slate-500">
            <span>
              进度：
              <strong className="font-semibold text-slate-800">
                第 {currentNo} / {targetRounds} 题
              </strong>
            </span>
            <span>已完成 {answeredCount} 题 · 过程中不显示评分</span>
          </div>

          {pairs.length || pendingAnswer ? (
            <div className="mb-6 space-y-4 border-l-2 border-amber-200/60 pl-4 sm:pl-6">
              {pairs.map((pair, idx) => (
                <div key={idx} className="space-y-2.5 rounded-2xl bg-white/60 p-4 ring-1 ring-slate-200/50">
                  <div className="flex items-start gap-2.5 text-sm text-slate-600">
                    <MessageSquare className="mt-0.5 size-4 shrink-0 text-amber-500" />
                    <p className="leading-6">{pair.question}</p>
                  </div>
                  <div className="flex items-start gap-2.5 pl-6 text-sm text-slate-800">
                    <User className="mt-0.5 size-4 shrink-0 text-slate-400" />
                    <div className="min-w-0 flex-1">
                      <p className="whitespace-pre-wrap break-words leading-6">{pair.answer}</p>
                      {pair.durationMs != null ? (
                        <p className="mt-1.5 text-[11px] text-slate-400">用时 {formatDurationText(pair.durationMs)}</p>
                      ) : null}
                    </div>
                  </div>
                </div>
              ))}
              {pendingAnswer ? (
                <div className="space-y-2.5 rounded-2xl bg-white/80 p-4 ring-1 ring-amber-200/50">
                  <div className="flex items-start gap-2.5 text-sm text-slate-500">
                    <MessageSquare className="mt-0.5 size-4 shrink-0 text-amber-400" />
                    <p className="leading-6">{currentQuestion}</p>
                  </div>
                  <div className="flex items-start gap-2.5 pl-6 text-sm text-slate-800">
                    <User className="mt-0.5 size-4 shrink-0 text-slate-400" />
                    <p className="whitespace-pre-wrap break-words leading-6">{pendingAnswer.text}</p>
                  </div>
                </div>
              ) : null}
            </div>
          ) : null}

          <section
            className={
              pendingAnswer
                ? 'rounded-[28px] border border-amber-200/40 bg-white/80 p-8 shadow-sm'
                : 'rounded-[28px] border border-amber-200/60 bg-white p-6 shadow-[0_24px_60px_-30px_rgba(180,83,9,0.25)] sm:p-8'
            }
          >
            <div className="mb-5 flex items-center justify-between gap-3">
              <span className="inline-flex items-center gap-2 rounded-full bg-amber-50 px-3 py-1 text-xs font-semibold text-amber-800">
                <span className="size-1.5 rounded-full bg-amber-500" />
                {pendingAnswer ? '面试官思考中' : `面试官提问 · 第 ${currentNo} 题`}
              </span>
              <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-600 tabular-nums">
                本题 {formatDurationMs(questionSeconds * 1000)}
              </span>
            </div>
            {pendingAnswer ? (
              <div className="flex items-center gap-3 py-2 text-base font-medium text-slate-500">
                <Loader2 className="size-5 animate-spin text-amber-500" />
                <span>面试官正在思考下一问…</span>
                <span className="flex gap-1">
                  <span className="size-1.5 animate-bounce rounded-full bg-amber-400 [animation-delay:0ms]" />
                  <span className="size-1.5 animate-bounce rounded-full bg-amber-400 [animation-delay:150ms]" />
                  <span className="size-1.5 animate-bounce rounded-full bg-amber-400 [animation-delay:300ms]" />
                </span>
              </div>
            ) : (
              <p className="text-lg font-medium leading-8 text-slate-950 sm:text-[21px] sm:leading-9">
                {currentQuestion}
              </p>
            )}
          </section>
          <div ref={bottomRef} />
        </div>
      </main>

      <footer className="relative z-10 border-t border-slate-200/70 bg-white/90 px-4 py-4 backdrop-blur-md sm:px-6">
        <div className="mx-auto max-w-3xl">
          <div className="mb-2.5 flex items-center justify-between gap-2">
            <label htmlFor="interview-room-answer" className="text-xs font-semibold text-slate-700">
              你的回答
            </label>
            <span className="hidden items-center gap-1 text-[11px] text-slate-400 sm:inline-flex">
              <Keyboard className="size-3" />
              Ctrl / ⌘ + Enter 提交
            </span>
          </div>
          {errorMessage ? (
            <p className="mb-2.5 rounded-xl bg-rose-50 px-3 py-2 text-xs text-rose-700">{errorMessage}</p>
          ) : null}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
            <Textarea
              id="interview-room-answer"
              ref={textareaRef}
              rows={3}
              value={answer}
              disabled={submitting || finishing}
              onChange={(e) => setAnswer(e.target.value)}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                  e.preventDefault();
                  void submit(false);
                }
              }}
              placeholder="像真实面试一样自然表达，建议结合具体场景、你的行动与量化结果…"
              className="min-h-[92px] flex-1 resize-none rounded-2xl border-slate-200 bg-slate-50/60 px-4 py-3 text-[15px] leading-6 focus:bg-white"
            />
            <div className="flex items-center justify-between gap-2 sm:flex-col sm:items-stretch sm:justify-end">
              <VoiceInputButton
                onTranscription={(text) => setAnswer((prev) => prev + text)}
                disabled={submitting || finishing}
              />
              <Button
                type="button"
                size="lg"
                onClick={() => void submit(false)}
                disabled={!answer.trim() || submitting || finishing}
                className="min-w-[132px] rounded-xl bg-slate-950 font-semibold text-white hover:bg-slate-800"
              >
                {submitting && !isLastQuestion ? (
                  <Loader2 className="size-4 animate-spin" />
                ) : (
                  <Send className="size-4" />
                )}
                {isLastQuestion ? '提交并生成报告' : '提交并下一题'}
              </Button>
            </div>
          </div>
          <div className="mt-2.5 flex items-center justify-between text-xs text-slate-400">
            <span>{isLastQuestion ? '提交本题后进入面试报告生成' : '提交后立即进入下一题，评分将在后台静默完成'}</span>
            {!isLastQuestion ? (
              <button
                type="button"
                disabled={!answer.trim() || submitting || finishing}
                onClick={() => void submit(true)}
                className="font-medium text-slate-500 underline-offset-4 transition hover:text-slate-800 hover:underline disabled:opacity-40"
              >
                提交并结束
              </button>
            ) : null}
          </div>
        </div>
      </footer>

      {confirmExit ? (
        <div className="absolute inset-0 z-20 flex items-center justify-center bg-slate-950/30 px-4 backdrop-blur-[2px]">
          <div className="w-full max-w-sm rounded-3xl border border-slate-200 bg-white p-6 shadow-2xl">
            <h3 className="text-base font-semibold text-slate-950">结束本场面试并生成报告？</h3>
            <p className="mt-2 text-sm leading-6 text-slate-500">
              已完成的 {answeredCount} 道题会统一评分并生成复盘图表。当前输入框未提交的内容不会计入。
            </p>
            <div className="mt-6 flex justify-end gap-2">
              <Button type="button" variant="outline" size="sm" onClick={() => setConfirmExit(false)}>
                继续作答
              </Button>
              <Button
                type="button"
                size="sm"
                className="bg-slate-950 text-white hover:bg-slate-800"
                onClick={() => {
                  setConfirmExit(false);
                  onEarlyExit();
                }}
              >
                结束并生成报告
              </Button>
            </div>
          </div>
        </div>
      ) : null}

      {finishing ? (
        <div className="absolute inset-0 z-30 flex flex-col items-center justify-center bg-[#f6f5f0]/95 px-6 backdrop-blur-md">
          <div className="relative mb-8 grid size-20 place-items-center">
            <span className="absolute inset-0 animate-ping rounded-full bg-amber-400/20" />
            <span className="relative grid size-16 place-items-center rounded-2xl bg-amber-500 text-slate-950 shadow-lg shadow-amber-500/20">
              <Sparkles className="size-7" />
            </span>
          </div>
          <h3 className="text-xl font-semibold tracking-tight text-slate-950">正在为你生成面试复盘报告</h3>
          <p className="mt-2 text-sm text-slate-500">评分与图表即将就绪，请稍候…</p>
          <p className="mt-6 rounded-full bg-white px-4 py-2 text-xs font-medium text-amber-800 shadow-sm ring-1 ring-amber-200/70">
            {FINISH_LINES[finishLineIdx]}
          </p>
        </div>
      ) : null}
    </div>,
    document.body,
  );
}
