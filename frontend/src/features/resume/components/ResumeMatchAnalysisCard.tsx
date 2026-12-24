import { Badge } from '@/components/ui/badge';
import type { ResumeGapAnalysis, ResumeScoreBreakdown } from '@/lib/types';

type ResumeMatchAnalysisCardProps = {
  gapAnalysis: ResumeGapAnalysis;
  scoreBreakdown: ResumeScoreBreakdown | null;
};

export function ResumeMatchAnalysisCard({ gapAnalysis, scoreBreakdown }: ResumeMatchAnalysisCardProps) {
  return (
    <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5">
      <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
        <p className="text-sm font-semibold text-slate-950">匹配分析</p>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {gapAnalysis.score !== null ? <Badge variant="success">匹配度 {gapAnalysis.score}%</Badge> : null}
        </div>
      </div>
      <div className="mt-4 grid min-w-0 gap-4 md:grid-cols-[repeat(3,minmax(0,1fr))]">
        <div className="min-w-0">
          <p className="text-xs font-medium text-slate-500">已匹配</p>
          <div className="mt-2 flex min-w-0 flex-wrap gap-2">
            {gapAnalysis.matched.length ? (
              gapAnalysis.matched.map((item) => (
                <Badge key={item} variant="secondary" className="max-w-full break-words">
                  {item}
                </Badge>
              ))
            ) : (
              <span className="text-sm text-slate-400">暂无</span>
            )}
          </div>
        </div>
        <div className="min-w-0">
          <p className="text-xs font-medium text-slate-500">缺失项</p>
          <div className="mt-2 flex min-w-0 flex-wrap gap-2">
            {gapAnalysis.missing.length ? (
              gapAnalysis.missing.map((item) => (
                <Badge key={item} variant="secondary" className="max-w-full break-words">
                  {item}
                </Badge>
              ))
            ) : (
              <span className="text-sm text-slate-400">暂无</span>
            )}
          </div>
        </div>
        <div className="min-w-0">
          <p className="text-xs font-medium text-slate-500">弱表达</p>
          <div className="mt-2 min-w-0 space-y-2 text-sm leading-5 text-slate-600">
            {gapAnalysis.weakExpressions.length ? (
              gapAnalysis.weakExpressions.slice(0, 3).map((item) => (
                <p key={item} className="break-words">
                  {item}
                </p>
              ))
            ) : (
              <p className="text-slate-400">暂无明显弱表达</p>
            )}
          </div>
        </div>
      </div>
      {/* Score Breakdown */}
      {scoreBreakdown?.skillDetails && scoreBreakdown.skillDetails.length > 0 ? (
        <div className="mt-4 min-w-0 border-t border-slate-100 pt-4">
          <p className="mb-2 text-xs font-semibold text-slate-700">技能命中明细</p>
          <div className="grid min-w-0 gap-2 text-sm">
            {scoreBreakdown.skillDetails.slice(0, 10).map((sd) => (
              <div key={sd.skill} className="flex min-w-0 items-start gap-2 rounded-xl bg-slate-50 p-2">
                <Badge variant={sd.status === 'matched' ? 'success' : 'secondary'} className="shrink-0">
                  {sd.status === 'matched' ? '✓' : '✗'}
                </Badge>
                <div className="min-w-0">
                  <p className="break-words font-medium text-slate-900">{sd.skill}</p>
                  {sd.evidenceSentences?.length > 0 ? (
                    <p className="mt-0.5 text-xs text-slate-500 line-clamp-2">证据：{sd.evidenceSentences[0]}</p>
                  ) : null}
                  <p className="mt-0.5 break-words text-xs text-slate-400">{sd.reason}</p>
                </div>
              </div>
            ))}
          </div>
          {scoreBreakdown.scoreBreakdown ? (
            <div className="mt-3 flex min-w-0 flex-wrap gap-2 text-xs text-slate-500">
              {Object.entries(scoreBreakdown.scoreBreakdown).map(([key, val]) => (
                <span key={key} className="max-w-full break-words rounded-lg bg-slate-100 px-2 py-1">
                  {key === 'skillCoverage'
                    ? '技能覆盖'
                    : key === 'projectRelevance'
                      ? '项目相关'
                      : key === 'quantifiedResults'
                        ? '量化结果'
                        : key === 'weakExpressions'
                          ? '弱表达'
                          : '结构完整性'}
                  ：{val > 0 ? '+' : ''}
                  {val}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}
