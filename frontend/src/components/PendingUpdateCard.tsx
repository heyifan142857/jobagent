import { useState } from 'react';
import { Check, Loader2, X } from 'lucide-react';
import type { PendingMemoryUpdate } from '../lib/types';
import { acceptPendingMemoryUpdate, rejectPendingMemoryUpdate } from '../lib/api';
import { toDisplayString } from '../lib/utils';
function sourceLabel(sourceType: string): string {
  if (sourceType === 'resume_upload') return '简历上传';
  if (sourceType === 'interview_reflection') return '面试复盘';
  if (sourceType === 'agent_profile_suggestion') return 'Agent 建议';
  return sourceType || '未知来源';
}

function evidenceLabel(evidence: string[]): string {
  if (!evidence || evidence.length === 0) return '';
  const first = evidence[0];
  if (first.startsWith('resume_asset:')) return `简历资产 #${first.split(':')[1]}`;
  if (first.startsWith('interview_session:')) return `面试场次 #${first.split(':')[1]}`;
  return first;
}

function formatValue(value: unknown, maxLen = 120): string {
  if (value === null || value === undefined) return '（无）';
  if (typeof value === 'string') {
    return value.length > maxLen ? value.slice(0, maxLen) + '…' : value;
  }
  if (Array.isArray(value)) {
    const parts = value.map((v) => {
      if (typeof v === 'object' && v !== null && 'label' in (v as Record<string, unknown>)) {
        return toDisplayString((v as Record<string, unknown>).label) || '?';
      }
      return toDisplayString(v);
    });
    const joined = parts.join('、');
    return joined.length > maxLen ? joined.slice(0, maxLen) + '…' : joined;
  }
  if (typeof value === 'object') {
    const v = value as Record<string, unknown>;
    if (typeof v.rollingSummary === 'string' && v.rollingSummary) {
      return v.rollingSummary.slice(0, maxLen);
    }
    const s = JSON.stringify(value, null, 2);
    return s.length > maxLen ? s.slice(0, maxLen) + '…' : s;
  }
  return toDisplayString(value);
}

function formatDetailValue(value: unknown, maxLen = 400): string {
  if (value === null || value === undefined) return '（无）';
  if (typeof value === 'string') {
    return value.length > maxLen ? value.slice(0, maxLen) + '…' : value;
  }
  if (Array.isArray(value) && value.length > 0) {
    const items: unknown[] = value;
    const first = items[0];
    if (typeof first === 'object' && first !== null && 'label' in first) {
      return items
        .map((w) => toDisplayString((w as Record<string, unknown>).label) || '?')
        .join('\n')
        .slice(0, maxLen);
    }
    if (typeof first === 'string') {
      return items
        .map((item) => toDisplayString(item))
        .join('\n')
        .slice(0, maxLen);
    }
    return JSON.stringify(value, null, 2).slice(0, maxLen);
  }
  if (typeof value === 'object') {
    const v = value as Record<string, unknown>;
    if (v.rollingSummary && typeof v.rollingSummary === 'string') {
      const parts: string[] = [v.rollingSummary];
      const focus = v.recentFocus as string[] | undefined;
      if (focus && focus.length) parts.push(`近期关注：${focus.join('、')}`);
      const facts = v.stableFacts as string[] | undefined;
      if (facts && facts.length) parts.push(`稳定信息：${facts.join('、')}`);
      return parts.join('\n').slice(0, maxLen);
    }
    return JSON.stringify(value, null, 2).slice(0, maxLen);
  }
  return toDisplayString(value).slice(0, maxLen);
}

function mergeArrayValues(oldValue: unknown, newValue: unknown): unknown[] | null {
  if (!Array.isArray(oldValue) && !Array.isArray(newValue)) return null;
  const merged: unknown[] = [];
  const seen = new Set<string>();
  const oldItems: unknown[] = Array.isArray(oldValue) ? (oldValue as unknown[]) : [];
  const newItems: unknown[] = Array.isArray(newValue) ? (newValue as unknown[]) : [];
  for (const value of [...oldItems, ...newItems]) {
    const key = typeof value === 'object' && value !== null ? JSON.stringify(value) : toDisplayString(value);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    merged.push(value);
  }
  return merged;
}

function isMergeListUpdate(item: PendingMemoryUpdate): boolean {
  return item.operation === 'merge' && (Array.isArray(item.oldValue) || Array.isArray(item.newValue));
}

