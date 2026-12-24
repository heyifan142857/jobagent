import { useEffect, useMemo, useState, type FormEvent } from 'react';
import * as Collapsible from '@radix-ui/react-collapsible';
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  Database,
  FileUp,
  Globe2,
  Info,
  Link2,
  Loader2,
  MoreVertical,
  Pencil,
  Plus,
  RefreshCcw,
  Search,
  ShieldAlert,
  SlidersHorizontal,
  Trash2,
  Workflow,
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
import { Switch } from '../components/ui/switch';
import { CATEGORY_ORDER, categoryCopy, describeAgentTool } from '@/features/settings/toolCopy';
import { cn } from '../lib/utils';

const RISK_LABELS: Record<string, string> = {
  low: '低风险',
  medium: '中风险',
  high: '高风险',
};

const RISK_BADGE: Record<string, string> = {
  low: 'bg-emerald-50 text-emerald-700 ring-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:ring-emerald-500/25',
  medium: 'bg-amber-50 text-amber-700 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-300 dark:ring-amber-500/25',
  high: 'bg-rose-50 text-rose-700 ring-rose-200 dark:bg-rose-500/10 dark:text-rose-300 dark:ring-rose-500/25',
};

const CATEGORY_ICONS = {
  workflow: Workflow,
  query: Search,
  memory: Database,
  utility: Wrench,
  other: SlidersHorizontal,
};

export function ToolManagementPage() {
  return <ToolManagementPanel />;
}

