import { ActiveInterviewCard } from '@/features/interview/components/ActiveInterviewCard';
import { InterviewHistorySection } from '@/features/interview/components/InterviewHistorySection';
import { upsertTraceStep } from '@/lib/utils';
import { FileDropzone } from '@/components/FileDropzone';
import { SearchableSelect } from '@/components/SearchableSelect';
import { TraceTimeline } from '@/components/TraceTimeline';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import {
  abandonChatInterviewSession,
  archiveInterviewSession,
  earlyExitInterview,
  fetchInterviewSession,
  fetchInterviewSessions,
  fetchJobs,
  fetchPendingMemoryUpdates,
  fetchResumeAssets,
  parseResumeUpload,
  replyInterviewStream,
  startInterviewStream,
} from '@/lib/api';
import { readSessionFile, removeSessionFile, writeSessionFile } from '@/lib/fileSession';
import { appendInterviewOpeningQuestion, readInterviewOpeningHistory } from '@/lib/interviewOpeningHistory';
import { useChatProfile, useChatSessionId, useWorkflowResumeSyncTick } from '@/lib/chatContext';
import { readSessionState, useSessionState } from '@/lib/sessionState';
import { WORKFLOW_STORE_KEYS } from '@/lib/syncWorkflowStoresFromChatResume';
import { normalizeTargetRole } from '@/lib/targetRole';
import {
  buildCandidateProfile,
  buildManualCandidateProfile,
  buildResumeText,
  getJobOptions,
  getRoleOptions,
} from '@/lib/profile';
import {
  type InterviewResponse,
  type InterviewSessionSummary,
  type JobSummary,
  type PendingMemoryUpdate,
  type ResumeAsset,
  type ResumeUploadResponse,
  type TraceStep,
} from '@/lib/types';
import {
  CHAT_INTERVIEW_LINK_KEY,
  MAX_INTERVIEW_ROUNDS,
  MIN_INTERVIEW_ROUNDS,
  clampInterviewRounds,
  interviewLaunchPromises,
  interviewUploadFileKey,
  isInterviewInProgress,
  launchSessionStorageKey,
  normalizeInterviewStatus,
  resumeAssetBody,
  resumeAssetTitle,
  withNormalizedInterviewStatus,
} from '@/features/interview/utils';
import type { ChatInterviewState } from '@/features/interview/utils';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';