function pathBadge(path: string): { label: string; color: string } {
  if (path === 'interviewWeakPoints' || path === 'interviewWeakPointItems')
    return { label: '面试弱点', color: 'bg-amber-100 text-amber-800' };
  if (path === 'memorySummary' || path === 'memorySummaryStructured')
    return { label: '长期摘要', color: 'bg-blue-100 text-blue-800' };
  if (path === 'basicInfo.name') return { label: '姓名', color: 'bg-purple-100 text-purple-800' };
  if (path === 'careerGoals.targetRoles') return { label: '目标岗位', color: 'bg-teal-100 text-teal-800' };
  if (path === 'careerGoals.targetCompanies') return { label: '目标公司', color: 'bg-cyan-100 text-cyan-800' };
  if (path === 'careerGoals.preferredCities') return { label: '意向城市', color: 'bg-emerald-100 text-emerald-800' };
  if (path === 'careerGoals.preferredIndustries') return { label: '意向行业', color: 'bg-lime-100 text-lime-800' };
  if (path === 'skills') return { label: '技能', color: 'bg-indigo-100 text-indigo-800' };
  return { label: path, color: 'bg-slate-100 text-slate-700' };
}

type Props = {
  sessionId?: number | null;
  item: PendingMemoryUpdate;
  onDecided?: (id: number) => void;
  compact?: boolean;
};

type WeakItem = { id: string; label?: string; status?: string };

function renderWeakPointItemsDiff(item: PendingMemoryUpdate): string {
  const oldItems: WeakItem[] = (Array.isArray(item.oldValue) ? item.oldValue : []) as WeakItem[];
  const newItems: WeakItem[] = (Array.isArray(item.newValue) ? item.newValue : []) as WeakItem[];
  const oldById = new Map(oldItems.map((w: WeakItem) => [w.id, w]));
  const newById = new Map(newItems.map((w: WeakItem) => [w.id, w]));

  const added: string[] = [];
  const changed: string[] = [];
  const removed: string[] = [];

  for (const [id, nw] of newById) {
    const ow = oldById.get(id);
    if (!ow) {
      added.push(nw.label || id);
    } else if (ow.status !== nw.status) {
      changed.push(`${nw.label || id}：${ow.status} → ${nw.status}`);
    }
  }
  for (const [id, ow] of oldById) {
    if (!newById.has(id)) {
      removed.push(ow.label || id);
    }
  }

  const parts: string[] = [];
  if (added.length) parts.push(`新增：${added.join('、')}`);
  if (changed.length) parts.push(`状态变化：${changed.join('；')}`);
  if (removed.length) parts.push(`移除：${removed.join('、')}`);
  return parts.length ? parts.join('\n') : '弱点列表有变化，请查看详情确认。';
}

function renderStructuredDiff(item: PendingMemoryUpdate): string {
  if (item.path === 'interviewWeakPointItems') {
    return renderWeakPointItemsDiff(item);
  }
  if (item.path === 'memorySummaryStructured') {
    const v = item.newValue as Record<string, unknown> | undefined;
    if (v && typeof v === 'object') {
      const parts: string[] = [];
      const rolling = toDisplayString(v.rollingSummary);
      if (rolling) parts.push(rolling);
      const focus = v.recentFocus as string[] | undefined;
      if (focus && focus.length) parts.push(`近期关注：${focus.join('、')}`);
      return parts.join('。') || '摘要结构已更新，请查看详情。';
    }
  }
  return '';
}

