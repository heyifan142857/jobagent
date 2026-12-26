import { ResumeQualityNotes } from '@/features/resume/components/ResumeQualityNotes';
import { PdfExportButton } from '@/features/resume/components/PdfExportButton';
import type { PdfOptions } from '@/lib/api';
import { ResumeQuestions } from './ResumeQuestions';
import { exportResume, generateResumeStream } from '@/lib/api';
import type { MessageMeta } from '@/lib/chatContext';
import {
  type ChatAction,
  type MatchItem,
  type ResumeResponse,
  type ResumeClarification,
  type TraceStep,
} from '@/lib/types';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { MATCH_LIST_PAGE_SIZE, MatchListPageBar, sliceMatchPage } from '@/components/MatchListPageBar';
import { jobBasicsPreviewLines } from '@/lib/jobTreatment';
import { MatchTreatmentDetailTrigger } from '@/components/MatchTreatmentDetail';
import {
  FLOW_LABELS,
  SPECIALIST_LABELS,
  actionButtonLabel,
  buildInterviewConfigFromMatch,
} from '@/features/chat/utils';
import type { InterviewFlowExtra } from '@/features/chat/utils';
import { AssistantMarkdown } from '@/features/chat/components/AssistantMarkdown';
import { AgentTraceBlock } from '@/features/chat/components/AgentTraceBlock';

import { useEffect, useMemo, useState, memo } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ArrowRight,
  Bot,
  Check,
  Download,
  FileText,
  Loader2,
  MessageSquare,
  Sparkles,
  Target,
  User,
} from 'lucide-react';

function MatchResultsBubbleSection({
  matches,
  msg,
  onNavigate,
}: {
  matches: MatchItem[];
  msg: MessageMeta;
  onNavigate: (actionType: string, meta?: MessageMeta, flowExtra?: InterviewFlowExtra) => void;
}) {
  const [page, setPage] = useState(1);
  useEffect(() => {
    setPage(1);
  }, [matches]);
  const pageItems = useMemo(() => sliceMatchPage(matches, page, MATCH_LIST_PAGE_SIZE), [matches, page]);

  return (
    <div className="mt-3 space-y-1.5">
      <MatchListPageBar
        page={page}
        totalItems={matches.length}
        pageSize={MATCH_LIST_PAGE_SIZE}
        onPageChange={setPage}
      />
      {pageItems.map((item) => {
        const basics = jobBasicsPreviewLines(item);
        return (
          <div key={item.job.id} className="rounded-xl border border-slate-100 bg-slate-50 px-3 py-2 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="font-medium text-slate-900">{item.job.title}</span>
              <Badge variant="success">{item.score}分</Badge>
            </div>
            {[item.job.company, item.job.city].filter(Boolean).length > 0 ? (
              <p className="mt-0.5 text-[11px] text-slate-500">
                {[item.job.company, item.job.city].filter(Boolean).join(' · ')}
              </p>
            ) : null}
            <p className="mt-1 text-slate-500 line-clamp-1">{item.summary}</p>
            {basics.length > 0 ? (
              <div className="mt-1 space-y-0.5 text-[11px] leading-snug text-slate-600">
                {basics.slice(0, 2).map((line, idx) => (
                  <p key={idx} className="line-clamp-1">
                    {line}
                  </p>
                ))}
              </div>
            ) : null}
            <MatchTreatmentDetailTrigger item={item} variant="compact" />
            <Button
              size="sm"
              variant="outline"
              className="mt-2 gap-1.5 text-xs"
              onClick={() =>
                onNavigate('start_interview', msg, {
                  targetJobId: item.job.id,
                  targetRole: item.job.title,
                  matchedJob: {
                    id: item.job.id,
                    title: item.job.title,
                    company: item.job.company,
                    city: item.job.city,
                  },
                  interviewConfig: buildInterviewConfigFromMatch(item),
                })
              }
            >
              <Sparkles className="size-3" />
              用此岗位创建面试
            </Button>
          </div>
        );
      })}
      <div className="flex flex-wrap gap-2 pt-1">
        <Button size="sm" variant="outline" className="gap-1.5 text-xs" onClick={() => onNavigate('match_jobs', msg)}>
          <Target className="size-3" />
          查看匹配详情
        </Button>
        {matches[0] ? (
          <Button
            size="sm"
            variant="accent"
            className="gap-1.5 text-xs"
            onClick={() =>
              onNavigate('start_interview', msg, {
                targetJobId: matches[0].job.id,
                targetRole: matches[0].job.title,
                matchedJob: {
                  id: matches[0].job.id,
                  title: matches[0].job.title,
                  company: matches[0].job.company,
                  city: matches[0].job.city,
                },
                interviewConfig: buildInterviewConfigFromMatch(matches[0]),
              })
            }
          >
            <Sparkles className="size-3" />用 Top1 岗位创建面试
          </Button>
        ) : null}
      </div>
    </div>
  );
}