export function InterviewPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const fromChatState = location.state as ChatInterviewState | null;
  const { profile: chatProfile, resumeText: chatResumeText } = useChatProfile();
  const workflowResumeSyncTick = useWorkflowResumeSyncTick();
  const assistantChatSessionIdFromContext = useChatSessionId();

  const fromChat = fromChatState?.fromChat ?? false;
  const initialChatTargetRole = fromChatState?.targetRole ?? chatProfile.targetRole ?? '';
  const hasExistingInterview = !!fromChatState?.interviewData;
  const interviewLaunchId = fromChatState?.interviewLaunchId;
  const shouldConfirmChatInterview =
    fromChat && fromChatState?.launchMode === 'page_structured' && !hasExistingInterview;
  const recommendedInterviewType = fromChatState?.recommendedInterviewType;
  const recommendedRounds =
    fromChatState?.recommendedRounds != null ? clampInterviewRounds(fromChatState.recommendedRounds) : 5;
  const recommendedFocusText = (fromChatState?.recommendedFocusInstructions ?? []).filter(Boolean).join('\n');

  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [targetRole, setTargetRole] = useSessionState('jobagent:interview:targetRole', initialChatTargetRole);
  const [targetJobId, setTargetJobId] = useSessionState('jobagent:interview:targetJobId', '');
  const [uploadResult, setUploadResult] = useState<ResumeUploadResponse | null>(null);
  const [uploadedFileName, setUploadedFileName] = useSessionState(
    'jobagent:interview:uploadedFileName',
    chatProfile.resumeUploaded ? (chatProfile.uploadFileName ?? '来自对话') : '',
  );
  const [selectedUploadFile, setSelectedUploadFile] = useState<File | null>(() =>
    readSessionFile(interviewUploadFileKey),
  );
  const [session, setSession] = useSessionState<InterviewResponse | null>(
    'jobagent:interview:session',
    fromChatState?.interviewData ?? null,
  );
  const [answer, setAnswer] = useSessionState('jobagent:interview:answer', '');
  const [loadingUpload, setLoadingUpload] = useState(false);
  const [loadingAction, setLoadingAction] = useState(false);
  const [replyMode, setReplyMode] = useState<'continue' | 'finish' | 'early' | null>(null);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [streamTrace, setStreamTrace] = useState<TraceStep[]>([]);
  const passedResumeText = fromChatState?.resumeText || chatResumeText || '';
  const passedSkills = fromChatState?.skills || chatProfile.skills || [];
  const effectiveTargetRole = targetRole || initialChatTargetRole;
  const hasChatContext = fromChat && Boolean(effectiveTargetRole);

  const [manualResumeText, setManualResumeText] = useSessionState(
    'jobagent:interview:manualResumeText',
    passedResumeText,
  );
  const [manualSummary, setManualSummary] = useSessionState(
    'jobagent:interview:manualSummary',
    passedSkills.length ? `掌握 ${passedSkills.join('、')} 等技能` : '',
  );
  const [inputMode, setInputMode] = useSessionState<'upload' | 'manual'>(
    'jobagent:interview:inputMode',
    hasChatContext ? 'manual' : 'upload',
  );
  const [selectedSkills, setSelectedSkills] = useSessionState<string[]>(
    'jobagent:interview:selectedSkills',
    passedSkills,
  );
  const [selectedInterviewType, setSelectedInterviewType] = useSessionState<string>(
    'jobagent:interview:interviewType',
    recommendedInterviewType ?? 'simple',
  );
  const [selectedRounds, setSelectedRounds] = useSessionState<number>('jobagent:interview:rounds', recommendedRounds);
  const [focusText, setFocusText] = useSessionState<string>(
    'jobagent:interview:focusInstructions',
    recommendedFocusText,
  );
  const [avoidText, setAvoidText] = useSessionState<string>('jobagent:interview:avoidInstructions', '');
  const [customText, setCustomText] = useSessionState<string>(
    'jobagent:interview:customInstructions',
    fromChatState?.recommendedCustomInstructions ?? '',
  );
  const [customCompetencies, setCustomCompetencies] = useSessionState<string>('jobagent:interview:competencies', '');
  const [useInterviewMemory, setUseInterviewMemory] = useSessionState<boolean>(
    'jobagent:interview:useInterviewMemory',
    fromChatState?.recommendedUseInterviewMemory ?? true,
  );
  const [resumeAssets, setResumeAssets] = useState<ResumeAsset[]>([]);
  const [interviewHistory, setInterviewHistory] = useState<InterviewSessionSummary[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyActionId, setHistoryActionId] = useState<number | null>(null);
  const [selectedResumeAssetId, setSelectedResumeAssetId] = useState<number | null>(null);
  const autoStartedRef = useRef(false);
  const [pendingUpdates, setPendingUpdates] = useState<PendingMemoryUpdate[]>([]);
  const [pendingLoading, setPendingLoading] = useState(false);
  const [showMoreSettings, setShowMoreSettings] = useState(false);
  const [showAllHistory, setShowAllHistory] = useState(true);
  const [showHistoryPanel, setShowHistoryPanel] = useState(false);

  useEffect(() => {
    fetchJobs()
      .then(setJobs)
      .catch(() => setJobs([]));
  }, []);

  const refreshHistoryAssets = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const [nextResumes, nextInterviews] = await Promise.all([
        fetchResumeAssets({ limit: 12 }),
        fetchInterviewSessions({ limit: 12 }),
      ]);
      setResumeAssets(nextResumes);
      setInterviewHistory(nextInterviews.map(withNormalizedInterviewStatus));
    } catch {
      setResumeAssets([]);
      setInterviewHistory([]);
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshHistoryAssets();
  }, [refreshHistoryAssets]);

  useEffect(() => {
    if (fromChatState?.chatSessionId != null && fromChatState.chatSessionId > 0) {
      sessionStorage.setItem(CHAT_INTERVIEW_LINK_KEY, String(fromChatState.chatSessionId));
    }
  }, [fromChatState?.chatSessionId]);

  useEffect(() => {
    if (fromChatState?.targetJobId) {
      setTargetJobId(fromChatState.targetJobId);
    }
  }, [fromChatState?.targetJobId, setTargetJobId]);

  const linkedAssistantChatSessionId =
    fromChatState?.chatSessionId != null && fromChatState.chatSessionId > 0
      ? fromChatState.chatSessionId
      : (() => {
          const raw = typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(CHAT_INTERVIEW_LINK_KEY) : null;
          const n = raw ? Number(raw) : NaN;
          return Number.isFinite(n) && n > 0 ? n : undefined;
        })();

  /** 与后端合并「首题避让」：优先当前助手对话 session，便于面试页新开一场仍避开对话里已出现过的开场题 */
  const resolvedConversationSessionId = useMemo(() => {
    const fromCtx =
      assistantChatSessionIdFromContext != null && assistantChatSessionIdFromContext > 0
        ? assistantChatSessionIdFromContext
        : undefined;
    return fromCtx ?? linkedAssistantChatSessionId;
  }, [assistantChatSessionIdFromContext, linkedAssistantChatSessionId]);
  const sessionStatus = session ? normalizeInterviewStatus(session.status) : null;

  /** 对话内上传简历后同步到 sessionStorage；本页已打开时靠 tick 刷新表单并清掉旧面试会话 */
  useEffect(() => {
    if (workflowResumeSyncTick === 0) {
      return;
    }
    const text = readSessionState<string>(WORKFLOW_STORE_KEYS.interviewManualResumeText, '');
    if (!text.trim()) {
      return;
    }
    setManualResumeText(text);
    setManualSummary(readSessionState(WORKFLOW_STORE_KEYS.interviewManualSummary, ''));
    setSelectedSkills(readSessionState<string[]>(WORKFLOW_STORE_KEYS.interviewSelectedSkills, []));
    setInputMode(readSessionState<'upload' | 'manual'>(WORKFLOW_STORE_KEYS.interviewInputMode, 'manual'));
    setUploadedFileName(readSessionState(WORKFLOW_STORE_KEYS.interviewUploadedFileName, ''));
    const tr = readSessionState<string>(WORKFLOW_STORE_KEYS.interviewTargetRole, '');
    if (tr.trim()) {
      setTargetRole(normalizeTargetRole(tr));
    }
    removeSessionFile(interviewUploadFileKey);
    setSelectedUploadFile(null);
    setUploadResult(null);
    setSelectedResumeAssetId(null);
    setSession(null);
    setAnswer('');
    setReplyMode(null);
    autoStartedRef.current = false;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workflowResumeSyncTick]);

  // 从 Chat 跳入时，强制用传入的 targetRole 覆盖 sessionStorage 中可能的旧空值
  useEffect(() => {
    const norm = normalizeTargetRole(initialChatTargetRole);
    if (norm && norm !== targetRole) {
      setTargetRole(norm);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialChatTargetRole]);

  // 从 Chat 重新跳入时，重置非持久化状态，确保开启新会话
  useEffect(() => {
    if (fromChatState?.reset) {
      autoStartedRef.current = false;
      setUploadResult(null);
      setSelectedUploadFile(null);
      setError(null);
      setStreamTrace([]);
      setDurationMs(null);
      setReplyMode(null);
      setAnswer('');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromChatState?.reset]);

  useEffect(() => {
    if (!fromChatState?.reset || !shouldConfirmChatInterview) {
      return;
    }
    if (recommendedInterviewType) {
      setSelectedInterviewType(recommendedInterviewType);
    }
    if (fromChatState.recommendedRounds != null) {
      setSelectedRounds(clampInterviewRounds(fromChatState.recommendedRounds));
    }
    setFocusText(recommendedFocusText);
    setCustomText(fromChatState.recommendedCustomInstructions ?? '');
    setUseInterviewMemory(fromChatState.recommendedUseInterviewMemory ?? true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    fromChatState?.reset,
    shouldConfirmChatInterview,
    recommendedInterviewType,
    fromChatState?.recommendedRounds,
    recommendedFocusText,
    fromChatState?.recommendedCustomInstructions,
    fromChatState?.recommendedUseInterviewMemory,
  ]);

  // 一键开始页跳转时会带 interviewData；sessionStorage 里可能仍是旧会话，需显式覆盖
  useEffect(() => {
    const st = location.state as ChatInterviewState | null;
    if (st?.reset && st.interviewData) {
      setSession(st.interviewData);
    }
  }, [location.state, setSession]);

  const roleOptions = useMemo(() => getRoleOptions(jobs), [jobs]);
  const jobOptions = useMemo(() => {
    const base = getJobOptions(jobs, targetRole);
    const matched = fromChatState?.matchedJob;
    if (!matched?.id) {
      return base;
    }
    if (base.some((option) => option.value === matched.id)) {
      return base;
    }
    const label = [matched.company, matched.title, matched.city].filter(Boolean).join(' · ');
    return [{ value: matched.id, label: label || matched.title || matched.id }, ...base];
  }, [fromChatState?.matchedJob, jobs, targetRole]);
  const selectedJob = useMemo(() => jobs.find((job) => job.id === targetJobId) ?? null, [jobs, targetJobId]);
  const companyName = selectedJob?.company ?? '';
  const sessionId = session?.sessionId ?? null;

  useEffect(() => {
    if (sessionId && sessionStatus === 'completed') {
      setPendingLoading(true);
      fetchPendingMemoryUpdates({
        sessionId: resolvedConversationSessionId,
        evidence: `interview_session:${sessionId}`,
      })
        .then(setPendingUpdates)
        .catch(() => setPendingUpdates([]))
        .finally(() => setPendingLoading(false));
    } else {
      setPendingUpdates([]);
    }
  }, [sessionId, sessionStatus, resolvedConversationSessionId]);

  function handleUpload(file: File) {
    setError(null);
    setSelectedUploadFile(file);
    setUploadedFileName(file.name);
    writeSessionFile(interviewUploadFileKey, file);
    setUploadResult(null);
    setSelectedResumeAssetId(null);
  }

  function applyResumeAsset(asset: ResumeAsset) {
    const body = resumeAssetBody(asset);
    if (!body.trim()) {
      setError('这条历史简历没有可用正文。');
      return;
    }
    setError(null);
    setInputMode('manual');
    setSelectedUploadFile(null);
    setUploadResult(null);
    setUploadedFileName(asset.fileName || resumeAssetTitle(asset));
    setManualResumeText(body);
    if (asset.structuredContent?.summary) {
      setManualSummary(asset.structuredContent.summary);
    }
    if (asset.structuredContent?.skills?.length) {
      setSelectedSkills(asset.structuredContent.skills);
    }
    const role = normalizeTargetRole(asset.targetRole || targetRole);
    if (role) {
      setTargetRole(role);
    }
    setSelectedResumeAssetId(asset.id);
  }

  async function handleLoadInterview(sessionId: number) {
    setHistoryActionId(sessionId);
    setError(null);
    try {
      const detail = await fetchInterviewSession(sessionId);
      const normalizedDetail = withNormalizedInterviewStatus(detail);
      setSession(normalizedDetail);
      setStreamTrace(detail.trace ?? []);
      setAnswer('');
      setReplyMode(null);
      if (detail.resumeAssetId != null) {
        setSelectedResumeAssetId(detail.resumeAssetId);
      }
      if (detail.targetJobId) {
        setTargetJobId(detail.targetJobId);
      }
    } catch (historyError) {
      setError(historyError instanceof Error ? historyError.message : '加载历史面试失败。');
    } finally {
      setHistoryActionId(null);
    }
  }

  async function handleArchiveInterview(sessionId: number) {
    setHistoryActionId(sessionId);
    setError(null);
    try {
      await archiveInterviewSession(sessionId);
      if (session?.sessionId === sessionId) {
        setSession(null);
      }
      await refreshHistoryAssets();
    } catch (historyError) {
      setError(historyError instanceof Error ? historyError.message : '归档历史面试失败。');
    } finally {
      setHistoryActionId(null);
    }
  }

  async function handleStartFromChat() {
    autoStartedRef.current = true;
    const roleForInterview = normalizeTargetRole(effectiveTargetRole);
    if (!roleForInterview) {
      autoStartedRef.current = false;
      return;
    }

    if (interviewLaunchId) {
      const cachedSessionId = Number(sessionStorage.getItem(launchSessionStorageKey(interviewLaunchId)));
      if (Number.isFinite(cachedSessionId) && cachedSessionId > 0) {
        try {
          const existing = await fetchInterviewSession(cachedSessionId);
          setSession(withNormalizedInterviewStatus(existing));
          setStreamTrace(existing.trace ?? []);
          setAnswer('');
          void refreshHistoryAssets();
          return;
        } catch {
          sessionStorage.removeItem(launchSessionStorageKey(interviewLaunchId));
        }
      }
    }

    setError(null);
    setLoadingAction(true);
    setStreamTrace([]);
    const startedAt = window.performance.now();
    const openingAvoid = readInterviewOpeningHistory();

    try {
      const derivedResumeText = chatResumeText ?? manualResumeText ?? manualSummary;
      const candidate = buildManualCandidateProfile({
        targetRole: roleForInterview,
        summary: manualSummary || chatProfile.skills.join('、'),
        projectsText: '',
        resumeText: derivedResumeText ?? '',
        skills: selectedSkills,
      });

      const payload = {
        candidate,
        targetJobId: targetJobId || null,
        resumeText: derivedResumeText ?? undefined,
        resumeAssetId: selectedResumeAssetId ?? undefined,
        conversationSessionId: resolvedConversationSessionId,
        metadata: {
          source: 'interview_page',
          deliveryMode: 'page_structured',
          interviewType: selectedInterviewType,
          ...(interviewLaunchId ? { launchId: interviewLaunchId, originalPrompt: fromChatState?.originalPrompt } : {}),
        },
        interviewType: selectedInterviewType,
        useInterviewMemory,
        rounds: selectedRounds,
        focusInstructions: focusText.trim() ? focusText.split('\n').filter(Boolean) : undefined,
        avoidInstructions: avoidText.trim() ? avoidText.split('\n').filter(Boolean) : undefined,
        customInstructions: customText.trim() || undefined,
        competencies:
          selectedInterviewType === 'custom' && customCompetencies.trim()
            ? customCompetencies
                .split('\n')
                .filter(Boolean)
                .map((name, i) => ({
                  id: `cust.${i + 1}`,
                  name: name.trim(),
                  required: true,
                  category: 'custom',
                  questionStyle: 'custom',
                  rubric: ['证据具体', '过程清晰', '结果可验证'],
                  probeHints: ['请结合一个具体场景说明', '当时你的判断依据是什么', '结果如何验证'],
                }))
            : undefined,
        avoidFirstQuestions: openingAvoid.length ? openingAvoid : undefined,
      };
      const startPromise = interviewLaunchId
        ? (interviewLaunchPromises.get(interviewLaunchId) ??
          startInterviewStream(payload, {
            onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
          }).finally(() => {
            interviewLaunchPromises.delete(interviewLaunchId);
          }))
        : startInterviewStream(payload, {
            onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
          });
      if (interviewLaunchId && !interviewLaunchPromises.has(interviewLaunchId)) {
        interviewLaunchPromises.set(interviewLaunchId, startPromise);
      }
      const response = await startPromise;
      if (interviewLaunchId && response.sessionId) {
        sessionStorage.setItem(launchSessionStorageKey(interviewLaunchId), String(response.sessionId));
      }
      setSession(response);
      setShowAllHistory(true);
      setStreamTrace(response.trace);
      setAnswer('');
      setDurationMs(window.performance.now() - startedAt);
      if (response.nextQuestion?.trim()) {
        appendInterviewOpeningQuestion(response.nextQuestion);
      }
      void refreshHistoryAssets();
    } catch (startError) {
      autoStartedRef.current = false;
      setDurationMs(window.performance.now() - startedAt);
      setError(startError instanceof Error ? startError.message : '暂时无法开始模拟面试，请稍后重试。');
    } finally {
      setLoadingAction(false);
    }
  }

  useEffect(() => {
    if (hasExistingInterview) {
      return;
    }
    if (
      fromChat &&
      hasChatContext &&
      !shouldConfirmChatInterview &&
      !autoStartedRef.current &&
      !session &&
      !loadingAction
    ) {
      void handleStartFromChat();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromChat, hasChatContext, shouldConfirmChatInterview, hasExistingInterview, session, loadingAction]);

  function handleRestartInterview() {
    if (isInterviewInProgress(session)) {
      if (!window.confirm('当前面试仍在进行中，确定要结束并重新开始吗？')) {
        return;
      }
    }
    setError(null);
    if (isInterviewInProgress(session) && session?.sessionId) {
      void earlyExitInterview(session.sessionId, { conversationSessionId: resolvedConversationSessionId }).catch(
        () => undefined,
      );
    }
    if (resolvedConversationSessionId) {
      void abandonChatInterviewSession(resolvedConversationSessionId).catch(() => undefined);
      sessionStorage.removeItem(CHAT_INTERVIEW_LINK_KEY);
    }
    setSession(null);
    setAnswer('');
    setStreamTrace([]);
    setReplyMode(null);
    setDurationMs(null);
    autoStartedRef.current = false;
    if (fromChat && hasChatContext && !shouldConfirmChatInterview) {
      void handleStartFromChat();
    }
  }

  async function handleStart() {
    const roleNorm = normalizeTargetRole(targetRole);
    if (!roleNorm) {
      setError('请选择目标岗位。');
      return;
    }
    if (inputMode === 'upload' && !selectedUploadFile) {
      setError('请先上传简历文件。');
      return;
    }
    if (inputMode === 'manual' && !manualResumeText.trim() && !manualSummary.trim()) {
      setError('请填写简历或介绍文本（可从对话同步后再试）。');
      return;
    }

    setError(null);
    setLoadingAction(true);
    setReplyMode(null);
    setStreamTrace([]);
    const startedAt = window.performance.now();
    const openingAvoid = readInterviewOpeningHistory();

    try {
      if (inputMode === 'manual') {
        const derived = manualResumeText.trim() || manualSummary.trim();
        const candidate = buildManualCandidateProfile({
          targetRole: roleNorm,
          summary: manualSummary || selectedSkills.join('、'),
          projectsText: '',
          resumeText: derived,
          skills: selectedSkills,
        });
        const response = await startInterviewStream(
          {
            candidate,
            targetJobId: targetJobId || null,
            resumeText: derived,
            resumeAssetId: selectedResumeAssetId ?? undefined,
            interviewType: selectedInterviewType,
            useInterviewMemory,
            rounds: selectedRounds,
            focusInstructions: focusText.trim() ? focusText.split('\n').filter(Boolean) : undefined,
            avoidInstructions: avoidText.trim() ? avoidText.split('\n').filter(Boolean) : undefined,
            customInstructions: customText.trim() || undefined,
            competencies:
              selectedInterviewType === 'custom' && customCompetencies.trim()
                ? customCompetencies
                    .split('\n')
                    .filter(Boolean)
                    .map((name, i) => ({
                      id: `cust.${i + 1}`,
                      name: name.trim(),
                      required: true,
                      category: 'custom',
                      questionStyle: 'custom',
                      rubric: ['证据具体', '过程清晰', '结果可验证'],
                      probeHints: ['请结合一个具体场景说明', '当时你的判断依据是什么', '结果如何验证'],
                    }))
                : undefined,
            conversationSessionId: resolvedConversationSessionId,
            metadata: {
              source: 'interview_page',
              deliveryMode: 'page_structured',
              interviewType: selectedInterviewType,
            },
            avoidFirstQuestions: openingAvoid.length ? openingAvoid : undefined,
          },
          {
            onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
          },
        );
        setSession(response);
        setShowAllHistory(true);
        setStreamTrace(response.trace);
        setAnswer('');
        setDurationMs(window.performance.now() - startedAt);
        if (response.nextQuestion?.trim()) {
          appendInterviewOpeningQuestion(response.nextQuestion);
        }
        void refreshHistoryAssets();
        return;
      }

      let nextUploadResult = uploadResult;
      if (!nextUploadResult) {
        setLoadingUpload(true);
        nextUploadResult = await parseResumeUpload(selectedUploadFile!, roleNorm);
        setUploadResult(nextUploadResult);
        setSelectedResumeAssetId(nextUploadResult.assetId);
        setSelectedSkills(nextUploadResult.structuredResume.skills);
      }
      const response = await startInterviewStream(
        {
          candidate: buildCandidateProfile({
            targetRole: roleNorm,
            structuredResume: nextUploadResult.structuredResume,
            resumeText: nextUploadResult.extractedText,
            skills: nextUploadResult.structuredResume.skills,
          }),
          targetJobId: targetJobId || null,
          resumeText: buildResumeText(nextUploadResult.extractedText, nextUploadResult.structuredResume),
          resumeAssetId: nextUploadResult.assetId,
          interviewType: selectedInterviewType,
          useInterviewMemory,
          rounds: selectedRounds,
          focusInstructions: focusText.trim() ? focusText.split('\n').filter(Boolean) : undefined,
          avoidInstructions: avoidText.trim() ? avoidText.split('\n').filter(Boolean) : undefined,
          customInstructions: customText.trim() || undefined,
          competencies:
            selectedInterviewType === 'custom' && customCompetencies.trim()
              ? customCompetencies
                  .split('\n')
                  .filter(Boolean)
                  .map((name, i) => ({
                    id: `cust.${i + 1}`,
                    name: name.trim(),
                    required: true,
                    category: 'custom',
                    questionStyle: 'custom',
                    rubric: ['证据具体', '过程清晰', '结果可验证'],
                    probeHints: ['请结合一个具体场景说明', '当时你的判断依据是什么', '结果如何验证'],
                  }))
              : undefined,
          conversationSessionId: resolvedConversationSessionId,
          metadata: { source: 'interview_page', deliveryMode: 'page_structured', interviewType: selectedInterviewType },
          avoidFirstQuestions: openingAvoid.length ? openingAvoid : undefined,
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
        },
      );
      setSession(response);
      setShowAllHistory(true);
      setStreamTrace(response.trace);
      setAnswer('');
      setDurationMs(window.performance.now() - startedAt);
      if (response.nextQuestion?.trim()) {
        appendInterviewOpeningQuestion(response.nextQuestion);
      }
      void refreshHistoryAssets();
    } catch (startError) {
      setDurationMs(window.performance.now() - startedAt);
      setError(startError instanceof Error ? startError.message : '暂时无法开始模拟面试，请稍后重试。');
    } finally {
      setLoadingUpload(false);
      setLoadingAction(false);
    }
  }

  async function handleEarlyExit() {
    const currentSession = session;
    if (!currentSession || !isInterviewInProgress(currentSession)) {
      return;
    }
    setError(null);
    setLoadingAction(true);
    setReplyMode('early');
    setStreamTrace([]);
    const startedAt = window.performance.now();
    try {
      const response = await earlyExitInterview(currentSession.sessionId, {
        conversationSessionId: resolvedConversationSessionId,
      });
      setSession(response);
      setShowAllHistory(true);
      setStreamTrace(response.trace ?? []);
      setAnswer('');
      setDurationMs(window.performance.now() - startedAt);
      void refreshHistoryAssets();
    } catch (exitError) {
      setDurationMs(window.performance.now() - startedAt);
      setError(exitError instanceof Error ? exitError.message : '提前结束失败，请稍后重试。');
    } finally {
      setLoadingAction(false);
      setReplyMode(null);
    }
  }

  async function handleReply(mode: 'continue' | 'finish') {
    if (!session || !answer.trim()) {
      setError('先写下你的回答，再继续。');
      return;
    }

    setError(null);
    setLoadingAction(true);
    setReplyMode(mode);
    setStreamTrace([]);
    const startedAt = window.performance.now();

    try {
      const response = await replyInterviewStream(
        session.sessionId,
        {
          answer,
          finishAfterAnswer: mode === 'finish',
          conversationSessionId: resolvedConversationSessionId,
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
        },
      );
      setSession(response);
      setShowAllHistory(true);
      setStreamTrace(response.trace);
      setAnswer('');
      setDurationMs(window.performance.now() - startedAt);
      void refreshHistoryAssets();
    } catch (replyError) {
      setDurationMs(window.performance.now() - startedAt);
      setError(replyError instanceof Error ? replyError.message : '提交回答失败，请稍后重试。');
    } finally {
      setLoadingAction(false);
      setReplyMode(null);
    }
  }

  const showForm = session
    ? false
    : hasExistingInterview
      ? false
      : fromChat
        ? !hasChatContext || shouldConfirmChatInterview
        : true;

  return (
    <div className="grid min-w-0 gap-6 xl:grid-cols-[minmax(0,1.02fr)_minmax(0,0.98fr)]">
      <div className="grid min-w-0 gap-6">
        <Card className="min-w-0 overflow-hidden">
          <CardHeader>
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <CardTitle>模拟面试</CardTitle>
                <CardDescription>
                  {fromChat
                    ? '从对话中继承了你的简历和目标岗位信息，可以直接开始面试。每轮出题与点评通常约 10～20 秒。'
                    : '这里只保留公司、岗位和简历。上传后系统会自动提取内容，按对应方向生成问题；每轮约 10～20 秒。'}
                </CardDescription>
              </div>
              {session ? (
                <Button type="button" variant="outline" size="sm" onClick={() => handleRestartInterview()}>
                  重新开始
                </Button>
              ) : null}
            </div>
          </CardHeader>
          <CardContent className="min-w-0 space-y-6">
            <InterviewHistorySection
              applyResumeAsset={applyResumeAsset}
              handleArchiveInterview={handleArchiveInterview}
              handleLoadInterview={handleLoadInterview}
              historyActionId={historyActionId}
              historyLoading={historyLoading}
              interviewHistory={interviewHistory}
              refreshHistoryAssets={refreshHistoryAssets}
              resumeAssets={resumeAssets}
              selectedResumeAssetId={selectedResumeAssetId}
              setShowHistoryPanel={setShowHistoryPanel}
              showHistoryPanel={showHistoryPanel}
            />

            {showForm && (
              <>
                <div className="grid gap-5 md:grid-cols-2">
                  <div className="space-y-3">
                    <Label htmlFor="interview-role">目标岗位</Label>
                    <SearchableSelect
                      id="interview-role"
                      value={targetRole}
                      options={roleOptions}
                      placeholder="输入岗位关键词搜索"
                      emptyMessage="没有匹配的岗位"
                      onChange={(nextRole) => {
                        setTargetRole(normalizeTargetRole(nextRole));
                        setTargetJobId('');
                        setUploadResult(null);
                      }}
                    />
                  </div>

                  <div className="space-y-3">
                    <Label htmlFor="interview-job">练习方向（可选）</Label>
                    <SearchableSelect
                      id="interview-job"
                      value={targetJobId}
                      options={jobOptions}
                      placeholder="输入公司、岗位或城市搜索"
                      emptyMessage={targetRole ? '暂无匹配方向，可直接开始面试' : '请先选择目标岗位'}
                      onChange={setTargetJobId}
                    />
                  </div>
                </div>

                {inputMode === 'upload' ? (
                  <FileDropzone
                    id="interview-upload"
                    label="上传简历"
                    fileName={uploadedFileName}
                    loading={loadingUpload}
                    helperText="上传后先暂存文件，开始面试时才读取全文并交给 agent 解析"
                    onFile={(file) => {
                      handleUpload(file);
                    }}
                    onError={setError}
                  />
                ) : (
                  <div className="grid gap-5">
                    <div className="space-y-3">
                      <Label htmlFor="interview-summary">个人介绍</Label>
                      <Textarea
                        id="interview-summary"
                        placeholder="简单介绍你的方向和技能"
                        value={manualSummary}
                        onChange={(event) => setManualSummary(event.target.value)}
                      />
                    </div>
                    <div className="space-y-3">
                      <Label htmlFor="interview-resume">补充简历内容</Label>
                      <Textarea
                        id="interview-resume"
                        placeholder="粘贴你的简历文本"
                        value={manualResumeText}
                        onChange={(event) => setManualResumeText(event.target.value)}
                      />
                    </div>
                  </div>
                )}

                {error ? <div className="rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div> : null}

                {fromChat && !hasChatContext ? (
                  <div className="flex gap-2">
                    <Button
                      type="button"
                      variant={inputMode === 'upload' ? 'default' : 'secondary'}
                      onClick={() => {
                        setInputMode('upload');
                        setError(null);
                      }}
                    >
                      上传简历
                    </Button>
                    <Button
                      type="button"
                      variant={inputMode === 'manual' ? 'default' : 'secondary'}
                      onClick={() => {
                        setInputMode('manual');
                        setError(null);
                      }}
                    >
                      手动填写
                    </Button>
                  </div>
                ) : null}

                {uploadResult ? (
                  <div className="rounded-2xl border border-slate-200 bg-slate-50/90 p-5">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-semibold text-slate-950">简历提取完成</p>
                        <p className="mt-2 text-sm leading-6 text-slate-600">
                          文件已暂存；开始面试时会读取全文，并由 agent 用 LLM 分析简历内容。
                        </p>
                      </div>
                      <div className="flex gap-2">
                        {companyName ? <Badge variant="accent">{companyName}</Badge> : null}
                        <Badge variant="success">可以开始</Badge>
                      </div>
                    </div>
                  </div>
                ) : null}

                {hasChatContext && (
                  <div className="rounded-2xl border border-slate-200 bg-slate-50/90 p-5">
                    <p className="text-sm font-semibold text-slate-950">使用对话中的信息</p>
                    <p className="mt-2 text-sm leading-6 text-slate-600">
                      已从对话中获取你的目标岗位和个人信息，面试将基于这些内容开始。
                    </p>
                  </div>
                )}

                {shouldConfirmChatInterview &&
                (fromChatState?.recommendedInterviewReason || fromChatState?.recommendedTargetCompany) ? (
                  <div className="rounded-2xl border border-amber-200 bg-amber-50/80 p-5">
                    <p className="text-sm font-semibold text-slate-950">来自对话的推荐配置</p>
                    {fromChatState?.recommendedInterviewReason ? (
                      <p className="mt-2 text-sm leading-6 text-slate-700">
                        {fromChatState.recommendedInterviewReason}
                      </p>
                    ) : null}
                    {fromChatState?.recommendedTargetCompany ? (
                      <Badge variant="accent" className="mt-3">
                        {fromChatState.recommendedTargetCompany}
                      </Badge>
                    ) : null}
                  </div>
                ) : null}

                {!session && (
                  <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                    <div className="mb-4 flex items-center gap-2">
                      <div className="size-2 rounded-full bg-amber-400" />
                      <span className="text-sm font-semibold text-slate-800">面试配置</span>
                    </div>
                    <div className="grid gap-4">
                      <div className="flex flex-wrap items-center gap-3">
                        <span className="min-w-[80px] text-sm font-medium text-slate-700">面试类型</span>
                        <div className="flex flex-wrap gap-1.5">
                          {[
                            { value: 'simple', label: '简洁通用' },
                            { value: 'project_deep_dive', label: '项目深挖' },
                            { value: 'technical_basic', label: '技术基础' },
                            { value: 'behavioral', label: '行为面试' },
                            { value: 'system_design', label: '系统设计' },
                            { value: 'custom', label: '自定义' },
                          ].map((t) => (
                            <button
                              key={t.value}
                              type="button"
                              onClick={() => setSelectedInterviewType(t.value)}
                              className={`rounded-lg px-3.5 py-1.5 text-sm font-medium transition-colors ${
                                selectedInterviewType === t.value
                                  ? 'bg-brand-500 text-[var(--brand-contrast)] shadow-sm'
                                  : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
                              }`}
                            >
                              {t.label}
                            </button>
                          ))}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-3">
                        <span className="min-w-[80px] text-sm font-medium text-slate-700">面试方向数</span>
                        <div className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-1">
                          <button
                            type="button"
                            className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                            disabled={selectedRounds <= MIN_INTERVIEW_ROUNDS}
                            onClick={() => setSelectedRounds(clampInterviewRounds(selectedRounds - 1))}
                          >
                            -
                          </button>
                          <span className="min-w-12 text-center text-sm font-semibold text-slate-900">
                            {selectedRounds}
                          </span>
                          <button
                            type="button"
                            className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                            disabled={selectedRounds >= MAX_INTERVIEW_ROUNDS}
                            onClick={() => setSelectedRounds(clampInterviewRounds(selectedRounds + 1))}
                          >
                            +
                          </button>
                        </div>
                      </div>

                      <label className="flex cursor-pointer items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-slate-50/80 px-4 py-3 transition hover:border-slate-300">
                        <span>
                          <span className="block text-sm font-medium text-slate-800">使用长期记忆</span>
                          <span className="block text-xs leading-5 text-slate-500 mt-0.5">
                            读取历史薄弱点和最近简历，定制本场面试
                          </span>
                        </span>
                        <div
                          role="checkbox"
                          aria-checked={useInterviewMemory}
                          tabIndex={0}
                          onClick={() => setUseInterviewMemory(!useInterviewMemory)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault();
                              setUseInterviewMemory(!useInterviewMemory);
                            }
                          }}
                          className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors ${
                            useInterviewMemory ? 'bg-amber-500' : 'bg-slate-300'
                          }`}
                        >
                          <span
                            className={`inline-block size-5 rounded-full bg-white shadow-sm transition-transform ${
                              useInterviewMemory ? 'translate-x-[22px]' : 'translate-x-0.5'
                            }`}
                          />
                        </div>
                      </label>

                      <div className="border-t border-slate-100 pt-3">
                        <button
                          type="button"
                          className="flex items-center gap-2 text-sm text-slate-500 hover:text-slate-700"
                          onClick={() => setShowMoreSettings((v) => !v)}
                        >
                          <span className={`transition-transform ${showMoreSettings ? 'rotate-90' : ''}`}>
                            <ArrowRight className="size-3.5" />
                          </span>
                          更多设置
                        </button>
                        {showMoreSettings && (
                          <div className="mt-3 grid gap-4 animate-in fade-in slide-in-from-top-1 duration-200">
                            <div>
                              <Label htmlFor="focusInstr">重点关注（一行一个）</Label>
                              <Textarea
                                id="focusInstr"
                                className="mt-1"
                                rows={2}
                                placeholder="分布式系统设计&#10;高并发处理"
                                value={focusText}
                                onChange={(e) => setFocusText(e.target.value)}
                              />
                            </div>
                            <div>
                              <Label htmlFor="avoidInstr">避免方向（一行一个）</Label>
                              <Textarea
                                id="avoidInstr"
                                className="mt-1"
                                rows={2}
                                placeholder="基础八股文&#10;手写算法"
                                value={avoidText}
                                onChange={(e) => setAvoidText(e.target.value)}
                              />
                            </div>
                            <div>
                              <Label htmlFor="customInstr">自定义指令</Label>
                              <Textarea
                                id="customInstr"
                                className="mt-1"
                                rows={2}
                                placeholder="请用更亲切的口吻提问"
                                value={customText}
                                onChange={(e) => setCustomText(e.target.value)}
                              />
                            </div>
                            {selectedInterviewType === 'custom' && (
                              <div>
                                <Label htmlFor="customComp">自定义能力点（一行一个）</Label>
                                <Textarea
                                  id="customComp"
                                  className="mt-1"
                                  rows={3}
                                  placeholder="系统设计能力&#10;故障排查能力&#10;项目复盘能力"
                                  value={customCompetencies}
                                  onChange={(e) => setCustomCompetencies(e.target.value)}
                                />
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>
                )}

                {!session ? (
                  <Button
                    size="lg"
                    onClick={fromChat ? handleStartFromChat : handleStart}
                    disabled={
                      loadingUpload ||
                      loadingAction ||
                      (selectedInterviewType === 'custom' && !customCompetencies.trim())
                    }
                  >
                    {loadingAction ? '正在生成第一问…' : '开始模拟面试'}
                    <ArrowRight className="size-4" />
                  </Button>
                ) : null}
              </>
            )}

            {fromChat && hasChatContext && session && (
              <div className="flex items-center gap-2 text-sm text-slate-500">
                <Badge variant="success">面试进行中</Badge>
                <span>岗位：{effectiveTargetRole}</span>
                {companyName ? <span>公司：{companyName}</span> : null}
              </div>
            )}
          </CardContent>
        </Card>

        <div className="min-w-0 max-w-full overflow-hidden">
          <TraceTimeline
            trace={streamTrace}
            isRunning={loadingAction}
            durationMs={durationMs}
            emptyMessage={
              loadingAction ? '正在等待服务端返回实时进度…' : '开始模拟面试后，这里会实时显示生成问题和点评回答的过程。'
            }
          />
        </div>
      </div>

      {session ? (
        <div className="ja-page-enter grid min-w-0 gap-6">
          {(() => {
            const plan = (session.executionPlan ||
              ((session.metadata as Record<string, unknown>)?.interview_state as Record<string, unknown> | undefined)
                ?.execution_plan) as Record<string, unknown> | undefined;
            if (!plan || !(plan.steps as unknown[])?.length) return null;
            const steps = plan.steps as Array<Record<string, unknown>>;
            const stepIndex = plan.current_step_index as number;
            const targetRounds = plan.target_rounds as number;
            const step = steps[stepIndex];
            if (!step) return null;
            const maxAttempts = (step.max_attempts as number) ?? (step.maxAttempts as number) ?? 3;
            return (
              <div className="grid min-w-0 gap-3 overflow-hidden rounded-xl border border-slate-200 bg-white px-5 py-4 shadow-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="text-sm font-medium text-blue-800">
                    方向 {stepIndex + 1}/{targetRounds}&ensp;·&ensp;
                    {(step.objective as string) || '继续考察'}
                  </span>
                  <span className="text-xs text-blue-600">
                    已问 {(step.attempts as number) ?? 0}/{maxAttempts}
                    {step.status === 'retrying' ? <span className="ml-2 text-amber-600">继续追问</span> : null}
                  </span>
                </div>
                <div className="flex gap-1.5 flex-wrap">
                  {steps.map((s, i) => (
                    <span
                      key={i}
                      className={`rounded-full px-2 py-0.5 text-xs ${
                        i === stepIndex
                          ? 'bg-blue-100 text-blue-700 font-semibold'
                          : s.status === 'completed'
                            ? 'bg-emerald-100 text-emerald-700'
                            : s.status === 'retrying'
                              ? 'bg-amber-100 text-amber-700'
                              : s.status === 'skipped'
                                ? 'bg-slate-100 text-slate-400 line-through'
                                : 'bg-slate-50 text-slate-300'
                      }`}
                    >
                      {i + 1}
                    </span>
                  ))}
                </div>
              </div>
            );
          })()}

          <ActiveInterviewCard
            answer={answer}
            fromChat={fromChat}
            handleEarlyExit={handleEarlyExit}
            handleReply={handleReply}
            loadingAction={loadingAction}
            navigate={navigate}
            pendingLoading={pendingLoading}
            pendingUpdates={pendingUpdates}
            replyMode={replyMode}
            session={session}
            sessionStatus={sessionStatus}
            setAnswer={setAnswer}
            setPendingUpdates={setPendingUpdates}
            setShowAllHistory={setShowAllHistory}
            showAllHistory={showAllHistory}
          />
        </div>
      ) : (
        <Card>
          <CardHeader>
            <CardTitle>面试对话</CardTitle>
            <CardDescription>面试结束后，这里会同时显示评分、薄弱点和下一轮该重点练什么。</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="flex min-h-[360px] items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-slate-50/50 p-6 text-center text-sm leading-6 text-slate-500">
              {fromChat && hasChatContext ? '正在基于对话信息准备面试…' : '选择目标岗位并上传简历后，开始模拟面试'}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
