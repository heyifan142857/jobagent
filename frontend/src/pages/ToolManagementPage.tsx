import { useEffect, useMemo, useState, type FormEvent } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  FileUp,
  Globe2,
  Link2,
  Loader2,
  LockKeyhole,
  MoreVertical,
  Pencil,
  Plus,
  Power,
  RefreshCcw,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';

import {
  createRagDocumentImport,
  createRagUrlImport,
  deleteRagCollection,
  fetchAgentTools,
  fetchRagCollections,
  fetchRagImportTask,
  fetchRagImportTasks,
  updateAgentTool,
  updateRagCollection,
  updateRagCollectionDetails,
} from '../lib/api';
import type { AgentToolInfo, RagCollectionInfo, RagImportTask } from '../lib/types';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/card';
import { Input } from '../components/ui/input';
import { Label } from '../components/ui/label';
import { Textarea } from '../components/ui/textarea';
import { cn } from '../lib/utils';

const CATEGORY_LABELS: Record<string, string> = {
  workflow: '工作流',
  query: '检索',
  memory: '记忆',
  utility: '实用',
  other: '其他',
};

const RISK_LABELS: Record<string, string> = {
  low: '低风险',
  medium: '中风险',
  high: '高风险',
};

const RISK_BADGE: Record<string, string> = {
  low: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  medium: 'bg-amber-50 text-amber-700 ring-amber-200',
  high: 'bg-rose-50 text-rose-700 ring-rose-200',
};

function categoryIcon(category: string) {
  if (category === 'query') return Search;
  if (category === 'memory') return LockKeyhole;
  if (category === 'utility') return Wrench;
  return SlidersHorizontal;
}

