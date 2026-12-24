import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Check,
  Cpu,
  Database,
  HardDrive,
  Info,
  Keyboard,
  Loader2,
  MessageSquare,
  Monitor,
  Moon,
  Palette,
  RefreshCcw,
  RotateCcw,
  SlidersHorizontal,
  Sun,
  Trash2,
  Wrench,
} from 'lucide-react';

import { ToolManagementPanel } from './ToolManagementPage';
import { fetchRuntimeStatus } from '@/lib/api';
import { useChatContext } from '@/lib/chatContext';
import { ACCENT_OPTIONS, useSettings, type EnterKeyBehavior, type FontScale, type ThemeMode } from '@/lib/settings';
import type { RuntimeStatus } from '@/lib/types';
import { cn } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Switch } from '@/components/ui/switch';

type SettingsTab = 'appearance' | 'chat' | 'tools' | 'system';

const TABS: Array<{ key: SettingsTab; label: string; icon: typeof Palette }> = [
  { key: 'appearance', label: '外观偏好', icon: Palette },
  { key: 'chat', label: '对话偏好', icon: MessageSquare },
  { key: 'tools', label: '工具管理', icon: Wrench },
  { key: 'system', label: '系统信息', icon: Info },
];

function tabFromParam(value: string | null): SettingsTab {
  if (value === 'tools' || value === 'system' || value === 'chat' || value === 'appearance') return value;
  return 'appearance';
}

export function SettingsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const activeTab = tabFromParam(searchParams.get('tab'));

  function selectTab(tab: SettingsTab) {
    setSearchParams(tab === 'appearance' ? {} : { tab }, { replace: true });
  }

  return (
    <div className="grid gap-5">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-950 dark:text-slate-50">系统设置</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          统一调整界面主题、对话行为、Agent 工具与知识库，以及查看运行环境信息。
        </p>
      </div>

      <div
        role="tablist"
        aria-label="设置分类"
        className="flex w-full gap-1 overflow-x-auto rounded-xl border border-slate-200/90 bg-white p-1 shadow-xs sm:w-fit dark:border-slate-800 dark:bg-slate-900"
      >
        {TABS.map((tab) => {
          const active = activeTab === tab.key;
          const Icon = tab.icon;
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => selectTab(tab.key)}
              className={cn(
                'inline-flex shrink-0 items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition-all duration-200 active:scale-[0.98]',
                active
                  ? 'bg-brand-50 text-brand-700 shadow-xs ring-1 ring-brand-100 dark:bg-brand-500/15 dark:text-brand-300 dark:ring-brand-500/25'
                  : 'text-slate-500 hover:bg-slate-50 hover:text-slate-800 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-100',
              )}
            >
              <Icon className={cn('size-4 transition-transform duration-200', active && 'scale-105')} />
              {tab.label}
            </button>
          );
        })}
      </div>

      {activeTab === 'appearance' ? <AppearancePanel /> : null}
      {activeTab === 'chat' ? <ChatPreferencesPanel /> : null}
      {activeTab === 'tools' ? <ToolManagementPanel embedded /> : null}
      {activeTab === 'system' ? <SystemInfoPanel /> : null}
    </div>
  );
}