export function PendingUpdateCard({ sessionId, item, onDecided, compact }: Props) {
  const [error, setError] = useState('');
  const [acting, setActing] = useState(false);
  const [showDetail, setShowDetail] = useState(false);
  const badge = pathBadge(item.path);
  const src = sourceLabel(item.sourceType);
  const ev = evidenceLabel(item.evidence);
  const diffText = renderStructuredDiff(item);
  const mergeList = isMergeListUpdate(item);
  const mergedValue = mergeList ? mergeArrayValues(item.oldValue, item.newValue) : null;
  const proposedLabel = mergeList ? '补充值' : '新值';
  const finalLabel = mergeList ? '确认后' : '新值';
  const operationText = item.operation === 'merge' ? '补充合并' : item.operation;

  async function decide(accepted: boolean) {
    setActing(true);
    try {
      if (accepted) await acceptPendingMemoryUpdate(item.id, sessionId);
      else await rejectPendingMemoryUpdate(item.id, sessionId);
      onDecided?.(item.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : '处理失败，请刷新后重试');
      setActing(false);
    }
  }

  const detailModal = showDetail ? (
    <div
      className="modal-backdrop-enter fixed inset-0 z-[100] flex items-center justify-center bg-black/30 backdrop-blur-sm"
      onClick={() => setShowDetail(false)}
    >
      <div
        className="modal-panel-enter mx-4 max-h-[80vh] w-full max-w-lg overflow-y-auto overflow-x-hidden rounded-xl bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b px-5 py-4">
          <h3 className="text-base font-semibold text-slate-900">记忆更新详情</h3>
          <button onClick={() => setShowDetail(false)} className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100">
            <X className="size-4" />
          </button>
        </div>
        <div className="min-w-0 space-y-3 px-5 py-4 text-sm">
          <div className="grid min-w-0 grid-cols-2 gap-3">
            <div className="min-w-0">
              <span className="text-xs text-slate-400">路径</span>
              <p className="break-words font-medium text-slate-800">{item.path}</p>
            </div>
            <div className="min-w-0">
              <span className="text-xs text-slate-400">操作</span>
              <p className="break-words font-medium text-slate-800">{operationText}</p>
            </div>
            <div className="min-w-0">
              <span className="text-xs text-slate-400">来源</span>
              <p className="break-words font-medium text-slate-800">{src}</p>
            </div>
            <div className="min-w-0">
              <span className="text-xs text-slate-400">状态</span>
              <p className="break-words font-medium text-slate-800">{item.status}</p>
            </div>
          </div>

          <div className="min-w-0">
            <span className="text-xs text-slate-400">原因</span>
            <p className="max-h-32 overflow-y-auto whitespace-pre-wrap break-words text-slate-700 [overflow-wrap:anywhere]">
              {item.reason}
            </p>
          </div>

          {diffText ? (
            <div className="min-w-0 rounded bg-blue-50 p-3 text-xs leading-relaxed text-blue-800">
              <p className="font-medium text-blue-900 mb-1">变化摘要</p>
              <p className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words [overflow-wrap:anywhere]">
                {diffText}
              </p>
            </div>
          ) : null}

          <div className="grid min-w-0 grid-cols-2 gap-3">
            <div className="min-w-0 rounded bg-rose-50 p-3">
              <p className="text-xs font-medium text-rose-700 mb-1">旧值</p>
              <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap break-all text-xs text-rose-600">
                {formatDetailValue(item.oldValue)}
              </pre>
            </div>
            <div className="min-w-0 rounded bg-emerald-50 p-3">
              <p className="text-xs font-medium text-emerald-700 mb-1">{proposedLabel}</p>
              <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap break-all text-xs text-emerald-600">
                {formatDetailValue(item.newValue)}
              </pre>
            </div>
          </div>

          {mergeList ? (
            <div className="min-w-0 rounded bg-teal-50 p-3">
              <p className="text-xs font-medium text-teal-700 mb-1">确认后</p>
              <pre className="max-h-48 overflow-y-auto whitespace-pre-wrap break-all text-xs text-teal-700">
                {formatDetailValue(mergedValue)}
              </pre>
            </div>
          ) : null}

          {item.evidence && item.evidence.length > 0 && (
            <div className="min-w-0">
              <span className="text-xs text-slate-400">证据 ({item.evidence.length} 条)</span>
              <ul className="mt-1 max-h-32 list-disc space-y-0.5 overflow-y-auto pl-5 text-xs text-slate-600">
                {item.evidence.map((e, i) => (
                  <li key={i} className="break-words [overflow-wrap:anywhere]">
                    {e}
                  </li>
                ))}
              </ul>
            </div>
          )}

          <div className="flex items-center gap-4 text-xs text-slate-400">
            {item.confidence != null && <span>置信度：{Math.round(item.confidence * 100)}%</span>}
            <span>创建于：{new Date(item.createdAt).toLocaleString()}</span>
          </div>
        </div>
        <div className="flex border-t px-5 py-4 gap-3">
          <button
            onClick={() => {
              void decide(true).then(() => setShowDetail(false));
            }}
            disabled={acting}
            className="flex-1 rounded-lg bg-emerald-600 py-2.5 text-sm font-medium text-white hover:bg-emerald-700 disabled:opacity-50"
          >
            {acting ? '处理中…' : '确认更新'}
          </button>
          <button
            onClick={() => {
              void decide(false).then(() => setShowDetail(false));
            }}
            disabled={acting}
            className="flex-1 rounded-lg border border-slate-200 py-2.5 text-sm font-medium text-slate-600 hover:bg-slate-50 disabled:opacity-50"
          >
            拒绝
          </button>
        </div>
      </div>
    </div>
  ) : null;

  if (compact) {
    return (
      <>
        <div className="min-w-0 max-w-full overflow-hidden rounded-lg border border-slate-200 bg-white p-3 text-sm">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 min-w-0 flex-1">
              <span className={`shrink-0 rounded px-1.5 py-0.5 text-xs font-medium ${badge.color}`}>{badge.label}</span>
              <span className="truncate text-slate-600">{item.reason.slice(0, 60)}</span>
            </div>
            <div className="flex items-center gap-1 shrink-0">
              <button
                onClick={() => setShowDetail(true)}
                className="rounded px-1.5 py-0.5 text-[11px] text-blue-600 hover:bg-blue-50"
              >
                详情
              </button>
              <button
                onClick={() => decide(true)}
                disabled={acting}
                className="rounded-md p-1 text-emerald-600 hover:bg-emerald-50 disabled:opacity-40"
                title="确认"
              >
                {acting ? <Loader2 className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
              </button>
              <button
                onClick={() => decide(false)}
                disabled={acting}
                className="rounded-md p-1 text-slate-400 hover:bg-slate-100 disabled:opacity-40"
                title="拒绝"
              >
                <X className="size-3.5" />
              </button>
            </div>
          </div>
        </div>
        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}
        {detailModal}
      </>
    );
  }

  return (
    <>
      <div className="min-w-0 max-w-full overflow-hidden rounded-lg border border-slate-200 bg-white p-4 text-sm space-y-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <span className={`rounded px-1.5 py-0.5 text-xs font-medium ${badge.color}`}>{badge.label}</span>
            {item.confidence != null && (
              <span className="text-xs text-slate-400">置信度 {Math.round(item.confidence * 100)}%</span>
            )}
          </div>
          <div className="flex items-center gap-1">
            <button
              onClick={() => setShowDetail(true)}
              className="rounded px-2 py-1 text-xs text-blue-600 hover:bg-blue-50"
            >
              详情 →
            </button>
            <button
              onClick={() => decide(true)}
              disabled={acting}
              className="rounded-md p-1.5 text-emerald-600 hover:bg-emerald-50 disabled:opacity-40"
              title="确认"
            >
              {acting ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}
            </button>
            <button
              onClick={() => decide(false)}
              disabled={acting}
              className="rounded-md p-1.5 text-slate-400 hover:bg-slate-100 disabled:opacity-40"
              title="忽略"
            >
              <X className="size-4" />
            </button>
          </div>
        </div>

        <div className="flex min-w-0 flex-wrap gap-x-3 gap-y-1 text-xs text-slate-500">
          {src && <span className="min-w-0 break-words [overflow-wrap:anywhere]">来源：{src}</span>}
          {ev && <span className="min-w-0 break-words [overflow-wrap:anywhere]">证据：{ev}</span>}
        </div>

        <p className="max-h-20 overflow-y-auto whitespace-pre-wrap break-words text-slate-600 [overflow-wrap:anywhere]">
          {item.reason}
        </p>

        {diffText ? (
          <div className="max-h-28 overflow-y-auto rounded bg-blue-50 p-2 text-xs leading-relaxed text-blue-800 whitespace-pre-wrap break-words [overflow-wrap:anywhere]">
            {diffText}
          </div>
        ) : null}

        <div className="grid min-w-0 grid-cols-2 gap-2 text-xs">
          <div className="min-w-0 rounded bg-rose-50 p-2">
            <p className="font-medium text-rose-700">旧值</p>
            <p className="mt-0.5 text-rose-600 break-all">{formatValue(item.oldValue, 80)}</p>
          </div>
          <div className="min-w-0 rounded bg-emerald-50 p-2">
            <p className="font-medium text-emerald-700">{finalLabel}</p>
            <p className="mt-0.5 text-emerald-600 break-all">
              {formatValue(mergeList ? mergedValue : item.newValue, 80)}
            </p>
            {mergeList ? (
              <p className="mt-1 break-words text-[11px] text-emerald-700 [overflow-wrap:anywhere]">
                本次补充：{formatValue(item.newValue, 60)}
              </p>
            ) : null}
          </div>
        </div>
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      {detailModal}
    </>
  );
}