export function ToolManagementPage() {
  const [tools, setTools] = useState<AgentToolInfo[]>([]);
  const [ragCollections, setRagCollections] = useState<RagCollectionInfo[]>([]);
  const [toolsLoading, setToolsLoading] = useState(true);
  const [ragLoading, setRagLoading] = useState(true);
  const [savingTool, setSavingTool] = useState<string | null>(null);
  const [savingCollection, setSavingCollection] = useState<string | null>(null);
  const [deletingCollection, setDeletingCollection] = useState<string | null>(null);
  const [openCollectionMenu, setOpenCollectionMenu] = useState<string | null>(null);
  const [editingCollection, setEditingCollection] = useState<RagCollectionInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [ragError, setRagError] = useState<string | null>(null);
  const [ragImportTasks, setRagImportTasks] = useState<RagImportTask[]>([]);
  const [activeImportTask, setActiveImportTask] = useState<RagImportTask | null>(null);
  const [ragImportsLoading, setRagImportsLoading] = useState(true);
  const [importDialogOpen, setImportDialogOpen] = useState(false);
  const [importSourceType, setImportSourceType] = useState<'upload' | 'url'>('upload');
  const [collectionName, setCollectionName] = useState('');
  const [description, setDescription] = useState('');
  const [topics, setTopics] = useState('');
  const [rebuild, setRebuild] = useState(false);
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [urlText, setUrlText] = useState('');
  const [importSubmitting, setImportSubmitting] = useState(false);
  const [metadataSaving, setMetadataSaving] = useState(false);
  const [importError, setImportError] = useState<string | null>(null);

  async function loadTools() {
    setToolsLoading(true);
    setError(null);
    try {
      setTools(await fetchAgentTools());
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载工具列表失败');
    } finally {
      setToolsLoading(false);
    }
  }

  async function loadRagCollections() {
    setRagLoading(true);
    setRagError(null);
    try {
      setRagCollections(await fetchRagCollections());
    } catch (err) {
      setRagError(err instanceof Error ? err.message : 'Failed to load RAG databases');
    } finally {
      setRagLoading(false);
    }
  }

  async function loadRagImports() {
    setRagImportsLoading(true);
    try {
      setRagImportTasks(await fetchRagImportTasks());
    } catch (err) {
      setImportError(err instanceof Error ? err.message : 'Failed to load RAG imports');
    } finally {
      setRagImportsLoading(false);
    }
  }

  useEffect(() => {
    void loadTools();
    void loadRagCollections();
    void loadRagImports();
  }, []);

  async function loadAll() {
    await Promise.all([loadTools(), loadRagCollections(), loadRagImports()]);
  }

  const groupedTools = useMemo(() => {
    const groups = new Map<string, AgentToolInfo[]>();
    tools.forEach((tool) => {
      const key = tool.category || 'other';
      groups.set(key, [...(groups.get(key) ?? []), tool]);
    });
    return Array.from(groups.entries());
  }, [tools]);

  const enabledCount = tools.filter((tool) => tool.enabled).length;
  const highRiskCount = tools.filter((tool) => tool.risk === 'high').length;
  const enabledCollectionCount = ragCollections.filter((collection) => collection.enabled).length;
  const loading = toolsLoading || ragLoading;
  const hasActiveImport = ragImportTasks.some((task) => task.status === 'queued' || task.status === 'running');
  const importLocked = importSubmitting || Boolean(activeImportTask && isImportActive(activeImportTask.status));

  useEffect(() => {
    if (!hasActiveImport) {
      return undefined;
    }
    const interval = window.setInterval(() => {
      void loadRagImports();
      void loadRagCollections();
    }, 2500);
    return () => window.clearInterval(interval);
  }, [hasActiveImport]);

  useEffect(() => {
    if (!activeImportTask || !isImportActive(activeImportTask.status)) {
      return undefined;
    }
    const interval = window.setInterval(async () => {
      try {
        const task = await fetchRagImportTask(activeImportTask.taskId);
        setActiveImportTask(task);
        setRagImportTasks((current) => [task, ...current.filter((item) => item.taskId !== task.taskId)].slice(0, 10));
        if (task.status === 'succeeded') {
          await Promise.all([loadRagCollections(), loadRagImports()]);
          window.setTimeout(() => {
            setImportDialogOpen(false);
            resetImportForm();
          }, 900);
        }
      } catch (err) {
        setImportError(err instanceof Error ? err.message : '导入任务状态刷新失败');
      }
    }, 1500);
    return () => window.clearInterval(interval);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeImportTask?.taskId, activeImportTask?.status]);

  async function handleToggle(tool: AgentToolInfo) {
    setSavingTool(tool.name);
    setError(null);
    try {
      const updated = await updateAgentTool(tool.name, !tool.enabled);
      setTools((current) => current.map((item) => (item.name === updated.name ? updated : item)));
    } catch (err) {
      setError(err instanceof Error ? err.message : '更新工具状态失败');
    } finally {
      setSavingTool(null);
    }
  }

  async function handleRagToggle(collection: RagCollectionInfo) {
    setSavingCollection(collection.name);
    setRagError(null);
    try {
      const updated = await updateRagCollection(collection.name, !collection.enabled);
      setRagCollections((current) => current.map((item) => (item.name === updated.name ? updated : item)));
    } catch (err) {
      setRagError(err instanceof Error ? err.message : 'Failed to update RAG database');
    } finally {
      setSavingCollection(null);
    }
  }

  async function handleRagDelete(collection: RagCollectionInfo) {
    setOpenCollectionMenu(null);
    const confirmed = window.confirm(`确定删除知识库 ${collection.name} 吗？这个操作会删除已入库的向量数据。`);
    if (!confirmed) {
      return;
    }
    setDeletingCollection(collection.name);
    setRagError(null);
    try {
      await deleteRagCollection(collection.name);
      setRagCollections((current) => current.filter((item) => item.name !== collection.name));
      await loadRagCollections();
    } catch (err) {
      setRagError(err instanceof Error ? err.message : '删除 RAG database 失败');
    } finally {
      setDeletingCollection(null);
    }
  }

  function openCreateImportDialog() {
    resetImportForm();
    setImportDialogOpen(true);
  }

  function openEditCollectionDialog(collection: RagCollectionInfo) {
    setOpenCollectionMenu(null);
    setEditingCollection(collection);
    setCollectionName(collection.name);
    setDescription(collection.description ?? '');
    setTopics((collection.topics ?? []).join(', '));
    setRebuild(true);
    setSelectedFiles([]);
    setUrlText('');
    setActiveImportTask(null);
    setImportError(null);
    setImportSourceType('upload');
    setImportDialogOpen(true);
  }

  async function handleSaveMetadata() {
    if (!editingCollection) {
      return;
    }
    setMetadataSaving(true);
    setImportError(null);
    try {
      const updated = await updateRagCollectionDetails(editingCollection.name, {
        description,
        topics,
      });
      setRagCollections((current) => current.map((item) => (item.name === updated.name ? updated : item)));
      setImportDialogOpen(false);
      resetImportForm();
    } catch (err) {
      setImportError(err instanceof Error ? err.message : '保存知识库信息失败');
    } finally {
      setMetadataSaving(false);
    }
  }

  function resetImportForm() {
    setCollectionName('');
    setDescription('');
    setTopics('');
    setRebuild(false);
    setSelectedFiles([]);
    setUrlText('');
    setActiveImportTask(null);
    setEditingCollection(null);
    setImportError(null);
  }

  async function handleImportSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setImportSubmitting(true);
    setImportError(null);
    try {
      const name = collectionName.trim();
      let task: RagImportTask;
      if (importSourceType === 'upload') {
        if (selectedFiles.length === 0) {
          throw new Error('请至少选择一个 PDF、DOCX、TXT 或 MD 文件。');
        }
        task = await createRagDocumentImport({
          collectionName: name,
          description,
          topics,
          rebuild,
          files: selectedFiles,
        });
      } else {
        const urls = urlText
          .split(/[\n,，]+/)
          .map((item) => item.trim())
          .filter(Boolean);
        if (urls.length === 0) {
          throw new Error('请至少输入一个网页 URL。');
        }
        task = await createRagUrlImport({
          collectionName: name,
          description,
          topics,
          rebuild,
          urls,
        });
      }
      setRagImportTasks((current) => [task, ...current.filter((item) => item.taskId !== task.taskId)].slice(0, 10));
      setActiveImportTask(task);
      setSelectedFiles([]);
      setUrlText('');
    } catch (err) {
      setImportError(err instanceof Error ? err.message : '提交导入任务失败');
    } finally {
      setImportSubmitting(false);
    }
  }

  return (
    <section className="grid gap-5">
      <div className="flex flex-col gap-3 md:flex-row md:items-end md:justify-between">
        <div>
          <h2 className="text-2xl font-semibold text-slate-950">Agent 工具管理</h2>
          <p className="mt-1 max-w-2xl text-sm leading-6 text-slate-500">
            控制对话 Agent 可调用的工具和 RAG 知识库。岗位匹配、简历、面试等专页仍使用各自固定工具，不受此处开关影响。
          </p>
        </div>
        <Button variant="outline" size="sm" className="w-fit gap-1.5" onClick={() => void loadAll()} disabled={loading}>
          <RefreshCcw className={cn('size-3.5', loading && 'animate-spin')} />
          刷新
        </Button>
      </div>

      <div className="grid gap-3 md:grid-cols-4">
        <MetricCard label="可管理工具" value={tools.length} icon={Wrench} />
        <MetricCard label="对话已启用" value={enabledCount} icon={CheckCircle2} />
        <MetricCard label="启用知识库" value={enabledCollectionCount} icon={Database} />
        <MetricCard label="高风险工具" value={highRiskCount} icon={ShieldAlert} />
      </div>

      {error ? (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
          <AlertTriangle className="size-4" />
          {error}
        </div>
      ) : null}

      <div className="grid gap-4">
        {toolsLoading ? (
          <Card className="rounded-lg">
            <CardContent className="p-6 text-sm text-slate-500">正在加载工具列表…</CardContent>
          </Card>
        ) : groupedTools.map(([category, items]) => {
          const Icon = categoryIcon(category);
          return (
            <Card key={category} className="rounded-lg">
              <CardHeader className="flex-row items-center justify-between gap-4 pb-3">
                <div className="flex items-center gap-3">
                  <span className="flex size-9 items-center justify-center rounded-full bg-slate-100 text-slate-700">
                    <Icon className="size-4" />
                  </span>
                  <div>
                    <CardTitle className="text-base">{CATEGORY_LABELS[category] ?? category}</CardTitle>
                    <CardDescription>
                      已启用 {items.filter((item) => item.enabled).length} / {items.length}
                    </CardDescription>
                  </div>
                </div>
              </CardHeader>
              <CardContent className="grid gap-2">
                {items.map((tool) => (
                  <ToolRow
                    key={tool.name}
                    tool={tool}
                    saving={savingTool === tool.name}
                    onToggle={() => void handleToggle(tool)}
                  />
                ))}
              </CardContent>
            </Card>
          );
        })}
      </div>

      <Card className="rounded-lg">
        <CardHeader className="flex-row items-center justify-between gap-4 pb-3">
          <div className="flex items-center gap-3">
            <span className="flex size-9 items-center justify-center rounded-full bg-slate-100 text-slate-700">
              <Database className="size-4" />
            </span>
            <div>
              <CardTitle className="text-base">RAG Databases</CardTitle>
              <CardDescription>{enabledCollectionCount} enabled of {ragCollections.length}</CardDescription>
            </div>
          </div>
          <Button size="sm" className="gap-1.5" onClick={openCreateImportDialog}>
            <Plus className="size-3.5" />
            Import Database
          </Button>
        </CardHeader>
        <CardContent className="grid gap-2">
          {ragError ? (
            <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
              <AlertTriangle className="size-4" />
              {ragError}
            </div>
          ) : null}
          {ragLoading ? (
            <div className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-500">Loading RAG databases...</div>
          ) : ragCollections.length === 0 ? (
            <div className="rounded-lg border border-dashed border-slate-300 bg-white/70 p-4 text-sm leading-6 text-slate-500">
              No RAG databases found in the configured Chroma store.
            </div>
          ) : ragCollections.map((collection) => (
            <RagCollectionRow
              key={collection.name}
              collection={collection}
              saving={savingCollection === collection.name}
              deleting={deletingCollection === collection.name}
              menuOpen={openCollectionMenu === collection.name}
              onToggle={() => void handleRagToggle(collection)}
              onEdit={() => openEditCollectionDialog(collection)}
              onDelete={() => void handleRagDelete(collection)}
              onMenuToggle={() => setOpenCollectionMenu((current) => (current === collection.name ? null : collection.name))}
            />
          ))}
          <RagImportTaskList tasks={ragImportTasks} loading={ragImportsLoading} />
        </CardContent>
      </Card>

      {importDialogOpen ? (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 p-4" role="presentation">
          <div
            className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-xl bg-white p-5 shadow-2xl shadow-slate-950/20"
            role="dialog"
            aria-modal="true"
            aria-labelledby="rag-import-title"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 id="rag-import-title" className="text-lg font-semibold text-slate-950">Import RAG Database</h3>
                <p className="mt-1 text-sm leading-6 text-slate-500">
                  {editingCollection ? '修改知识库信息，或选择新来源后重新导入。' : '上传文档或导入单页 URL，完成后知识库会自动启用。'}
                </p>
              </div>
              <Button
                variant="ghost"
                size="icon"
                onClick={() => {
                  setImportDialogOpen(false);
                  if (!activeImportTask || !isImportActive(activeImportTask.status)) {
                    resetImportForm();
                  }
                }}
                aria-label="关闭导入弹窗"
              >
                <X className="size-4" />
              </Button>
            </div>

            <form className="mt-5 grid gap-4" onSubmit={(event) => void handleImportSubmit(event)}>
              <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-100 p-1">
                <button
                  type="button"
                  className={cn(
                    'inline-flex h-10 items-center justify-center gap-2 rounded-md text-sm font-medium text-slate-600',
                    importSourceType === 'upload' && 'bg-white text-slate-950 shadow-sm',
                  )}
                  disabled={importLocked}
                  onClick={() => setImportSourceType('upload')}
                >
                  <FileUp className="size-4" />
                  上传文档
                </button>
                <button
                  type="button"
                  className={cn(
                    'inline-flex h-10 items-center justify-center gap-2 rounded-md text-sm font-medium text-slate-600',
                    importSourceType === 'url' && 'bg-white text-slate-950 shadow-sm',
                  )}
                  disabled={importLocked}
                  onClick={() => setImportSourceType('url')}
                >
                  <Link2 className="size-4" />
                  网页 URL
                </button>
              </div>

              <div className="grid gap-3 md:grid-cols-2">
                <div className="grid gap-2">
                  <Label htmlFor="rag-collection-name">Collection name（内部 ID）</Label>
                  <Input
                    id="rag-collection-name"
                    value={collectionName}
                    onChange={(event) => setCollectionName(event.target.value)}
                    placeholder="my_knowledge_base"
                    disabled={importLocked || Boolean(editingCollection)}
                    required
                    minLength={2}
                    maxLength={64}
                    pattern="[A-Za-z0-9_-]+"
                  />
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="rag-topics">Topics（主题标签）</Label>
                  <Input
                    id="rag-topics"
                    value={topics}
                    onChange={(event) => setTopics(event.target.value)}
                    placeholder="简历, 面试, 求职"
                    disabled={importLocked}
                  />
                </div>
              </div>

              <div className="grid gap-2">
                <Label htmlFor="rag-description">Description（说明）</Label>
                <Textarea
                  id="rag-description"
                  className="min-h-24 rounded-xl"
                  value={description}
                  onChange={(event) => setDescription(event.target.value)}
                  placeholder="例如：Java 后端面试资料、目标公司岗位 JD、个人项目文档"
                  disabled={importLocked}
                />
              </div>

              {importSourceType === 'upload' ? (
                <div className="grid gap-2">
                  <Label htmlFor="rag-files">文档</Label>
                  <Input
                    id="rag-files"
                    className="rounded-xl"
                    type="file"
                    multiple
                    accept=".pdf,.docx,.txt,.md,.markdown,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown"
                    onChange={(event) => setSelectedFiles(Array.from(event.target.files ?? []))}
                    disabled={importLocked}
                  />
                  <p className="text-xs text-slate-500">已选择 {selectedFiles.length} 个文件 · 支持 PDF、DOCX、TXT、MD · 单文件 20MB 以内</p>
                </div>
              ) : (
                <div className="grid gap-2">
                  <Label htmlFor="rag-urls">网页 URL</Label>
                  <Textarea
                    id="rag-urls"
                    className="min-h-28 rounded-xl"
                    value={urlText}
                    onChange={(event) => setUrlText(event.target.value)}
                    placeholder="https://example.com/page"
                    disabled={importLocked}
                  />
                </div>
              )}

              <label className="flex items-center gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700">
                <input
                  type="checkbox"
                  className="size-4 rounded border-slate-300"
                  checked={rebuild}
                  onChange={(event) => setRebuild(event.target.checked)}
                  disabled={importLocked}
                />
                导入前重建 collection（会先清空同名知识库）
              </label>

              {activeImportTask ? <ImportTaskProgress task={activeImportTask} /> : null}

              {importError ? (
                <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
                  <AlertTriangle className="size-4" />
                  {importError}
                </div>
              ) : null}

              <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    setImportDialogOpen(false);
                    if (!activeImportTask || !isImportActive(activeImportTask.status)) {
                      resetImportForm();
                    }
                  }}
                >
                  关闭
                </Button>
                {editingCollection ? (
                  <Button type="button" variant="outline" disabled={importLocked || metadataSaving} onClick={() => void handleSaveMetadata()}>
                    {metadataSaving ? <Loader2 className="size-3.5 animate-spin" /> : <Pencil className="size-3.5" />}
                    {metadataSaving ? '保存中' : '保存修改'}
                  </Button>
                ) : null}
                <Button type="submit" disabled={importLocked} className="gap-1.5">
                  {importSubmitting ? <Loader2 className="size-3.5 animate-spin" /> : <Database className="size-3.5" />}
                  {importSubmitting ? '提交中' : activeImportTask && isImportActive(activeImportTask.status) ? '导入中' : editingCollection ? '重新导入' : '开始导入'}
                </Button>
              </div>
            </form>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function MetricCard({ label, value, icon: Icon }: { label: string; value: number; icon: typeof Wrench }) {
  return (
    <Card className="rounded-lg">
      <CardContent className="flex items-center justify-between p-4">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
          <p className="mt-1 text-2xl font-semibold text-slate-950">{value}</p>
        </div>
        <span className="flex size-10 items-center justify-center rounded-full bg-slate-100 text-slate-700">
          <Icon className="size-4" />
        </span>
      </CardContent>
    </Card>
  );
}

function ImportTaskProgress({ task }: { task: RagImportTask }) {
  const progress = task.totalItems > 0 ? Math.round((task.processedItems / task.totalItems) * 100) : 0;
  return (
    <div className="grid gap-2 rounded-lg border border-slate-200 bg-slate-50 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {isImportActive(task.status) ? <Loader2 className="size-4 animate-spin text-slate-600" /> : null}
          <span className="text-sm font-semibold text-slate-950">{taskStatusText(task.status)}</span>
        </div>
        <span className="text-xs text-slate-500">{task.processedItems}/{task.totalItems} 个来源</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-200">
        <div
          className={cn(
            'h-full rounded-full transition-all',
            task.status === 'failed' ? 'bg-rose-500' : task.status === 'succeeded' ? 'bg-emerald-500' : 'bg-slate-900',
          )}
          style={{ width: `${task.status === 'succeeded' ? 100 : Math.min(100, progress)}%` }}
        />
      </div>
      <p className="text-sm leading-6 text-slate-600">
        已解析 {task.documentCount} 个文档，写入 {task.chunkCount} 个 chunks。
        {task.status === 'succeeded' ? ' 导入成功，弹窗将自动关闭。' : ''}
      </p>
      {task.error ? <p className="text-sm leading-6 text-rose-700">{task.error}</p> : null}
    </div>
  );
}

function RagImportTaskList({ tasks, loading }: { tasks: RagImportTask[]; loading: boolean }) {
  if (loading && tasks.length === 0) {
    return null;
  }
  if (tasks.length === 0) {
    return null;
  }
  return (
    <div className="mt-2 grid gap-2 border-t border-slate-200 pt-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-sm font-semibold text-slate-950">最近导入任务</h3>
        {loading ? <Loader2 className="size-4 animate-spin text-slate-400" /> : null}
      </div>
      {tasks.slice(0, 5).map((task) => {
        const progress = task.totalItems > 0 ? Math.round((task.processedItems / task.totalItems) * 100) : 0;
        return (
          <div key={task.taskId} className="grid gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="truncate text-sm font-medium text-slate-900">{task.collectionName}</span>
                <Badge variant={taskStatusVariant(task.status)}>{taskStatusText(task.status)}</Badge>
                <Badge variant="secondary">{task.sourceType === 'url' ? 'URL' : '文档'}</Badge>
              </div>
              <span className="text-xs text-slate-500">
                {task.processedItems}/{task.totalItems} 个来源 · {task.chunkCount} chunks
              </span>
            </div>
            {(task.status === 'queued' || task.status === 'running') ? (
              <div className="h-1.5 overflow-hidden rounded-full bg-slate-200">
                <div className="h-full rounded-full bg-slate-900 transition-all" style={{ width: `${Math.min(100, progress)}%` }} />
              </div>
            ) : null}
            {task.error ? <p className="text-sm leading-6 text-rose-700">{task.error}</p> : null}
          </div>
        );
      })}
    </div>
  );
}

function isImportActive(status: string): boolean {
  return status === 'queued' || status === 'running';
}

function taskStatusText(status: string): string {
  if (status === 'queued') return '排队中';
  if (status === 'running') return '导入中';
  if (status === 'succeeded') return '已完成';
  if (status === 'failed') return '失败';
  return status;
}

function taskStatusVariant(status: string): 'secondary' | 'success' | 'warning' {
  if (status === 'succeeded') return 'success';
  if (status === 'failed') return 'warning';
  return 'secondary';
}

function RagCollectionRow({
  collection,
  saving,
  deleting,
  menuOpen,
  onToggle,
  onEdit,
  onDelete,
  onMenuToggle,
}: {
  collection: RagCollectionInfo;
  saving: boolean;
  deleting: boolean;
  menuOpen: boolean;
  onToggle: () => void;
  onEdit: () => void;
  onDelete: () => void;
  onMenuToggle: () => void;
}) {
  const topics = collection.topics ?? [];
  return (
    <div className="grid gap-3 rounded-lg border border-slate-200 bg-white p-4 md:grid-cols-[1fr_auto] md:items-center">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold text-slate-950">{collection.name}</h3>
          {collection.isDefault ? <Badge variant="accent">default</Badge> : null}
          <Badge variant={collection.enabled ? 'success' : 'secondary'}>
            {collection.enabled ? 'enabled' : 'disabled'}
          </Badge>
        </div>
        {collection.description ? (
          <p className="mt-2 text-sm leading-6 text-slate-600">{collection.description}</p>
        ) : null}
        {topics.length > 0 ? (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {topics.slice(0, 8).map((topic) => (
              <Badge key={topic} variant="secondary">{topic}</Badge>
            ))}
          </div>
        ) : null}
        <p className="mt-2 text-sm leading-6 text-slate-500">
          {collection.documentCount.toLocaleString()} stored chunks
          {collection.source ? ` · ${collection.source}` : ''}
        </p>
      </div>
      <div className="flex items-center gap-2 md:justify-end">
        <Button
          variant={collection.enabled ? 'default' : 'outline'}
          size="sm"
          className="w-full gap-1.5 md:w-28"
          onClick={onToggle}
          disabled={saving || deleting}
          aria-label={`Toggle RAG database ${collection.name}`}
        >
          <Power className="size-3.5" />
          {saving ? 'Saving' : collection.enabled ? 'Enabled' : 'Disabled'}
        </Button>
        <div className="relative">
          <Button
            variant="outline"
            size="icon"
            onClick={onMenuToggle}
            disabled={saving || deleting}
            aria-label={`More actions for RAG database ${collection.name}`}
          >
            {deleting ? <Loader2 className="size-4 animate-spin" /> : <MoreVertical className="size-4" />}
          </Button>
          {menuOpen ? (
            <div className="absolute right-0 top-11 z-20 w-44 overflow-hidden rounded-lg border border-slate-200 bg-white py-1 shadow-xl shadow-slate-950/10">
              <button
                type="button"
                className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-slate-700 hover:bg-slate-50"
                onClick={onEdit}
              >
                <Pencil className="size-4" />
                编辑/重新导入
              </button>
              <button
                type="button"
                className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-rose-700 hover:bg-rose-50"
                onClick={onDelete}
                aria-label={`Delete RAG database ${collection.name}`}
              >
                <Trash2 className="size-4" />
                删除
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function ToolRow({ tool, saving, onToggle }: { tool: AgentToolInfo; saving: boolean; onToggle: () => void }) {
  return (
    <div className="grid gap-3 rounded-lg border border-slate-200 bg-white p-4 md:grid-cols-[1fr_auto] md:items-center">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold text-slate-950">{tool.displayName}</h3>
          <Badge variant="secondary">{tool.name}</Badge>
          <span className={cn('rounded-full px-2 py-0.5 text-xs font-medium ring-1', RISK_BADGE[tool.risk] ?? RISK_BADGE.low)}>
            {RISK_LABELS[tool.risk] ?? tool.risk}
          </span>
          {tool.requiresConfirmation ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2 py-0.5 text-xs font-medium text-rose-700 ring-1 ring-rose-200">
              <ShieldAlert className="size-3" />
              需确认
            </span>
          ) : null}
          {tool.tags.includes('external') ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-xs font-medium text-sky-700 ring-1 ring-sky-200">
              <Globe2 className="size-3" />
              外部
            </span>
          ) : null}
        </div>
        <p className="mt-2 line-clamp-2 text-sm leading-6 text-slate-500">{tool.description}</p>
      </div>
      <Button
        variant={tool.enabled ? 'default' : 'outline'}
        size="sm"
        className="w-full gap-1.5 md:w-28"
        onClick={onToggle}
        disabled={saving}
      >
        <Power className="size-3.5" />
        {saving ? '保存中' : tool.enabled ? '已启用' : '已禁用'}
      </Button>
    </div>
  );
}
