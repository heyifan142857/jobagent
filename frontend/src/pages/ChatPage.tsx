import {
  archiveChatSession,
  createChatSession,
  deleteAllChatSessions,
  deleteChatSession,
  fetchChatSession,
  fetchChatSessions,
  fetchJobs,
  fetchMemoryConfig,
  fetchResumeAssets,
  isAbortError,
  generateResumeStream,
  parseResumeUpload,
  sendChatStream,
  updateChatSession,
  updateChatSessionResume,
  updateMemoryConfig,
} from '@/lib/api';
import { normalizeTargetRole } from '@/lib/targetRole';
import { useChatContext } from '@/lib/chatContext';
import { useSettings } from '@/lib/settings';
import type { MessageMeta } from '@/lib/chatContext';
import { syncWorkflowStoresFromChatResume } from '@/lib/syncWorkflowStoresFromChatResume';
import {
  type ChatAction,
  type ChatSessionDetail,
  type ChatSessionSummary,
  type ResumeAsset,
  type ResumeClarification,
  type ResumeUploadResponse,
  type TraceStep,
} from '@/lib/types';
import { resumeAssetTitle } from '@/features/resume/utils';
import { cn, extractResumeSnapshot, finalizeTrace, upsertTraceStep } from '@/lib/utils';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { ResumeLivePreview } from '@/components/ResumeLivePreview';
import { SearchableSelect } from '@/components/SearchableSelect';
import { SessionDrawer } from '@/components/SessionDrawer';
import { VoiceInputButton } from '@/components/VoiceInputButton';
import { MessageBubble } from '@/features/chat/components/MessageBubble';
import {
  CHAT_INTERVIEW_MAX_ROUNDS,
  CHAT_INTERVIEW_MIN_ROUNDS,
  FLOW_LABELS,
  HANDOFF_MESSAGES,
  INTERVIEW_TYPE_LABELS,
  QUICK_PROMPTS,
  buildProfileFromSession,
  clampChatInterviewRounds,
  createInterviewLaunchId,
  enrichAssistantMessage,
  formatSessionTime,
  hasMeaningfulProfile,
  interviewTypeLabel,
  mergePreservedMessageMeta,
  normalizeInterviewConfig,
  readNowMs,
  reconstructResumeDataFromSession,
  reconstructRichDataFromSession,
  reconstructSpecialistFromSession,
  shouldPreserveStreamingCitations,
} from '@/features/chat/utils';
import type {
  ChatResumeReviewMeta,
  ConfirmedChatAction,
  InterviewEntryChoice,
  InterviewFlowExtra,
  InterviewRecommendationConfig,
  InterviewRecommendationType,
} from '@/features/chat/utils';

import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import {
  Archive,
  Bot,
  Check,
  Loader2,
  MessageSquare,
  Pencil,
  Pin,
  Send,
  Square,
  Sparkles,
  Trash2,
  Upload,
  X,
} from 'lucide-react';

