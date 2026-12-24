import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Archive,
  BookOpen,
  Briefcase,
  ChevronDown,
  ChevronUp,
  Clock3,
  Eye,
  FileText,
  Library,
  Pencil,
  RefreshCcw,
  Save,
  Star,
  Target,
  User,
  X,
} from 'lucide-react';

import {
  acceptAllPendingMemoryUpdates,
  archiveResumeAsset,
  clearMemory,
  type MemoryNote,
  fetchResumeAsset,
  fetchResumeAssets,
  fetchMemoryEvents,
  fetchMemoryProfile,
  fetchPendingMemoryUpdates,
  restoreResumeAsset,
  setDefaultResumeAsset,
  updateResumeAsset,
  saveProfileFields,
} from '../lib/api';
import type {
  InterviewWeakPointItem,
  InterviewWeakPointStatus,
  PendingMemoryUpdate,
  ResumeAsset,
  UserProfile,
  UserProfileEvent,
} from '../lib/types';
import { useChatSessionId } from '../lib/chatContext';
import { MemoryNotes } from '../components/MemoryNotes';
import { PendingUpdateCard } from '../components/PendingUpdateCard';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/card';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Textarea } from '../components/ui/textarea';
import { toDisplayString } from '../lib/utils';
type FieldDef = {
  path: string;
  label: string;
  kind: 'text' | 'list';
  section: 'personal' | 'career' | 'skills';
};

type FieldSection = {
  key: string;
  label: string;
  icon: typeof User;
  fields: FieldDef[];
};

const SECTIONS: FieldSection[] = [
  {
    key: 'personal',
    label: '基本信息',
    icon: User,
    fields: [
      { path: 'basicInfo.name', label: '姓名', kind: 'text', section: 'personal' },
      { path: 'basicInfo.education', label: '教育经历', kind: 'list', section: 'personal' },
    ],
  },
  {
    key: 'career',
    label: '职业方向',
    icon: Target,
    fields: [
      { path: 'careerGoals.targetRoles', label: '目标岗位', kind: 'list', section: 'career' },
      { path: 'careerGoals.targetCompanies', label: '目标公司', kind: 'list', section: 'career' },
      { path: 'careerGoals.preferredCities', label: '意向城市', kind: 'list', section: 'career' },
      { path: 'careerGoals.preferredIndustries', label: '意向行业', kind: 'list', section: 'career' },
    ],
  },
  {
    key: 'skills',
    label: '能力评估',
    icon: BookOpen,
    fields: [
      { path: 'skills', label: '技能', kind: 'list', section: 'skills' },
      { path: 'strengths', label: '优势', kind: 'list', section: 'skills' },
      { path: 'weaknesses', label: '短板', kind: 'list', section: 'skills' },
      { path: 'resumeIssues', label: '简历问题', kind: 'list', section: 'skills' },
    ],
  },
];

const ALL_FIELDS = SECTIONS.flatMap((s) => s.fields);

function profileTitle(profile: UserProfile | null) {
  if (!profile) return '当前画像';
  if (profile.userId === 'default-user') return '默认画像';
  const name = profile.basicInfo.name;
  if (name && name !== '同学') return name;
  if (profile.userId.startsWith('person:')) {
    try {
      return `简历归属 · ${decodeURIComponent(profile.userId.slice(7))}`;
    } catch {
      return '当前画像';
    }
  }
  return '当前画像';
}

function fieldSource(value: unknown) {
  if (typeof value !== 'string' || !value) return '';
  if (value === 'memory_management_page') return '手动编辑';
  if (value.startsWith('resume_asset:')) return '简历';
  if (value.startsWith('interview_session:')) return '面试复盘';
  return '其他更新';
}

function fieldLabel(path: string) {
  if (path === 'memorySummary' || path === 'memorySummaryStructured') return '长期摘要';
  if (path === 'interviewWeakPointItems' || path === 'interviewWeakPoints') return '面试薄弱点';
  return ALL_FIELDS.find((field) => field.path === path)?.label ?? path;
}

function valueAt(profile: UserProfile | null, path: string): unknown {
  if (!profile) return '';
  let current: unknown = profile;
  for (const part of path.split('.')) {
    if (!current || typeof current !== 'object') return '';
    current = (current as Record<string, unknown>)[part];
  }
  return current ?? '';
}

function stringifyValue(value: unknown): string {
  if (Array.isArray(value)) return value.join('\n');
  return toDisplayString(value);
}

