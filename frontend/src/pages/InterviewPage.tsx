import { ResumeNotes } from '../components/ResumeNotes';
import { combineResumeText } from '../lib/profile';
import { InterviewHistorySection } from '@/features/interview/components/InterviewHistorySection';
import { InterviewRoomOverlay } from '@/features/interview/components/InterviewRoomOverlay';
import { InterviewReportOverlay } from '@/features/interview/components/InterviewReportOverlay';
import { FileDropzone } from '@/components/FileDropzone';
import { SearchableSelect } from '@/components/SearchableSelect';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import {
  archiveInterviewSession,
  earlyExitInterview,
  fetchInterviewSession,
  fetchInterviewSessions,
  fetchJobs,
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
import type {
  InterviewResponse,
  InterviewSessionSummary,
  JobSummary,
  ResumeAsset,
  ResumeUploadResponse,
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
import { useLocation } from 'react-router-dom';
import { ArrowRight, BarChart3, Loader2, Maximize2, Mic, Sparkles, Timer } from 'lucide-react';

function interviewErrorText(e: unknown, fallback: string): string {
  return e instanceof Error ? e.message : fallback;
}

export function InterviewPage() {
  const location = useLocation();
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
  const [roomOpen, setRoomOpen] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [loadingUpload, setLoadingUpload] = useState(false);
  const [loadingAction, setLoadingAction] = useState(false);
  const [submittingAnswer, setSubmittingAnswer] = useState(false);
  const [finishingReport, setFinishingReport] = useState(false);
  const [roomError, setRoomError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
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
  const [notes, setNotes] = useSessionState('jobagent:interview:notes', '');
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
  const loadedReportRef = useRef<number | null>(null);
  const [showMoreSettings, setShowMoreSettings] = useState(false);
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

  const resolvedConversationSessionId = useMemo(() => {
    const fromCtx =
      assistantChatSessionIdFromContext != null && assistantChatSessionIdFromContext > 0
        ? assistantChatSessionIdFromContext
        : undefined;
    return fromCtx ?? linkedAssistantChatSessionId;
  }, [assistantChatSessionIdFromContext, linkedAssistantChatSessionId]);

  useEffect(() => {
    if (fromChatState?.fromResume && fromChatState.resumeText) {
      setManualResumeText(fromChatState.resumeText);
      setManualSummary('');
      setSelectedSkills([]);
      setNotes('');
      setUploadedFileName('简历共创 · 当前稿');
      setTargetJobId(fromChatState.targetJobId || '');
      setTargetRole(normalizeTargetRole(fromChatState.targetRole || ''));
    } else {
      if (workflowResumeSyncTick === 0) return;
      const text = readSessionState<string>(WORKFLOW_STORE_KEYS.interviewManualResumeText, '');
      if (!text.trim()) return;
      setManualResumeText(text);
      setManualSummary(readSessionState(WORKFLOW_STORE_KEYS.interviewManualSummary, ''));
      setSelectedSkills(readSessionState<string[]>(WORKFLOW_STORE_KEYS.interviewSelectedSkills, []));
      setUploadedFileName(readSessionState(WORKFLOW_STORE_KEYS.interviewUploadedFileName, ''));
      const role = readSessionState<string>(WORKFLOW_STORE_KEYS.interviewTargetRole, '');
      if (role.trim()) setTargetRole(normalizeTargetRole(role));
    }
    removeSessionFile(interviewUploadFileKey);
    setSelectedUploadFile(null);
    setUploadResult(null);
    setSelectedResumeAssetId(null);
    setSession(null);
    setRoomOpen(false);
    setReportOpen(false);
    autoStartedRef.current = false;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workflowResumeSyncTick, location.key]);

  useEffect(() => {
    const norm = normalizeTargetRole(initialChatTargetRole);
    if (norm && norm !== targetRole) {
      setTargetRole(norm);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialChatTargetRole]);

  useEffect(() => {
    if (fromChatState?.reset) {
      autoStartedRef.current = false;
      setUploadResult(null);
      setSelectedUploadFile(null);
      setError(null);
      setRoomError(null);
      setRoomOpen(false);
      setReportOpen(false);
    }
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

  useEffect(() => {
    const st = location.state as ChatInterviewState | null;
    if (st?.reset && st.interviewData) {
      setSession(st.interviewData);
      if (st.interviewData.status === 'in_progress') setRoomOpen(true);
    }
  }, [location.state, setSession]);

  useEffect(() => {
    const reportId = fromChatState?.reportSessionId;
    if (!reportId || loadedReportRef.current === reportId) return;
    loadedReportRef.current = reportId;
    fetchInterviewSession(reportId)
      .then((detail) => {
        const normalized = withNormalizedInterviewStatus(detail);
        setSession(normalized);
        if (normalized.status === 'completed') {
          setReportOpen(true);
          setRoomOpen(false);
        } else if (normalized.status === 'in_progress') {
          setRoomOpen(true);
          setReportOpen(false);
        }
      })
      .catch((e) => setError(interviewErrorText(e, '加载面试报告失败。')));
  }, [fromChatState?.reportSessionId, setSession]);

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
  const sessionStatus = session ? normalizeInterviewStatus(session.status) : null;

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
    writeSessionFile(interviewUploadFileKey, null);
    setSelectedUploadFile(null);
    setUploadResult(null);
    setUploadedFileName(asset.fileName || resumeAssetTitle(asset));
    setManualResumeText(body);
    setManualSummary('');
    setSelectedSkills(asset.structuredContent?.skills ?? []);
    const role = normalizeTargetRole(asset.targetRole || targetRole);
    if (role) setTargetRole(role);
    setSelectedResumeAssetId(asset.id);
  }

  function openSessionView(next: InterviewResponse) {
    const normalized = withNormalizedInterviewStatus(next);
    setSession(normalized);
    setRoomError(null);
    if (normalized.status === 'in_progress') {
      setRoomOpen(true);
      setReportOpen(false);
    } else if (normalized.status === 'completed') {
      setRoomOpen(false);
      setReportOpen(true);
    } else {
      setRoomOpen(false);
      setReportOpen(false);
    }
  }

  async function handleLoadInterview(sessionId: number) {
    setHistoryActionId(sessionId);
    setError(null);
    try {
      const detail = await fetchInterviewSession(sessionId);
      openSessionView(detail);
      if (detail.resumeAssetId != null) setSelectedResumeAssetId(detail.resumeAssetId);
      if (detail.targetJobId) setTargetJobId(detail.targetJobId);
    } catch (historyError) {
      setError(interviewErrorText(historyError, '加载历史面试失败。'));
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
        setRoomOpen(false);
        setReportOpen(false);
      }
      await refreshHistoryAssets();
    } catch (historyError) {
      setError(interviewErrorText(historyError, '归档历史面试失败。'));
    } finally {
      setHistoryActionId(null);
    }
  }

  function buildCompetencies() {
    return selectedInterviewType === 'custom' && customCompetencies.trim()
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
      : undefined;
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
          openSessionView(existing);
          void refreshHistoryAssets();
          return;
        } catch {
          sessionStorage.removeItem(launchSessionStorageKey(interviewLaunchId));
        }
      }
    }

    setError(null);
    setLoadingAction(true);
    const openingAvoid = readInterviewOpeningHistory();
    try {
      const derivedResumeText = combineResumeText(manualResumeText || manualSummary, notes);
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
        competencies: buildCompetencies(),
        avoidFirstQuestions: openingAvoid.length ? openingAvoid : undefined,
      };
      const startPromise = interviewLaunchId
        ? (interviewLaunchPromises.get(interviewLaunchId) ??
          startInterviewStream(payload, {}).finally(() => {
            interviewLaunchPromises.delete(interviewLaunchId);
          }))
        : startInterviewStream(payload, {});
      if (interviewLaunchId && !interviewLaunchPromises.has(interviewLaunchId)) {
        interviewLaunchPromises.set(interviewLaunchId, startPromise);
      }
      const response = await startPromise;
      if (interviewLaunchId && response.sessionId) {
        sessionStorage.setItem(launchSessionStorageKey(interviewLaunchId), String(response.sessionId));
      }
      openSessionView(response);
      if (response.nextQuestion?.trim()) appendInterviewOpeningQuestion(response.nextQuestion);
      void refreshHistoryAssets();
    } catch (startError) {
      autoStartedRef.current = false;
      setError(interviewErrorText(startError, '暂时无法开始模拟面试，请稍后重试。'));
    } finally {
      setLoadingAction(false);
    }
  }

  useEffect(() => {
    if (hasExistingInterview) return;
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

  async function handleStart() {
    const roleNorm = normalizeTargetRole(targetRole);
    if (!roleNorm) {
      setError('请选择目标岗位。');
      return;
    }
    if (!selectedUploadFile && !manualResumeText.trim() && !manualSummary.trim() && !notes.trim()) {
      setError('请上传简历或填写简历内容。');
      return;
    }

    setError(null);
    setLoadingAction(true);
    const openingAvoid = readInterviewOpeningHistory();
    try {
      let nextUploadResult = uploadResult;
      if (selectedUploadFile && !nextUploadResult) {
        setLoadingUpload(true);
        nextUploadResult = await parseResumeUpload(selectedUploadFile, roleNorm);
        setUploadResult(nextUploadResult);
        setSelectedResumeAssetId(nextUploadResult.assetId);
      }
      const derived = combineResumeText(
        nextUploadResult
          ? buildResumeText(nextUploadResult.extractedText, nextUploadResult.structuredResume)
          : manualResumeText.trim() || manualSummary.trim(),
        notes,
      );
      const response = await startInterviewStream(
        {
          candidate: !nextUploadResult
            ? buildManualCandidateProfile({
                targetRole: roleNorm,
                summary: manualSummary,
                projectsText: '',
                resumeText: derived,
                skills: selectedSkills,
              })
            : buildCandidateProfile({
                targetRole: roleNorm,
                structuredResume: nextUploadResult.structuredResume,
                resumeText: derived,
                skills: nextUploadResult.structuredResume.skills,
              }),
          targetJobId: targetJobId || null,
          resumeText: derived,
          resumeAssetId: nextUploadResult?.assetId ?? selectedResumeAssetId ?? undefined,
          interviewType: selectedInterviewType,
          useInterviewMemory,
          rounds: selectedRounds,
          focusInstructions: focusText.trim() ? focusText.split('\n').filter(Boolean) : undefined,
          avoidInstructions: avoidText.trim() ? avoidText.split('\n').filter(Boolean) : undefined,
          customInstructions: customText.trim() || undefined,
          competencies: buildCompetencies(),
          conversationSessionId: resolvedConversationSessionId,
          metadata: { source: 'interview_page', deliveryMode: 'page_structured', interviewType: selectedInterviewType },
          avoidFirstQuestions: openingAvoid.length ? openingAvoid : undefined,
        },
        {},
      );
      openSessionView(response);
      if (response.nextQuestion?.trim()) appendInterviewOpeningQuestion(response.nextQuestion);
      void refreshHistoryAssets();
    } catch (startError) {
      setError(interviewErrorText(startError, '暂时无法开始模拟面试，请稍后重试。'));
    } finally {
      setLoadingUpload(false);
      setLoadingAction(false);
    }
  }

  async function handleReplyFromRoom(text: string, answerDurationMs: number, finishAfter: boolean): Promise<boolean> {
    if (!session) return false;
    setRoomError(null);
    setError(null);
    setSubmittingAnswer(true);
    if (finishAfter) setFinishingReport(true);
    try {
      const response = await replyInterviewStream(
        session.sessionId,
        {
          answer: text,
          finishAfterAnswer: finishAfter,
          answerDurationMs,
          conversationSessionId: resolvedConversationSessionId,
        },
        {},
      );
      openSessionView(response);
      void refreshHistoryAssets();
      return true;
    } catch (replyError) {
      setRoomError(interviewErrorText(replyError, '提交回答失败，请稍后重试。'));
      return false;
    } finally {
      setSubmittingAnswer(false);
      setFinishingReport(false);
    }
  }

  async function handleEarlyExitFromRoom() {
    if (!session || !isInterviewInProgress(session)) return;
    setRoomError(null);
    setError(null);
    setFinishingReport(true);
    try {
      const response = await earlyExitInterview(session.sessionId, {
        conversationSessionId: resolvedConversationSessionId,
      });
      openSessionView(response);
      void refreshHistoryAssets();
    } catch (exitError) {
      setRoomError(interviewErrorText(exitError, '结束面试失败，请稍后重试。'));
      setFinishingReport(false);
    }
  }

  function handleRestartToSetup() {
    setRoomOpen(false);
    setReportOpen(false);
    setSession(null);
    setRoomError(null);
    setError(null);
    autoStartedRef.current = true;
  }

  function handleCloseReport() {
    setReportOpen(false);
    if (session && session.status !== 'in_progress') setSession(null);
    void refreshHistoryAssets();
  }

  const showForm = !session || sessionStatus === 'abandoned' || (sessionStatus === 'completed' && !reportOpen);

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <section className="rounded-[4px] border border-[var(--paper-border-strong)] border-t-2 border-t-[var(--ink)] bg-[var(--paper-bg)] p-6 shadow-[3px_3px_0_var(--paper-border)] sm:p-7">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <div className="mb-2 inline-flex items-center gap-1.5 text-xs font-semibold text-brand-700 dark:text-brand-300">
              <Sparkles className="size-3.5" />
              沉浸式模拟面试
            </div>
            <h1 className="text-2xl font-bold sm:text-[26px]">像真实面试一样表达，结束后看完整复盘</h1>
            <p className="mt-2 text-sm leading-6 text-[var(--ink-muted)]">
              全屏面试间即时切题，作答过程不展示分数与点评；结束后统一生成能力图表、计时统计、薄弱点建议与逐题回顾。
            </p>
          </div>
          <div className="flex flex-wrap gap-2 text-xs">
            <span className="inline-flex items-center gap-1.5 rounded-[3px] border border-[var(--paper-border)] bg-[var(--paper-subtle)] px-3 py-2 text-[var(--ink-soft)]">
              <Maximize2 className="size-3.5 text-brand-600 dark:text-brand-400" /> 全屏作答
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-[3px] border border-[var(--paper-border)] bg-[var(--paper-subtle)] px-3 py-2 text-[var(--ink-soft)]">
              <Timer className="size-3.5 text-brand-600 dark:text-brand-400" /> 自动计时
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-[3px] border border-[var(--paper-border)] bg-[var(--paper-subtle)] px-3 py-2 text-[var(--ink-soft)]">
              <BarChart3 className="size-3.5 text-brand-600 dark:text-brand-400" /> 图表报告
            </span>
          </div>
        </div>
      </section>

      {session && sessionStatus === 'in_progress' && !roomOpen ? (
        <Card className="border-amber-200 bg-amber-50/50">
          <CardContent className="flex flex-wrap items-center justify-between gap-4 py-4">
            <div className="flex items-center gap-3">
              <span className="size-2.5 animate-pulse rounded-full bg-emerald-500" />
              <div>
                <p className="text-sm font-semibold text-slate-900">有一场进行中的面试已收起</p>
                <p className="text-xs text-slate-500">进度与已答内容已保存，随时可继续作答。</p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <Button type="button" size="sm" onClick={() => setRoomOpen(true)}>
                <Mic className="size-4" />
                返回面试间
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={finishingReport}
                onClick={() => void handleEarlyExitFromRoom()}
              >
                {finishingReport ? <Loader2 className="size-4 animate-spin" /> : null}
                结束并生成报告
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {session && sessionStatus === 'completed' && !reportOpen ? (
        <Card className="border-slate-200 bg-white">
          <CardContent className="flex flex-wrap items-center justify-between gap-3 py-4">
            <div className="flex items-center gap-2 text-sm text-slate-700">
              <BarChart3 className="size-4 text-amber-600" />
              上一场面试报告已生成（综合得分 {session.overallScore ?? '--'} 分）
            </div>
            <Button type="button" size="sm" variant="outline" onClick={() => setReportOpen(true)}>
              查看报告
            </Button>
          </CardContent>
        </Card>
      ) : null}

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

      {error ? <div className="rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div> : null}

      {showForm && (
        <Card className="min-w-0 overflow-hidden rounded-3xl border-slate-200/80 shadow-sm">
          <CardHeader>
            <CardTitle>面试设置</CardTitle>
            <CardDescription>
              {fromChat
                ? '已继承对话中的目标岗位与简历信息，可调整后进入面试间。'
                : '选择目标岗位并上传或填写简历，进入全屏面试间开始练习。'}
            </CardDescription>
          </CardHeader>
          <CardContent className="min-w-0 space-y-6">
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

            <FileDropzone
              id="interview-upload"
              label="上传简历"
              fileName={uploadedFileName || (manualResumeText || manualSummary ? '已关联简历' : '')}
              loading={loadingUpload}
              helperText="文件选填。开始面试时会同时读取文件和补充内容。"
              onFile={handleUpload}
              onError={setError}
            />
            <ResumeNotes
              value={notes}
              onChange={setNotes}
              onRemove={
                selectedUploadFile || manualResumeText || manualSummary
                  ? () => {
                      setError(null);
                      setUploadedFileName('');
                      setSelectedUploadFile(null);
                      writeSessionFile(interviewUploadFileKey, null);
                      setUploadResult(null);
                      setSelectedResumeAssetId(null);
                      setManualResumeText('');
                      setManualSummary('');
                      setSelectedSkills([]);
                    }
                  : undefined
              }
            />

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
                  <p className="mt-2 text-sm leading-6 text-slate-700">{fromChatState.recommendedInterviewReason}</p>
                ) : null}
                {fromChatState?.recommendedTargetCompany ? (
                  <Badge variant="accent" className="mt-3">
                    {fromChatState.recommendedTargetCompany}
                  </Badge>
                ) : null}
              </div>
            ) : null}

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
                      { value: 'simple', label: '综合通用' },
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
                  <span className="min-w-[80px] text-sm font-medium text-slate-700">面试题数</span>
                  <div className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-1">
                    <button
                      type="button"
                      className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                      disabled={selectedRounds <= MIN_INTERVIEW_ROUNDS}
                      onClick={() => setSelectedRounds(clampInterviewRounds(selectedRounds - 1))}
                    >
                      -
                    </button>
                    <span className="min-w-12 text-center text-sm font-semibold text-slate-900">{selectedRounds}</span>
                    <button
                      type="button"
                      className="grid size-7 place-items-center rounded-md text-sm text-slate-500 hover:bg-slate-100 disabled:opacity-35"
                      disabled={selectedRounds >= MAX_INTERVIEW_ROUNDS}
                      onClick={() => setSelectedRounds(clampInterviewRounds(selectedRounds + 1))}
                    >
                      +
                    </button>
                  </div>
                  <span className="text-xs text-slate-400">答完设定题数自动生成复盘报告</span>
                </div>

                <label className="flex cursor-pointer items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-slate-50/80 px-4 py-3 transition hover:border-slate-300">
                  <span>
                    <span className="block text-sm font-medium text-slate-800">使用长期记忆</span>
                    <span className="mt-0.5 block text-xs leading-5 text-slate-500">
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
                    <div className="mt-3 grid gap-4">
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

            <Button
              size="lg"
              onClick={
                fromChat && !selectedUploadFile && (manualResumeText || manualSummary)
                  ? handleStartFromChat
                  : handleStart
              }
              disabled={
                loadingUpload || loadingAction || (selectedInterviewType === 'custom' && !customCompetencies.trim())
              }
            >
              {loadingAction ? <Loader2 className="size-4 animate-spin" /> : null}
              {loadingAction ? '正在准备面试间…' : '开始模拟面试'}
              <ArrowRight className="size-4" />
            </Button>
          </CardContent>
        </Card>
      )}

      {session && isInterviewInProgress(session) && roomOpen ? (
        <InterviewRoomOverlay
          session={session}
          submitting={submittingAnswer}
          finishing={finishingReport}
          errorMessage={roomError}
          onSubmitAnswer={(text, durationMs, finishAfter) => handleReplyFromRoom(text, durationMs, finishAfter)}
          onEarlyExit={() => void handleEarlyExitFromRoom()}
          onMinimize={() => setRoomOpen(false)}
        />
      ) : null}

      {session && sessionStatus === 'completed' && reportOpen ? (
        <InterviewReportOverlay session={session} onClose={handleCloseReport} onRestart={handleRestartToSetup} />
      ) : null}
    </div>
  );
}