export function ChatPage() {
  const { settings } = useSettings();
  const navigate = useNavigate();
  const location = useLocation();
  const {
    messages,
    setMessages,
    profile,
    setProfile,
    resumeText,
    setResumeText,
    sessionId,
    setSessionId,
    streamTrace,
    setStreamTrace,
    setChatDurationMs,
    loading,
    setLoading,
    uploadingResume,
    setUploadingResume,
    input,
    setInput,
    clearAll,
    bumpWorkflowResumeSync,
    agentPreferences,
    setAgentPreferences,
  } = useChatContext();

  const [jobs, setJobsList] = useState<{ id: string; title: string }[]>([]);
  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [sessionsError, setSessionsError] = useState('');
  const [editingSessionId, setEditingSessionId] = useState<number | null>(null);
  const [editingSessionTitle, setEditingSessionTitle] = useState('');
  const [savingSessionId, setSavingSessionId] = useState<number | null>(null);
  const [showSessionDrawer, setShowSessionDrawer] = useState(false);
  const [stickToBottom, setStickToBottom] = useState(true);
  const [resumeAssets, setResumeAssets] = useState<ResumeAsset[]>([]);
  const [activeResumeAssetId, setActiveResumeAssetId] = useState<number | null>(null);
  const [resumeBindingMode, setResumeBindingMode] = useState<'auto' | 'manual' | 'none'>('auto');
  const [resumeBindingLoading, setResumeBindingLoading] = useState(false);
  const [resumeBindingError, setResumeBindingError] = useState('');
  const [loadingSession, setLoadingSession] = useState(false);
  const [memoryConfigEnabled, setMemoryConfigEnabled] = useState(true);
  const [profileWriteEnabled, setProfileWriteEnabled] = useState(true);
  const [memoryConfigLoading, setMemoryConfigLoading] = useState(false);
  const [memoryConfigSaving, setMemoryConfigSaving] = useState(false);
  const [isDraggingResume, setIsDraggingResume] = useState(false);
  const [profileReady, setProfileReady] = useState(false);
  const [interviewEntryChoice, setInterviewEntryChoice] = useState<InterviewEntryChoice | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const chatStreamAbortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const roleOptions = useMemo(() => jobs.map((job) => ({ value: job.title, label: job.title })), [jobs]);

  const interviewResultInjected = useRef(false);
  const resumeHandoffInjected = useRef(false);
  const initialSessionLoaded = useRef(false);

  const refreshSessions = useCallback(async () => {
    setSessionsLoading(true);
    setSessionsError('');
    try {
      const fetched = await fetchChatSessions();
      setSessions(fetched);
      return fetched;
    } catch {
      setSessionsError('历史会话加载失败，请稍后重试。');
      return [];
    } finally {
      setSessionsLoading(false);
    }
  }, []);

  const refreshMemoryConfig = useCallback(async () => {
    setMemoryConfigLoading(true);
    try {
      const config = await fetchMemoryConfig();
      setMemoryConfigEnabled(config.sharedMemory);
      setProfileWriteEnabled(config.profileWrite);
    } catch {
      // ignore
    } finally {
      setMemoryConfigLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshMemoryConfig();
  }, [refreshMemoryConfig]);

  const applySession = useCallback(
    (
      session: Awaited<ReturnType<typeof fetchChatSession>>,
      options?: { preserveRichMessages?: boolean; preserveStreamTrace?: boolean },
    ) => {
      setSessionId(session.sessionId);
      const sessionMessages: MessageMeta[] = session.messages.map((m) => ({ role: m.role, content: m.content }));
      setMessages((prev) => {
        const merged = options?.preserveRichMessages
          ? mergePreservedMessageMeta(sessionMessages, prev)
          : sessionMessages;
        let result = reconstructRichDataFromSession(merged, session);
        result = reconstructResumeDataFromSession(result, session);
        result = reconstructSpecialistFromSession(result, session);
        return result;
      });
      setResumeText(session.resumeText ?? null);
      if (!options?.preserveStreamTrace) {
        setStreamTrace([]);
        setChatDurationMs(null);
      }
      setProfile(buildProfileFromSession(session));
      setActiveResumeAssetId(session.activeResumeAssetId ?? null);
      setResumeBindingMode(session.resumeBindingMode ?? 'auto');
      setMemoryConfigEnabled(session.memorySharingEnabled ?? true);
      setProfileWriteEnabled(session.profileWriteEnabled ?? true);
      if (session.agentPreferences?.crossSessionRetrievalEnabled !== undefined) {
        setAgentPreferences((prev) => ({
          ...prev,
          crossSessionRetrievalEnabled: session.agentPreferences!.crossSessionRetrievalEnabled,
        }));
      }
      setProfileReady(true);
    },
    [setAgentPreferences, setChatDurationMs, setMessages, setProfile, setResumeText, setSessionId, setStreamTrace],
  );

  const applyResumeSessionDetail = useCallback(
    (session: ChatSessionDetail) => {
      setResumeText(session.resumeText ?? null);
      setProfile((prev) => ({ ...prev, ...buildProfileFromSession(session) }));
      setActiveResumeAssetId(session.activeResumeAssetId ?? null);
      setResumeBindingMode(session.resumeBindingMode ?? 'auto');
    },
    [setProfile, setResumeText],
  );

  useEffect(() => {
    let active = true;
    fetchResumeAssets({ limit: 20 })
      .then((items) => {
        if (active) setResumeAssets(Array.isArray(items) ? items : []);
      })
      .catch(() => {
        if (active) setResumeAssets([]);
      });
    return () => {
      active = false;
    };
  }, [activeResumeAssetId, profile.resumeUploaded, sessionId]);

  const handleToggleMemoryConfig = useCallback(async () => {
    setMemoryConfigSaving(true);
    try {
      const nextSharedMemory = !memoryConfigEnabled;
      const next = await updateMemoryConfig({ sharedMemory: nextSharedMemory });
      setMemoryConfigEnabled(next.sharedMemory);
      setProfileWriteEnabled(next.profileWrite);
      if (sessionId) {
        const updated = await updateChatSession(sessionId, { memorySharingEnabled: nextSharedMemory });
        if ('memorySharingEnabled' in updated && typeof updated.memorySharingEnabled === 'boolean') {
          setMemoryConfigEnabled(updated.memorySharingEnabled);
        }
        const session = await fetchChatSession(sessionId);
        applySession(session, { preserveRichMessages: true, preserveStreamTrace: true });
      }
    } finally {
      setMemoryConfigSaving(false);
    }
  }, [applySession, memoryConfigEnabled, sessionId]);

  const handleToggleProfileWrite = useCallback(async () => {
    setMemoryConfigSaving(true);
    try {
      const nextProfileWrite = !profileWriteEnabled;
      const next = await updateMemoryConfig({ profileWrite: nextProfileWrite });
      setMemoryConfigEnabled(next.sharedMemory);
      setProfileWriteEnabled(next.profileWrite);
      if (sessionId) {
        const updated = await updateChatSession(sessionId, { profileWriteEnabled: nextProfileWrite });
        if ('profileWriteEnabled' in updated && typeof updated.profileWriteEnabled === 'boolean') {
          setProfileWriteEnabled(updated.profileWriteEnabled);
        }
        const session = await fetchChatSession(sessionId);
        applySession(session, { preserveRichMessages: true, preserveStreamTrace: true });
      }
    } finally {
      setMemoryConfigSaving(false);
    }
  }, [applySession, profileWriteEnabled, sessionId]);

  const visibleSessions = useMemo(() => {
    if (!sessionId || sessions.some((item) => item.id === sessionId)) {
      return sessions;
    }
    const firstUserMessage = messages.find((message) => message.role === 'user')?.content.trim();
    const latestAssistantMessage = [...messages]
      .reverse()
      .find((message) => message.role === 'assistant')
      ?.content.trim();
    return [
      {
        id: sessionId,
        candidateId: null,
        title: firstUserMessage ? firstUserMessage.slice(0, 36) : `Session ${sessionId}`,
        summary: latestAssistantMessage ? latestAssistantMessage.slice(0, 80) : '',
        archivedAt: null,
        pinnedAt: null,
        stage: null,
        tags: [],
        createdAt: '',
        updatedAt: '',
      },
      ...sessions,
    ];
  }, [messages, sessionId, sessions]);

  useEffect(() => {
    // 只在组件首次挂载时执行一次会话恢复，避免 loading/messages 变化时重复触发
    // 导致正在进行的会话被自动恢复逻辑覆盖为其他会话
    if (initialSessionLoaded.current) {
      return;
    }
    initialSessionLoaded.current = true;

    async function restoreLatestSession() {
      try {
        if (sessionId) {
          // 已有 sessionId：恢复该会话并拉取会话列表
          const [session] = await Promise.all([fetchChatSession(sessionId), refreshSessions()]);
          if (session.messages.length === 0 && messages.length > 0) {
            applyResumeSessionDetail(session);
            setProfileReady(true);
          } else {
            applySession(session, { preserveRichMessages: true, preserveStreamTrace: true });
          }
          return;
        }
        if (messages.length > 0) {
          // 有消息但没有 sessionId（极少见）：只刷新会话列表
          void refreshSessions().finally(() => setProfileReady(true));
          return;
        }
        // 全空状态：自动加载最近一条历史会话
        const fetched = await refreshSessions();
        const target = fetched[0];
        if (!target) {
          setProfileReady(true);
          return;
        }
        const session = await fetchChatSession(target.id);
        applySession(session);
      } catch {
        setProfileReady(true);
      }
    }

    void restoreLatestSession();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []); // 故意空依赖：只在挂载时执行一次，防止 loading/sessionId 变化触发重复加载

  // 处理从子页面返回：只注入面试结果，不再自动继续
  useEffect(() => {
    const state = location.state as {
      fromChat?: boolean;
      resumeHandoff?: boolean;
      interviewResult?: {
        status: string;
        overallScore: number | null;
        reflection?: { weakPoints: string[]; suggestions: string; nextFocus: string };
      };
    } | null;

    if (!state?.fromChat) {
      return;
    }

    if (state?.interviewResult && !interviewResultInjected.current) {
      interviewResultInjected.current = true;
      const result = state.interviewResult;
      const score = result.overallScore;
      const reflection = result.reflection;
      const parts = [score != null ? `模拟面试已完成，最终得分：${score}分。` : '模拟面试已结束（本轮无数值评分）。'];
      if (reflection) {
        if (reflection.weakPoints.length > 0) {
          parts.push(`薄弱点：${reflection.weakPoints.join('、')}`);
        }
        if (reflection.suggestions) {
          parts.push(`改进建议：${reflection.suggestions}`);
        }
      }
      setMessages((prev) => [...prev, { role: 'assistant', content: parts.join('\n') }]);
    }

    if (state?.resumeHandoff && !resumeHandoffInjected.current) {
      resumeHandoffInjected.current = true;
      setInput('基于当前简历修改：');
      window.setTimeout(() => {
        inputRef.current?.focus();
        const length = inputRef.current?.value.length ?? 0;
        inputRef.current?.setSelectionRange(length, length);
      }, 250);
    }

    if (state?.interviewResult || state?.resumeHandoff) {
      window.history.replaceState({}, '');
    }
  }, [location.state, setInput, setMessages]);

  const loadJobs = useCallback(async () => {
    if (jobs.length > 0) {
      return;
    }
    try {
      const fetched = await fetchJobs();
      setJobsList(fetched.map((j: { id: string; title: string }) => ({ id: j.id, title: j.title })));
    } catch {
      // ignore
    }
  }, [jobs]);

  async function handleUploadResume(file: File) {
    setUploadingResume(true);
    setMessages((prev) => [
      ...prev,
      {
        role: 'assistant',
        content: `正在解析「${file.name}」… 完成后即可直接说「帮我匹配岗位」或「优化简历」。`,
      },
    ]);
    try {
      const result: ResumeUploadResponse = await parseResumeUpload(file, profile.targetRole || undefined, sessionId, {
        quick: true,
      });
      setActiveResumeAssetId(result.assetId ?? null);
      setResumeBindingMode('manual');
      if (result.sessionId) {
        setSessionId(result.sessionId);
        setProfile((prev) => ({
          ...prev,
          name: prev.name || '同学',
          uploadFileName: file.name,
          resumeUploaded: true,
        }));
        void fetchChatSession(result.sessionId)
          .then((session) => {
            const sessionProfile = buildProfileFromSession(session);
            setProfile((prev) => ({
              ...prev,
              name: sessionProfile.name || prev.name,
              targetRole: sessionProfile.targetRole,
              skills: sessionProfile.skills,
              uploadFileName: file.name,
              resumeUploaded: true,
            }));
          })
          .catch(() => undefined);
      } else {
        setProfile((prev) => ({
          ...prev,
          name: prev.name || '同学',
          uploadFileName: file.name,
          resumeUploaded: true,
        }));
      }
      void refreshSessions();
      setResumeText(result.extractedText);
      syncWorkflowStoresFromChatResume(result, file.name, {
        targetRoleHint: profile.targetRole?.trim() || undefined,
      });
      bumpWorkflowResumeSync();
      setMessages((prev) => [
        ...prev,
        {
          role: 'assistant',
          content: profileWriteEnabled
              ? `简历「${file.name}」已上传并解析成功，当前会话简历已更新，相关长期记忆也已按你的设置自动写入，可在「记忆管理」查看或调整。`
              : `简历「${file.name}」已上传并解析成功，已更新当前会话简历；长期记忆自动写入当前已关闭，本次只影响当前会话。`,
          actions: [
            { actionType: 'match_jobs', description: '帮我匹配适合的岗位' },
            { actionType: 'generate_resume', description: '优化我的简历' },
            { actionType: 'start_interview', description: '开始模拟面试' },
          ],
        },
      ]);
    } catch {
      setMessages((prev) => [
        ...prev,
        { role: 'assistant', content: '简历上传失败，请稍后再试，或直接在下方描述你的情况。' },
      ]);
    } finally {
      setUploadingResume(false);
    }
  }

  async function handleSend(
    message?: string,
    options?: { bypassInterviewChoice?: boolean; confirmedAction?: ConfirmedChatAction },
  ) {
    const text = message ?? input.trim();
    if (!text || loading || loadingSession) {
      return;
    }
    setInput('');
    setStickToBottom(true);
    setMessages((prev) => [
      ...prev,
      { role: 'user', content: text },
      {
        role: 'assistant',
        content: '',
        streaming: true,
        trace: [],
        traceDurationMs: null,
        traceStartedAt: Date.now(),
        traceOutcome: 'completed',
      },
    ]);
    setLoading(true);
    setStreamTrace([]);
    setChatDurationMs(null);
    const startedAt = readNowMs();
    const abortController = new AbortController();
    chatStreamAbortRef.current = abortController;
    const updateStreamingAssistant = (updater: (message: MessageMeta) => MessageMeta) => {
      setMessages((prev) => {
        const next = [...prev];
        let targetIndex = -1;
        for (let index = next.length - 1; index >= 0; index -= 1) {
          if (next[index].role === 'assistant' && next[index].streaming) {
            targetIndex = index;
            break;
          }
        }
        if (targetIndex === -1) {
          for (let index = next.length - 1; index >= 0; index -= 1) {
            if (next[index].role === 'assistant') {
              targetIndex = index;
              break;
            }
          }
        }
        if (targetIndex === -1) {
          return prev;
        }
        next[targetIndex] = updater(next[targetIndex]);
        return next;
      });
    };

    try {
      const hasSidebarProfile = Boolean(profile.targetRole?.trim()) || profile.skills.length > 0;
      const response = await sendChatStream(
        {
          message: text,
          sessionId: sessionId ?? undefined,
          resumeText: resumeText ?? undefined,
          ...(hasSidebarProfile
            ? {
                candidate: {
                  name: profile.name?.trim() || '同学',
                  targetRole: normalizeTargetRole(profile.targetRole?.trim() || ''),
                  skills: profile.skills,
                  projects: [],
                  summary: resumeText ? resumeText.slice(0, 4000) : undefined,
                },
              }
            : {}),
          ...(options?.confirmedAction ? { confirmedAction: options.confirmedAction } : {}),
          crossSessionRetrievalEnabled: agentPreferences.crossSessionRetrievalEnabled,
        },
        {
          onTraceStep: (step) => {
            setStreamTrace((current) => upsertTraceStep(current, step));
            updateStreamingAssistant((current) => ({
              ...current,
              trace: upsertTraceStep(current.trace ?? [], step),
            }));
          },
          onDelta: (delta) => {
            if (!delta) {
              return;
            }
            updateStreamingAssistant((current) => ({
              ...current,
              content: `${current.content}${delta}`,
            }));
          },
          signal: abortController.signal,
        },
      );

      if (response.sessionId) {
        setSessionId(response.sessionId);
        void fetchChatSession(response.sessionId)
          .then((session) => {
            const sessionProfile = buildProfileFromSession(session);
            if (hasMeaningfulProfile(sessionProfile)) {
              setProfile((prev) => ({
                ...prev,
                ...sessionProfile,
              }));
            }
            setResumeText(session.resumeText ?? null);
            setActiveResumeAssetId(session.activeResumeAssetId ?? null);
            setResumeBindingMode(session.resumeBindingMode ?? 'auto');
          })
          .catch(() => undefined);
      }

      setStreamTrace((current) => finalizeTrace(current, response.trace));
      const finishedDurationMs = readNowMs() - startedAt;
      // 在对话气泡中展示完整回复 + 内嵌操作按钮（不再自动跳转）
      updateStreamingAssistant((current) => {
        const finalContent = shouldPreserveStreamingCitations(current.content, response.message, response.sources)
          ? current.content
          : response.message;
        return enrichAssistantMessage(
          {
            ...current,
            role: 'assistant',
            content: finalContent,
            streaming: false,
            trace: finalizeTrace(current.trace ?? [], response.trace),
            traceDurationMs: finishedDurationMs,
            traceOutcome: 'completed',
          },
          response,
        );
      });
      const assistantMessage = enrichAssistantMessage(
        { role: 'assistant', content: response.message, streaming: false },
        response,
      );
      const asksInterviewEntryChoice =
        response.actions.length === 1 && response.actions[0]?.actionType === 'start_interview' && !response.interview;
      if (asksInterviewEntryChoice && !options?.confirmedAction) {
        setInterviewEntryChoice({
          prompt: text,
          msg: assistantMessage,
          interviewConfig: response.actions[0].interviewConfig,
        });
      }
      void refreshSessions();
    } catch (error) {
      const finishedDurationMs = readNowMs() - startedAt;
      if (abortController.signal.aborted || isAbortError(error)) {
        updateStreamingAssistant((current) => ({
          ...current,
          content: current.content.trim() ? current.content : '已停止生成。',
          streaming: false,
          trace: finalizeTrace(current.trace ?? [], []),
          traceDurationMs: finishedDurationMs,
          traceOutcome: 'stopped',
        }));
      } else {
        updateStreamingAssistant((current) => ({
          ...current,
          role: 'assistant',
          content: '抱歉，处理时出现了问题，请稍后再试。',
          streaming: false,
          trace: finalizeTrace(current.trace ?? [], []),
          traceDurationMs: finishedDurationMs,
          traceOutcome: 'error',
        }));
      }
    } finally {
      if (chatStreamAbortRef.current === abortController) {
        chatStreamAbortRef.current = null;
      }
      setChatDurationMs(readNowMs() - startedAt);
      setLoading(false);
      inputRef.current?.focus();
    }
  }

  function handleNewSession() {
    clearAll();
    setSessionId(null);
    setMessages([]);
    setStreamTrace([]);
    setChatDurationMs(null);
    setActiveResumeAssetId(null);
    setResumeBindingMode('auto');
    inputRef.current?.focus();
    void createChatSession()
      .then((session) => {
        setSessionId(session.sessionId);
        applyResumeSessionDetail(session);
      })
      .catch(() => undefined);
  }

  async function handleRestoreSession(id: number) {
    if (loading || loadingSession) {
      return;
    }
    setLoadingSession(true);
    try {
      applySession(await fetchChatSession(id), { preserveRichMessages: true });
    } finally {
      setLoadingSession(false);
      inputRef.current?.focus();
    }
  }

  const cannotDeleteAll =
    loading || loadingSession || sessionsLoading || uploadingResume || savingSessionId !== null || !profileReady;

  async function handleDeleteAllSessions() {
    if (cannotDeleteAll) return;
    if (
      !window.confirm(
        '永久删除此工作区的所有会话（含置顶和归档）？进行中的关联面试将结束，简历、面试记录和长期记忆将保留。此操作无法撤销。',
      )
    )
      return;
    setLoadingSession(true);
    try {
      await deleteAllChatSessions();
      setSessions([]);
      setSessionsError('');
      setEditingSessionId(null);
      setInterviewEntryChoice(null);
      handleNewSession();
    } catch {
      setSessionsError('删除所有会话失败，请重试。');
    } finally {
      setLoadingSession(false);
    }
  }

  async function handleDeleteSession(id: number) {
    if (loading || loadingSession) {
      return;
    }
    setLoadingSession(true);
    try {
      await deleteChatSession(id);
      const fetched = await refreshSessions();
      if (id !== sessionId) {
        return;
      }
      const next = fetched.find((item) => item.id !== id);
      if (next) {
        applySession(await fetchChatSession(next.id));
      } else {
        clearAll();
        setSessionId(null);
        setMessages([]);
        setStreamTrace([]);
        setChatDurationMs(null);
      }
    } finally {
      setLoadingSession(false);
      inputRef.current?.focus();
    }
  }

  async function handleArchiveSession(id: number) {
    if (loading || loadingSession) {
      return;
    }
    setLoadingSession(true);
    try {
      await archiveChatSession(id);
      const fetched = await refreshSessions();
      if (id !== sessionId) {
        return;
      }
      const next = fetched.find((item) => item.id !== id);
      if (next) {
        applySession(await fetchChatSession(next.id));
      } else {
        clearAll();
        setSessionId(null);
        setMessages([]);
        setStreamTrace([]);
        setChatDurationMs(null);
      }
    } finally {
      setLoadingSession(false);
      inputRef.current?.focus();
    }
  }

  async function handleTogglePinSession(item: ChatSessionSummary) {
    if (loading || loadingSession || savingSessionId) {
      return;
    }
    setSavingSessionId(item.id);
    try {
      await updateChatSession(item.id, { pinned: !item.pinnedAt });
      void refreshSessions();
    } finally {
      setSavingSessionId(null);
    }
  }

  function beginRenameSession(item: ChatSessionSummary) {
    setEditingSessionId(item.id);
    setEditingSessionTitle(item.title || `Session ${item.id}`);
  }

  async function submitRenameSession(id: number) {
    const title = editingSessionTitle.trim();
    if (!title) {
      return;
    }
    setSavingSessionId(id);
    try {
      const updated = await updateChatSession(id, { title });
      setSessions((prev) => prev.map((item) => (item.id === id ? { ...item, ...updated } : item)));
      setEditingSessionId(null);
      setEditingSessionTitle('');
    } finally {
      setSavingSessionId(null);
    }
  }

  function handleAction(action: ChatAction, msg?: MessageMeta) {
    if (action.actionType === 'view_interview_report') {
      const targetId = action.interviewConfig?.interviewSessionId;
      if (targetId) {
        void navigate('/interview', { state: { reportSessionId: targetId } });
      }
      return;
    }
    if (action.actionType === 'start_interview') {
      setInterviewEntryChoice({ msg, interviewConfig: action.interviewConfig });
      return;
    }
    if (action.actionType.startsWith('handoff_')) {
      void handleSend(HANDOFF_MESSAGES[action.actionType] ?? action.description);
      return;
    }
    if (action.actionType.startsWith('confirm_tool:')) {
      void handleSend(action.description || '确认执行', {
        confirmedAction: { actionType: action.actionType, confirmationId: action.confirmationId },
      });
      return;
    }
    const labels: Record<string, string> = {
      match_jobs: '帮我做岗位匹配',
      generate_resume: '帮我优化简历',
      search_jobs: '帮我搜索岗位',
      get_job_detail: '查看岗位详情',
    };
    void handleSend(labels[action.actionType] ?? action.description);
  }

  function buildFlowState(
    actionType: string,
    msg?: MessageMeta,
    interviewConfig?: ChatAction['interviewConfig'],
    flowExtra?: InterviewFlowExtra,
  ) {
    const effectiveInterviewConfig = interviewConfig ?? flowExtra?.interviewConfig;
    const state: Record<string, unknown> = { fromChat: true, reset: true };
    if (sessionId) {
      state.chatSessionId = sessionId;
    }
    if (profile.targetRole) {
      state.targetRole = profile.targetRole;
    }
    if (resumeText) {
      state.resumeText = resumeText;
    }
    if (profile.skills.length) {
      state.skills = profile.skills;
    }
    const dataSource: ChatResumeReviewMeta | undefined = msg;
    if (actionType === 'generate_resume' && dataSource?.resumeData) {
      state.resumeResult = dataSource.resumeData;
      if (dataSource.resumeReviewDecisions) {
        state.resumeReviewDecisions = dataSource.resumeReviewDecisions;
      }
      if (dataSource.resumeSupplementTexts) {
        state.resumeSupplementTexts = dataSource.resumeSupplementTexts;
      }
    }
    if (actionType === 'match_jobs' && dataSource?.matchData) {
      state.matchResult = dataSource.matchData;
    }
    if (actionType === 'start_interview' && dataSource?.interviewData) {
      state.interviewData = dataSource.interviewData;
    }
    if (actionType === 'start_interview' && effectiveInterviewConfig) {
      state.recommendedInterviewType = effectiveInterviewConfig.interviewType;
      state.recommendedInterviewReason = effectiveInterviewConfig.recommendationReason;
      state.recommendedRounds = effectiveInterviewConfig.rounds;
      state.recommendedFocusInstructions = effectiveInterviewConfig.focusInstructions;
      state.recommendedCustomInstructions = effectiveInterviewConfig.customInstructions;
      state.recommendedTargetCompany = effectiveInterviewConfig.targetCompany;
      state.recommendedUseInterviewMemory = effectiveInterviewConfig.useInterviewMemory ?? true;
      if (effectiveInterviewConfig.targetRole) {
        state.targetRole = effectiveInterviewConfig.targetRole;
      }
    }
    if (flowExtra?.targetJobId) {
      state.targetJobId = flowExtra.targetJobId;
    }
    if (flowExtra?.matchedJob) {
      state.matchedJob = flowExtra.matchedJob;
    }
    if (flowExtra?.targetRole) {
      state.targetRole = flowExtra.targetRole;
    }
    return state;
  }

  function clearFlowSessionState(actionType: string) {
    const prefixMap: Record<string, string> = {
      match_jobs: 'jobagent:match:',
      generate_resume: 'jobagent:resume:',
      start_interview: 'jobagent:interview:',
    };
    const prefix = prefixMap[actionType];
    if (prefix) {
      Object.keys(window.sessionStorage)
        .filter((k) => k.startsWith(prefix))
        .forEach((k) => window.sessionStorage.removeItem(k));
    }
  }

  function navigateToInterviewPage(
    msg?: MessageMeta,
    prompt?: string,
    interviewConfig?: ChatAction['interviewConfig'],
  ) {
    clearFlowSessionState('start_interview');
    const interviewLaunchId = createInterviewLaunchId(sessionId, prompt);
    void navigate('/interview', {
      state: {
        ...buildFlowState('start_interview', msg, interviewConfig),
        launchMode: 'page_structured',
        originalPrompt: prompt,
        interviewLaunchId,
      },
    });
  }

  function updateInterviewChoiceConfig(next: Partial<InterviewRecommendationConfig>) {
    setInterviewEntryChoice((current) => {
      if (!current) {
        return current;
      }
      return {
        ...current,
        interviewConfig: {
          ...normalizeInterviewConfig(current.interviewConfig),
          ...next,
        },
      };
    });
  }

  function handleChooseChatInterview() {
    const pending = interviewEntryChoice;
    setInterviewEntryChoice(null);
    if (pending?.msg?.interviewData) {
      inputRef.current?.focus();
      return;
    }
    void handleSend(pending?.prompt || '开始模拟面试', {
      bypassInterviewChoice: true,
      confirmedAction: {
        actionType: 'start_interview',
        deliveryMode: 'chat_quick',
        interviewConfig: normalizeInterviewConfig(pending?.interviewConfig),
      },
    });
  }

  function handleChooseInterviewPage() {
    const pending = interviewEntryChoice;
    setInterviewEntryChoice(null);
    navigateToInterviewPage(pending?.msg, pending?.prompt, normalizeInterviewConfig(pending?.interviewConfig));
  }

  function handleNavigateToFlow(actionType: string, msg?: MessageMeta, flowExtra?: InterviewFlowExtra) {
    if (actionType === 'start_interview') {
      if (flowExtra?.targetJobId) {
        clearFlowSessionState('start_interview');
        void navigate('/interview', {
          state: {
            ...buildFlowState('start_interview', msg, undefined, flowExtra),
            launchMode: 'page_structured',
          },
        });
        return;
      }
      const action = msg?.actions?.find((item) => item.actionType === 'start_interview');
      setInterviewEntryChoice({ msg, interviewConfig: action?.interviewConfig });
      return;
    }
    const flow = FLOW_LABELS[actionType];
    if (!flow) {
      return;
    }
    clearFlowSessionState(actionType);
    void navigate(flow.path, { state: buildFlowState(actionType, msg, undefined, flowExtra) });
  }

  function handleSelectRole(role: string) {
    setProfile((prev) => ({ ...prev, targetRole: normalizeTargetRole(role) }));
    setProfileReady(true);
  }

  function isDraggingFile(event: DragEvent<HTMLElement>) {
    return Array.from(event.dataTransfer.types).includes('Files');
  }

  function handleResumeDragOver(event: DragEvent<HTMLElement>) {
    if (!isDraggingFile(event) || uploadingResume) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = 'copy';
    setIsDraggingResume(true);
  }

  function handleResumeDragLeave(event: DragEvent<HTMLElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
      setIsDraggingResume(false);
    }
  }

  function handleResumeDrop(event: DragEvent<HTMLElement>) {
    if (!isDraggingFile(event)) {
      return;
    }
    event.preventDefault();
    setIsDraggingResume(false);
    const file = event.dataTransfer.files?.[0];
    if (file) {
      void handleUploadResume(file);
    }
  }

  const handleBubbleMessageUpdate = useCallback(
    (index: number, updater: (msg: MessageMeta) => MessageMeta) => {
      setMessages((prev) => {
        const next = [...prev];
        if (index >= 0 && index < next.length) {
          next[index] = updater(next[index]);
        }
        return next;
      });
    },
    [setMessages],
  );

  const handleBubbleStreamTrace = useCallback(
    (steps: TraceStep[], messageIndex: number) => {
      setStreamTrace((current) => steps.reduce((acc, step) => upsertTraceStep(acc, step), current));
      setMessages((prev) =>
        prev.map((message, index) =>
          index === messageIndex && message.role === 'assistant'
            ? { ...message, trace: steps.reduce((acc, step) => upsertTraceStep(acc, step), message.trace ?? []) }
            : message,
        ),
      );
    },
    [setMessages, setStreamTrace],
  );

  async function answerResumeQuestions(index: number, answers: ResumeClarification[]) {
    const draft = messages[index]?.resumeData;
    if (!draft || loading || loadingSession || chatStreamAbortRef.current) return;
    const controller = new AbortController();
    chatStreamAbortRef.current = controller;
    setLoading(true);
    setStreamTrace([]);
    const structured = draft.structuredResume;
    const { targetRole, ...context } = draft.chatContext ?? {};
    try {
      const result = await generateResumeStream(
        {
          ...context,
          candidate: {
            name: profile.name || '同学',
            targetRole: targetRole || profile.targetRole,
            summary: structured.summary,
            skills: structured.skills,
            projects: structured.projects,
          },
          conversationSessionId: sessionId,
          resumeText: resumeText || draft.baseResume.markdown,
          structuredResume: structured,
          structuredResumeEdited: true,
          clarifications: answers,
          phase: 'draft',
          planMode: 'continue',
          autoReview: true,
        },
        { signal: controller.signal, onTraceStep: step => handleBubbleStreamTrace([step], index) },
      );
      if (controller.signal.aborted) throw new Error('已停止改写，可以调整答案后重试。');
      const markdown = result.optimizedResume?.markdown;
      if (markdown) setResumeText(markdown);
      handleBubbleMessageUpdate(index, current => ({
        ...current,
        content: markdown ? '简历已更新，可以查看修改对照或继续告诉我想改哪里。' : '请核对下面的简历草稿。',
        resumeData: result,
      }));
      setStreamTrace(result.trace);
    } catch (cause) {
      if (controller.signal.aborted || isAbortError(cause)) throw new Error('已停止改写，可以调整答案后重试。');
      throw cause;
    } finally {
      if (chatStreamAbortRef.current === controller) chatStreamAbortRef.current = null;
      setLoading(false);
    }
  }

  const latestResumeIndex = messages.reduce((last, msg, i) => msg.resumeData ? i : last, -1);

  const messageScrollRef = useRef<HTMLDivElement>(null);
  const lastMessage = messages[messages.length - 1];
  const lastMessageContentLength = lastMessage?.content.length ?? 0;
  const lastMessageTraceLength = lastMessage?.trace?.length ?? 0;
  const lastMessageStreaming = Boolean(lastMessage?.streaming);

  useEffect(() => {
    if (!lastMessageStreaming || !stickToBottom || !settings.autoScrollChat) return;
    const container = messageScrollRef.current;
    if (container && typeof container.scrollTo === 'function') {
      container.scrollTo({ top: container.scrollHeight, behavior: 'smooth' });
    }
  }, [lastMessageContentLength, lastMessageStreaming, lastMessageTraceLength, settings.autoScrollChat, stickToBottom]);

  async function handleResumeBindingChange(value: string) {
    const payload =
      value === '__auto__'
        ? { mode: 'auto' as const }
        : value === '__none__'
          ? { mode: 'none' as const }
          : { mode: 'manual' as const, assetId: Number(value.slice(6)) };
    setResumeBindingLoading(true);
    setResumeBindingError('');
    try {
      let targetSessionId = sessionId;
      if (!targetSessionId) {
        const created = await createChatSession();
        targetSessionId = created.sessionId;
        setSessionId(targetSessionId);
      }
      const updated = await updateChatSessionResume(targetSessionId, payload);
      applyResumeSessionDetail(updated);
    } catch (err) {
      setResumeBindingError(err instanceof Error ? err.message : '切换简历失败，请稍后再试。');
    } finally {
      setResumeBindingLoading(false);
    }
  }

  return (
    <div className="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_320px]">
      <Card className="flex min-w-0 flex-col">
        <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-3 space-y-0 border-b border-slate-100 pb-3.5">
          <div className="min-w-0">
            <CardTitle>智能对话</CardTitle>
            {profileReady && (profile.targetRole || profile.skills?.length || profile.resumeUploaded) ? (
              <p className="mt-1 text-xs leading-5 text-slate-500">
                {profile.targetRole ? (
                  <span>
                    目标 <strong className="font-medium text-slate-700">{profile.targetRole}</strong>
                  </span>
                ) : (
                  '未设目标岗位'
                )}
                {profile.skills?.length ? ` · ${profile.skills.length} 项技能` : ''}
                {profile.resumeUploaded ? ' · 已上传简历' : ''}
              </p>
            ) : null}
          </div>
          <div className="flex items-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1">
            <span className="mr-1 text-xs text-slate-500">共享记忆</span>
            <button
              type="button"
              className={cn(
                'flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors disabled:opacity-50',
                memoryConfigEnabled ? 'bg-emerald-50 text-emerald-700' : 'text-slate-500 hover:bg-white',
              )}
              onClick={() => {
                void handleToggleMemoryConfig();
              }}
              disabled={memoryConfigLoading || memoryConfigSaving}
              title={
                memoryConfigEnabled
                  ? '跨对话读取长期档案：已开启，新会话会自动带入长期画像。点击关闭。'
                  : '跨对话读取长期档案：已关闭，新会话不会带入长期画像。点击开启。'
              }
            >
              <span className={cn('size-1.5 rounded-full', memoryConfigEnabled ? 'bg-emerald-500' : 'bg-slate-300')} />
              读取
            </button>
            <button
              type="button"
              className={cn(
                'flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] font-medium transition-colors disabled:opacity-50',
                profileWriteEnabled ? 'bg-emerald-50 text-emerald-700' : 'text-slate-500 hover:bg-white',
              )}
              onClick={() => {
                void handleToggleProfileWrite();
              }}
              disabled={memoryConfigLoading || memoryConfigSaving}
              title={
                profileWriteEnabled
                  ? '长期记忆自动写入：已开启，简历与对话中的稳定信息会直接写入长期档案，可在记忆管理中查看或调整。点击关闭。'
                  : '长期记忆自动写入：已关闭，新信息只保留在当前会话。点击开启。'
              }
            >
              <span className={cn('size-1.5 rounded-full', profileWriteEnabled ? 'bg-emerald-500' : 'bg-slate-300')} />
              自动写入
            </button>
          </div>
        </CardHeader>
        <CardContent
          className="relative flex min-w-0 flex-1 flex-col gap-3 pt-4"
          onDragEnter={handleResumeDragOver}
          onDragOver={handleResumeDragOver}
          onDragLeave={handleResumeDragLeave}
          onDrop={handleResumeDrop}
        >
          {isDraggingResume ? (
            <div className="pointer-events-none absolute inset-6 z-20 flex items-center justify-center rounded-2xl border border-dashed border-brand-400 bg-brand-50/95 px-6 text-center text-sm font-semibold text-brand-800 shadow-lg">
              松开即可上传简历文件
            </div>
          ) : null}
          <div
            ref={messageScrollRef}
            onScroll={(event) => {
              const el = event.currentTarget;
              setStickToBottom(el.scrollHeight - el.scrollTop - el.clientHeight < 120);
            }}
            className={cn(
              'flex h-[62vh] min-h-[460px] max-h-[780px] min-w-0 flex-col space-y-4 overflow-y-auto overflow-x-hidden rounded-xl border border-slate-200/80 bg-slate-50/80 p-4 transition-colors',
              isDraggingResume && 'border-brand-400 bg-brand-50/80',
            )}
          >
            {messages.length === 0 && (
              <div className="my-auto flex flex-col items-center justify-center gap-4 py-10 text-center">
                <span className="flex size-12 items-center justify-center rounded-2xl bg-brand-50 text-brand-600 ring-1 ring-brand-100">
                  <Bot className="size-6" />
                </span>
                <div className="space-y-1.5">
                  <p className="text-base font-semibold text-slate-900">和求职助手聊一聊</p>
                  <p className="mx-auto max-w-sm text-sm leading-6 text-slate-500">
                    告诉我你想做什么，Agent 会自动识别意图并选择合适的工具帮你完成岗位匹配、简历优化或模拟面试。
                  </p>
                </div>
                <div className="mt-1 flex flex-wrap justify-center gap-2">
                  {QUICK_PROMPTS.map((prompt) => (
                    <button
                      key={prompt.label}
                      type="button"
                      className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 shadow-sm transition-colors hover:border-brand-300 hover:bg-brand-50 hover:text-brand-800 disabled:opacity-50"
                      onClick={() => {
                        if (prompt.label === '开始模拟面试') {
                          setInterviewEntryChoice({ prompt: prompt.message });
                          return;
                        }
                        void handleSend(prompt.message);
                      }}
                      disabled={loading}
                    >
                      <prompt.icon className="size-3.5 text-brand-600" />
                      {prompt.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((msg, idx) => (
              <MessageBubble
                key={idx}
                msg={msg}
                messageIndex={idx}
                loading={loading}
                sessionId={sessionId}
                resumeText={resumeText}
                profile={profile}
                onAction={handleAction}
                onNavigate={handleNavigateToFlow}
                onPrefillInput={(text) => {
                  setInput(text);
                  window.setTimeout(() => {
                    inputRef.current?.focus();
                    const length = inputRef.current?.value.length ?? 0;
                    inputRef.current?.setSelectionRange(length, length);
                  }, 0);
                }}
                onResumeAnswers={idx === latestResumeIndex && msg.resumeData?.status === 'needs_input'
                  ? answers => answerResumeQuestions(idx, answers) : undefined}
                onMessageUpdate={handleBubbleMessageUpdate}
                onStreamTrace={handleBubbleStreamTrace}
                autoCollapseTrace={settings.autoCollapseTrace}
              />
            ))}
          </div>

          {interviewEntryChoice
            ? (() => {
                const config = normalizeInterviewConfig(interviewEntryChoice.interviewConfig);
                const focusText = config.focusInstructions?.join('\n') ?? '';
                return (
                  <div className="rounded-xl border border-amber-200 bg-amber-50/80 p-4">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-semibold text-slate-950">选择面试练习方式</p>
                        <p className="mt-1 text-xs leading-5 text-slate-600">
                          Chat 内适合快速追问；面试专页适合查看历史、载入简历并继续完整练习。
                        </p>
                        <div className="mt-3 rounded-2xl border border-amber-200 bg-white/70 px-3 py-3 text-xs text-slate-700">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant="accent">已推荐：{interviewTypeLabel(config.interviewType)}</Badge>
                            {config.recommendationReason ? (
                              <span className="leading-5 text-slate-500">原因：{config.recommendationReason}</span>
                            ) : null}
                          </div>
                          <div className="mt-3 grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
                            <div>
                              <label htmlFor="chat-interview-type" className="text-xs font-medium text-slate-600">
                                面试类型
                              </label>
                              <select
                                id="chat-interview-type"
                                className="mt-1 h-9 w-full rounded-lg border border-slate-200 bg-white px-3 text-sm text-slate-900"
                                value={config.interviewType}
                                onChange={(event) =>
                                  updateInterviewChoiceConfig({
                                    interviewType: event.target.value as InterviewRecommendationType,
                                  })
                                }
                              >
                                {Object.entries(INTERVIEW_TYPE_LABELS).map(([value, label]) => (
                                  <option key={value} value={value}>
                                    {label}
                                  </option>
                                ))}
                              </select>
                            </div>
                            <div>
                              <span className="text-xs font-medium text-slate-600">轮数</span>
                              <div className="mt-1 flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-1">
                                <button
                                  type="button"
                                  className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                                  disabled={(config.rounds ?? 7) <= CHAT_INTERVIEW_MIN_ROUNDS}
                                  onClick={() =>
                                    updateInterviewChoiceConfig({
                                      rounds: clampChatInterviewRounds((config.rounds ?? 7) - 1),
                                    })
                                  }
                                >
                                  -
                                </button>
                                <span className="min-w-12 text-center text-sm font-semibold text-slate-900">
                                  {config.rounds} 轮
                                </span>
                                <button
                                  type="button"
                                  className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                                  disabled={(config.rounds ?? 7) >= CHAT_INTERVIEW_MAX_ROUNDS}
                                  onClick={() =>
                                    updateInterviewChoiceConfig({
                                      rounds: clampChatInterviewRounds((config.rounds ?? 7) + 1),
                                    })
                                  }
                                >
                                  +
                                </button>
                              </div>
                            </div>
                          </div>
                          <div className="mt-3">
                            <label htmlFor="chat-interview-focus" className="text-xs font-medium text-slate-600">
                              关注方向
                            </label>
                            <Textarea
                              id="chat-interview-focus"
                              className="mt-1 min-h-16 bg-white text-sm"
                              value={focusText}
                              onChange={(event) =>
                                updateInterviewChoiceConfig({
                                  focusInstructions: event.target.value
                                    .split('\n')
                                    .map((item) => item.trim())
                                    .filter(Boolean),
                                })
                              }
                            />
                          </div>
                          <label className="mt-3 flex items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-3 py-2">
                            <span>
                              <span className="block text-xs font-medium text-slate-700">使用长期记忆</span>
                              <span className="block text-xs leading-5 text-slate-500">
                                将历史薄弱点和最近简历用于定制本场面试
                              </span>
                            </span>
                            <input
                              type="checkbox"
                              className="size-4 accent-amber-500"
                              checked={config.useInterviewMemory ?? true}
                              onChange={(event) =>
                                updateInterviewChoiceConfig({ useInterviewMemory: event.target.checked })
                              }
                            />
                          </label>
                        </div>
                      </div>
                      <Button type="button" size="sm" variant="outline" onClick={() => setInterviewEntryChoice(null)}>
                        取消
                      </Button>
                    </div>
                    <div className="mt-3 flex flex-wrap gap-2">
                      <Button type="button" size="sm" onClick={handleChooseChatInterview} disabled={loading}>
                        <Bot className="size-3.5" />
                        {interviewEntryChoice.msg?.interviewData ? '继续在对话中回答' : '在对话中快速练习'}
                      </Button>
                      <Button type="button" size="sm" variant="secondary" onClick={handleChooseInterviewPage}>
                        <Sparkles className="size-3.5" />
                        进入面试专页
                      </Button>
                    </div>
                  </div>
                );
              })()
            : null}

          <form
            className="flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white p-1.5 shadow-sm transition-colors focus-within:border-brand-400 focus-within:ring-2 focus-within:ring-brand-500/15"
            onSubmit={(event) => {
              event.preventDefault();
              void handleSend();
            }}
          >
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="size-10 shrink-0 rounded-lg text-slate-500"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploadingResume}
              title="上传简历"
              aria-label="上传简历"
            >
              {uploadingResume ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}
            </Button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.docx,.md"
              className="sr-only"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) {
                  void handleUploadResume(file);
                }
                event.target.value = '';
              }}
            />
            <VoiceInputButton onTranscription={(text) => setInput((prev) => prev + text)} disabled={loading} />
            <Textarea
              ref={inputRef}
              placeholder={profile.resumeUploaded ? '简历已上传，直接说需求…' : '告诉我你想做什么…'}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== 'Enter' || e.nativeEvent.isComposing) return;
                const shouldSend = settings.enterKeyBehavior === 'mod-enter' ? e.ctrlKey || e.metaKey : !e.shiftKey;
                if (shouldSend) {
                  e.preventDefault();
                  void handleSend();
                }
              }}
              className="min-h-10 flex-1 resize-none border-0 bg-transparent px-2 py-2 shadow-none focus:border-transparent focus:ring-0"
              rows={1}
            />
            {loading ? (
              <Button
                type="button"
                size="icon"
                variant="secondary"
                className="size-10 shrink-0 rounded-lg"
                onClick={() => chatStreamAbortRef.current?.abort()}
                title="停止生成"
                aria-label="停止生成"
              >
                <Square className="size-3.5" />
              </Button>
            ) : (
              <Button
                type="submit"
                size="icon"
                variant="accent"
                className="size-10 shrink-0 rounded-lg"
                disabled={!input.trim()}
                aria-label="发送消息"
              >
                <Send className="size-4" />
              </Button>
            )}
          </form>
          <p className="-mt-1 text-right text-[10px] text-slate-400">
            {settings.enterKeyBehavior === 'mod-enter'
              ? 'Ctrl / ⌘ + Enter 发送 · Enter 换行'
              : 'Enter 发送 · Shift + Enter 换行'}
          </p>
        </CardContent>
      </Card>

      <div className="space-y-6">
        {/* Live resume preview — appears when resume workflow is active */}
        {(() => {
          const snapshot = extractResumeSnapshot(streamTrace);
          if (snapshot) {
            return <ResumeLivePreview snapshot={snapshot} isRunning={loading} />;
          }
          return null;
        })()}

        <Card>
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <CardTitle className="text-sm">历史会话</CardTitle>
              <Button
                variant="outline"
                size="sm"
                className="h-8 gap-1.5 text-xs"
                onClick={handleNewSession}
                disabled={loadingSession || loading}
              >
                新会话
              </Button>
            </div>
          </CardHeader>
          <CardContent className="space-y-2">
            {sessionId ? (
              <p className="text-xs text-slate-500">当前 Session：{sessionId}</p>
            ) : (
              <p className="text-xs text-slate-500">新会话将在发送消息或上传文件后保存。</p>
            )}
            {sessionsError && visibleSessions.length > 0 && (
              <p role="alert" className="text-xs text-red-600">
                {sessionsError}
              </p>
            )}
            <div className="session-list-scroll max-h-64 space-y-1.5 overflow-x-hidden overflow-y-auto px-1 py-0.5">
              {sessionsLoading && visibleSessions.length === 0 ? (
                <p className="py-2 text-center text-xs text-slate-400">正在加载历史会话…</p>
              ) : sessionsError && visibleSessions.length === 0 ? (
                <p role="alert" className="py-2 text-center text-xs text-red-500">
                  {sessionsError}
                </p>
              ) : visibleSessions.length === 0 ? (
                <p className="rounded-xl border border-dashed border-slate-200 py-5 text-center text-xs text-slate-400 dark:border-slate-700">
                  暂无历史会话
                </p>
              ) : (
                visibleSessions.map((item) => {
                  const isEditing = editingSessionId === item.id;
                  const isActive = item.id === sessionId;
                  const isBusy = loadingSession || loading || savingSessionId === item.id;
                  const sessionTime = formatSessionTime(item.updatedAt);
                  return (
                    <div
                      key={item.id}
                      title={item.title || `Session ${item.id}`}
                      className={cn(
                        'session-item relative rounded-xl border px-2.5 py-2 transition-all duration-200',
                        isActive
                          ? 'border-brand-200/90 bg-brand-50/70 shadow-sm ring-1 ring-brand-200/80 dark:border-brand-200/70'
                          : 'border-slate-200/80 bg-white hover:border-slate-300 hover:bg-slate-50/70 hover:shadow-sm dark:border-slate-800 dark:bg-slate-900/60 dark:hover:border-slate-700 dark:hover:bg-slate-800/60',
                      )}
                    >
                      {isEditing ? (
                        <div className="flex items-center gap-1.5">
                          <Input
                            className="h-8 min-w-0 flex-1 rounded-lg px-2 py-1 text-xs"
                            value={editingSessionTitle}
                            autoFocus
                            onChange={(event) => setEditingSessionTitle(event.target.value)}
                            onKeyDown={(event) => {
                              if (event.key === 'Enter') {
                                event.preventDefault();
                                void submitRenameSession(item.id);
                              }
                              if (event.key === 'Escape') {
                                setEditingSessionId(null);
                                setEditingSessionTitle('');
                              }
                            }}
                          />
                          <button
                            type="button"
                            className="rounded-lg p-1.5 text-emerald-600 transition hover:bg-emerald-50 disabled:opacity-50 dark:hover:bg-emerald-500/10"
                            onClick={() => {
                              void submitRenameSession(item.id);
                            }}
                            disabled={isBusy || !editingSessionTitle.trim()}
                            title="保存名称"
                          >
                            <Check className="size-3.5" />
                          </button>
                          <button
                            type="button"
                            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50 dark:hover:bg-slate-700"
                            onClick={() => {
                              setEditingSessionId(null);
                              setEditingSessionTitle('');
                            }}
                            disabled={isBusy}
                            title="取消重命名"
                          >
                            <X className="size-3.5" />
                          </button>
                        </div>
                      ) : (
                        <>
                          <button
                            type="button"
                            className="flex w-full min-w-0 flex-col gap-1.5 rounded-md text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-400 disabled:opacity-60"
                            onClick={() => {
                              void handleRestoreSession(item.id);
                            }}
                            disabled={loadingSession || loading}
                          >
                            <span className="flex w-full min-w-0 items-center gap-2">
                              <span
                                className={cn(
                                  'flex size-6 shrink-0 items-center justify-center rounded-md transition-colors',
                                  isActive
                                    ? 'bg-brand-100 text-brand-700'
                                    : 'bg-slate-100 text-slate-400 dark:bg-slate-800 dark:text-slate-400',
                                )}
                              >
                                <MessageSquare className="size-3.5" />
                              </span>
                              {item.pinnedAt ? (
                                <Pin className="size-3 shrink-0 fill-amber-400 text-amber-500" />
                              ) : null}
                              <span
                                className={cn(
                                  'block min-w-0 flex-1 truncate text-xs font-medium leading-5',
                                  isActive
                                    ? 'text-brand-800'
                                    : 'text-slate-700 dark:text-slate-200',
                                )}
                              >
                                {item.title || `Session ${item.id}`}
                              </span>
                            </span>
                            <span className="flex w-full min-w-0 items-center gap-1.5 pl-8 text-[11px] leading-4 text-slate-400">
                              {isActive ? (
                                <span className="shrink-0 rounded bg-brand-100 px-1 text-[10px] font-medium leading-4 text-brand-700">
                                  当前
                                </span>
                              ) : null}
                              {sessionTime ? (
                                <span className="shrink-0 tabular-nums">{sessionTime}</span>
                              ) : null}
                              {item.summary ? (
                                <span className="block min-w-0 flex-1 truncate">{item.summary}</span>
                              ) : null}
                              {!sessionTime && !item.summary && !isActive ? (
                                <span className="truncate text-slate-300">会话 #{item.id}</span>
                              ) : null}
                            </span>
                          </button>
                          <div
                            className="session-card-actions pointer-events-none absolute right-2 top-1.5 flex items-center gap-0.5 rounded-lg border border-slate-200/90 bg-white/95 p-0.5 opacity-0 shadow-md backdrop-blur transition-opacity duration-150 dark:border-slate-700 dark:bg-slate-900/95"
                          >
                            <button
                              type="button"
                              className={cn(
                                'rounded-md p-1.5 transition focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand-400 disabled:opacity-50',
                                item.pinnedAt
                                  ? 'bg-brand-50/60 text-brand-600 hover:bg-brand-100'
                                  : 'text-slate-500 hover:bg-slate-100 hover:text-brand-600 dark:text-slate-300 dark:hover:bg-slate-800',
                              )}
                              onClick={() => {
                                void handleTogglePinSession(item);
                              }}
                              disabled={isBusy}
                              title={item.pinnedAt ? '取消置顶' : '置顶会话'}
                            >
                              <Pin className={cn('size-3.5', item.pinnedAt && 'fill-amber-400')} />
                            </button>
                            <button
                              type="button"
                              className="rounded-md p-1.5 text-slate-500 transition hover:bg-slate-100 hover:text-slate-800 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand-400 disabled:opacity-50 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100"
                              onClick={() => beginRenameSession(item)}
                              disabled={isBusy}
                              title="重命名会话"
                            >
                              <Pencil className="size-3.5" />
                            </button>
                            <button
                              type="button"
                              className="rounded-md p-1.5 text-slate-500 transition hover:bg-slate-100 hover:text-slate-800 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-brand-400 disabled:opacity-50 dark:text-slate-300 dark:hover:bg-slate-800 dark:hover:text-slate-100"
                              onClick={() => {
                                void handleArchiveSession(item.id);
                              }}
                              disabled={isBusy}
                              title="归档会话"
                            >
                              <Archive className="size-3.5" />
                            </button>
                            <button
                              type="button"
                              className="rounded-md p-1.5 text-slate-500 transition hover:bg-rose-50 hover:text-rose-600 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-rose-400 disabled:opacity-50 dark:text-slate-300 dark:hover:bg-rose-500/15 dark:hover:text-rose-400"
                              onClick={() => {
                                void handleDeleteSession(item.id);
                              }}
                              disabled={isBusy}
                              title="删除会话"
                            >
                              <Trash2 className="size-3.5" />
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                  );
                })
              )}
            </div>
            <div className="mt-2 flex items-center justify-between">
              <Button
                variant="ghost"
                size="sm"
                className="text-xs text-slate-500"
                onClick={() => setShowSessionDrawer(true)}
              >
                查看全部 →
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="text-xs text-red-600 hover:bg-red-50 hover:text-red-700"
                disabled={cannotDeleteAll}
                onClick={handleDeleteAllSessions}
              >
                删除所有会话
              </Button>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">求职档案</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <div>
              <p className="font-medium text-slate-950">目标岗位</p>
              {profile.targetRole ? (
                <div className="mt-1 flex items-center gap-2">
                  <Badge variant="accent">{profile.targetRole}</Badge>
                  <button
                    type="button"
                    className="text-xs text-slate-400 underline"
                    onClick={() => setProfile((p) => ({ ...p, targetRole: '' }))}
                  >
                    清除
                  </button>
                </div>
              ) : (
                <SearchableSelect
                  id="chat-role"
                  className="mt-1"
                  value=""
                  options={roleOptions}
                  placeholder="输入岗位关键词"
                  emptyMessage="没有匹配的岗位"
                  size="sm"
                  onOpen={() => {
                    void loadJobs();
                  }}
                  onChange={handleSelectRole}
                />
              )}
            </div>

            {profile.skills.length > 0 && (
              <div>
                <p className="font-medium text-slate-950">已识别技能</p>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  {profile.skills.slice(0, 8).map((skill) => (
                    <Badge key={skill} variant="secondary">
                      {skill}
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <p className="font-medium text-slate-950">简历</p>
                {profile.resumeUploaded ? (
                  <span className="rounded-full bg-brand-50 px-2 py-0.5 text-[10px] font-medium text-brand-700 ring-1 ring-inset ring-brand-200">
                    {resumeBindingMode === 'auto' ? '简历库默认' : '当前会话专用'}
                  </span>
                ) : resumeBindingMode === 'none' ? (
                  <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-500">已解绑</span>
                ) : null}
              </div>
              <p className="text-xs text-slate-500">
                {profile.resumeUploaded
                  ? profile.uploadFileName
                    ? `已就绪「${profile.uploadFileName}」`
                    : '已绑定简历，可直接用于匹配与优化'
                  : resumeBindingMode === 'none'
                    ? '当前对话不使用简历'
                    : '未上传，可点击下方选择简历库简历或直接上传'}
              </p>
              {(() => {
                const selectValue =
                  resumeBindingMode === 'auto'
                    ? '__auto__'
                    : resumeBindingMode === 'none'
                      ? '__none__'
                      : activeResumeAssetId
                        ? `asset:${activeResumeAssetId}`
                        : '__manual__';
                const hasSelectedAsset =
                  activeResumeAssetId !== null && resumeAssets.some((asset) => asset.id === activeResumeAssetId);
                return (
                  <select
                    aria-label="当前对话简历"
                    value={selectValue}
                    disabled={resumeBindingLoading || loading}
                    onChange={(event) => void handleResumeBindingChange(event.target.value)}
                    className="h-8 w-full rounded-lg border border-slate-200 bg-white px-2 text-xs text-slate-700 transition-colors focus:border-brand-400 focus:outline-none disabled:opacity-60"
                  >
                    <option value="__auto__">自动使用简历库默认/最新简历</option>
                    {selectValue === '__manual__' ? (
                      <option value="__manual__" disabled>
                        当前会话自定义简历
                      </option>
                    ) : null}
                    {resumeAssets.map((asset) => (
                      <option key={asset.id} value={`asset:${asset.id}`}>
                        {resumeAssetTitle(asset)}
                        {asset.isDefault ? '（默认）' : ''}
                      </option>
                    ))}
                    {activeResumeAssetId !== null && !hasSelectedAsset && selectValue.startsWith('asset:') ? (
                      <option value={selectValue}>当前已绑定简历</option>
                    ) : null}
                    <option value="__none__">不在当前对话使用简历（解绑）</option>
                  </select>
                );
              })()}
              {resumeBindingLoading ? <p className="text-[11px] text-slate-400">正在更新简历绑定…</p> : null}
              {resumeBindingError ? <p className="text-[11px] leading-4 text-rose-600">{resumeBindingError}</p> : null}
              {sessionId ? (
                <p className="text-[10px] leading-4 text-slate-400">
                  切换或解绑只影响当前对话，不会删除简历库中的文件。
                </p>
              ) : null}
            </div>

            {messages.length > 0 && (
              <div>
                <p className="font-medium text-slate-950">对话轮数</p>
                <p className="text-xs text-slate-500">{messages.filter((m) => m.role === 'user').length} 轮</p>
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-sm">Agent 能力</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-xs">
            {Object.entries(FLOW_LABELS).map(([key, flow]) => (
              <button
                key={key}
                type="button"
                className="flex w-full items-center gap-2.5 rounded-lg border border-slate-200 bg-slate-50/60 px-3 py-2.5 text-left transition-colors hover:border-brand-200 hover:bg-brand-50"
                onClick={() => {
                  if (key === 'start_interview') {
                    setInterviewEntryChoice({ prompt: '开始模拟面试' });
                    return;
                  }
                  handleNavigateToFlow(key);
                }}
              >
                <flow.icon className="size-4 shrink-0 text-brand-600" />
                <span className="font-medium text-slate-800">{flow.label}</span>
              </button>
            ))}
          </CardContent>
        </Card>
      </div>
      <SessionDrawer open={showSessionDrawer} onOpenChange={setShowSessionDrawer} />
    </div>
  );
}