function AppearancePanel() {
  const { settings, resolvedTheme, updateSettings, resetAppearance } = useSettings();
  const themeOptions: Array<{
    value: ThemeMode;
    label: string;
    hint: string;
    icon: typeof Sun;
  }> = [
    { value: 'light', label: '白天模式', hint: '明亮清爽的浅色界面', icon: Sun },
    { value: 'dark', label: '黑夜模式', hint: '低亮度深色背景，适合夜间使用', icon: Moon },
    {
      value: 'system',
      label: '跟随系统',
      hint: `自动匹配系统设置（当前为${resolvedTheme === 'dark' ? '黑夜' : '白天'}）`,
      icon: Monitor,
    },
  ];
  const fontOptions: Array<{ value: FontScale; label: string; size: string }> = [
    { value: 'compact', label: '紧凑', size: '14px' },
    { value: 'standard', label: '标准', size: '16px' },
    { value: 'large', label: '大号', size: '17px' },
  ];

  return (
    <div className="grid gap-5">
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2.5">
            <Palette className="size-4 text-brand-600" />
            <CardTitle className="text-base">主题与外观</CardTitle>
          </div>
          <CardDescription>外观偏好会自动保存在当前浏览器中，下次打开时立即生效。</CardDescription>
        </CardHeader>
        <CardContent className="space-y-6">
          <div>
            <div className="mb-2.5 flex items-center justify-between">
              <p className="text-sm font-medium text-slate-800 dark:text-slate-100">显示模式</p>
              <span className="text-xs text-slate-400">
                当前生效：{resolvedTheme === 'dark' ? '黑夜模式' : '白天模式'}
              </span>
            </div>
            <div role="radiogroup" aria-label="主题模式" className="grid gap-3 sm:grid-cols-3">
              {themeOptions.map((option) => {
                const selected = settings.theme === option.value;
                const Icon = option.icon;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    onClick={() => updateSettings({ theme: option.value })}
                    className={cn(
                      'group rounded-xl border p-3 text-left transition-all duration-200 hover:-translate-y-0.5',
                      selected
                        ? 'border-brand-300 bg-brand-50/50 ring-2 ring-brand-500/10 dark:border-brand-500/50 dark:bg-brand-500/10'
                        : 'border-slate-200 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900/60 dark:hover:border-slate-700',
                    )}
                  >
                    <ThemePreview mode={option.value} />
                    <div className="mt-3 flex items-center justify-between gap-2">
                      <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-900 dark:text-slate-100">
                        <Icon className="size-4 text-brand-600 dark:text-brand-300" />
                        {option.label}
                      </span>
                      {selected ? <Check className="size-4 text-brand-600 dark:text-brand-300" /> : null}
                    </div>
                    <p className="mt-1 text-xs leading-5 text-slate-500 dark:text-slate-400">{option.hint}</p>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="border-t border-slate-100 pt-5 dark:border-slate-800">
            <p className="mb-2.5 text-sm font-medium text-slate-800 dark:text-slate-100">主题强调色</p>
            <div role="radiogroup" aria-label="主题强调色" className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
              {ACCENT_OPTIONS.map((option) => {
                const selected = settings.accent === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={selected}
                    onClick={() => updateSettings({ accent: option.value })}
                    className={cn(
                      'flex items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-all duration-200',
                      selected
                        ? 'border-brand-300 bg-brand-50/40 ring-2 ring-brand-500/10 dark:border-brand-500/40 dark:bg-brand-500/10'
                        : 'border-slate-200 bg-white hover:border-slate-300 dark:border-slate-800 dark:bg-slate-900 dark:hover:border-slate-700',
                    )}
                  >
                    <span
                      className="flex size-7 shrink-0 items-center justify-center rounded-full shadow-inner"
                      style={{ backgroundColor: option.swatch }}
                    >
                      {selected ? <Check className="size-4 text-white drop-shadow" /> : null}
                    </span>
                    <span className="min-w-0">
                      <span className="block text-xs font-semibold text-slate-800 dark:text-slate-100">
                        {option.label}
                      </span>
                      <span className="block truncate text-[11px] text-slate-400">{option.description}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          <div className="grid gap-5 border-t border-slate-100 pt-5 md:grid-cols-2 dark:border-slate-800">
            <div>
              <p className="text-sm font-medium text-slate-800 dark:text-slate-100">界面字号</p>
              <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">调整全局文字大小与组件比例</p>
              <div
                role="radiogroup"
                aria-label="界面字号"
                className="mt-3 inline-flex rounded-lg bg-slate-100 p-1 dark:bg-slate-800"
              >
                {fontOptions.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={settings.fontScale === option.value}
                    onClick={() => updateSettings({ fontScale: option.value })}
                    className={cn(
                      'rounded-md px-3 py-1.5 text-xs font-medium transition-all duration-200',
                      settings.fontScale === option.value
                        ? 'bg-white text-slate-900 shadow-xs dark:bg-slate-900 dark:text-slate-100'
                        : 'text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-slate-100',
                    )}
                  >
                    {option.label}（{option.size}）
                  </button>
                ))}
              </div>
            </div>
            <SettingRow
              className="border-t-0 pt-0 md:py-0"
              label="减少界面动效"
              description="关闭流光、弹跳与大部分过渡动画，保留基础状态反馈。"
            >
              <Switch
                checked={settings.reduceMotion}
                onCheckedChange={(checked) => updateSettings({ reduceMotion: checked })}
                aria-label="减少界面动效"
              />
            </SettingRow>
          </div>

          <div className="flex justify-end border-t border-slate-100 pt-4 dark:border-slate-800">
            <Button variant="outline" size="sm" className="gap-1.5" onClick={resetAppearance}>
              <RotateCcw className="size-3.5" />
              恢复默认外观
            </Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function ThemePreview({ mode }: { mode: ThemeMode }) {
  return (
    <div
      className={cn(
        'flex h-16 overflow-hidden rounded-lg border text-left shadow-inner',
        mode === 'dark'
          ? 'border-slate-700 bg-slate-900'
          : mode === 'system'
            ? 'border-slate-200'
            : 'border-slate-200 bg-slate-50',
      )}
    >
      {mode !== 'dark' ? (
        <div className={cn('flex-1 p-2', mode === 'system' ? 'bg-slate-50' : '')}>
          <div className="h-1.5 w-8 rounded-full bg-slate-800" />
          <div className="mt-2 space-y-1.5">
            <div className="h-2 w-4/5 rounded bg-[#ffffff] shadow-xs" />
            <div className="h-2 w-3/5 rounded bg-amber-300/80" />
          </div>
        </div>
      ) : null}
      {mode !== 'light' ? (
        <div className={cn('flex-1 bg-slate-900 p-2', mode === 'system' ? 'border-l border-slate-300/50' : '')}>
          <div className="h-1.5 w-8 rounded-full bg-slate-100" />
          <div className="mt-2 space-y-1.5">
            <div className="h-2 w-4/5 rounded bg-slate-800" />
            <div className="h-2 w-3/5 rounded bg-amber-400/80" />
          </div>
        </div>
      ) : null}
    </div>
  );
}

function ChatPreferencesPanel() {
  const { settings, updateSettings, resetSettings } = useSettings();
  const { agentPreferences, setAgentPreferences, clearAll } = useChatContext();
  const [notice, setNotice] = useState('');

  function flashNotice(text: string) {
    setNotice(text);
    window.setTimeout(() => setNotice((current) => (current === text ? '' : current)), 2400);
  }

  const sendModes: Array<{ value: EnterKeyBehavior; label: string; hint: string }> = [
    { value: 'enter', label: 'Enter 发送', hint: '按 Shift + Enter 换行，适合快速连续对话' },
    { value: 'mod-enter', label: 'Ctrl / ⌘ + Enter 发送', hint: '按 Enter 直接换行，适合输入多行简历或长文本' },
  ];

  return (
    <div className="grid gap-5">
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2.5">
            <SlidersHorizontal className="size-4 text-brand-600" />
            <CardTitle className="text-base">对话与 Agent 行为</CardTitle>
          </div>
          <CardDescription>这些设置立即作用于「智能对话」页，保存在本地并与当前会话同步。</CardDescription>
        </CardHeader>
        <CardContent>
          <SettingRow
            label="跨会话记忆读取"
            description="开启后，新对话会参考历史长期档案；关闭后仅使用当前会话上下文。"
          >
            <Switch
              checked={agentPreferences.crossSessionRetrievalEnabled}
              onCheckedChange={(checked) =>
                setAgentPreferences((prev) => ({ ...prev, crossSessionRetrievalEnabled: checked }))
              }
              aria-label="跨会话记忆读取"
            />
          </SettingRow>

          <SettingRow label="消息发送快捷键" description="选择输入框中触发发送的按键组合。">
            <div
              role="radiogroup"
              aria-label="消息发送快捷键"
              className="grid w-full max-w-sm grid-cols-2 gap-2 sm:w-auto"
            >
              {sendModes.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  role="radio"
                  aria-checked={settings.enterKeyBehavior === option.value}
                  onClick={() => updateSettings({ enterKeyBehavior: option.value })}
                  className={cn(
                    'rounded-lg border px-3 py-2 text-xs font-medium transition-all',
                    settings.enterKeyBehavior === option.value
                      ? 'border-brand-300 bg-brand-50 text-brand-700 dark:border-brand-500/40 dark:bg-brand-500/15 dark:text-brand-300'
                      : 'border-slate-200 text-slate-600 hover:bg-slate-50 dark:border-slate-700 dark:text-slate-300 dark:hover:bg-slate-800',
                  )}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </SettingRow>

          <SettingRow
            label="流式回复自动滚动"
            description="开启后，生成回复或追加执行轨迹时自动滚动到最新消息（手动上翻则暂停跟随）。"
          >
            <Switch
              checked={settings.autoScrollChat}
              onCheckedChange={(checked) => updateSettings({ autoScrollChat: checked })}
              aria-label="流式回复自动滚动"
            />
          </SettingRow>

          <SettingRow
            label="完成后收起 Agent 过程"
            description="关闭后，回复完成时保持执行轨迹展开，方便继续查看中间步骤和工具详情。"
            last
          >
            <Switch
              checked={settings.autoCollapseTrace}
              onCheckedChange={(checked) => updateSettings({ autoCollapseTrace: checked })}
              aria-label="完成后收起 Agent 过程"
            />
          </SettingRow>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center gap-2.5">
            <Keyboard className="size-4 text-brand-600" />
            <CardTitle className="text-base">快捷键提示</CardTitle>
          </div>
          <CardDescription>
            当前生效方式：{sendModes.find((m) => m.value === settings.enterKeyBehavior)?.hint}
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 sm:grid-cols-2">
          <ShortcutItem
            label="发送消息"
            keys={settings.enterKeyBehavior === 'enter' ? ['Enter'] : ['Ctrl / ⌘', 'Enter']}
          />
          <ShortcutItem
            label="换行输入"
            keys={settings.enterKeyBehavior === 'enter' ? ['Shift', 'Enter'] : ['Enter']}
          />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center gap-2.5">
            <Database className="size-4 text-brand-600" />
            <CardTitle className="text-base">本地数据与偏好重置</CardTitle>
          </div>
          <CardDescription>
            外观和偏好设置保存在浏览器 localStorage；工具开关与知识库开关保存在服务端，不受「重置全部偏好」影响。
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-sm font-medium text-slate-800 dark:text-slate-100">清空本地对话缓存</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                清除当前浏览器里的聊天消息、草稿与流程缓存（不会删除服务端历史会话）。
              </p>
            </div>
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5 text-rose-600 hover:border-rose-200 hover:bg-rose-50 dark:text-rose-300 dark:hover:bg-rose-500/10"
              onClick={() => {
                if (window.confirm('确定清空当前浏览器缓存的本地对话与草稿吗？服务端历史会话不受影响。')) {
                  clearAll();
                  flashNotice('本地对话缓存已清空');
                }
              }}
            >
              <Trash2 className="size-3.5" />
              清空本地缓存
            </Button>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3 dark:border-slate-800">
            <div>
              <p className="text-sm font-medium text-slate-800 dark:text-slate-100">重置全部偏好</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                将外观、字号、快捷键和对话行为恢复为默认设置。
              </p>
            </div>
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5"
              onClick={() => {
                if (window.confirm('确定将所有本地偏好恢复为默认值吗？')) {
                  resetSettings();
                  flashNotice('已恢复默认偏好设置');
                }
              }}
            >
              <RotateCcw className="size-3.5" />
              恢复默认偏好
            </Button>
          </div>
          {notice ? (
            <p className="ja-detail-in flex items-center gap-1.5 rounded-lg bg-emerald-50 px-3 py-2 text-xs text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
              <Check className="size-3.5" />
              {notice}
            </p>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}

function SystemInfoPanel() {
  const { settings, resolvedTheme } = useSettings();
  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [storageUsage, setStorageUsage] = useState<{ usage: number; quota: number } | null>(null);

  const loadRuntime = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      setRuntime(await fetchRuntimeStatus());
    } catch (err) {
      setError(err instanceof Error ? err.message : '无法获取后端运行状态');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadRuntime();
  }, [loadRuntime]);

  useEffect(() => {
    let active = true;
    navigator.storage
      ?.estimate?.()
      .then((estimate) => {
        if (active && estimate.usage && estimate.quota) {
          setStorageUsage({ usage: estimate.usage, quota: estimate.quota });
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, []);

  const fontSizeLabel =
    settings.fontScale === 'compact'
      ? '紧凑（14px）'
      : settings.fontScale === 'large'
        ? '大号（17px）'
        : '标准（16px）';

  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Card className="lg:col-span-2">
        <CardHeader className="flex-row items-start justify-between gap-4 space-y-0">
          <div>
            <div className="flex items-center gap-2.5">
              <Cpu className="size-4 text-brand-600" />
              <CardTitle className="text-base">后端与模型状态</CardTitle>
            </div>
            <CardDescription>读取服务端实时配置，便于确认模型与外部招聘源是否就绪。</CardDescription>
          </div>
          <Button
            variant="outline"
            size="sm"
            className="shrink-0 gap-1.5"
            onClick={() => void loadRuntime()}
            disabled={loading}
          >
            <RefreshCcw className={cn('size-3.5', loading && 'animate-spin')} />
            重新检测
          </Button>
        </CardHeader>
        <CardContent>
          {loading && !runtime ? (
            <div className="flex items-center gap-2 py-6 text-sm text-slate-500">
              <Loader2 className="size-4 animate-spin" />
              正在检测后端状态…
            </div>
          ) : error ? (
            <p className="rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">
              {error}
            </p>
          ) : runtime ? (
            <div className="grid gap-3 md:grid-cols-3">
              <InfoTile
                label="大模型服务"
                value={runtime.llmModel || '未配置模型'}
                badge={
                  <Badge variant={runtime.llmConfigured ? 'success' : 'warning'}>
                    {runtime.llmConfigured ? '已接入' : '本地启发式'}
                  </Badge>
                }
              />
              <InfoTile
                label="外部招聘源"
                value={runtime.zizaiProvider || 'zizaiwork'}
                badge={
                  <Badge variant={runtime.zizaiJobsEnabled && runtime.zizaiConfigured ? 'success' : 'secondary'}>
                    {runtime.zizaiJobsEnabled ? (runtime.zizaiConfigured ? '已连接' : '缺少 API Key') : '未启用'}
                  </Badge>
                }
                footnote={runtime.zizaiApiBaseUrl || undefined}
              />
              <InfoTile
                label="当前运行环境"
                value={import.meta.env.MODE === 'production' ? '生产构建' : '开发模式'}
                badge={<Badge variant="accent">前端</Badge>}
                footnote={import.meta.env.DEV ? 'API 请求通过 Vite 同源代理转发' : 'API 请求按当前域名与配置地址发送'}
              />
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center gap-2.5">
            <HardDrive className="size-4 text-brand-600" />
            <CardTitle className="text-base">本地存储状态</CardTitle>
          </div>
        </CardHeader>
        <CardContent className="space-y-2.5 text-xs text-slate-600 dark:text-slate-300">
          <div className="flex justify-between gap-3">
            <span className="text-slate-500 dark:text-slate-400">偏好存储位置</span>
            <code className="font-mono text-[11px]">localStorage · jobagent_settings</code>
          </div>
          {storageUsage ? (
            <div className="flex justify-between gap-3">
              <span className="text-slate-500 dark:text-slate-400">站点已用存储</span>
              <span>
                {(storageUsage.usage / 1024 / 1024).toFixed(1)} MB / {(storageUsage.quota / 1024 / 1024).toFixed(0)} MB
              </span>
            </div>
          ) : null}
          <p className="pt-1 leading-5 text-slate-500 dark:text-slate-400">
            清理浏览器站点数据会同时重置这里的本地偏好；服务端保存的会话与知识库不受影响。
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div className="flex items-center gap-2.5">
            <Monitor className="size-4 text-brand-600" />
            <CardTitle className="text-base">当前生效概览</CardTitle>
          </div>
        </CardHeader>
        <CardContent className="space-y-2.5 text-xs text-slate-600 dark:text-slate-300">
          <div className="flex justify-between gap-3">
            <span className="text-slate-500 dark:text-slate-400">界面主题</span>
            <span>
              {settings.theme === 'system' ? '跟随系统' : settings.theme === 'dark' ? '黑夜模式' : '白天模式'}（实际为
              {resolvedTheme === 'dark' ? '黑夜' : '白天'}）
            </span>
          </div>
          <div className="flex justify-between gap-3">
            <span className="text-slate-500 dark:text-slate-400">强调色与字号</span>
            <span>
              {ACCENT_OPTIONS.find((item) => item.value === settings.accent)?.label} · {fontSizeLabel}
            </span>
          </div>
          <div className="flex justify-between gap-3">
            <span className="text-slate-500 dark:text-slate-400">Agent 轨迹完成策略</span>
            <span>{settings.autoCollapseTrace ? '自动收起为摘要' : '保持展开'}</span>
          </div>
        </CardContent>
      </Card>

      <Card className="overflow-hidden border-brand-100/80 bg-gradient-to-b from-brand-50/40 to-white lg:col-span-2 dark:border-slate-800 dark:from-brand-500/[0.06] dark:to-slate-900">
        <CardContent className="flex flex-col items-center py-7 text-center">
          <img
            src="/jobagent-logo.png"
            alt="JobAgent 标志"
            className="size-20 object-contain drop-shadow-sm"
            width={80}
            height={80}
          />
          <div className="mt-3 inline-flex items-center rounded-full border border-brand-200/80 bg-brand-50 px-3 py-1 font-mono text-xs font-semibold text-brand-700 shadow-xs dark:border-brand-500/25 dark:bg-brand-500/15 dark:text-brand-300">
            v{__APP_VERSION__}
          </div>
          <p className="mt-2.5 text-xs text-slate-500 dark:text-slate-400">JobAgent · 面向计算机学生的求职练习助手</p>
        </CardContent>
      </Card>
    </div>
  );
}

function InfoTile({
  label,
  value,
  badge,
  footnote,
}: {
  label: string;
  value: string;
  badge: ReactNode;
  footnote?: string;
}) {
  return (
    <div className="rounded-xl border border-slate-200/80 bg-slate-50/70 p-3.5 dark:border-slate-800 dark:bg-slate-950/40">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-slate-500 dark:text-slate-400">{label}</span>
        {badge}
      </div>
      <p className="mt-2 break-all text-sm font-semibold text-slate-900 dark:text-slate-100">{value}</p>
      {footnote ? <p className="mt-1 break-all text-[11px] text-slate-400">{footnote}</p> : null}
    </div>
  );
}

function ShortcutItem({ label, keys }: { label: string; keys: string[] }) {
  return (
    <div className="flex items-center justify-between rounded-xl border border-slate-200/80 px-3.5 py-2.5 text-xs dark:border-slate-800">
      <span className="text-slate-600 dark:text-slate-300">{label}</span>
      <span className="flex items-center gap-1">
        {keys.map((key) => (
          <kbd
            key={key}
            className="rounded-md border border-slate-200 bg-slate-50 px-2 py-1 font-mono text-[11px] font-medium text-slate-700 shadow-2xs dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200"
          >
            {key}
          </kbd>
        ))}
      </span>
    </div>
  );
}

function SettingRow({
  label,
  description,
  children,
  className,
  last = false,
}: {
  label: string;
  description: string;
  children: ReactNode;
  className?: string;
  last?: boolean;
}) {
  return (
    <div
      className={cn(
        'flex flex-col gap-3 py-4 sm:flex-row sm:items-center sm:justify-between sm:gap-6',
        !last && 'border-b border-slate-100 dark:border-slate-800',
        className,
      )}
    >
      <div className="min-w-0 max-w-2xl">
        <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{label}</p>
        <p className="mt-1 text-xs leading-5 text-slate-500 dark:text-slate-400">{description}</p>
      </div>
      <div className="shrink-0">{children}</div>
    </div>
  );
}