function ResumeBubbleSection({
  msg,
  messageIndex,
  sessionId,
  resumeText,
  profile,
  onNavigate,
  onPrefillInput,
  onMessageUpdate,
  onStreamTrace,
}: {
  msg: MessageMeta;
  messageIndex: number;
  sessionId: number | null;
  resumeText: string | null;
  profile: { targetRole: string; skills: string[]; name: string };
  onNavigate: (actionType: string, meta?: MessageMeta) => void;
  onPrefillInput?: (text: string) => void;
  onMessageUpdate: (index: number, updater: (msg: MessageMeta) => MessageMeta) => void;
  onStreamTrace: (steps: TraceStep[], messageIndex: number) => void;
}) {
  const resumeData = msg.resumeData!;
  const variant =
    resumeData.optimizedResume ?? resumeData.reviewPreviewResume ?? resumeData.targetedResume ?? resumeData.baseResume;
  const modifications = resumeData.modifications ?? [];
  const [expanded, setExpanded] = useState(false);
  const [showChanges, setShowChanges] = useState(false);
  const [exporting, setExporting] = useState<string | null>(null);
  const [finalizing, setFinalizing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleExport(format: 'DOCX' | 'PDF', options?: PdfOptions) {
    if (!variant) return;
    setExporting(format);
    setError(null);
    try {
      const { blob, fileName } = await exportResume({
        title: variant.title,
        markdown: variant.markdown,
        format,
        ...options,
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = fileName;
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (error) {
      setError(error instanceof Error ? error.message : '导出失败，请稍后重试。');
    } finally {
      setExporting(null);
    }
  }

  async function handleAutoFinalizeLegacy() {
    const reviewSessionId = resumeData.reviewSessionId;
    if (!reviewSessionId || finalizing) return;
    setFinalizing(true);
    setError(null);
    try {
      let response: ResumeResponse = resumeData;
      let currentSessionId = reviewSessionId;
      for (let attempt = 0; attempt < 3 && response.status === 'needs_review'; attempt += 1) {
        const decisions = (response.reviewItems ?? []).map((item) => ({
          itemId: item.id,
          decision:
            item.status === 'needs_evidence' || item.reviewType === 'fact_check'
              ? ('reject' as const)
              : ('accept' as const),
        }));
        response = await generateResumeStream(
          {
            candidate: {
              name: profile.name || '同学',
              targetRole: profile.targetRole || '',
              skills: profile.skills,
              projects: [],
              summary: resumeText ? resumeText.slice(0, 4000) : undefined,
            },
            resumeText: resumeText ?? '',
            phase: 'finalize',
            reviewSessionId: currentSessionId,
            reviewDecisions: decisions,
            conversationSessionId: sessionId ?? undefined,
          },
          { onTraceStep: (step) => onStreamTrace([step], messageIndex) },
        );
        if (response.reviewSessionId) currentSessionId = response.reviewSessionId;
      }
      if (response.status === 'completed') {
        onMessageUpdate(messageIndex, (current) => ({ ...current, resumeData: response }));
      } else {
        setError('还有少数表述需要补充事实依据，可以直接在对话里告诉我怎么处理。');
      }
    } catch {
      setError('自动整理失败，请稍后重试。');
    } finally {
      setFinalizing(false);
    }
  }

  if (!variant) return null;

  if (resumeData.status === 'needs_review') {
    return (
      <div className="mt-3 rounded-2xl border border-slate-200 bg-white/90 p-4 text-xs dark:border-slate-800 dark:bg-slate-900">
        <div className="flex items-center justify-between gap-2">
          <p className="text-sm font-semibold text-slate-900 dark:text-white">{variant.title}</p>
          <span className="rounded-full bg-brand-50 px-2 py-0.5 text-brand-700 dark:bg-brand-500/15 dark:text-brand-300">
            草稿
          </span>
        </div>
        <p className="mt-1.5 leading-5 text-slate-500 dark:text-slate-400">
          系统会自动保留有依据的表达、回退无证据内容，不需要你逐条点击确认。
        </p>
        <div className="chat-markdown mt-3 max-h-48 overflow-y-auto rounded-xl bg-slate-50 p-3 text-xs leading-6 dark:bg-slate-950/60">
          <Markdown remarkPlugins={[remarkGfm]}>{variant.markdown}</Markdown>
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          <Button size="sm" variant="accent" disabled={finalizing} onClick={() => void handleAutoFinalizeLegacy()}>
            {finalizing ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
            {finalizing ? '正在整理…' : '自动整理为终稿'}
          </Button>
          <Button size="sm" variant="outline" onClick={() => onPrefillInput?.('基于当前简历草稿修改：')}>
            <MessageSquare className="size-3.5" />
            继续对话修改
          </Button>
          <Button size="sm" variant="outline" onClick={() => onNavigate('generate_resume', msg)}>
            完整简历
          </Button>
        </div>
        {error ? <p className="mt-2 text-rose-600">{error}</p> : null}
      </div>
    );
  }

  return (
    <div className="mt-3 rounded-2xl border border-slate-200 bg-white/95 p-4 text-xs shadow-xs dark:border-slate-800 dark:bg-slate-900">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="flex size-6 items-center justify-center rounded-full bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
            <Check className="size-3.5" />
          </span>
          <p className="min-w-0 break-words text-sm font-semibold text-slate-900 dark:text-white">{variant.title}</p>
        </div>
        {resumeData.gapAnalysis?.score != null && (
          <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
            岗位匹配 {resumeData.gapAnalysis.score}%
          </span>
        )}
      </div>

      <div
        className={cn(
          'chat-markdown mt-3 rounded-xl bg-slate-50 p-3 text-xs leading-6 dark:bg-slate-950/60',
          !expanded && 'max-h-56 overflow-y-auto',
        )}
      >
        <Markdown remarkPlugins={[remarkGfm]}>{variant.markdown}</Markdown>
      </div>
      {variant.markdown.length > 500 && (
        <button
          type="button"
          className="mt-1.5 text-xs text-brand-700 hover:underline dark:text-brand-300"
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? '收起预览' : '展开全文'}
        </button>
      )}

      <ResumeQualityNotes result={resumeData} />
      {showChanges && modifications.length > 0 && (
        <div className="ja-detail-in mt-3 space-y-2 border-t border-slate-100 pt-3 dark:border-slate-800">
          {modifications.slice(0, 8).map((item, index) => (
            <div
              key={`${item.original}-${index}`}
              className="rounded-lg bg-slate-50 p-2.5 leading-5 dark:bg-slate-800/60"
            >
              {item.original && item.original !== item.optimized ? (
                <p className="break-words text-slate-400 line-through">{item.original}</p>
              ) : null}
              <p className="mt-1 break-words font-medium text-slate-800 dark:text-slate-100">{item.optimized}</p>
              {item.reason ? <p className="mt-1 text-slate-500 dark:text-slate-400">{item.reason}</p> : null}
            </div>
          ))}
        </div>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="accent" onClick={() => onPrefillInput?.('基于当前简历修改：')}>
          <MessageSquare className="size-3.5" />
          继续对话修改
        </Button>
        {modifications.length > 0 && (
          <Button size="sm" variant="outline" onClick={() => setShowChanges((value) => !value)}>
            修改对照 ({Math.min(modifications.length, 99)})
          </Button>
        )}
        <Button size="sm" variant="outline" disabled={exporting !== null} onClick={() => void handleExport('DOCX')}>
          <Download className="size-3.5" />
          {exporting === 'DOCX' ? '导出中…' : 'DOCX'}
        </Button>
        <PdfExportButton
          disabled={exporting !== null}
          busy={exporting === 'PDF'}
          onExport={(options) => void handleExport('PDF', options)}
        />
        <Button size="sm" variant="ghost" onClick={() => onNavigate('generate_resume', msg)}>
          <FileText className="size-3.5" />
          完整简历
        </Button>
      </div>
      {error ? <p className="mt-2 text-rose-600">{error}</p> : null}
    </div>
  );
}

export const MessageBubble = memo(function MessageBubble({
  msg,
  messageIndex,
  loading,
  sessionId,
  resumeText,
  profile,
  onAction,
  onNavigate,
  onPrefillInput,
  onMessageUpdate,
  onStreamTrace,
  autoCollapseTrace = true,
  onResumeAnswers,
}: {
  msg: MessageMeta;
  messageIndex: number;
  loading: boolean;
  sessionId: number | null;
  resumeText: string | null;
  profile: { targetRole: string; skills: string[]; name: string };
  onAction: (action: ChatAction, meta?: MessageMeta) => void;
  onNavigate: (actionType: string, meta?: MessageMeta, flowExtra?: InterviewFlowExtra) => void;
  onPrefillInput?: (text: string) => void;
  onMessageUpdate: (index: number, updater: (msg: MessageMeta) => MessageMeta) => void;
  onStreamTrace: (steps: TraceStep[], messageIndex: number) => void;
  autoCollapseTrace?: boolean;
  onResumeAnswers?: (answers: ResumeClarification[]) => Promise<void>;
}) {
  const [resumeError, setResumeError] = useState<string | null>(null);
  const traceSteps = msg.trace ?? [];
  const showTrace =
    msg.role === 'assistant' &&
    (Boolean(msg.streaming) ||
      traceSteps.length > 0 ||
      (msg.traceDurationMs !== undefined && msg.traceDurationMs !== null));
  const hasRichSections = Boolean(
    msg.actions?.length || (msg.matchData && msg.matchData.matches.length) || msg.resumeData || msg.activeSpecialist,
  );
  const showBubble =
    msg.role === 'user' || Boolean(msg.content) || (!msg.streaming && hasRichSections) || (!showTrace && msg.streaming);

  const bubbleContent = (
    <>
      {msg.role === 'assistant' ? (
        msg.content ? (
          <AssistantMarkdown content={msg.content} sources={msg.sources} streaming={Boolean(msg.streaming)} />
        ) : null
      ) : (
        <p className="whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{msg.content}</p>
      )}

      {msg.role === 'assistant' && msg.activeSpecialist ? (
        <Badge variant="secondary" className="mt-2 text-[10px] font-normal text-slate-600">
          {SPECIALIST_LABELS[msg.activeSpecialist] ?? msg.activeSpecialist}
        </Badge>
      ) : null}

      {msg.actions &&
        msg.actions.filter((action) => !(action.actionType === 'generate_resume' && msg.resumeData)).length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {msg.actions
              .filter((action) => !(action.actionType === 'generate_resume' && msg.resumeData))
              .map((action) => {
                const flow = FLOW_LABELS[action.actionType];
                return (
                  <Button
                    key={action.actionType + action.description}
                    variant="outline"
                    size="sm"
                    className="gap-1.5 rounded-full border-slate-300 text-xs transition-all hover:-translate-y-0.5"
                    onClick={() => onAction(action, msg)}
                    disabled={loading}
                  >
                    {flow ? <flow.icon className="size-3" /> : <ArrowRight className="size-3" />}
                    {actionButtonLabel(action)}
                  </Button>
                );
              })}
          </div>
        )}

      {msg.matchData && msg.matchData.matches.length > 0 ? (
        <MatchResultsBubbleSection matches={msg.matchData.matches} msg={msg} onNavigate={onNavigate} />
      ) : null}

      {msg.resumeData?.status === 'needs_input' ? (
        onResumeAnswers ? (
          <ResumeQuestions
            key={sessionId}
            questions={msg.resumeData.needsUserInput ?? []}
            busy={loading}
            error={resumeError}
            onSubmit={async (answers) => {
              setResumeError(null);
              try {
                await onResumeAnswers(answers);
              } catch (cause) {
                setResumeError(cause instanceof Error ? cause.message : '改写失败，请重试。');
              }
            }}
          />
        ) : (
          <p className="mt-2 text-xs text-slate-500">请在最新的简历消息中继续修改。</p>
        )
      ) : msg.resumeData ? (
        <ResumeBubbleSection
          msg={msg}
          messageIndex={messageIndex}
          sessionId={sessionId}
          resumeText={resumeText}
          profile={profile}
          onNavigate={onNavigate}
          onPrefillInput={onPrefillInput}
          onMessageUpdate={onMessageUpdate}
          onStreamTrace={onStreamTrace}
        />
      ) : null}
    </>
  );

  if (msg.role === 'user') {
    return (
      <div className="ja-bubble-user flex min-w-0 justify-end gap-3">
        <div className="min-w-0 max-w-[80%] overflow-hidden rounded-[4px] border border-[#dcc694] bg-[#f6e8c8] px-4 py-3 text-sm leading-6 text-[#2c261d] shadow-[2px_2px_0_rgba(92,64,34,0.1)] dark:border-[#594a2c] dark:bg-[#382e1d] dark:text-[#f4ecd9]">
          {bubbleContent}
        </div>
        <span className="flex size-8 shrink-0 items-center justify-center rounded-[3px] border border-[var(--paper-border)] bg-[var(--paper-subtle)] text-[var(--ink-soft)]">
          <User className="size-4" />
        </span>
      </div>
    );
  }

  return (
    <div className="ja-bubble-assistant flex min-w-0 items-start gap-3">
      <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-[3px] border border-[var(--paper-border-strong)] bg-[var(--paper-bg)] text-brand-700 dark:text-brand-300">
        <Bot className="size-4" />
      </span>
      <div className="flex min-w-0 max-w-[calc(100%-2.75rem)] flex-1 flex-col items-stretch gap-2">
        {showTrace ? (
          <AgentTraceBlock
            trace={traceSteps}
            isRunning={Boolean(msg.streaming)}
            durationMs={msg.traceDurationMs}
            startedAt={msg.traceStartedAt}
            outcome={msg.traceOutcome}
            autoCollapse={autoCollapseTrace}
          />
        ) : null}
        {msg.streaming && !msg.content ? <span className="sr-only" aria-label="正在生成回复" /> : null}
        {showBubble ? (
          <div className="min-w-0 max-w-full overflow-hidden rounded-[4px] border border-[var(--paper-border)] bg-[var(--paper-bg)] px-4 py-3 text-sm leading-6 text-[var(--ink)] shadow-[2px_2px_0_var(--paper-border)]">
            {bubbleContent}
          </div>
        ) : null}
      </div>
    </div>
  );
});
