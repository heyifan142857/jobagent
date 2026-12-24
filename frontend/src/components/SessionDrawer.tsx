import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Archive,
  ArrowLeft,
  ArrowRight,
  Check,
  CheckCircle,
  Loader2,
  Pencil,
  Pin,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';

import {
  archiveChatSession,
  deleteChatSession,
  fetchAllChatSessions,
  restoreChatSession,
  updateChatSession,
} from '../lib/api';
import type { ChatSessionSummary } from '../lib/types';
import { cn } from '../lib/utils';
import { Button } from './ui/button';
import { Input } from './ui/input';

const PAGE_SIZE = 20;

function formatDate(iso: string | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  const month = d.getMonth() + 1;
  const day = String(d.getDate()).padStart(2, '0');
  const hours = String(d.getHours()).padStart(2, '0');
  const mins = String(d.getMinutes()).padStart(2, '0');
  return `${month}-${day} ${hours}:${mins}`;
}

function paginationRange(current: number, total: number): (number | 'gap')[] {
  if (total <= 7) return Array.from({ length: total }, (_, i) => i);
  const result: (number | 'gap')[] = [0];
  const start = Math.max(1, current - 2);
  const end = Math.min(total - 2, current + 2);
  if (start > 1) result.push('gap');
  for (let i = start; i <= end; i++) result.push(i);
  if (end < total - 2) result.push('gap');
  result.push(total - 1);
  return result;
}

