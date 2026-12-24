import { exportResume, generateResumeStream, rewriteReviewItem } from '@/lib/api';
import type { MessageMeta } from '@/lib/chatContext';
import {
  type ChatAction,
  type MatchItem,
  type ResumeReviewDecision,
  type ResumeReviewItem,
  type ResumeResponse,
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
import type { ChatResumeReviewMeta, InterviewFlowExtra } from '@/features/chat/utils';
import { AssistantMarkdown } from '@/features/chat/components/AssistantMarkdown';
import { AgentTraceBlock } from '@/features/chat/components/AgentTraceBlock';

import { reviewEditorReducer, withLocalKeys } from '@/features/chat/reviewEditor';

import { useEffect, useMemo, useState, memo, useReducer } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  ArrowRight,
  Bot,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  FileText,
  Loader2,
  MessageSquare,
  RefreshCw,
  Sparkles,
  Target,
  ThumbsDown,
  User,
  X,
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

function ResumeReviewBubbleSection({
  msg,
  messageIndex,
  sessionId,
  resumeText,
  profile,
  onNavigate,
  onMessageUpdate,
  onStreamTrace,
}: {
  msg: MessageMeta;
  messageIndex: number;
  sessionId: number | null;
  resumeText: string | null;
  profile: { targetRole: string; skills: string[]; name: string };
  onNavigate: (actionType: string, meta?: MessageMeta) => void;
  onMessageUpdate: (index: number, updater: (msg: MessageMeta) => MessageMeta) => void;
  onStreamTrace: (steps: TraceStep[], messageIndex: number) => void;
}) {
  const resumeData = msg.resumeData;
  const reviewItems: ResumeReviewItem[] = useMemo(() => resumeData?.reviewItems ?? [], [resumeData?.reviewItems]);
  const reviewSessionId = resumeData?.reviewSessionId ?? null;

  // ── Augment items with guaranteed-unique local keys ──
  // ── Review state (managed by reducer to avoid cascading renders) ──
  const [editorState, dispatchEditor] = useReducer(reviewEditorReducer, reviewItems, (initial) => ({
    decisions: {},
    supplementTexts: {},
    showSupplementInput: null,
    items: withLocalKeys(initial),
  }));
  const { decisions, supplementTexts, showSupplementInput, items: localItems } = editorState;

  const [rewritingItemId, setRewritingItemId] = useState<string | null>(null);
  const [finalizing, setFinalizing] = useState(false);
  const [finalizedResume, setFinalizedResume] = useState<ResumeResponse | null>(null);
  const [finalizeError, setFinalizeError] = useState('');
  const [collapsed, setCollapsed] = useState(false);

  useEffect(() => {
    dispatchEditor({ type: 'itemsSynced', items: withLocalKeys(reviewItems) });
  }, [reviewItems]);

  const decidedCount = Object.keys(decisions).length;
  const totalCount = localItems.length;
  const allDecided =
    totalCount > 0 &&
    localItems.every((item) => {
      const d = decisions[item._localKey];
      return d === 'accept' || d === 'reject';
    });
  const progressPct = totalCount > 0 ? Math.round((decidedCount / totalCount) * 100) : 0;

  function sectionLabel(section: string, reviewType?: string) {
    if (reviewType === 'enrichment') return 'AI 丰富化';
    const map: Record<string, string> = {
      fact_check: '事实核验',
      project: '项目经历',
      internship: '实习经验',
      experience: '工作经历',
      summary: '个人简介',
      skill: '技能',
    };
    return map[section] ?? section;
  }

  function riskBadge(riskLevel: string, reviewType?: string) {
    if (reviewType === 'enrichment') return { cls: 'bg-purple-100 text-purple-700', label: '虚构详情' };
    if (riskLevel === 'high') return { cls: 'bg-red-100 text-red-700', label: '高风险' };
    if (riskLevel === 'medium') return { cls: 'bg-amber-100 text-amber-700', label: '中风险' };
    return { cls: 'bg-slate-100 text-slate-600', label: '低风险' };
  }

  // ── Decision handlers (use _localKey for local state, item.id for API) ──
  function handleAccept(localKey: string) {
    dispatchEditor({ type: 'accept', localKey });
  }

  function handleReject(localKey: string) {
    dispatchEditor({ type: 'reject', localKey });
  }

  function handleSupplementStart(localKey: string) {
    dispatchEditor({ type: 'supplementStart', localKey });
  }

  async function handleSupplementSubmit(localKey: string, backendId: string) {
    const text = (supplementTexts[localKey] ?? '').trim();
    if (!text || !reviewSessionId) return;

    setRewritingItemId(localKey);
    try {
      const result = await rewriteReviewItem({
        reviewSessionId,
        itemId: backendId,
        supplementText: text,
      });
      dispatchEditor({ type: 'supplementApplied', localKey, newItem: result.reviewItem });
      if (result.trace) {
        onStreamTrace(result.trace, messageIndex);
      }
    } catch (err) {
      console.error('rewriteReviewItem failed', err);
    } finally {
      setRewritingItemId(null);
    }
  }

  function handleUndoDecision(localKey: string) {
    dispatchEditor({ type: 'undoDecision', localKey });
  }

  function handleCancelSupplement(localKey: string) {
    dispatchEditor({ type: 'supplementCancel', localKey });
  }

  // ── Finalize handler ──
  async function handleFinalize() {
    if (!reviewSessionId || finalizing) return;

    // Build localKey → backendId mapping for sending decisions to API
    const localToBackend = new Map<string, string>();
    for (const item of localItems) {
      localToBackend.set(item._localKey, item.id);
    }

    const decisionEntries: ResumeReviewDecision[] = Object.entries(decisions)
      .filter(([, d]) => d === 'accept' || d === 'reject')
      .map(([localKey, decision]) => ({
        itemId: localToBackend.get(localKey) ?? localKey,
        decision: decision as 'accept' | 'reject',
      }));

    if (decisionEntries.length === 0) return;

    // Build backendId → decision map for carrying decisions across finalize rounds
    const decisionsByBackendId = new Map<string, 'accept' | 'reject' | 'supplement'>();
    for (const item of localItems) {
      const d = decisions[item._localKey];
      if (d && item.id) {
        decisionsByBackendId.set(item.id, d);
      }
    }

    setFinalizing(true);
    setFinalizeError('');

    try {
      const response = await generateResumeStream(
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
          reviewSessionId,
          reviewDecisions: decisionEntries,
          conversationSessionId: sessionId ?? undefined,
        },
        {
          onTraceStep: (step) => onStreamTrace([step], messageIndex),
        },
      );

      if (response.status === 'completed') {
        setFinalizedResume(response);
        // Update the message with the final resume data
        onMessageUpdate(messageIndex, (current) => ({
          ...current,
          resumeData: response,
          actions: [...(current.actions ?? []).filter((a) => a.actionType !== 'generate_resume')],
        }));
      } else if (response.status === 'needs_review') {
        // New review items surfaced — carry over decisions by backend item.id
        const newItems = withLocalKeys(response.reviewItems ?? []);
        const kept: Record<string, 'accept' | 'reject' | 'supplement'> = {};
        for (const item of newItems) {
          const prevDecision = item.id ? decisionsByBackendId.get(item.id) : undefined;
          if (prevDecision) {
            kept[item._localKey] = prevDecision;
          }
        }
        dispatchEditor({ type: 'roundUpdated', items: newItems, decisions: kept });
        // Update the message with new review data
        onMessageUpdate(messageIndex, (current) => ({
          ...current,
          resumeData: response,
        }));
      }
    } catch (err) {
      setFinalizeError('终稿生成失败，请稍后重试。');
      console.error('finalize failed', err);
    } finally {
      setFinalizing(false);
    }
  }

  // ── Navigate to resume page with current state ──
  function navigateWithReviewState() {
    const meta: ChatResumeReviewMeta = {
      ...msg,
      resumeReviewDecisions: Object.fromEntries(
        Object.entries(decisions).filter(([, d]) => d === 'accept' || d === 'reject'),
      ),
      resumeSupplementTexts: supplementTexts,
    };
    onNavigate('generate_resume', meta);
  }

  // ── Rendered states ──

  // State: Finalized resume
  if (finalizedResume?.optimizedResume) {
    const opt = finalizedResume.optimizedResume;
    return (
      <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/70 p-3 text-xs">
        <p className="flex items-center gap-1.5 font-semibold text-emerald-800">
          <Check className="size-3.5" />
          简历优化完成
        </p>
        <div className="mt-2 max-h-48 overflow-hidden rounded-lg border border-emerald-100 bg-white p-2">
          <div className="chat-markdown text-[11px] leading-relaxed">
            <Markdown remarkPlugins={[remarkGfm]}>
              {opt.markdown.slice(0, 600) + (opt.markdown.length > 600 ? '\n\n…' : '')}
            </Markdown>
          </div>
        </div>
        {finalizedResume.suggestions?.length > 0 && (
          <div className="mt-2 flex flex-wrap gap-1">
            {finalizedResume.suggestions.slice(0, 3).map((s) => (
              <Badge key={s} variant="secondary">
                {s.slice(0, 30)}
              </Badge>
            ))}
          </div>
        )}
        <div className="mt-2 flex flex-wrap gap-2">
          <Button size="sm" variant="outline" className="gap-1 text-xs" onClick={navigateWithReviewState}>
            <FileText className="size-3" />
            查看简历详情
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="gap-1 text-xs"
            onClick={() => {
              void (async () => {
                try {
                  const { blob, fileName } = await exportResume({
                    title: opt.title,
                    markdown: opt.markdown,
                    format: 'DOCX',
                  });
                  const url = URL.createObjectURL(blob);
                  const a = document.createElement('a');
                  a.href = url;
                  a.download = fileName;
                  a.click();
                  URL.revokeObjectURL(url);
                } catch {
                  /* ignore */
                }
              })();
            }}
          >
            <Download className="size-3" />
            导出 DOCX
          </Button>
        </div>
      </div>
    );
  }

  // State: No review items (shouldn't happen in needs_review, but handle gracefully)
  if (totalCount === 0) {
    return (
      <div className="mt-3 rounded-xl bg-slate-50 p-3 text-xs">
        <p className="font-medium text-amber-700">
          {resumeData?.reviewPhase === 'supplementary' ? '补充核验：部分调整需要再次确认' : '简历草稿已生成'}
        </p>
        <p className="mt-1 text-slate-500">
          {resumeData?.targetedResume?.title ?? resumeData?.baseResume?.title ?? ''}
        </p>
        <Button size="sm" variant="default" className="mt-2 gap-1.5 text-xs" onClick={navigateWithReviewState}>
          <FileText className="size-3" />
          前往查看简历
        </Button>
      </div>
    );
  }

  // Main state: Review items
  return (
    <div className="mt-3 rounded-xl border border-amber-200 bg-amber-50/70 p-3 text-xs">
      {/* Header */}
      <div className="flex items-center justify-between gap-2">
        <div>
          <p className="font-semibold text-amber-800">
            {resumeData?.reviewPhase === 'supplementary'
              ? '补充核验：部分调整需要再次确认'
              : '简历草稿已生成，需要审阅'}
          </p>
          <p className="mt-0.5 text-amber-600">
            {resumeData?.targetedResume?.title ?? resumeData?.baseResume?.title ?? ''}
          </p>
        </div>
        <button
          type="button"
          className="rounded-md p-1 text-amber-500 transition hover:bg-amber-100"
          onClick={() => setCollapsed(!collapsed)}
        >
          {collapsed ? <ChevronDown className="size-4" /> : <ChevronUp className="size-4" />}
        </button>
      </div>

      {/* Progress bar */}
      <div className="mt-2 flex items-center gap-2 text-[11px] text-amber-700">
        <span>
          已处理 {decidedCount}/{totalCount} 项
        </span>
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-amber-200">
          <div
            className="h-full rounded-full bg-amber-500 transition-[width] duration-500 ease-out"
            style={{ width: `${progressPct}%` }}
          />
        </div>
        <span>{progressPct}%</span>
      </div>

      {/* Review item cards (collapsible) */}
      {!collapsed && (
        <div className="ja-detail-in mt-2 space-y-2">
          {localItems.map((item) => {
            const decision = decisions[item._localKey];
            const isRewriting = rewritingItemId === item._localKey;
            const showSuppInput = showSupplementInput === item._localKey;
            const risk = riskBadge(item.riskLevel ?? 'low', item.reviewType);

            return (
              <div
                key={item._localKey}
                className={cn(
                  'rounded-lg border p-2.5 transition',
                  decision === 'accept' && 'border-emerald-200 bg-emerald-50/50',
                  decision === 'reject' && 'border-slate-200 bg-slate-50/70',
                  decision === 'supplement' && 'border-blue-200 bg-blue-50/50',
                  !decision && 'border-amber-200 bg-white',
                )}
              >
                {/* Top row: risk + section + decision status */}
                <div className="flex items-center gap-1.5">
                  <span className={cn('rounded px-1 py-0 text-[10px] font-medium', risk.cls)}>{risk.label}</span>
                  <span className="text-[10px] text-slate-400">{sectionLabel(item.section, item.reviewType)}</span>
                  {decision === 'accept' && (
                    <span className="ml-auto flex items-center gap-0.5 text-[10px] font-medium text-emerald-600">
                      <Check className="size-3" /> 已同意
                    </span>
                  )}
                  {decision === 'reject' && (
                    <span className="ml-auto flex items-center gap-0.5 text-[10px] font-medium text-slate-500">
                      <X className="size-3" /> 已拒绝
                    </span>
                  )}
                  {decision === 'supplement' && (
                    <span className="ml-auto flex items-center gap-0.5 text-[10px] font-medium text-blue-600">
                      <MessageSquare className="size-3" /> 补充中
                    </span>
                  )}
                </div>

                {/* Original sentence */}
                {item.reviewType === 'fact_check' ? (
                  <div className="mt-1.5 text-[11px] leading-relaxed">
                    <p className="font-medium text-slate-400">你的原文：</p>
                    <p className="mt-0.5 rounded bg-slate-50 p-1.5 text-slate-600">
                      {item.originalText || item.originalSentence}
                    </p>
                  </div>
                ) : (
                  <p className="mt-1.5 text-[11px] leading-relaxed text-slate-500">
                    <span className="font-medium text-slate-400">原文：</span>
                    {item.originalSentence}
                  </p>
                )}

                {/* Suggested sentence */}
                <div className="mt-1 rounded bg-white/70 p-1.5 text-[11px] leading-relaxed text-slate-800">
                  <span
                    className={cn(
                      'font-medium',
                      item.reviewType === 'enrichment'
                        ? 'text-purple-600'
                        : item.reviewType === 'fact_check'
                          ? 'text-amber-600'
                          : 'text-amber-600',
                    )}
                  >
                    {item.reviewType === 'enrichment'
                      ? 'AI 丰富化建议（含虚构内容）：'
                      : item.reviewType === 'fact_check'
                        ? 'AI 建议新增（需确认）：'
                        : '建议：'}
                  </span>
                  <span className="inline chat-markdown">
                    <Markdown
                      remarkPlugins={[remarkGfm]}
                      components={{
                        p: ({ children }) => <span>{children}</span>,
                        strong: ({ children }) => <span className="font-semibold text-brand-700">{children}</span>,
                        em: ({ children }) => <span className="italic text-blue-600">{children}</span>,
                      }}
                    >
                      {item.suggestedSentence}
                    </Markdown>
                  </span>
                </div>

                {/* Evidence / tags — fact_check gets diff-style tags; reason hidden for fact_check */}
                {item.reviewType === 'fact_check' ? (
                  <div className="mt-1 space-y-0.5">
                    {item.addedClaims && item.addedClaims.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        <span className="text-[10px] text-red-400">✚ 未找到证据：</span>
                        {item.addedClaims.slice(0, 5).map((c, i) => (
                          <span key={i} className="rounded bg-red-50 px-1.5 py-0 text-[10px] text-red-600">
                            {c}
                          </span>
                        ))}
                      </div>
                    )}
                    {item.evidence && item.evidence.length > 0 && (
                      <div className="flex flex-wrap gap-1">
                        <span className="text-[10px] text-emerald-500">✓ 原文证据：</span>
                        {item.evidence.slice(0, 3).map((ev, i) => (
                          <span key={i} className="rounded bg-emerald-100 px-1.5 py-0 text-[10px] text-emerald-700">
                            {ev.length > 40 ? ev.slice(0, 40) + '…' : ev}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                ) : item.reviewType === 'enrichment' ? (
                  <p className="mt-1 text-[10px] leading-relaxed text-slate-400">{item.reason}</p>
                ) : (
                  <p className="mt-1 text-[10px] leading-relaxed text-slate-400">{item.reason}</p>
                )}

                {/* Evidence snippets / fabricated details (non-fact-check) */}
                {item.reviewType !== 'fact_check' && item.evidence?.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {item.reviewType === 'enrichment' ? (
                      <span className="text-[10px] text-purple-600">
                        ⚠ AI 虚构细节：{item.evidence.slice(0, 5).join('；')}
                      </span>
                    ) : (
                      item.evidence.slice(0, 3).map((ev, i) => (
                        <span key={i} className="rounded bg-emerald-100 px-1.5 py-0 text-[10px] text-emerald-700">
                          {ev.length > 40 ? ev.slice(0, 40) + '…' : ev}
                        </span>
                      ))
                    )}
                  </div>
                )}

                {/* Supplement input */}
                {showSuppInput && (
                  <div className="mt-2 rounded border border-blue-200 bg-white p-2">
                    <textarea
                      className="w-full resize-none rounded border border-slate-200 p-1.5 text-[11px] text-slate-800 placeholder:text-slate-400"
                      rows={3}
                      placeholder={
                        item.section === 'fact_check'
                          ? '请提供证据或上下文，帮助验证这条声明…'
                          : '请补充具体的技术细节、数据或背景…'
                      }
                      value={supplementTexts[item._localKey] ?? ''}
                      onChange={(e) =>
                        dispatchEditor({ type: 'supplementChange', localKey: item._localKey, text: e.target.value })
                      }
                      disabled={isRewriting}
                    />
                    <div className="mt-1.5 flex gap-1.5">
                      <Button
                        size="sm"
                        variant="default"
                        className="h-7 gap-1 text-[10px]"
                        onClick={() => handleSupplementSubmit(item._localKey, item.id)}
                        disabled={isRewriting || !(supplementTexts[item._localKey] ?? '').trim()}
                      >
                        {isRewriting ? <Loader2 className="size-3 animate-spin" /> : <RefreshCw className="size-3" />}
                        提交补充
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-[10px]"
                        onClick={() => handleCancelSupplement(item._localKey)}
                        disabled={isRewriting}
                      >
                        取消
                      </Button>
                    </div>
                  </div>
                )}

                {/* Action buttons (only when no decision yet) */}
                {!decision && !showSuppInput && (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 gap-1 border-emerald-200 text-[10px] text-emerald-700 hover:bg-emerald-50"
                      onClick={() => handleAccept(item._localKey)}
                      disabled={isRewriting || finalizing}
                    >
                      <Check className="size-3" />
                      同意
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 gap-1 border-red-200 text-[10px] text-red-600 hover:bg-red-50"
                      onClick={() => handleReject(item._localKey)}
                      disabled={isRewriting || finalizing}
                    >
                      <ThumbsDown className="size-3" />
                      拒绝
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-7 gap-1 border-blue-200 text-[10px] text-blue-600 hover:bg-blue-50"
                      onClick={() => handleSupplementStart(item._localKey)}
                      disabled={isRewriting || finalizing}
                    >
                      <MessageSquare className="size-3" />
                      {item.status === 'needs_evidence' ? '补充证据' : '补充说明'}
                    </Button>
                  </div>
                )}

                {/* Undo / change decision (when already decided and not in supplement mode) */}
                {decision && !showSuppInput && decision !== 'supplement' && (
                  <div className="mt-1.5 flex gap-1.5">
                    <button
                      type="button"
                      className="text-[10px] text-slate-400 underline transition hover:text-slate-600"
                      onClick={() => handleUndoDecision(item._localKey)}
                      disabled={finalizing}
                    >
                      撤回决定
                    </button>
                    {decision === 'reject' && (
                      <button
                        type="button"
                        className="text-[10px] text-blue-500 underline transition hover:text-blue-700"
                        onClick={() => handleSupplementStart(item._localKey)}
                        disabled={finalizing}
                      >
                        改为补充说明
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Action footer */}
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-amber-200 pt-2">
        <Button
          size="sm"
          variant="default"
          className="gap-1.5 text-xs"
          onClick={handleFinalize}
          disabled={!allDecided || finalizing}
        >
          {finalizing ? <Loader2 className="size-3 animate-spin" /> : <Check className="size-3" />}
          完成审阅并生成终稿
        </Button>
        <Button size="sm" variant="outline" className="gap-1 text-xs" onClick={navigateWithReviewState}>
          <FileText className="size-3" />
          进入简历优化页
        </Button>
        {finalizeError && <p className="text-[10px] text-red-500">{finalizeError}</p>}
        {!allDecided && totalCount > 0 && (
          <p className="text-[10px] text-amber-600">请处理全部 {totalCount} 项后生成终稿</p>
        )}
      </div>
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
  onMessageUpdate,
  onStreamTrace,
  autoCollapseTrace = true,
}: {
  msg: MessageMeta;
  messageIndex: number;
  loading: boolean;
  sessionId: number | null;
  resumeText: string | null;
  profile: { targetRole: string; skills: string[]; name: string };
  onAction: (action: ChatAction, meta?: MessageMeta) => void;
  onNavigate: (actionType: string, meta?: MessageMeta, flowExtra?: InterviewFlowExtra) => void;
  onMessageUpdate: (index: number, updater: (msg: MessageMeta) => MessageMeta) => void;
  onStreamTrace: (steps: TraceStep[], messageIndex: number) => void;
  autoCollapseTrace?: boolean;
}) {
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

      {msg.actions && msg.actions.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {msg.actions.map((action) => {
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

      {msg.resumeData &&
        (msg.resumeData.status === 'needs_review' ? (
          <ResumeReviewBubbleSection
            msg={msg}
            messageIndex={messageIndex}
            sessionId={sessionId}
            resumeText={resumeText}
            profile={profile}
            onNavigate={onNavigate}
            onMessageUpdate={onMessageUpdate}
            onStreamTrace={onStreamTrace}
          />
        ) : (
          <div className="mt-3 rounded-xl bg-slate-50 p-3 text-xs">
            <>
              <p className="font-medium text-slate-900">
                {(msg.resumeData.optimizedResume ?? msg.resumeData.targetedResume).title}
              </p>
              <p className="mt-1 text-slate-500 line-clamp-2">
                {(msg.resumeData.optimizedResume ?? msg.resumeData.targetedResume).markdown.slice(0, 150)}…
              </p>
              {msg.resumeData.suggestions.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {msg.resumeData.suggestions.slice(0, 3).map((s) => (
                    <Badge key={s} variant="secondary">
                      {s.slice(0, 20)}
                    </Badge>
                  ))}
                </div>
              )}
              <Button
                size="sm"
                variant="outline"
                className="mt-2 gap-1.5 text-xs"
                onClick={() => onNavigate('generate_resume', msg)}
              >
                <FileText className="size-3" />
                查看简历详情
              </Button>
            </>
          </div>
        ))}
    </>
  );

  if (msg.role === 'user') {
    return (
      <div className="ja-bubble-user flex min-w-0 justify-end gap-3">
        <div className="min-w-0 max-w-[80%] overflow-hidden rounded-2xl rounded-br-md bg-gradient-to-br from-slate-900 to-slate-800 px-4 py-3 text-sm leading-6 text-white shadow-sm shadow-slate-900/10">
          {bubbleContent}
        </div>
        <span className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-slate-200 text-slate-600">
          <User className="size-4" />
        </span>
      </div>
    );
  }

  return (
    <div className="ja-bubble-assistant flex min-w-0 items-start gap-3">
      <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl bg-brand-50 text-brand-700 ring-1 ring-brand-100">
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
          <div className="min-w-0 max-w-full overflow-hidden rounded-2xl rounded-bl-md border border-slate-200 bg-white px-4 py-3 text-sm leading-6 text-slate-900 shadow-xs transition-shadow duration-300 hover:shadow-sm">
            {bubbleContent}
          </div>
        ) : null}
      </div>
    </div>
  );
});
