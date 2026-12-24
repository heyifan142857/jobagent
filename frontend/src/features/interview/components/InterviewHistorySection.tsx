import type { SetStateAction } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import type { InterviewSessionSummary, ResumeAsset } from '@/lib/types';
import { interviewTitle, resumeAssetTitle } from '@/features/interview/utils';
import { Archive, ArrowRight, FileText, History, RefreshCcw } from 'lucide-react';

type InterviewHistorySectionProps = {
  applyResumeAsset: (asset: ResumeAsset) => void;
  handleArchiveInterview: (sessionId: number) => Promise<void>;
  handleLoadInterview: (sessionId: number) => Promise<void>;
  historyActionId: number | null;
  historyLoading: boolean;
  interviewHistory: InterviewSessionSummary[];
  refreshHistoryAssets: () => Promise<void>;
  resumeAssets: ResumeAsset[];
  selectedResumeAssetId: number | null;
  setShowHistoryPanel: (value: SetStateAction<boolean>) => void;
  showHistoryPanel: boolean;
};

export function InterviewHistorySection({
  applyResumeAsset,
  handleArchiveInterview,
  handleLoadInterview,
  historyActionId,
  historyLoading,
  interviewHistory,
  refreshHistoryAssets,
  resumeAssets,
  selectedResumeAssetId,
  setShowHistoryPanel,
  showHistoryPanel,
}: InterviewHistorySectionProps) {
  return (
    <section className="min-w-0 overflow-hidden rounded-xl border border-slate-200 bg-slate-50/80 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          className="flex items-center gap-2 text-left"
          onClick={() => setShowHistoryPanel((v) => !v)}
        >
          <span className={showHistoryPanel ? 'rotate-90 transition-transform' : 'transition-transform'}>
            <ArrowRight className="size-3.5 text-slate-400" />
          </span>
          <p className="text-sm font-semibold text-slate-950">历史资料</p>
        </button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => void refreshHistoryAssets()}
          disabled={historyLoading}
        >
          <RefreshCcw className="size-4" />
          {historyLoading ? '刷新中' : '刷新'}
        </Button>
      </div>
      {!showHistoryPanel ? (
        <p className="mt-2 text-xs text-slate-400">点击展开查看历史简历和面试记录</p>
      ) : (
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          <div className="min-w-0">
            <div className="mb-2 flex items-center gap-2 text-xs font-medium text-slate-500">
              <FileText className="size-4" />
              历史简历
            </div>
            <div className="grid max-h-72 gap-2 overflow-y-auto pr-1">
              {resumeAssets.length ? (
                resumeAssets.map((asset) => (
                  <button
                    key={asset.id}
                    type="button"
                    className={`rounded-2xl border bg-white p-3 text-left ${
                      selectedResumeAssetId === asset.id ? 'border-amber-300 bg-amber-50/70' : 'border-slate-200'
                    }`}
                    onClick={() => applyResumeAsset(asset)}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="truncate text-sm font-medium text-slate-900">{resumeAssetTitle(asset)}</span>
                      {asset.isDefault ? <Badge variant="success">默认</Badge> : null}
                    </div>
                    <p className="mt-1 line-clamp-1 text-xs text-slate-500">
                      {asset.targetRole ||
                        asset.targetJobId ||
                        (asset.createdAt ? `创建于 ${asset.createdAt.slice(0, 10)}` : '历史版本')}
                    </p>
                  </button>
                ))
              ) : (
                <p className="rounded-2xl border border-dashed border-slate-200 bg-white px-3 py-4 text-sm text-slate-400">
                  {historyLoading ? '正在加载历史简历…' : '暂无历史简历'}
                </p>
              )}
            </div>
          </div>

          <div className="min-w-0">
            <div className="mb-2 flex items-center gap-2 text-xs font-medium text-slate-500">
              <History className="size-4" />
              历史面试
            </div>
            <div className="grid max-h-72 gap-2 overflow-y-auto pr-1">
              {interviewHistory.length ? (
                interviewHistory.map((item) => (
                  <div key={item.sessionId} className="grid gap-2 rounded-2xl border border-slate-200 bg-white p-3">
                    <button
                      type="button"
                      className="min-w-0 text-left"
                      onClick={() => void handleLoadInterview(item.sessionId)}
                    >
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="truncate text-sm font-medium text-slate-900">{interviewTitle(item)}</span>
                        <Badge
                          variant={
                            item.status === 'completed'
                              ? 'success'
                              : item.status === 'abandoned'
                                ? 'secondary'
                                : 'accent'
                          }
                        >
                          {item.status === 'completed' ? '已完成' : item.status === 'abandoned' ? '已放弃' : '进行中'}
                        </Badge>
                      </div>
                      <p className="mt-1 text-xs text-slate-500">
                        {item.overallScore != null ? `评分 ${item.overallScore}` : '暂无评分'}
                        {item.updatedAt ? ` · ${item.updatedAt.slice(0, 10)}` : ''}
                      </p>
                    </button>
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => void handleLoadInterview(item.sessionId)}
                        disabled={historyActionId === item.sessionId}
                      >
                        载入
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => void handleArchiveInterview(item.sessionId)}
                        disabled={historyActionId === item.sessionId}
                        title="归档面试"
                      >
                        <Archive className="size-4" />
                      </Button>
                    </div>
                  </div>
                ))
              ) : (
                <p className="rounded-2xl border border-dashed border-slate-200 bg-white px-3 py-4 text-sm text-slate-400">
                  {historyLoading ? '正在加载历史面试…' : '暂无历史面试'}
                </p>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