export function ToolManagementPanel({ embedded = false }: { embedded?: boolean }) {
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
  const [toolQuery, setToolQuery] = useState('');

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
      setRagError(err instanceof Error ? err.message : '加载知识库列表失败');
    } finally {
      setRagLoading(false);
    }
  }

  async function loadRagImports() {
    setRagImportsLoading(true);
    try {
      setRagImportTasks(await fetchRagImportTasks());
    } catch (err) {
      setImportError(err instanceof Error ? err.message : '加载知识库导入记录失败');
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
    const keyword = toolQuery.trim().toLowerCase();
    const groups = new Map<string, AgentToolInfo[]>();
    tools.forEach((tool) => {
      const copy = describeAgentTool(tool);
      if (
        keyword &&
        !`${tool.name} ${copy.title} ${copy.summary} ${tool.tags.join(' ')}`.toLowerCase().includes(keyword)
      ) {
        return;
      }
      const key = tool.category || 'other';
      groups.set(key, [...(groups.get(key) ?? []), tool]);
    });
    return Array.from(groups.entries()).sort(([a], [b]) => {
      const ai = CATEGORY_ORDER.indexOf(a);
      const bi = CATEGORY_ORDER.indexOf(b);
      return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi);
    });
  }, [toolQuery, tools]);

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
      setRagError(err instanceof Error ? err.message : '更新知识库状态失败');
    } finally {
      setSavingCollection(null);
    }
  }

  async function handleRagDelete(collection: RagCollectionInfo) {
    setOpenCollectionMenu(null);
    const confirmed = window.confirm(
      `确定删除知识库「${collection.name}」吗？已入库的向量数据会一并删除，此操作不可撤销。`,
    );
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
      setRagError(err instanceof Error ? err.message : '删除知识库失败');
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
          throw new Error('请至少输入一个有效的网页链接。');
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
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-lg font-semibold text-slate-950 dark:text-slate-100">
            {embedded ? '工具与知识库' : '工具管理'}
          </h2>
          <p className="mt-1 max-w-3xl text-xs leading-5 text-slate-500 dark:text-slate-400">
            这里的开关只影响对话中的 Agent；岗位匹配、简历优化和模拟面试专页使用各自固定流程，不受开关影响。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute left-3 top-1/2 size-3.5 -translate-y-1/2 text-slate-400" />
            <Input
              value={toolQuery}
              onChange={(event) => setToolQuery(event.target.value)}
              placeholder="搜索工具名称或用途…"
              aria-label="搜索工具"
              className="h-9 pl-8 text-xs"
            />
          </div>
          <Button
            variant="outline"
            size="sm"
            className="shrink-0 gap-1.5"
            onClick={() => void loadAll()}
            disabled={loading}
          >
            <RefreshCcw className={cn('size-3.5', loading && 'animate-spin')} />
            刷新
          </Button>
        </div>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard label="可管理工具" value={tools.length} hint="对话可调用的工具总数" icon={Wrench} />
        <MetricCard
          label="已启用工具"
          value={enabledCount}
          hint="当前允许对话 Agent 使用"
          icon={CheckCircle2}
          tone="emerald"
        />
        <MetricCard
          label="已启用知识库"
          value={enabledCollectionCount}
          hint={`共 ${ragCollections.length} 个知识库`}
          icon={Database}
          tone="brand"
        />
        <MetricCard label="高风险工具" value={highRiskCount} hint="执行前会要求你确认" icon={ShieldAlert} tone="rose" />
      </div>

      {error ? (
        <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:border-rose-500/25 dark:bg-rose-500/10 dark:text-rose-300">
          <AlertTriangle className="size-4 shrink-0" />
          {error}
        </div>
      ) : null}

      <div className="grid gap-3">
        {toolsLoading ? (
          <Card className="rounded-xl">
            <CardContent className="flex items-center gap-2 p-6 text-sm text-slate-500">
              <Loader2 className="size-4 animate-spin" />
              正在加载工具列表…
            </CardContent>
          </Card>
        ) : groupedTools.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-300 bg-white/70 p-6 text-center text-sm text-slate-500 dark:border-slate-700 dark:bg-slate-900/60 dark:text-slate-400">
            没有找到与「{toolQuery}」匹配的工具，换个关键词试试。
          </div>
        ) : (
          groupedTools.map(([category, items]) => (
            <CategoryToolGroup
              key={category}
              category={category}
              items={items}
              savingTool={savingTool}
              onToggle={(tool) => void handleToggle(tool)}
            />
          ))
        )}
      </div>

      <Card className="rounded-xl">
        <CardHeader className="flex-row items-center justify-between gap-4 pb-3">
          <div className="flex items-center gap-3">
            <span className="flex size-9 items-center justify-center rounded-xl bg-brand-50 text-brand-600 ring-1 ring-brand-100 dark:bg-brand-500/10 dark:text-brand-300 dark:ring-brand-500/20">
              <Database className="size-4" />
            </span>
            <div>
              <CardTitle className="text-base">知识库管理</CardTitle>
              <CardDescription>
                供「知识库检索」工具查询的向量资料库 · 已启用 {enabledCollectionCount} / {ragCollections.length}
              </CardDescription>
            </div>
          </div>
          <Button size="sm" variant="accent" className="gap-1.5" onClick={openCreateImportDialog}>
            <Plus className="size-3.5" />
            导入知识库
          </Button>
        </CardHeader>
        <CardContent className="grid gap-2.5">
          {ragError ? (
            <div className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:border-rose-500/25 dark:bg-rose-500/10 dark:text-rose-300">
              <AlertTriangle className="size-4" />
              {ragError}
            </div>
          ) : null}
          {ragLoading ? (
            <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-400">
              <Loader2 className="size-4 animate-spin" />
              正在加载知识库…
            </div>
          ) : ragCollections.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-300 bg-white/70 p-5 text-center text-xs leading-6 text-slate-500 dark:border-slate-700 dark:bg-slate-900/60 dark:text-slate-400">
              <p className="font-medium text-slate-700 dark:text-slate-200">未找到可用知识库</p>
              <p className="mt-0.5">点击右上角「导入知识库」，上传文档或导入网页后即可在这里管理。</p>
            </div>
          ) : (
            ragCollections.map((collection) => (
              <RagCollectionRow
                key={collection.name}
                collection={collection}
                saving={savingCollection === collection.name}
                deleting={deletingCollection === collection.name}
                menuOpen={openCollectionMenu === collection.name}
                onToggle={() => void handleRagToggle(collection)}
                onEdit={() => openEditCollectionDialog(collection)}
                onDelete={() => void handleRagDelete(collection)}
                onMenuToggle={() =>
                  setOpenCollectionMenu((current) => (current === collection.name ? null : collection.name))
                }
              />
            ))
          )}
          <RagImportTaskList tasks={ragImportTasks} loading={ragImportsLoading} />
        </CardContent>
      </Card>

      {importDialogOpen ? (
        <div
          className="modal-backdrop-enter fixed inset-0 z-50 flex items-center justify-center bg-slate-950/40 p-4"
          role="presentation"
        >
          <div
            className="modal-panel-enter max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-xl bg-white p-5 shadow-2xl shadow-slate-950/20 dark:bg-slate-900"
            role="dialog"
            aria-modal="true"
            aria-labelledby="rag-import-title"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <h3 id="rag-import-title" className="text-lg font-semibold text-slate-950 dark:text-slate-100">
                  {editingCollection ? '编辑知识库' : '导入知识库'}
                </h3>
                <p className="mt-1 text-xs leading-5 text-slate-500 dark:text-slate-400">
                  {editingCollection
                    ? '修改知识库的说明与标签，或选择新的文档、网页重新导入内容。'
                    : '上传本地文档或粘贴网页链接，解析入库后会自动启用。'}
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
                  <Label htmlFor="rag-collection-name">知识库名称（英文标识）</Label>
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
                  <p className="text-[11px] text-slate-400">2–64 位字母、数字、下划线或短横线，创建后不可修改</p>
                </div>
                <div className="grid gap-2">
                  <Label htmlFor="rag-topics">主题标签（逗号分隔）</Label>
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
                <Label htmlFor="rag-description">知识库简介</Label>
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
                  <Label htmlFor="rag-files">上传文档</Label>
                  <Input
                    id="rag-files"
                    className="rounded-xl"
                    type="file"
                    multiple
                    accept=".pdf,.docx,.txt,.md,.markdown,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain,text/markdown"
                    onChange={(event) => setSelectedFiles(Array.from(event.target.files ?? []))}
                    disabled={importLocked}
                  />
                  <p className="text-xs text-slate-500">
                    已选择 {selectedFiles.length} 个文件 · 支持 PDF、DOCX、TXT、MD · 单文件 20MB 以内
                  </p>
                </div>
              ) : (
                <div className="grid gap-2">
                  <Label htmlFor="rag-urls">网页链接（每行一个）</Label>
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
                导入前清空同名知识库（覆盖原有内容，重新建库）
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
                  <Button
                    type="button"
                    variant="outline"
                    disabled={importLocked || metadataSaving}
                    onClick={() => void handleSaveMetadata()}
                  >
                    {metadataSaving ? <Loader2 className="size-3.5 animate-spin" /> : <Pencil className="size-3.5" />}
                    {metadataSaving ? '保存中' : '保存修改'}
                  </Button>
                ) : null}
                <Button type="submit" disabled={importLocked} className="gap-1.5">
                  {importSubmitting ? <Loader2 className="size-3.5 animate-spin" /> : <Database className="size-3.5" />}
                  {importSubmitting
                    ? '提交中'
                    : activeImportTask && isImportActive(activeImportTask.status)
                      ? '导入中'
                      : editingCollection
                        ? '重新导入'
                        : '开始导入'}
                </Button>
              </div>
            </form>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function MetricCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = 'slate',
}: {
  label: string;
  value: number;
  hint: string;
  icon: typeof Wrench;
  tone?: 'slate' | 'emerald' | 'brand' | 'rose';
}) {
  const toneClass = {
    slate: 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300',
    emerald: 'bg-emerald-50 text-emerald-600 dark:bg-emerald-500/10 dark:text-emerald-300',
    brand: 'bg-brand-50 text-brand-600 dark:bg-brand-500/10 dark:text-brand-300',
    rose: 'bg-rose-50 text-rose-600 dark:bg-rose-500/10 dark:text-rose-300',
  }[tone];
  return (
    <Card className="rounded-xl">
      <CardContent className="flex items-start justify-between p-4">
        <div>
          <p className="text-xs font-medium text-slate-500 dark:text-slate-400">{label}</p>
          <p className="mt-1 text-2xl font-semibold text-slate-950 tabular-nums dark:text-slate-100">{value}</p>
          <p className="mt-1 text-[11px] text-slate-400">{hint}</p>
        </div>
        <span className={cn('flex size-9 items-center justify-center rounded-xl', toneClass)}>
          <Icon className="size-4" />
        </span>
      </CardContent>
    </Card>
  );
}

