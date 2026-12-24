import { PendingUpdateCard } from '@/components/PendingUpdateCard';
import type { NavigateFunction } from 'react-router-dom';
import type { InterviewResponse } from '@/lib/types';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { VoiceInputButton } from '@/components/VoiceInputButton';
import type { PendingMemoryUpdate } from '@/lib/types';
import type { SetStateAction } from 'react';
import { ArrowLeft, Building2, Loader2, MessageSquareMore } from 'lucide-react';

type ActiveInterviewCardProps = {
  answer: string;
  fromChat: boolean;
  handleEarlyExit: () => Promise<void>;
  handleReply: (mode: 'continue' | 'finish') => Promise<void>;
  loadingAction: boolean;
  navigate: NavigateFunction;
  pendingLoading: boolean;
  pendingUpdates: PendingMemoryUpdate[];
  replyMode: 'continue' | 'finish' | 'early' | null;
  session: InterviewResponse;
  sessionStatus: InterviewResponse['status'] | null;
  setAnswer: (value: SetStateAction<string>) => void;
  setPendingUpdates: (value: SetStateAction<PendingMemoryUpdate[]>) => void;
  setShowAllHistory: (value: SetStateAction<boolean>) => void;
  showAllHistory: boolean;
};

export function ActiveInterviewCard({
  answer,
  fromChat,
  handleEarlyExit,
  handleReply,
  loadingAction,
  navigate,
  pendingLoading,
  pendingUpdates,
  replyMode,
  session,
  sessionStatus,
  setAnswer,
  setPendingUpdates,
  setShowAllHistory,
  showAllHistory,
}: ActiveInterviewCardProps) {
  return (
    <Card className="min-w-0 overflow-hidden">
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <CardTitle>面试对话</CardTitle>
          <Button
            variant="ghost"
            size="sm"
            className="text-xs text-slate-500"
            onClick={() => setShowAllHistory((v) => !v)}
          >
            {showAllHistory ? '收起历史 ▲' : '展开全部 ▼'}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="grid min-w-0 gap-4">
        <div className="min-w-0 space-y-3 overflow-hidden rounded-2xl border border-slate-200 bg-slate-50/85 p-4">
          {(showAllHistory ? session.turns : session.turns.slice(-4)).map((turn, index) => {
            const evaluation = turn.evaluation;
            const missingPoints = evaluation?.missingPoints ?? [];
            if (turn.speaker === 'agent' && turn.score != null) {
              return (
                <article
                  key={`${turn.speaker}-${index}`}
                  className="min-w-0 overflow-hidden rounded-[18px] border border-amber-200 bg-amber-50/90 px-4 py-3 text-sm text-amber-950"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <div className="flex items-center gap-1.5 rounded-full bg-amber-100 px-2.5 py-1 text-xs font-semibold text-amber-900">
                        <svg className="size-4" viewBox="0 0 20 20" fill="none">
                          <circle cx="10" cy="10" r="8" stroke="currentColor" strokeWidth="2" opacity="0.25" />
                          <circle
                            cx="10"
                            cy="10"
                            r="8"
                            stroke="currentColor"
                            strokeWidth="2"
                            strokeDasharray={`${(turn.score / 10) * 50.27} 50.27`}
                            strokeLinecap="round"
                            transform="rotate(-90 10 10)"
                          />
                        </svg>
                        {turn.score}
                      </div>
                      {evaluation?.covered != null ? (
                        <Badge variant={evaluation.covered ? 'success' : 'secondary'}>
                          {evaluation.covered ? '已覆盖' : '需补充'}
                        </Badge>
                      ) : null}
                    </div>
                    {missingPoints.length ? (
                      <span className="text-xs text-amber-700">缺失 {missingPoints.length} 项</span>
                    ) : null}
                  </div>
                  <p className="mt-3 whitespace-pre-wrap break-words leading-6 [overflow-wrap:anywhere]">
                    {turn.content}
                  </p>
                  {missingPoints.length ? (
                    <div className="mt-3 flex flex-wrap gap-2">
                      {missingPoints.map((item) => (
                        <Badge
                          key={item}
                          variant="secondary"
                          className="max-w-full whitespace-normal break-words text-left [overflow-wrap:anywhere]"
                        >
                          {item}
                        </Badge>
                      ))}
                    </div>
                  ) : null}
                  {evaluation?.evidenceSummary ? (
                    <p className="mt-3 max-h-24 overflow-y-auto whitespace-pre-wrap break-words text-xs leading-5 text-amber-800 [overflow-wrap:anywhere]">
                      证据：{evaluation.evidenceSummary}
                    </p>
                  ) : null}
                  {evaluation?.nextProbe ? (
                    <p className="mt-2 whitespace-pre-wrap break-words text-xs leading-5 text-amber-800 [overflow-wrap:anywhere]">
                      下一问重点：{evaluation.nextProbe}
                    </p>
                  ) : null}
                </article>
              );
            }
            return (
              <article
                key={`${turn.speaker}-${index}`}
                className={`min-w-0 overflow-hidden rounded-xl px-4 py-3 text-sm leading-6 ${
                  turn.speaker === 'agent'
                    ? 'bg-white text-slate-700 shadow-sm shadow-slate-100'
                    : 'ml-8 bg-blue-50 text-blue-900 shadow-sm shadow-blue-100/50'
                }`}
              >
                <div className="mb-2 flex items-center gap-2">
                  {turn.speaker === 'agent' ? (
                    <MessageSquareMore className="size-4 text-slate-400" />
                  ) : (
                    <Building2 className="size-4 text-blue-400" />
                  )}
                  <strong className="text-sm">{turn.speaker === 'agent' ? '面试官' : '你'}</strong>
                </div>
                <p className="whitespace-pre-wrap break-words [overflow-wrap:anywhere]">{turn.content}</p>
                {turn.feedback ? (
                  <p className="mt-2 whitespace-pre-wrap break-words text-xs opacity-80 [overflow-wrap:anywhere]">
                    {turn.feedback}
                  </p>
                ) : null}
              </article>
            );
          })}
        </div>

        {sessionStatus === 'in_progress' ? (
          <>
            <div className="space-y-3">
              <Label htmlFor="interview-answer">你的回答</Label>
              <div className="flex gap-2">
                <VoiceInputButton
                  onTranscription={(text) => setAnswer((prev) => prev + text)}
                  disabled={loadingAction}
                />
                <Textarea
                  id="interview-answer"
                  placeholder="尽量结合项目经历、你的职责和结果来回答。"
                  value={answer}
                  onChange={(event) => setAnswer(event.target.value)}
                  className="flex-1"
                />
              </div>
            </div>

            <div className="flex flex-wrap gap-3">
              <Button onClick={() => handleReply('continue')} disabled={loadingAction}>
                {loadingAction && replyMode === 'continue' ? '正在生成下一题…' : '提交并继续'}
              </Button>
              <Button variant="secondary" onClick={() => handleReply('finish')} disabled={loadingAction}>
                {loadingAction && replyMode === 'finish' ? '正在生成复盘…' : '提交并结束'}
              </Button>
              <Button
                type="button"
                variant="outline"
                onClick={() => void handleEarlyExit()}
                disabled={loadingAction}
                title="结束当前面试，不提交当前回答，直接生成复盘"
              >
                {loadingAction && replyMode === 'early' ? '正在生成复盘…' : '结束面试'}
              </Button>
            </div>
          </>
        ) : null}

        <div className="grid gap-4 md:grid-cols-2">
          <article className="min-w-0 overflow-hidden rounded-2xl border border-slate-200 bg-white p-5">
            <p className="text-sm font-semibold text-slate-950">当前状态</p>
            <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-6 text-slate-600 [overflow-wrap:anywhere]">
              {session.planSummary}
            </p>
            <div className="mt-4 flex items-center gap-2">
              {session.overallScore != null ? (
                <div className="flex items-center gap-1.5 rounded-full bg-emerald-100 px-3 py-1.5 text-sm font-semibold text-emerald-900">
                  <svg className="size-5" viewBox="0 0 20 20" fill="none">
                    <circle cx="10" cy="10" r="8" stroke="currentColor" strokeWidth="2" opacity="0.2" />
                    <circle
                      cx="10"
                      cy="10"
                      r="8"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeDasharray={`${(session.overallScore / 10) * 50.27} 50.27`}
                      strokeLinecap="round"
                      transform="rotate(-90 10 10)"
                    />
                  </svg>
                  {session.overallScore}
                </div>
              ) : (
                <span className="rounded-full bg-slate-100 px-3 py-1.5 text-xs font-medium text-slate-500">
                  暂无评分
                </span>
              )}
              <Badge variant={sessionStatus === 'abandoned' ? 'secondary' : 'success'}>
                {sessionStatus === 'completed' ? '已完成' : sessionStatus === 'abandoned' ? '已放弃' : '进行中'}
              </Badge>
            </div>
          </article>

          {session.reflection ? (
            <article className="min-w-0 overflow-hidden rounded-2xl border border-slate-200 bg-slate-50 p-5">
              <p className="text-sm font-semibold text-slate-950">面试复盘</p>
              {session.reflection.weakPoints.length > 0 ? (
                <div className="mt-4 flex flex-wrap gap-2">
                  {session.reflection.weakPoints.map((item) => (
                    <Badge
                      key={item}
                      variant="accent"
                      className="max-w-full whitespace-normal break-words text-left [overflow-wrap:anywhere]"
                    >
                      {item}
                    </Badge>
                  ))}
                </div>
              ) : (
                <p className="mt-3 text-sm text-slate-500">本次没有发现明确薄弱点。</p>
              )}
              <p className="mt-4 whitespace-pre-wrap break-words text-sm leading-6 text-slate-600 [overflow-wrap:anywhere]">
                {session.reflection.suggestions}
              </p>
              <p className="mt-3 whitespace-pre-wrap break-words text-sm leading-6 text-slate-600 [overflow-wrap:anywhere]">
                {session.reflection.nextFocus}
              </p>
            </article>
          ) : null}
        </div>

        {(session.warnings ?? []).length ? (
          <div className="min-w-0 overflow-hidden rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900 break-words [overflow-wrap:anywhere]">
            {(session.warnings ?? []).join('；')}
          </div>
        ) : null}

        {sessionStatus === 'completed' ? (
          pendingLoading ? (
            <div className="flex items-center gap-2 rounded-2xl border border-slate-200 bg-slate-50/80 px-5 py-4 text-sm text-slate-500">
              <Loader2 className="size-4 animate-spin" />
              正在检查长期记忆更新…
            </div>
          ) : pendingUpdates.length > 0 ? (
            <div className="min-w-0 overflow-hidden rounded-2xl border border-emerald-200 bg-emerald-50/80 p-5">
              <p className="text-sm font-semibold text-emerald-950">本次面试可更新长期记忆</p>
              <p className="mt-1 text-xs text-emerald-700">以下建议来自本次面试复盘，确认后写入长期画像。</p>
              <div className="mt-3 grid min-w-0 gap-3">
                {pendingUpdates.map((item) => (
                  <PendingUpdateCard
                    sessionId={item.sessionId}
                    key={item.id}
                    item={item}
                    onDecided={(id) => setPendingUpdates((prev) => prev.filter((p) => p.id !== id))}
                  />
                ))}
              </div>
            </div>
          ) : null
        ) : null}

        {fromChat ? (
          <Button
            size="lg"
            variant="accent"
            onClick={() =>
              navigate('/chat', {
                state: {
                  fromChat: true,
                  interviewResult:
                    sessionStatus === 'completed'
                      ? {
                          status: sessionStatus,
                          overallScore: session.overallScore ?? null,
                          reflection: session.reflection ?? undefined,
                        }
                      : undefined,
                },
              })
            }
          >
            <ArrowLeft className="size-4" />
            返回对话继续
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}