export function SessionDrawer({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const navigate = useNavigate();
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [searchInput, setSearchInput] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [page, setPage] = useState(0);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [actionLoading, setActionLoading] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editingTitle, setEditingTitle] = useState('');
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const feedbackTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  type Feedback = { type: 'success' | 'error'; message: string };
  const [feedback, setFeedback] = useState<Feedback | null>(null);

  function showFeedback(type: 'success' | 'error', message: string) {
    if (feedbackTimer.current) clearTimeout(feedbackTimer.current);
    setFeedback({ type, message });
    if (type === 'success') {
      feedbackTimer.current = setTimeout(() => setFeedback(null), 3000);
    }
  }

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const all = await fetchAllChatSessions();
      setSessions(all);
    } catch {
      /* keep stale */
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) void refresh();
  }, [open, refresh]);

  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => setSearch(searchInput), 300);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [searchInput]);

  const filtered = useMemo(() => {
    let list = sessions;
    if (!showArchived) list = list.filter((s) => !s.archivedAt);
    if (search) {
      const q = search.toLowerCase();
      list = list.filter(
        (s) => (s.title || '').toLowerCase().includes(q) || (s.summary || '').toLowerCase().includes(q),
      );
    }
    return list;
  }, [sessions, showArchived, search]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages - 1);
  const pageItems = filtered.slice(safePage * PAGE_SIZE, (safePage + 1) * PAGE_SIZE);

  useEffect(() => {
    setPage(0);
    setSelectedIds(new Set());
  }, [search, showArchived]);

  function toggleSelect(id: number) {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function toggleSelectAll() {
    const allOnPage = pageItems.map((s) => s.id);
    const allSelected = allOnPage.every((id) => selectedIds.has(id));
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (allSelected) allOnPage.forEach((id) => next.delete(id));
      else allOnPage.forEach((id) => next.add(id));
      return next;
    });
  }

  async function batchArchive() {
    const ids = [...selectedIds].filter((id) => {
      const s = sessions.find((x) => x.id === id);
      return s && !s.archivedAt;
    });
    if (ids.length === 0) return;
    if (!confirm(`确定要归档 ${ids.length} 个会话？`)) return;
    setActionLoading(true);
    try {
      await Promise.all(ids.map((id) => archiveChatSession(id)));
      await refresh();
      setSelectedIds(new Set());
      showFeedback('success', `已归档 ${ids.length} 个会话`);
    } catch {
      showFeedback('error', '归档失败，请重试');
    } finally {
      setActionLoading(false);
    }
  }

  async function batchDelete() {
    if (!confirm(`确定要删除 ${selectedIds.size} 个会话？此操作不可撤销。`)) return;
    setActionLoading(true);
    try {
      await Promise.all([...selectedIds].map((id) => deleteChatSession(id)));
      await refresh();
      setSelectedIds(new Set());
      showFeedback('success', `已删除 ${selectedIds.size} 个会话`);
    } catch {
      showFeedback('error', '删除失败，请重试');
    } finally {
      setActionLoading(false);
    }
  }

  async function toggleArchiveOne(session: ChatSessionSummary) {
    const isArchived = !!session.archivedAt;
    try {
      if (isArchived) await restoreChatSession(session.id);
      else await archiveChatSession(session.id);
      await refresh();
      showFeedback('success', isArchived ? '已恢复' : '已归档');
    } catch {
      showFeedback('error', isArchived ? '恢复失败' : '归档失败');
    }
  }

  async function deleteOne(id: number) {
    if (!confirm('确定删除此会话？')) return;
    try {
      await deleteChatSession(id);
      await refresh();
      showFeedback('success', '已删除');
    } catch {
      showFeedback('error', '删除失败');
    }
  }

  function beginRename(session: ChatSessionSummary) {
    setEditingId(session.id);
    setEditingTitle(session.title || `Session ${session.id}`);
  }

  async function submitRename(id: number) {
    if (!editingTitle.trim()) return;
    try {
      await updateChatSession(id, { title: editingTitle.trim() });
      setEditingId(null);
      setEditingTitle('');
      await refresh();
      showFeedback('success', '已重命名');
    } catch {
      showFeedback('error', '重命名失败');
    }
  }

  function openSession(id: number) {
    onOpenChange(false);
    void navigate(`/chat?sessionId=${id}`);
  }

  if (!open) return null;

  return (
    <div
      className="modal-backdrop-enter fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/40 backdrop-blur-[2px]"
      role="presentation"
      onClick={() => onOpenChange(false)}
    >
      <div
        role="dialog"
        aria-modal="true"
        className="modal-panel-enter flex h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center justify-between border-b border-slate-100 px-6 py-4">
          <h2 className="text-lg font-semibold text-slate-950">聊天会话管理</h2>
          <button
            type="button"
            className="rounded-full p-1 text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
            onClick={() => onOpenChange(false)}
          >
            <X className="size-5" />
          </button>
        </div>

        <div className="flex shrink-0 items-center gap-3 border-b border-slate-100 px-6 py-3">
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-slate-400" />
            <Input
              className="h-9 pl-8 text-sm"
              placeholder="搜索标题或摘要..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
            />
          </div>
          <label className="flex cursor-pointer select-none items-center gap-1.5 whitespace-nowrap text-sm text-slate-600">
            <input
              type="checkbox"
              className="size-4 rounded"
              checked={showArchived}
              onChange={(e) => setShowArchived(e.target.checked)}
            />
            显示已归档
          </label>
          <Button variant="ghost" size="sm" onClick={refresh} disabled={loading}>
            <RefreshCw className={cn('size-4', loading && 'animate-spin')} />
          </Button>
        </div>

        {selectedIds.size > 0 && (
          <div className="flex shrink-0 items-center gap-3 bg-amber-50 px-6 py-2.5 text-sm">
            <span className="font-medium text-amber-800">已选 {selectedIds.size} 项</span>
            <Button variant="outline" size="sm" onClick={batchArchive} disabled={actionLoading}>
              <Archive className="mr-1 size-3.5" />
              批量归档
            </Button>
            <Button
              variant="outline"
              size="sm"
              className="border-red-200 text-red-600 hover:bg-red-50"
              onClick={batchDelete}
              disabled={actionLoading}
            >
              <Trash2 className="mr-1 size-3.5" />
              批量删除
            </Button>
            <button
              type="button"
              className="ml-auto text-xs text-slate-400 underline"
              onClick={() => setSelectedIds(new Set())}
            >
              取消选择
            </button>
          </div>
        )}

        <div className="flex-1 overflow-y-auto">
          {loading && sessions.length === 0 ? (
            <div className="flex items-center justify-center py-20 text-slate-400">
              <Loader2 className="mr-2 size-6 animate-spin" /> 正在加载…
            </div>
          ) : filtered.length === 0 ? (
            <div className="flex items-center justify-center py-20 text-sm text-slate-400">
              {search ? '没有匹配的会话' : '暂无会话'}
            </div>
          ) : (
            <table className="w-full text-sm">
              <thead className="sticky top-0 z-10 bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="w-10 px-4 py-2.5">
                    <input
                      type="checkbox"
                      className="size-4 rounded"
                      checked={pageItems.length > 0 && pageItems.every((s) => selectedIds.has(s.id))}
                      onChange={toggleSelectAll}
                    />
                  </th>
                  <th className="w-8 px-2 py-2.5" />
                  <th className="px-3 py-2.5">标题</th>
                  <th className="hidden px-3 py-2.5 md:table-cell">摘要</th>
                  <th className="w-28 px-3 py-2.5">时间</th>
                  <th className="w-[152px] px-4 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-50">
                {pageItems.map((session) => {
                  const isArchived = !!session.archivedAt;
                  const isEditing = editingId === session.id;
                  return (
                    <tr
                      key={session.id}
                      className={cn(
                        'transition-colors hover:bg-slate-50',
                        selectedIds.has(session.id) && 'bg-amber-50/50',
                      )}
                    >
                      <td className="px-4 py-2.5">
                        <input
                          type="checkbox"
                          className="size-4 rounded"
                          checked={selectedIds.has(session.id)}
                          onChange={() => toggleSelect(session.id)}
                        />
                      </td>
                      <td className="px-2 py-2.5">
                        {session.pinnedAt ? <Pin className="size-3.5 text-amber-500" /> : null}
                      </td>
                      <td className="max-w-[180px] truncate px-3 py-2.5 font-medium text-slate-800">
                        {isEditing ? (
                          <Input
                            className="h-8 text-sm"
                            value={editingTitle}
                            autoFocus
                            onChange={(e) => setEditingTitle(e.target.value)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') {
                                e.preventDefault();
                                void submitRename(session.id);
                              }
                              if (e.key === 'Escape') {
                                setEditingId(null);
                                setEditingTitle('');
                              }
                            }}
                          />
                        ) : (
                          <button
                            type="button"
                            className={cn('text-left hover:underline', isArchived && 'text-slate-400')}
                            onClick={() => openSession(session.id)}
                          >
                            {session.title || `Session ${session.id}`}
                          </button>
                        )}
                      </td>
                      <td className="hidden max-w-[240px] truncate px-3 py-2.5 text-slate-500 md:table-cell">
                        {session.summary || '—'}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-xs text-slate-400">
                        {formatDate(session.updatedAt)}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        <div className="flex items-center justify-end gap-0.5">
                          {isEditing ? (
                            <>
                              <button
                                type="button"
                                className="rounded-md p-1.5 text-emerald-600 transition hover:bg-emerald-50"
                                onClick={() => {
                                  void submitRename(session.id);
                                }}
                                title="保存"
                              >
                                <Check className="size-3.5" />
                              </button>
                              <button
                                type="button"
                                className="rounded-md p-1.5 text-slate-400 transition hover:bg-slate-100"
                                onClick={() => {
                                  setEditingId(null);
                                  setEditingTitle('');
                                }}
                                title="取消"
                              >
                                <X className="size-3.5" />
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              className="rounded-md p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                              onClick={() => beginRename(session)}
                              disabled={actionLoading}
                              title="重命名"
                            >
                              <Pencil className="size-3.5" />
                            </button>
                          )}
                          <button
                            type="button"
                            className="rounded-md p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                            onClick={() => {
                              void toggleArchiveOne(session);
                            }}
                            disabled={actionLoading}
                            title={isArchived ? '恢复' : '归档'}
                          >
                            {isArchived ? <RotateCcw className="size-3.5" /> : <Archive className="size-3.5" />}
                          </button>
                          <button
                            type="button"
                            className="rounded-md p-1.5 text-slate-400 transition hover:bg-red-50 hover:text-red-500"
                            onClick={() => {
                              void deleteOne(session.id);
                            }}
                            disabled={actionLoading}
                            title="删除"
                          >
                            <Trash2 className="size-3.5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        {feedback && (
          <div
            className={cn(
              'flex shrink-0 items-center border-t px-6 py-2.5 text-sm',
              feedback.type === 'success'
                ? 'border-emerald-100 bg-emerald-50 text-emerald-800'
                : 'border-red-100 bg-red-50 text-red-800',
            )}
          >
            {feedback.type === 'success' ? (
              <CheckCircle className="mr-2 size-4 shrink-0" />
            ) : (
              <XCircle className="mr-2 size-4 shrink-0" />
            )}
            <span className="flex-1">{feedback.message}</span>
            {feedback.type === 'error' && (
              <button
                type="button"
                className="ml-2 rounded p-0.5 text-red-400 transition hover:text-red-600"
                onClick={() => setFeedback(null)}
              >
                <X className="size-4" />
              </button>
            )}
          </div>
        )}

        {totalPages > 1 && (
          <div className="flex shrink-0 items-center justify-between border-t border-slate-100 px-6 py-3">
            <span className="text-xs text-slate-400">共 {filtered.length} 个会话</span>
            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="sm"
                disabled={safePage === 0}
                onClick={() => {
                  setPage(Math.max(0, safePage - 1));
                  setSelectedIds(new Set());
                }}
              >
                <ArrowLeft className="size-4" />
              </Button>
              {paginationRange(safePage, totalPages).map((item, i) => (
                <span key={i}>
                  {item === 'gap' ? (
                    <span className="px-1 text-xs text-slate-400">…</span>
                  ) : (
                    <Button
                      variant={item === safePage ? 'default' : 'ghost'}
                      size="sm"
                      className="min-w-[2rem] px-2"
                      onClick={() => {
                        setPage(item);
                        setSelectedIds(new Set());
                      }}
                    >
                      {item + 1}
                    </Button>
                  )}
                </span>
              ))}
              <Button
                variant="ghost"
                size="sm"
                disabled={safePage >= totalPages - 1}
                onClick={() => {
                  setPage(Math.min(totalPages - 1, safePage + 1));
                  setSelectedIds(new Set());
                }}
              >
                <ArrowRight className="size-4" />
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