function CategoryToolGroup({
  category,
  items,
  savingTool,
  onToggle,
}: {
  category: string;
  items: AgentToolInfo[];
  savingTool: string | null;
  onToggle: (tool: AgentToolInfo) => void;
}) {
  const [open, setOpen] = useState(true);
  const Icon = CATEGORY_ICONS[category as keyof typeof CATEGORY_ICONS] ?? SlidersHorizontal;
  const meta = categoryCopy(category);

  return (
    <Collapsible.Root open={open} onOpenChange={setOpen}>
      <Card className="overflow-hidden rounded-xl">
        <Collapsible.Trigger className="group flex w-full items-center justify-between gap-4 px-4 py-3.5 text-left transition-colors duration-200 hover:bg-slate-50/80 dark:hover:bg-slate-800/40">
          <span className="flex min-w-0 items-center gap-3">
            <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-600 transition-colors group-hover:bg-brand-50 group-hover:text-brand-600 dark:bg-slate-800 dark:text-slate-300 dark:group-hover:bg-brand-500/10 dark:group-hover:text-brand-300">
              <Icon className="size-4" />
            </span>
            <span className="min-w-0">
              <span className="block text-sm font-semibold text-slate-900 dark:text-slate-100">{meta.label}</span>
              <span className="mt-0.5 block text-xs text-slate-500 dark:text-slate-400">{meta.description}</span>
            </span>
          </span>
          <span className="flex shrink-0 items-center gap-3">
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs text-slate-600 tabular-nums dark:bg-slate-800 dark:text-slate-300">
              启用 {items.filter((item) => item.enabled).length} / {items.length}
            </span>
            <ChevronDown
              className={cn(
                'size-4 text-slate-400 transition-transform duration-300 group-hover:text-slate-600',
                open && 'rotate-180',
              )}
            />
          </span>
        </Collapsible.Trigger>
        <Collapsible.Content className="collapsible-content overflow-hidden border-t border-slate-100 dark:border-slate-800">
          <div className="grid gap-2 p-3">
            {items.map((tool) => (
              <ToolRow key={tool.name} tool={tool} saving={savingTool === tool.name} onToggle={() => onToggle(tool)} />
            ))}
          </div>
        </Collapsible.Content>
      </Card>
    </Collapsible.Root>
  );
}