function parseValue(raw: string, kind: FieldDef['kind']): unknown {
  if (kind === 'list') {
    return raw
      .split(/\r?\n|,/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  return raw.trim();
}

function formatValue(value: unknown): string {
  if (Array.isArray(value)) {
    if (!value.length) return '空';
    if (typeof value[0] === 'object' && value[0] !== null) {
      return (value as Array<Record<string, unknown>>).map((v) => toDisplayString(v.label || v.name) || '?').join('\n');
    }
    return value.join('、');
  }
  if (value == null || value === '') return '空';
  if (typeof value === 'object') return JSON.stringify(value);
  return toDisplayString(value);
}

function statusBadge(status: InterviewWeakPointStatus): { label: string; color: string } {
  const map: Record<InterviewWeakPointStatus, { label: string; color: string }> = {
    active: { label: '活跃', color: 'bg-amber-100 text-amber-800' },
    improving: { label: '改善中', color: 'bg-blue-100 text-blue-800' },
    resolved: { label: '已解决', color: 'bg-emerald-100 text-emerald-800' },
    stale: { label: '过时', color: 'bg-slate-100 text-slate-600' },
    dismissed: { label: '已忽略', color: 'bg-slate-100 text-slate-500' },
  };
  return map[status] ?? { label: status, color: 'bg-slate-100 text-slate-700' };
}

function severityBadge(sev?: string): string {
  if (sev === 'high') return 'bg-red-100 text-red-700';
  if (sev === 'medium') return 'bg-orange-100 text-orange-700';
  if (sev === 'low') return 'bg-slate-100 text-slate-600';
  return 'bg-slate-100 text-slate-500';
}

function fmtTime(iso?: string): string {
  if (!iso) return '';
  try {
    return new Date(iso).toLocaleDateString();
  } catch {
    return iso.slice(0, 10);
  }
}

function resumeAssetTitle(asset: ResumeAsset): string {
  return (
    asset.title ||
    asset.fileName ||
    `${asset.sourceType === 'GENERATED_OPTIMIZED' ? '优化简历' : '历史简历'} #${asset.id}`
  );
}

function resumeAssetBody(asset: ResumeAsset): string {
  return asset.renderedMarkdown || asset.originalContent || '';
}

function resumeSourceLabel(sourceType?: string | null): string {
  if (sourceType === 'UPLOAD') return '上传';
  if (sourceType === 'GENERATED_BASE') return '基础版';
  if (sourceType === 'GENERATED_TARGETED') return '定制版';
  if (sourceType === 'GENERATED_OPTIMIZED') return '优化版';
  return sourceType || '简历';
}

function WeakPointDetail({ item }: { item: InterviewWeakPointItem }) {
  const sb = statusBadge(item.status);
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="font-medium text-slate-900">{item.label}</span>
        <div className="flex items-center gap-1.5">
          {item.severity ? (
            <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${severityBadge(item.severity)}`}>
              {item.severity === 'high' ? '高' : item.severity === 'medium' ? '中' : '低'}
            </span>
          ) : null}
          <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${sb.color}`}>{sb.label}</span>
        </div>
      </div>
      <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
        {item.confidence != null ? <span>置信度：{Math.round(item.confidence * 100)}%</span> : null}
        {item.evidenceCount != null ? <span>证据：{item.evidenceCount} 条</span> : null}
        {item.firstSeenAt ? <span>首次：{fmtTime(item.firstSeenAt)}</span> : null}
        {item.lastSeenAt ? <span>最近：{fmtTime(item.lastSeenAt)}</span> : null}
        {item.lastImprovedAt ? <span>改善于：{fmtTime(item.lastImprovedAt)}</span> : null}
      </div>
      {item.evidence && item.evidence.length > 0 ? (
        <div className="mt-2 space-y-1">
          {item.evidence.slice(0, 3).map((e, i) => (
            <div key={i} className="rounded bg-slate-50 px-2 py-1 text-xs text-slate-600">
              <span className="text-slate-400">{e.source}</span>
              {e.sessionId != null ? <span className="text-slate-400"> #{e.sessionId}</span> : null}
              {e.score != null ? <span className="ml-2 text-slate-500">得分 {e.score}</span> : null}
              {e.summary ? <p className="mt-0.5">{e.summary.slice(0, 120)}</p> : null}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function MemoryPage() {
  const sessionId = useChatSessionId();
  return <SessionMemory key={sessionId ?? 'default'} sessionId={sessionId} />;
}

function SessionMemory({ sessionId }: { sessionId: number | null }) {
  const [view, setView] = useState<'profile' | 'notes' | 'memory'>('profile');
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [notes, setNotes] = useState<MemoryNote[]>([]);
  const [clearing, setClearing] = useState(false);
  const [notice, setNotice] = useState('');
  const [pending, setPending] = useState<PendingMemoryUpdate[]>([]);
  const [acceptingAll, setAcceptingAll] = useState(false);
  const [autoWriteEnabled, setAutoWriteEnabled] = useState(true);
  const [events, setEvents] = useState<UserProfileEvent[]>([]);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [savingPaths, setSavingPaths] = useState<Set<string>>(new Set());
  const [error, setError] = useState('');
  const [showWeakPointHistory, setShowWeakPointHistory] = useState(false);
  const [editingWeakPoints, setEditingWeakPoints] = useState(false);
  const [weakPointDraft, setWeakPointDraft] = useState('');
  const [resumeDialogOpen, setResumeDialogOpen] = useState(false);
  const [resumeAssets, setResumeAssets] = useState<ResumeAsset[]>([]);
  const [resumeAssetsLoading, setResumeAssetsLoading] = useState(false);
  const [resumeAssetsError, setResumeAssetsError] = useState('');
  const [selectedResumeAsset, setSelectedResumeAsset] = useState<ResumeAsset | null>(null);
  const [resumeActionId, setResumeActionId] = useState<number | null>(null);
  const [resumeEditId, setResumeEditId] = useState<number | null>(null);
  const [resumeEditDraft, setResumeEditDraft] = useState({ title: '', targetRole: '' });

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [profilePayload, pendingItems, eventItems] = await Promise.all([
        fetchMemoryProfile(sessionId),
        fetchPendingMemoryUpdates({ sessionId }),
        fetchMemoryEvents(80, sessionId),
      ]);
      setProfile(profilePayload.profile);
      setNotes(profilePayload.notes ?? []);
      setPending(pendingItems);
      setAutoWriteEnabled(profilePayload.config?.profile_write ?? true);
      setEvents(eventItems);
      setDrafts(
        Object.fromEntries(
          ALL_FIELDS.map((field) => [field.path, stringifyValue(valueAt(profilePayload.profile, field.path))]),
        ),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : '记忆信息加载失败');
    } finally {
      setLoading(false);
    }
  }, [sessionId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const loadResumeAssets = useCallback(async () => {
    setResumeAssetsLoading(true);
    setResumeAssetsError('');
    try {
      const assets = await fetchResumeAssets({ includeArchived: true, limit: 200 });
      setResumeAssets(assets);
      setSelectedResumeAsset((current) => {
        if (!current) return null;
        return assets.find((item) => item.id === current.id) ?? current;
      });
    } catch (err) {
      setResumeAssetsError(err instanceof Error ? err.message : '历史简历加载失败');
      setResumeAssets([]);
    } finally {
      setResumeAssetsLoading(false);
    }
  }, []);

  async function openResumeDialog() {
    setResumeDialogOpen(true);
    await loadResumeAssets();
  }

  async function viewResumeAsset(assetId: number) {
    setResumeActionId(assetId);
    setResumeAssetsError('');
    try {
      const asset = await fetchResumeAsset(assetId);
      setSelectedResumeAsset(asset);
    } catch (err) {
      setResumeAssetsError(err instanceof Error ? err.message : '简历详情加载失败');
    } finally {
      setResumeActionId(null);
    }
  }

  function startEditResumeAsset(asset: ResumeAsset) {
    setResumeEditId(asset.id);
    setResumeEditDraft({
      title: asset.title || asset.fileName || '',
      targetRole: asset.targetRole || '',
    });
  }

  async function saveResumeAssetMeta(assetId: number) {
    setResumeActionId(assetId);
    setResumeAssetsError('');
    try {
      const updated = await updateResumeAsset(assetId, {
        title: resumeEditDraft.title.trim(),
        targetRole: resumeEditDraft.targetRole.trim(),
      });
      setResumeAssets((items) => items.map((item) => (item.id === assetId ? { ...item, ...updated } : item)));
      setSelectedResumeAsset((current) => (current?.id === assetId ? { ...current, ...updated } : current));
      setResumeEditId(null);
    } catch (err) {
      setResumeAssetsError(err instanceof Error ? err.message : '保存简历信息失败');
    } finally {
      setResumeActionId(null);
    }
  }

  async function setDefaultResume(assetId: number) {
    setResumeActionId(assetId);
    setResumeAssetsError('');
    try {
      await setDefaultResumeAsset(assetId);
      await loadResumeAssets();
    } catch (err) {
      setResumeAssetsError(err instanceof Error ? err.message : '设置默认简历失败');
    } finally {
      setResumeActionId(null);
    }
  }

  async function toggleArchiveResume(asset: ResumeAsset) {
    setResumeActionId(asset.id);
    setResumeAssetsError('');
    try {
      if (asset.archivedAt) {
        await restoreResumeAsset(asset.id);
      } else {
        await archiveResumeAsset(asset.id);
      }
      await loadResumeAssets();
    } catch (err) {
      setResumeAssetsError(err instanceof Error ? err.message : '更新简历归档状态失败');
    } finally {
      setResumeActionId(null);
    }
  }

  async function acceptLegacyPending() {
    setAcceptingAll(true);
    setError('');
    try {
      const result = await acceptAllPendingMemoryUpdates(sessionId);
      setNotice(`已自动写入 ${result.acceptedCount} 条历史记忆建议。`);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : '批量写入失败，请稍后重试。');
    } finally {
      setAcceptingAll(false);
    }
  }

  const summary = useMemo(
    () => ({
      skills: profile?.skills?.length ?? 0,
      targets: profile?.careerGoals?.targetRoles?.length ?? 0,
      weakPoints:
        profile?.interviewWeakPointItems?.filter((i) => i.status === 'active' || i.status === 'improving').length ??
        profile?.interviewWeakPoints?.length ??
        0,
      historyCount: events.length,
    }),
    [profile, events.length],
  );

  const initialDrafts = useMemo(
    () => Object.fromEntries(ALL_FIELDS.map((f) => [f.path, stringifyValue(valueAt(profile, f.path))])),
    [profile],
  );

  const dirtyFields = useMemo(
    () => (profile ? ALL_FIELDS.filter((f) => drafts[f.path] !== initialDrafts[f.path]) : []),
    [profile, drafts, initialDrafts],
  );

  function setDraft(path: string, value: string) {
    setDrafts((prev) => ({ ...prev, [path]: value }));
  }

  async function refreshHistory() {
    try {
      setEvents(await fetchMemoryEvents(80, sessionId));
    } catch {
      setError('修改已保存，更新历史加载失败，请刷新查看。');
    }
  }

  async function forgetSummary() {
    if (!profile || !window.confirm('清除当前长期摘要？原始记录和更新历史会保留。')) return;
    setSavingPaths(new Set(['memorySummary']));
    setError('');
    try {
      const result = await saveProfileFields(sessionId, profile.userId, [
        {
          path: 'memorySummary',
          expectedValue: profile.memorySummary,
          value: '',
          reason: '手动清除长期摘要',
        },
      ]);
      setProfile(result.profile);
      setDrafts(
        Object.fromEntries(
          ALL_FIELDS.map((field) => [field.path, stringifyValue(valueAt(result.profile, field.path))]),
        ),
      );
      await refreshHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : '清除摘要失败');
    } finally {
      setSavingPaths(new Set());
    }
  }

  async function saveAllFields() {
    if (!profile || dirtyFields.length === 0) return;
    setSavingPaths(new Set(dirtyFields.map((f) => f.path)));
    setError('');
    try {
      const { profile: updatedProfile } = await saveProfileFields(
        sessionId,
        profile.userId,
        dirtyFields.map((field) => ({
          path: field.path,
          expectedValue: valueAt(profile, field.path),
          value: parseValue(drafts[field.path] ?? '', field.kind),
          reason: `手动更新${field.label}`,
        })),
      );
      setProfile(updatedProfile);
      setDrafts(
        Object.fromEntries(
          ALL_FIELDS.map((field) => [field.path, stringifyValue(valueAt(updatedProfile, field.path))]),
        ),
      );
      await refreshHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSavingPaths(new Set());
    }
  }

  function startEditingWeakPoints() {
    const items = profile?.interviewWeakPointItems || [];
    setWeakPointDraft(items.map((item) => item.label).join('\n'));
    setEditingWeakPoints(true);
  }

  async function saveWeakPoints() {
    if (!profile) return;
    setSavingPaths(new Set(['interviewWeakPointItems']));
    setError('');
    try {
      const labels = weakPointDraft
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter(Boolean);
      const now = new Date().toISOString();
      const existing = profile?.interviewWeakPointItems || [];
      const existingMap = new Map(existing.map((item: InterviewWeakPointItem) => [item.label, item]));
      const items: InterviewWeakPointItem[] = labels.map((label) => {
        const old = existingMap.get(label);
        if (old) return { ...old };
        return {
          id: `wp_${Math.random().toString(36).slice(2, 10)}`,
          label,
          status: 'active' as const,
          severity: 'medium' as const,
          confidence: 0.7,
          evidenceCount: 0,
          firstSeenAt: now,
          evidence: [],
        };
      });
      const result = await saveProfileFields(sessionId, profile.userId, [
        {
          path: 'interviewWeakPointItems',
          expectedValue: profile.interviewWeakPointItems ?? [],
          value: items,
          reason: '手动编辑面试弱点',
        },
      ]);
      setProfile(result.profile);
      setDrafts(
        Object.fromEntries(
          ALL_FIELDS.map((field) => [field.path, stringifyValue(valueAt(result.profile, field.path))]),
        ),
      );
      setEditingWeakPoints(false);
      await refreshHistory();
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败');
    } finally {
      setSavingPaths(new Set());
    }
  }

  async function clearCurrentMemory() {
    if (
      !profile ||
      !window.confirm(
        `确定清空「${profileTitle(profile)}」的全部长期记忆？这会影响使用该画像的所有会话。\n\n将删除画像字段、摘要、面试薄弱点、独立记忆、待确认建议和更新历史。未保存的编辑也会丢失。\n\n简历、聊天和面试原文会保留。清空前的会话和面试不再用于跨会话检索。重新打开旧会话时仍可使用本会话内容和简历。此操作无法撤销。`,
      )
    )
      return;
    setClearing(true);
    setNotice('');
    try {
      await clearMemory(sessionId, profile.userId);
      setProfile(null);
      setNotes([]);
      setDrafts({});
      setPending([]);
      setEvents([]);
      setWeakPointDraft('');
      setEditingWeakPoints(false);
      setNotice('已清空当前画像的长期记忆。');
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : '清空失败，请重试');
    } finally {
      setClearing(false);
    }
  }

  function isSaving(path?: string): boolean {
    if (!path) return savingPaths.size > 0;
    return savingPaths.has(path);
  }

  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
          <div>
            <CardTitle>记忆管理</CardTitle>
            <CardDescription>
              {profileTitle(profile)}
              {sessionId ? ` · 会话 #${sessionId}` : ' · 未选择会话'}
            </CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              className="text-red-600"
              disabled={!profile || loading || clearing || isSaving()}
              onClick={() => void clearCurrentMemory()}
            >
              {clearing ? '正在清空…' : '一键清空记忆'}
            </Button>
            <Button
              variant="outline"
              onClick={() => {
                void openResumeDialog();
              }}
            >
              <Library className="size-4" />
              历史简历管理
            </Button>
            <Button
              variant="outline"
              onClick={() => {
                if ((dirtyFields.length || editingWeakPoints) && !window.confirm('刷新会丢弃未保存的编辑，确定刷新？'))
                  return;
                setEditingWeakPoints(false);
                void loadAll();
              }}
              disabled={loading || isSaving() || clearing}
            >
              <RefreshCcw className="size-4" />
              {loading ? '加载中' : '刷新'}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-4">
          <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex size-10 items-center justify-center rounded-full bg-amber-100 text-amber-600">
              <BookOpen className="size-5" />
            </div>
            <div>
              <p className="text-xs text-slate-500">技能</p>
              <p className="text-xl font-semibold">{summary.skills}</p>
            </div>
          </div>
          <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex size-10 items-center justify-center rounded-full bg-blue-100 text-blue-600">
              <Target className="size-5" />
            </div>
            <div>
              <p className="text-xs text-slate-500">目标岗位</p>
              <p className="text-xl font-semibold">{summary.targets}</p>
            </div>
          </div>
          <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex size-10 items-center justify-center rounded-full bg-rose-100 text-rose-600">
              <Briefcase className="size-5" />
            </div>
            <div>
              <p className="text-xs text-slate-500">面试薄弱点</p>
              <p className="text-xl font-semibold">{summary.weakPoints}</p>
            </div>
          </div>
          <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="flex size-10 items-center justify-center rounded-full bg-emerald-100 text-emerald-600">
              <Clock3 className="size-5" />
            </div>
            <div>
              <p className="text-xs text-slate-500">更新记录</p>
              <p className="text-xl font-semibold">{summary.historyCount}</p>
            </div>
          </div>
        </CardContent>
      </Card>

      {notice && (
        <p role="status" className="text-sm text-emerald-700">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-rose-600">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-2" onClick={() => setNotice('')}>
        <Button variant={view === 'profile' ? 'default' : 'outline'} onClick={() => setView('profile')}>
          用户画像
        </Button>
        <Button variant={view === 'notes' ? 'default' : 'outline'} onClick={() => setView('notes')}>
          独立记忆
        </Button>
        <Button variant={view === 'memory' ? 'default' : 'outline'} onClick={() => setView('memory')}>
          更新历史
        </Button>
      </div>
      <div>
        {view === 'notes' && profile && (
          <MemoryNotes
            key={profile.userId}
            owner={profile.userId}
            sessionId={sessionId}
            notes={notes}
            onChange={setNotes}
          />
        )}
        <Card className={view === 'profile' ? '' : 'hidden'}>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>长期画像</CardTitle>
              <CardDescription>列表字段支持一行一个，也可用英文逗号分隔。长期记忆自动写入当前{autoWriteEnabled ? '已开启' : '已关闭'}。</CardDescription>
            </div>
            {dirtyFields.length > 0 && (
              <Button
                onClick={() => {
                  void saveAllFields();
                }}
                disabled={isSaving()}
              >
                <Save className="size-4" />
                {isSaving() ? '保存中…' : `保存全部 (${dirtyFields.length})`}
              </Button>
            )}
          </CardHeader>
          <CardContent className="grid gap-6">
            {SECTIONS.map((section) => {
              const Icon = section.icon;
              return (
                <div key={section.key}>
                  <div className="mb-3 flex items-center gap-2">
                    <div className="flex size-7 items-center justify-center rounded-full bg-slate-100 text-slate-600">
                      <Icon className="size-4" />
                    </div>
                    <span className="text-sm font-semibold text-slate-800">{section.label}</span>
                    <div className="ml-auto h-px flex-1 bg-slate-100" />
                  </div>
                  <div className="grid gap-3">
                    {section.fields.map((field) => (
                      <div
                        key={field.path}
                        className="rounded-xl border border-slate-100 bg-slate-50/60 px-4 py-3 transition hover:border-slate-200"
                      >
                        <Label
                          htmlFor={field.path}
                          className="mb-1.5 flex justify-between text-xs font-medium text-slate-600"
                        >
                          {field.label}
                          <span className="font-normal text-slate-500">
                            {fieldSource(profile?.sourceMap?.[field.path])}
                          </span>
                        </Label>
                        {field.kind === 'list' ? (
                          <Textarea
                            id={field.path}
                            disabled={!profile || clearing || loading || isSaving() || editingWeakPoints}
                            value={drafts[field.path] ?? ''}
                            rows={3}
                            className="min-h-[72px]"
                            onChange={(event) => setDraft(field.path, event.target.value)}
                          />
                        ) : (
                          <Input
                            id={field.path}
                            disabled={!profile || clearing || loading || isSaving() || editingWeakPoints}
                            value={drafts[field.path] ?? ''}
                            onChange={(event) => setDraft(field.path, event.target.value)}
                          />
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              );
            })}

            <div className="border-t border-slate-100 pt-4">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">面试弱点详情</h3>
                  <p className="mt-0.5 text-xs text-slate-500">按状态分类展示，可编辑修改。</p>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={!profile || loading || isSaving() || dirtyFields.length > 0}
                  onClick={
                    editingWeakPoints
                      ? () => {
                          void saveWeakPoints();
                        }
                      : startEditingWeakPoints
                  }
                >
                  {editingWeakPoints ? (
                    <>
                      <Save className="size-3.5" />
                      保存
                    </>
                  ) : (
                    <>
                      <Pencil className="size-3.5" />
                      编辑
                    </>
                  )}
                </Button>
              </div>

              {editingWeakPoints ? (
                <div className="mt-3 space-y-2">
                  <Label className="text-xs text-slate-500">每行一个弱点名称</Label>
                  <Textarea
                    disabled={isSaving() || clearing}
                    value={weakPointDraft}
                    rows={6}
                    onChange={(e) => setWeakPointDraft(e.target.value)}
                    placeholder="量化结果表达不足&#10;项目复盘不够具体"
                  />
                  <div className="flex gap-2">
                    <Button size="sm" variant="outline" onClick={() => setEditingWeakPoints(false)}>
                      取消
                    </Button>
                  </div>
                </div>
              ) : profile?.interviewWeakPointItems && profile.interviewWeakPointItems.length > 0 ? (
                <div className="mt-3 grid gap-3">
                  {(() => {
                    const activeItems = profile.interviewWeakPointItems.filter(
                      (item) => item.status === 'active' || item.status === 'improving',
                    );
                    const historyItems = profile.interviewWeakPointItems.filter(
                      (item) => item.status === 'resolved' || item.status === 'stale' || item.status === 'dismissed',
                    );
                    return (
                      <>
                        {activeItems.length === 0 ? (
                          <p className="text-sm text-slate-500">暂无活跃弱点。</p>
                        ) : (
                          activeItems.map((item) => <WeakPointDetail key={item.id} item={item} />)
                        )}
                        {historyItems.length > 0 && (
                          <div>
                            <button
                              type="button"
                              className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-700"
                              onClick={() => setShowWeakPointHistory((v) => !v)}
                            >
                              {showWeakPointHistory ? (
                                <ChevronUp className="size-3.5" />
                              ) : (
                                <ChevronDown className="size-3.5" />
                              )}
                              历史弱点 ({historyItems.length})
                            </button>
                            {showWeakPointHistory && (
                              <div className="mt-2 grid gap-2">
                                {historyItems.map((item) => (
                                  <WeakPointDetail key={item.id} item={item} />
                                ))}
                              </div>
                            )}
                          </div>
                        )}
                      </>
                    );
                  })()}
                </div>
              ) : (
                <p className="mt-3 text-sm text-slate-500">暂无弱点记录，点击"编辑"添加。</p>
              )}
            </div>

            <div className="border-t border-slate-100 pt-4">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900">长期摘要</h3>
                  <p className="mt-0.5 text-xs text-slate-500">
                    确认简历或面试复盘中的摘要建议后，这里会显示最新内容。
                  </p>
                </div>
                {profile?.memorySummary && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={loading || isSaving() || editingWeakPoints || dirtyFields.length > 0}
                    onClick={() => void forgetSummary()}
                  >
                    清除摘要
                  </Button>
                )}
              </div>
              <p className="mt-3 whitespace-pre-wrap text-sm text-slate-700">
                {profile?.memorySummary || '暂无长期摘要。'}
              </p>
            </div>
          </CardContent>
        </Card>

        <div className={view === 'memory' ? 'grid gap-6 lg:grid-cols-2 items-start' : 'hidden'}>
          {pending.length > 0 && (
            <Card className="border-brand-200 bg-brand-50/30">
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <CardTitle>此前保存的待确认建议（{pending.length}）</CardTitle>
                    <CardDescription className="mt-1">
                      现在开启沉淀即会自动写入；这些是你之前留下的建议，可一键全部写入或逐条忽略。
                    </CardDescription>
                  </div>
                  <Button
                    size="sm"
                    variant="accent"
                    disabled={acceptingAll || dirtyFields.length > 0 || editingWeakPoints}
                    onClick={() => void acceptLegacyPending()}
                  >
                    {acceptingAll ? '写入中…' : '一键全部写入'}
                  </Button>
                </div>
              </CardHeader>
              <CardContent className="grid max-h-96 gap-3 overflow-y-auto pr-1">
                {dirtyFields.length || editingWeakPoints ? (
                  <p className="text-sm text-amber-700">画像有未保存的编辑，请先返回用户画像保存。</p>
                ) : null}
                {pending.map((item) => (
                  <PendingUpdateCard
                    sessionId={sessionId}
                    key={item.id}
                    item={item}
                    onDecided={() => {
                      void loadAll();
                    }}
                  />
                ))}
              </CardContent>
            </Card>
          )}

          <Card className={pending.length ? '' : 'lg:col-span-2'}>
            <CardHeader>
              <CardTitle>更新历史</CardTitle>
              <CardDescription>自动与手动写入长期画像的操作记录，均可回到上方画像字段直接修正。</CardDescription>
            </CardHeader>
            <CardContent className="grid max-h-80 gap-3 overflow-y-auto pr-2">
              {events.length === 0 ? (
                <p className="text-sm text-slate-500">暂无更新历史。</p>
              ) : (
                events.map((event) => (
                  <div key={event.id} className="rounded-xl border border-slate-100 bg-white p-3 text-sm">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-medium text-slate-800">{fieldLabel(event.path)}</span>
                      <Badge variant="secondary">
                        {{ update: '修改', merge: '合并', add: '新增', remove: '移除' }[event.operation] ??
                          event.operation}
                      </Badge>
                    </div>
                    <p className="mt-2 flex items-center gap-1 text-xs text-slate-400">
                      <Clock3 className="size-3" />
                      {fmtTime(event.createdAt)}
                    </p>
                    <div className="mt-2 grid gap-1 text-xs">
                      <p className="text-slate-500">旧值：{formatValue(event.oldValue)}</p>
                      <p className="text-slate-700">新值：{formatValue(event.newValue)}</p>
                    </div>
                    {event.reason ? <p className="mt-2 text-xs text-slate-400">{event.reason}</p> : null}
                  </div>
                ))
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      {resumeDialogOpen ? (
        <div
          className="modal-backdrop-enter fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 px-4 py-6 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          onClick={() => setResumeDialogOpen(false)}
        >
          <div
            className="modal-panel-enter flex max-h-[88vh] w-full max-w-6xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
              <div className="min-w-0">
                <h2 className="text-base font-semibold text-slate-950">历史简历管理</h2>
                <p className="mt-1 text-xs text-slate-500">管理所有上传、生成和归档的简历版本。</p>
              </div>
              <div className="flex items-center gap-2">
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    void loadResumeAssets();
                  }}
                  disabled={resumeAssetsLoading}
                >
                  <RefreshCcw className="size-3.5" />
                  {resumeAssetsLoading ? '加载中' : '刷新'}
                </Button>
                <button
                  type="button"
                  className="rounded-full p-2 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                  onClick={() => setResumeDialogOpen(false)}
                  aria-label="关闭"
                >
                  <X className="size-4" />
                </button>
              </div>
            </div>

            {resumeAssetsError ? (
              <div className="mx-5 mt-4 rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">
                {resumeAssetsError}
              </div>
            ) : null}

            <div className="grid min-h-0 flex-1 gap-0 md:grid-cols-[minmax(280px,0.9fr)_minmax(0,1.1fr)]">
              <div className="min-h-0 overflow-y-auto border-r border-slate-100 p-4">
                {resumeAssetsLoading && resumeAssets.length === 0 ? (
                  <div className="flex items-center gap-2 rounded-2xl border border-slate-100 bg-slate-50 px-4 py-5 text-sm text-slate-500">
                    <RefreshCcw className="size-4 animate-spin" />
                    正在加载历史简历…
                  </div>
                ) : resumeAssets.length === 0 ? (
                  <div className="rounded-2xl border border-dashed border-slate-200 bg-slate-50 px-4 py-8 text-center text-sm text-slate-500">
                    暂无历史简历。
                  </div>
                ) : (
                  <div className="grid gap-3">
                    {resumeAssets.map((asset) => {
                      const isSelected = selectedResumeAsset?.id === asset.id;
                      const isEditing = resumeEditId === asset.id;
                      const busy = resumeActionId === asset.id;
                      return (
                        <article
                          key={asset.id}
                          className={`min-w-0 rounded-2xl border bg-white p-3 transition ${
                            isSelected ? 'border-amber-300 bg-amber-50/50' : 'border-slate-200 hover:border-slate-300'
                          } ${asset.archivedAt ? 'opacity-75' : ''}`}
                        >
                          {isEditing ? (
                            <div className="grid gap-2">
                              <Input
                                value={resumeEditDraft.title}
                                onChange={(event) =>
                                  setResumeEditDraft((draft) => ({ ...draft, title: event.target.value }))
                                }
                                placeholder="简历标题"
                              />
                              <Input
                                value={resumeEditDraft.targetRole}
                                onChange={(event) =>
                                  setResumeEditDraft((draft) => ({ ...draft, targetRole: event.target.value }))
                                }
                                placeholder="目标岗位"
                              />
                              <div className="flex flex-wrap gap-2">
                                <Button
                                  size="sm"
                                  onClick={() => {
                                    void saveResumeAssetMeta(asset.id);
                                  }}
                                  disabled={busy}
                                >
                                  <Save className="size-3.5" />
                                  保存
                                </Button>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => setResumeEditId(null)}
                                  disabled={busy}
                                >
                                  取消
                                </Button>
                              </div>
                            </div>
                          ) : (
                            <>
                              <div className="flex min-w-0 items-start justify-between gap-3">
                                <div className="min-w-0">
                                  <p className="truncate text-sm font-semibold text-slate-950">
                                    {resumeAssetTitle(asset)}
                                  </p>
                                  <div className="mt-1 flex flex-wrap gap-1.5">
                                    <Badge variant={asset.isDefault ? 'success' : 'secondary'}>
                                      {asset.isDefault ? '默认' : resumeSourceLabel(asset.sourceType)}
                                    </Badge>
                                    {asset.archivedAt ? <Badge variant="secondary">已归档</Badge> : null}
                                    {asset.targetRole ? <Badge variant="accent">{asset.targetRole}</Badge> : null}
                                  </div>
                                </div>
                                <button
                                  type="button"
                                  className="rounded-full p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                                  onClick={() => startEditResumeAsset(asset)}
                                  title="编辑标题和目标岗位"
                                >
                                  <Pencil className="size-3.5" />
                                </button>
                              </div>
                              <p className="mt-2 text-xs text-slate-500">
                                {asset.fileName || `#${asset.id}`}
                                {asset.createdAt ? ` · ${asset.createdAt.slice(0, 10)}` : ''}
                              </p>
                              <div className="mt-3 flex flex-wrap gap-2">
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => {
                                    void viewResumeAsset(asset.id);
                                  }}
                                  disabled={busy}
                                >
                                  <Eye className="size-3.5" />
                                  查看
                                </Button>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => {
                                    void setDefaultResume(asset.id);
                                  }}
                                  disabled={busy || asset.isDefault || Boolean(asset.archivedAt)}
                                >
                                  <Star className="size-3.5" />
                                  设默认
                                </Button>
                                <Button
                                  size="sm"
                                  variant="outline"
                                  onClick={() => {
                                    void toggleArchiveResume(asset);
                                  }}
                                  disabled={busy || asset.isDefault}
                                >
                                  <Archive className="size-3.5" />
                                  {asset.archivedAt ? '恢复' : '归档'}
                                </Button>
                              </div>
                            </>
                          )}
                        </article>
                      );
                    })}
                  </div>
                )}
              </div>

              <div className="min-h-0 overflow-y-auto p-5">
                {selectedResumeAsset ? (
                  <div className="grid min-w-0 gap-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="break-words text-lg font-semibold text-slate-950">
                          {resumeAssetTitle(selectedResumeAsset)}
                        </p>
                        <p className="mt-1 text-xs text-slate-500">
                          {resumeSourceLabel(selectedResumeAsset.sourceType)}
                          {selectedResumeAsset.targetRole ? ` · ${selectedResumeAsset.targetRole}` : ''}
                          {selectedResumeAsset.updatedAt
                            ? ` · 更新于 ${selectedResumeAsset.updatedAt.slice(0, 10)}`
                            : ''}
                        </p>
                      </div>
                      {selectedResumeAsset.isDefault ? <Badge variant="success">默认简历</Badge> : null}
                    </div>
                    <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4">
                      <div className="mb-2 flex items-center gap-2 text-sm font-medium text-slate-700">
                        <FileText className="size-4" />
                        正文预览
                      </div>
                      {resumeAssetBody(selectedResumeAsset).trim() ? (
                        <pre className="max-h-[52vh] overflow-y-auto whitespace-pre-wrap break-words rounded-xl bg-white p-4 text-xs leading-5 text-slate-700 [overflow-wrap:anywhere]">
                          {resumeAssetBody(selectedResumeAsset)}
                        </pre>
                      ) : (
                        <p className="rounded-xl bg-white px-4 py-8 text-center text-sm text-slate-400">
                          这条简历没有可预览正文。
                        </p>
                      )}
                    </div>
                  </div>
                ) : (
                  <div className="flex h-full min-h-[360px] flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-slate-50 text-center">
                    <FileText className="size-8 text-slate-300" />
                    <p className="mt-3 text-sm font-medium text-slate-700">选择一条简历查看详情</p>
                    <p className="mt-1 text-xs text-slate-500">可查看正文、编辑元信息、设默认或归档。</p>
                  </div>
                )}
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