function ImportTaskProgress({ task }: { task: RagImportTask }) {
  const progress = task.totalItems > 0 ? Math.round((task.processedItems / task.totalItems) * 100) : 0;
  return (
    <div className="grid gap-2 rounded-xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-950/50">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          {isImportActive(task.status) ? <Loader2 className="size-4 animate-spin text-brand-600" /> : null}
          <span className="text-sm font-semibold text-slate-950 dark:text-slate-100">
            {taskStatusText(task.status)}
          </span>
        </div>
        <span className="text-xs text-slate-500 tabular-nums dark:text-slate-400">
          已处理 {task.processedItems}/{task.totalItems} 个来源
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
        <div
          className={cn(
            'h-full rounded-full transition-all duration-500',
            task.status === 'failed' ? 'bg-rose-500' : task.status === 'succeeded' ? 'bg-emerald-500' : 'bg-brand-500',
          )}
          style={{ width: `${task.status === 'succeeded' ? 100 : Math.min(100, progress)}%` }}
        />
      </div>
      <p className="text-xs leading-5 text-slate-600 dark:text-slate-400">
        已解析 {task.documentCount} 份文档，写入 {task.chunkCount.toLocaleString()} 个向量片段。
        {task.status === 'succeeded' ? ' 导入成功，弹窗将自动关闭。' : ''}
      </p>
      {task.error ? <p className="text-xs leading-5 text-rose-600 dark:text-rose-300">{task.error}</p> : null}
    </div>
  );
}

function RagImportTaskList({ tasks, loading }: { tasks: RagImportTask[]; loading: boolean }) {
  const [open, setOpen] = useState(false);
  const hasActiveTask = tasks.some((task) => isImportActive(task.status));
  useEffect(() => {
    if (hasActiveTask) setOpen(true);
  }, [hasActiveTask]);

  if (tasks.length === 0) {
    return null;
  }
  return (
    <Collapsible.Root
      open={open}
      onOpenChange={setOpen}
      className="mt-1 border-t border-slate-100 pt-3 dark:border-slate-800"
    >
      <Collapsible.Trigger className="flex w-full items-center justify-between rounded-lg px-1 py-1.5 text-xs font-medium text-slate-600 transition-colors hover:text-slate-900 dark:text-slate-300 dark:hover:text-slate-100">
        <span className="inline-flex items-center gap-2">
          最近导入记录（{tasks.length}）
          {loading || tasks.some((task) => isImportActive(task.status)) ? (
            <Loader2 className="size-3 animate-spin text-slate-400" />
          ) : null}
        </span>
        <span className="inline-flex items-center gap-1 text-slate-400">
          {open ? '收起' : '展开'}
          <ChevronDown className={cn('size-3.5 transition-transform duration-200', open && 'rotate-180')} />
        </span>
      </Collapsible.Trigger>
      <Collapsible.Content className="collapsible-content overflow-hidden">
        <div className="mt-2 grid gap-2">
          {tasks.slice(0, 5).map((task) => {
            const progress = task.totalItems > 0 ? Math.round((task.processedItems / task.totalItems) * 100) : 0;
            return (
              <div
                key={task.taskId}
                className="grid gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3 dark:border-slate-800 dark:bg-slate-950/40"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-2">
                    <span className="truncate text-xs font-semibold text-slate-900 dark:text-slate-100">
                      {task.collectionName}
                    </span>
                    <Badge variant={taskStatusVariant(task.status)}>{taskStatusText(task.status)}</Badge>
                    <Badge variant="secondary">{task.sourceType === 'url' ? '网页链接' : '本地文档'}</Badge>
                  </div>
                  <span className="text-[11px] text-slate-500 tabular-nums dark:text-slate-400">
                    {task.processedItems}/{task.totalItems} 个来源 · {task.chunkCount} 个片段
                  </span>
                </div>
                {isImportActive(task.status) ? (
                  <div className="h-1.5 overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
                    <div
                      className="h-full rounded-full bg-brand-500 transition-all duration-500"
                      style={{ width: `${Math.min(100, progress)}%` }}
                    />
                  </div>
                ) : null}
                {task.error ? <p className="text-xs leading-5 text-rose-600 dark:text-rose-300">{task.error}</p> : null}
              </div>
            );
          })}
        </div>
      </Collapsible.Content>
    </Collapsible.Root>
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

function sourceLabel(source?: string): string {
  if (!source) return '本地知识库';
  if (source === 'user_import') return '手动导入';
  if (source === 'default' || source === 'builtin') return '内置资料';
  return source;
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
  const [open, setOpen] = useState(false);
  const topics = collection.topics ?? [];

  return (
    <Collapsible.Root
      open={open}
      onOpenChange={setOpen}
      className={cn(
        'rounded-xl border transition-colors duration-200',
        open
          ? 'border-brand-200 bg-white dark:border-brand-500/30 dark:bg-slate-900'
          : 'border-slate-200/80 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900/70 dark:hover:border-slate-700',
      )}
    >
      <div className="flex items-center gap-3 p-3.5">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-xl bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
          <Database className="size-4" />
        </span>
        <Collapsible.Trigger
          aria-label={`查看知识库 ${collection.name} 详情`}
          className="min-w-0 flex-1 text-left focus-visible:outline-none"
        >
          <span className="flex flex-wrap items-center gap-1.5">
            <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">{collection.name}</span>
            {collection.isDefault ? <Badge variant="accent">默认</Badge> : null}
            <Badge variant={collection.enabled ? 'success' : 'secondary'}>
              {collection.enabled ? '已启用' : '已停用'}
            </Badge>
          </span>
          <span className="mt-1 block line-clamp-1 text-xs leading-5 text-slate-500 dark:text-slate-400">
            {collection.description || '暂无简介，可在右侧菜单中编辑资料补充用途说明。'}
          </span>
          <span className="mt-1 block text-[11px] text-slate-400">
            {collection.documentCount.toLocaleString()} 个向量片段 · {topics.length} 个主题标签 ·{' '}
            {open ? '点击收起详情' : '点击展开详情'}
          </span>
        </Collapsible.Trigger>
        <div className="flex shrink-0 items-center gap-2.5">
          {saving ? <Loader2 className="size-3.5 animate-spin text-slate-400" /> : null}
          <Switch
            checked={collection.enabled}
            onCheckedChange={onToggle}
            disabled={saving || deleting}
            aria-label={`启用或停用知识库 ${collection.name}`}
          />
          <div className="relative">
            <Button
              variant="ghost"
              size="icon"
              className="size-8"
              onClick={onMenuToggle}
              disabled={saving || deleting}
              aria-label={`更多操作 ${collection.name}`}
            >
              {deleting ? <Loader2 className="size-4 animate-spin" /> : <MoreVertical className="size-4" />}
            </Button>
            {menuOpen ? (
              <div className="absolute right-0 top-10 z-20 w-44 overflow-hidden rounded-xl border border-slate-200 bg-white py-1 shadow-xl shadow-slate-950/10 dark:border-slate-700 dark:bg-slate-900">
                <button
                  type="button"
                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-800"
                  onClick={onEdit}
                >
                  <Pencil className="size-3.5" />
                  编辑资料 / 重新导入
                </button>
                <button
                  type="button"
                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs text-rose-600 hover:bg-rose-50 dark:text-rose-300 dark:hover:bg-rose-500/10"
                  onClick={onDelete}
                  aria-label={`删除知识库 ${collection.name}`}
                >
                  <Trash2 className="size-3.5" />
                  删除知识库
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </div>

      <Collapsible.Content className="collapsible-content overflow-hidden">
        <div className="ja-detail-in mx-3.5 mb-3.5 space-y-3 rounded-xl bg-slate-50 p-3 text-xs dark:bg-slate-950/60">
          <div>
            <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">主题标签</p>
            {topics.length ? (
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {topics.map((topic) => (
                  <Badge key={topic} variant="secondary">
                    {topic}
                  </Badge>
                ))}
              </div>
            ) : (
              <p className="mt-1 text-slate-400">未设置主题标签</p>
            )}
          </div>
          <div className="flex flex-wrap gap-x-6 gap-y-1 border-t border-slate-200/70 pt-2 text-[11px] text-slate-500 dark:border-slate-800 dark:text-slate-400">
            <span>
              内部标识：<code className="font-mono text-slate-700 dark:text-slate-200">{collection.name}</code>
            </span>
            <span>数据来源：{sourceLabel(collection.source)}</span>
            {typeof collection.metadata.kind === 'string' && collection.metadata.kind ? (
              <span>
                类型标记：<code className="font-mono">{collection.metadata.kind}</code>
              </span>
            ) : null}
          </div>
        </div>
      </Collapsible.Content>
    </Collapsible.Root>
  );
}

function ToolRow({ tool, saving, onToggle }: { tool: AgentToolInfo; saving: boolean; onToggle: () => void }) {
  const [open, setOpen] = useState(false);
  const copy = describeAgentTool(tool);
  const Icon = CATEGORY_ICONS[tool.category as keyof typeof CATEGORY_ICONS] ?? SlidersHorizontal;

  return (
    <Collapsible.Root
      open={open}
      onOpenChange={setOpen}
      className={cn(
        'rounded-xl border transition-colors duration-200',
        open
          ? 'border-brand-200 bg-white shadow-xs dark:border-brand-500/30 dark:bg-slate-900'
          : 'border-slate-200/80 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900/70 dark:hover:border-slate-700',
        !tool.enabled && !open && 'bg-slate-50/60 dark:bg-slate-900/40',
      )}
    >
      <div className="flex items-center gap-3 px-3.5 py-3">
        <span
          className={cn(
            'flex size-9 shrink-0 items-center justify-center rounded-xl ring-1 transition-colors',
            tool.enabled
              ? 'bg-brand-50/70 text-brand-600 ring-brand-100 dark:bg-brand-500/10 dark:text-brand-300 dark:ring-brand-500/20'
              : 'bg-slate-100 text-slate-400 ring-slate-200/60 dark:bg-slate-800 dark:text-slate-500 dark:ring-slate-700',
          )}
        >
          <Icon className="size-4" />
        </span>

        <Collapsible.Trigger
          aria-label={`查看工具 ${copy.title} 详情`}
          className="min-w-0 flex-1 text-left focus-visible:outline-none"
        >
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="text-sm font-semibold text-slate-900 dark:text-slate-100">{copy.title}</span>
            <ChevronDown
              className={cn(
                'size-3.5 text-slate-400 transition-transform duration-200',
                open && 'rotate-180 text-brand-600',
              )}
            />
            {tool.requiresConfirmation ? (
              <span className="inline-flex items-center gap-1 rounded-md bg-rose-50 px-1.5 py-0.5 text-[10px] font-medium text-rose-600 ring-1 ring-inset ring-rose-200/80 dark:bg-rose-500/10 dark:text-rose-300 dark:ring-rose-500/25">
                <ShieldAlert className="size-2.5" />
                需确认
              </span>
            ) : null}
            {tool.tags.includes('external') ? (
              <span className="inline-flex items-center gap-1 rounded-md bg-sky-50 px-1.5 py-0.5 text-[10px] font-medium text-sky-600 ring-1 ring-inset ring-sky-200/80 dark:bg-sky-500/10 dark:text-sky-300 dark:ring-sky-500/25">
                <Globe2 className="size-2.5" />
                外部平台
              </span>
            ) : null}
            <span
              className={cn(
                'rounded-md px-1.5 py-0.5 text-[10px] font-medium ring-1 ring-inset',
                RISK_BADGE[tool.risk] ?? RISK_BADGE.low,
              )}
            >
              {RISK_LABELS[tool.risk] ?? tool.risk}
            </span>
          </span>
          <span
            className={cn('mt-1 block text-xs leading-5 text-slate-500 dark:text-slate-400', !open && 'line-clamp-1')}
          >
            {copy.summary}
          </span>
        </Collapsible.Trigger>

        <div className="flex shrink-0 items-center gap-2">
          {saving ? (
            <Loader2 className="size-3.5 animate-spin text-slate-400" />
          ) : (
            <span className="hidden text-[11px] text-slate-400 sm:inline">{tool.enabled ? '启用中' : '已停用'}</span>
          )}
          <Switch
            checked={tool.enabled}
            onCheckedChange={onToggle}
            disabled={saving}
            aria-label={`启用或停用工具 ${copy.title}`}
          />
        </div>
      </div>

      <Collapsible.Content className="collapsible-content overflow-hidden">
        <div className="mx-3.5 mb-3 grid gap-2 border-t border-slate-100 pt-2.5 sm:grid-cols-2 dark:border-slate-800">
          <div className="rounded-lg bg-emerald-50/60 p-2.5 dark:bg-emerald-500/[0.07]">
            <p className="flex items-center gap-1.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
              <CheckCircle2 className="size-3" />
              适用场景
            </p>
            <p className="mt-1 text-xs leading-5 text-slate-600 dark:text-slate-300">
              {copy.useWhen || '未提供具体说明。'}
            </p>
          </div>
          <div className="rounded-lg bg-amber-50/60 p-2.5 dark:bg-amber-500/[0.07]">
            <p className="flex items-center gap-1.5 text-[11px] font-semibold text-amber-700 dark:text-amber-300">
              <Info className="size-3" />
              不适用场景
            </p>
            <p className="mt-1 text-xs leading-5 text-slate-600 dark:text-slate-300">
              {copy.avoidWhen || '无特殊限制，按实际需要调用。'}
            </p>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5 text-[10px] text-slate-400 sm:col-span-2">
            <span>
              工具标识：<code className="font-mono text-slate-500 dark:text-slate-300">{tool.name}</code>
            </span>
            <span>
              {tool.llmExposed ? '模型可自主判断调用' : '仅内部流程调用'} ·{' '}
              {tool.requiresConfirmation ? '执行前需手动确认' : '开启后可直接调用'}
            </span>
          </div>
        </div>
      </Collapsible.Content>
    </Collapsible.Root>
  );
}
