import { ResumeQualityNotes } from '@/features/resume/components/ResumeQualityNotes';
import { PdfExportButton } from '@/features/resume/components/PdfExportButton';
import type { PdfOptions } from '@/lib/api';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronDown,
  Download,
  Eye,
  FileText,
  Loader2,
  Maximize2,
  MessageSquare,
  Pencil,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-react';
import Markdown from 'react-markdown';

import { FileDropzone } from '@/components/FileDropzone';
import { SearchableSelect } from '@/components/SearchableSelect';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import {
  archiveResumeAsset,
  continueResumeInChat,
  createChatSession,
  deleteAllResumeAssets,
  exportResume,
  fetchExternalJobs,
  fetchJobs,
  fetchResumeAssets,
  generateResumeStream,
  parseResumeUpload,
  setDefaultResumeAsset,
  updateChatSessionResume,
} from '@/lib/api';
import { useChatContext, useChatProfile, useChatResumeSync, useWorkflowResumeSyncTick } from '@/lib/chatContext';
import { readSessionFile, writeSessionFile } from '@/lib/fileSession';
import { buildCandidateProfile, getCompanyOptions, getRoleOptions } from '@/lib/profile';
import { readSessionState, useSessionState } from '@/lib/sessionState';
import type {
  JobSummary,
  ResumeAsset,
  ResumeClarification,
  ResumeResponse,
  ResumeUploadResponse,
  ResumeUserInputRequest,
  StructuredResume,
  TraceStep,
} from '@/lib/types';
import { normalizeTargetRole } from '@/lib/targetRole';
import { cn } from '@/lib/utils';
import { ResumeNotes } from '../components/ResumeNotes';
import { combineResumeText } from '../lib/profile';
import { ResumeAssetHistorySection } from '@/features/resume/components/ResumeAssetHistorySection';
import { ResumeStudioOverlay, type StudioStage } from '@/features/resume/components/ResumeStudioOverlay';
import {
  emptyStructuredResume,
  normalizeQualityChecks,
  resumeAssetBody,
  resumeAssetTitle,
  resumeUploadFileKey,
} from '@/features/resume/utils';

type StudioSessionState = {
  key: number;
  stage: StudioStage;
  plan: string[];
  questions: ResumeUserInputRequest[];
  baseMarkdown: string;
  preview: ResumeResponse | null;
  finalResult: ResumeResponse | null;
  error: string | null;
  progressLabel: string;
};

type ResultTab = 'resume' | 'changes' | 'advice';

const FIELD_FALLBACK_PLAN: ResumeUserInputRequest = {
  type: 'plan',
  message: '简历信息已经足够完整，按计划开始优化？',
  question: '简历信息已经足够完整，按计划开始优化？',
  hint: '接下来只做表达优化、事实核验和排版检查。',
  fields: [],
  projectKey: 'confirm:plan',
};

function friendlyProgress(step: TraceStep['step']): string {
  if (step.includes('fact')) return '正在核对数字、技术与事实依据';
  if (step.includes('typo') || step.includes('tone')) return '正在打磨语言专业度';
  if (step.includes('ats') || step.includes('finalize')) return '正在完成 ATS 与最终检查';
  if (step.includes('rewrite') || step.includes('vague') || step.includes('enrich')) {
    return '正在按岗位重点改写项目表达';
  }
  return '正在整合你确认的经历与证据';
}

function wait(ms: number) {
  return new Promise<void>((resolve) => window.setTimeout(resolve, ms));
}

export function ResumePage() {
  const location = useLocation();
  const navigate = useNavigate();
  const fromChatState = location.state as {
    fromChat?: boolean;
    reset?: boolean;
    targetRole?: string;
    resumeText?: string;
    skills?: string[];
    resumeResult?: ResumeResponse;
  } | null;
  const { profile: chatProfile, resumeText: chatResumeText } = useChatProfile();
  const workflowResumeSyncTick = useWorkflowResumeSyncTick();
  const { getChatSessionId, syncUploadedResume, clearChatResume } = useChatResumeSync();
  const {
    setSessionId: setChatSessionId,
    setResumeText: setChatContextResumeText,
    setInput: setChatInput,
  } = useChatContext();

  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [externalJobs, setExternalJobs] = useState<JobSummary[]>([]);
  const [targetRole, setTargetRole] = useSessionState(
    'jobagent:resume:targetRole',
    fromChatState?.targetRole ?? chatProfile.targetRole ?? '',
  );
  const [targetCompany, setTargetCompany] = useSessionState('jobagent:resume:targetCompany', '');
  const [targetRoleQuery, setTargetRoleQuery] = useState('');
  const [targetCompanyQuery, setTargetCompanyQuery] = useState('');
  const [targetJobId, setTargetJobId] = useSessionState('jobagent:resume:targetJobId', '');
  const [structuredResume, setStructuredResume] = useSessionState<StructuredResume>(
    'jobagent:resume:structuredResume',
    emptyStructuredResume,
  );
  const [resumeText, setResumeText] = useSessionState(
    'jobagent:resume:resumeText',
    fromChatState?.resumeText ?? chatResumeText ?? '',
  );
  const [uploadedFileName, setUploadedFileName] = useSessionState('jobagent:resume:uploadedFileName', '');
  const [uploadResult, setUploadResult] = useState<ResumeUploadResponse | null>(null);
  const [notes, setNotes] = useSessionState('jobagent:resume:notes', '');
  const [generated, setGenerated] = useSessionState<ResumeResponse | null>('jobagent:resume:generated', null);
  const [loadingUpload, setLoadingUpload] = useState(false);
  const [loadingGenerate, setLoadingGenerate] = useState(false);
  const [loadingExport, setLoadingExport] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editedMarkdown, setEditedMarkdown] = useSessionState('jobagent:resume:editedMarkdown', '');
  const [isEditing, setIsEditing] = useState(false);
  const [selectedUploadFile, setSelectedUploadFile] = useState<File | null>(() => readSessionFile(resumeUploadFileKey));
  const [resumeAssets, setResumeAssets] = useState<ResumeAsset[]>([]);
  const [assetsLoading, setAssetsLoading] = useState(false);
  const [assetActionId, setAssetActionId] = useState<number | null>(null);
  const [selectedResumeAssetId, setSelectedResumeAssetId] = useState<number | null>(null);
  const [clearNotice, setClearNotice] = useState('');
  const [clearAllAssetsLoading, setClearingAllAssets] = useState(false);
  const [resultTab, setResultTab] = useState<ResultTab>('resume');
  const [inputExpanded, setInputExpanded] = useState(() => !generated);
  const [compactHistoryOpen, setCompactHistoryOpen] = useState(false);
  const [focusPreview, setFocusPreview] = useState(false);
  const [continuingInChat, setContinuingInChat] = useState(false);
  const [studio, setStudio] = useState<StudioSessionState | null>(null);

  const studioKeyRef = useRef(0);
  const studioAbortRef = useRef<AbortController | null>(null);
  const studioPreviewRef = useRef<ResumeResponse | null>(null);
  const studioResumeInputRef = useRef('');
  const studioAssetIdRef = useRef<number | null>(null);
  const studioAutoCloseRef = useRef<number | null>(null);
  const studioGenerationStartedRef = useRef(false);

  useEffect(() => {
    fetchJobs()
      .then(setJobs)
      .catch(() => setJobs([]));
  }, []);

  useEffect(() => {
    const query = targetCompanyQuery.trim() || targetRoleQuery.trim() || targetCompany.trim() || targetRole.trim();
    if (!query) {
      setExternalJobs([]);
      return;
    }
    const timer = window.setTimeout(() => {
      fetchExternalJobs(query, 12)
        .then((result) => setExternalJobs(Array.isArray(result?.jobs) ? result.jobs : []))
        .catch(() => setExternalJobs([]));
    }, 350);
    return () => window.clearTimeout(timer);
  }, [targetCompany, targetCompanyQuery, targetRole, targetRoleQuery]);

  const refreshResumeAssets = useCallback(async () => {
    setAssetsLoading(true);
    try {
      setResumeAssets(await fetchResumeAssets({ limit: 20 }));
    } catch {
      setResumeAssets([]);
    } finally {
      setAssetsLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshResumeAssets();
  }, [refreshResumeAssets]);

  useEffect(() => {
    return () => {
      studioAbortRef.current?.abort();
      if (studioAutoCloseRef.current !== null) window.clearTimeout(studioAutoCloseRef.current);
    };
  }, []);

  useEffect(() => {
    if (!focusPreview) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setFocusPreview(false);
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', handleKeyDown);
    };
  }, [focusPreview]);

  useEffect(() => {
    if (workflowResumeSyncTick === 0) return;
    const text = readSessionState<string>('jobagent:resume:resumeText', '');
    const sr = readSessionState<StructuredResume>('jobagent:resume:structuredResume', emptyStructuredResume);
    if (!text.trim() && !sr.skills?.length && !(sr.summary ?? '').trim() && !(sr.headline ?? '').trim()) return;
    setResumeText(text);
    setStructuredResume(sr);
    setUploadedFileName(readSessionState('jobagent:resume:uploadedFileName', ''));
    const role = readSessionState<string>('jobagent:resume:targetRole', '');
    if (role.trim()) setTargetRole(normalizeTargetRole(role));
    setUploadResult(null);
    setSelectedUploadFile(null);
  }, [setResumeText, setStructuredResume, setTargetRole, setUploadedFileName, workflowResumeSyncTick]);

  useEffect(() => {
    if (fromChatState?.fromChat && fromChatState.resumeResult) {
      const result = fromChatState.resumeResult;
      setGenerated(result);
      setInputExpanded(false);
      setEditedMarkdown(
        result.optimizedResume?.markdown ??
          result.reviewPreviewResume?.markdown ??
          result.targetedResume?.markdown ??
          result.baseResume?.markdown ??
          '',
      );
      setResultTab('resume');
    }
  }, [fromChatState?.fromChat, fromChatState?.resumeResult, setEditedMarkdown, setGenerated]);

  useEffect(() => {
    if (fromChatState?.reset) {
      setUploadResult(null);
      setSelectedUploadFile(null);
      setError(null);
      setIsEditing(false);
    }
  }, [fromChatState?.reset]);

  const selectableJobs = useMemo(() => {
    const seen = new Set<string>();
    return [...externalJobs, ...jobs].filter((job) => {
      const key = `${job.company}|${job.title}|${job.city}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [externalJobs, jobs]);
  const roleOptions = useMemo(() => getRoleOptions(selectableJobs), [selectableJobs]);
  const companyOptions = useMemo(() => getCompanyOptions(selectableJobs, targetRole), [selectableJobs, targetRole]);
  const resumeInputText = combineResumeText(resumeText, notes);

  const closeStudio = useCallback(() => {
    studioAbortRef.current?.abort();
    studioAbortRef.current = null;
    if (studioAutoCloseRef.current !== null) {
      window.clearTimeout(studioAutoCloseRef.current);
      studioAutoCloseRef.current = null;
    }
    studioGenerationStartedRef.current = false;
    studioPreviewRef.current = null;
    setStudio(null);
    setLoadingGenerate(false);
    setLoadingUpload(false);
  }, []);

  function handleUpload(file: File) {
    setError(null);
    setSelectedUploadFile(file);
    setUploadedFileName(file.name);
    writeSessionFile(resumeUploadFileKey, file);
    setUploadResult(null);
    setResumeText('');
    setStructuredResume(emptyStructuredResume);
    setSelectedResumeAssetId(null);
  }

  function applyResumeAsset(asset: ResumeAsset) {
    const body = resumeAssetBody(asset);
    if (!body.trim()) {
      setError('这条历史简历没有可用正文。');
      return;
    }
    setError(null);
    writeSessionFile(resumeUploadFileKey, null);
    setStructuredResume(asset.structuredContent ?? emptyStructuredResume);
    setSelectedUploadFile(null);
    setUploadedFileName(asset.fileName || resumeAssetTitle(asset));
    setResumeText(body);
    const role = normalizeTargetRole(asset.targetRole || targetRole);
    if (role) setTargetRole(role);
    setUploadResult(null);
    setSelectedResumeAssetId(asset.id);
  }

  function resetResumeEditorState() {
    setNotes('');
    setResumeText('');
    setStructuredResume(emptyStructuredResume);
    setUploadedFileName('');
    setSelectedUploadFile(null);
    writeSessionFile(resumeUploadFileKey, null);
    setUploadResult(null);
    setSelectedResumeAssetId(null);
    setGenerated(null);
    setEditedMarkdown('');
    setIsEditing(false);
    setError(null);
    setResultTab('resume');
    setInputExpanded(true);
    setTargetRoleQuery('');
    setTargetCompanyQuery('');
  }

  function showClearNotice(text: string) {
    setClearNotice(text);
    window.setTimeout(() => setClearNotice(''), 3000);
  }

  async function handleClearAllResumeLibrary() {
    if (loadingUpload || loadingGenerate || clearAllAssetsLoading || resumeAssets.length === 0) return;
    const confirmed = window.confirm(
      `确定清空简历库中的全部 ${resumeAssets.length} 份简历吗？这会移除历史简历列表中的所有简历（含已归档项，页面不可恢复），同时清空当前简历草稿并解绑当前对话已绑定的简历。`,
    );
    if (!confirmed) return;
    setClearingAllAssets(true);
    setError(null);
    try {
      const result = await deleteAllResumeAssets();
      const activeChatSessionId = getChatSessionId();
      if (activeChatSessionId) {
        await updateChatSessionResume(activeChatSessionId, { mode: 'none' }).catch(() => undefined);
      }
      clearChatResume();
      resetResumeEditorState();
      await refreshResumeAssets();
      showClearNotice(`已清空全部简历库资产（移除 ${result.deletedCount} 份）与当前简历草稿。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : '清空全部简历失败，请稍后重试。');
    } finally {
      setClearingAllAssets(false);
    }
  }

  async function handleSetDefaultAsset(assetId: number) {
    setAssetActionId(assetId);
    setError(null);
    try {
      await setDefaultResumeAsset(assetId);
      await refreshResumeAssets();
    } catch (assetError) {
      setError(assetError instanceof Error ? assetError.message : '设置默认简历失败。');
    } finally {
      setAssetActionId(null);
    }
  }

  async function handleArchiveAsset(assetId: number) {
    setAssetActionId(assetId);
    setError(null);
    try {
      await archiveResumeAsset(assetId);
      if (selectedResumeAssetId === assetId) setSelectedResumeAssetId(null);
      await refreshResumeAssets();
    } catch (assetError) {
      setError(assetError instanceof Error ? assetError.message : '归档简历失败。');
    } finally {
      setAssetActionId(null);
    }
  }

  const handleStudioFinalSettled = useCallback(() => {
    if (studioAutoCloseRef.current !== null) window.clearTimeout(studioAutoCloseRef.current);
    studioAutoCloseRef.current = window.setTimeout(() => closeStudio(), 2400);
  }, [closeStudio]);

  function completeWithResponse(response: ResumeResponse, autoCloseDelay = 25000) {
    const markdown =
      response.optimizedResume?.markdown ??
      response.reviewPreviewResume?.markdown ??
      response.targetedResume?.markdown ??
      response.baseResume?.markdown ??
      '';
    const normalized: ResumeResponse =
      response.status === 'completed'
        ? response
        : {
            ...response,
            status: 'completed',
            optimizedResume: response.optimizedResume ?? { title: '优化版简历', markdown },
          };
    setGenerated(normalized);
    setEditedMarkdown(markdown);
    setStructuredResume(normalized.structuredResume);
    setIsEditing(false);
    setResultTab('resume');
    setInputExpanded(false);
    setStudio((current) =>
      current ? { ...current, stage: 'completed', finalResult: normalized, error: null } : current,
    );
    void refreshResumeAssets();
    if (studioAutoCloseRef.current !== null) window.clearTimeout(studioAutoCloseRef.current);
    studioAutoCloseRef.current = window.setTimeout(() => closeStudio(), autoCloseDelay);
  }

  async function resolveLegacyReviewIfNeeded(response: ResumeResponse, signal: AbortSignal): Promise<ResumeResponse> {
    if (response.status !== 'needs_review' || !response.reviewSessionId) return response;
    const decisions = (response.reviewItems ?? []).map((item) => ({
      itemId: item.id,
      decision:
        item.status === 'needs_evidence' || item.reviewType === 'fact_check'
          ? ('reject' as const)
          : ('accept' as const),
    }));
    return generateResumeStream(
      {
        candidate: buildCandidateProfile({
          targetRole,
          structuredResume: response.structuredResume,
          resumeText: studioResumeInputRef.current,
          skills: response.structuredResume.skills,
        }),
        resumeText: studioResumeInputRef.current,
        phase: 'finalize',
        reviewSessionId: response.reviewSessionId,
        reviewDecisions: decisions,
      },
      { signal },
    );
  }

  async function runStudioGeneration(preview: ResumeResponse, clarifications: ResumeClarification[]) {
    if (studioGenerationStartedRef.current) return;
    studioGenerationStartedRef.current = true;
    const controller = studioAbortRef.current;
    const signal = controller?.signal;
    setStudio((current) =>
      current ? { ...current, stage: 'generating', progressLabel: '正在整合你确认的经历与证据' } : current,
    );

    try {
      const response = await generateResumeStream(
        {
          candidate: buildCandidateProfile({
            targetRole,
            structuredResume: preview.structuredResume,
            resumeText: studioResumeInputRef.current,
            skills: preview.structuredResume.skills,
          }),
          structuredResume: preview.structuredResume,
          structuredResumeEdited: true,
          resumeAssetId: studioAssetIdRef.current ?? undefined,
          targetJobId: targetCompany ? null : targetJobId || null,
          targetCompany: targetCompany || null,
          resumeText: studioResumeInputRef.current,
          planMode: 'continue',
          autoReview: true,
          clarifications,
          phase: 'draft',
        },
        {
          signal,
          onTraceStep: (step) => {
            const label = friendlyProgress(step.step);
            setStudio((current) =>
              current && current.stage === 'generating' ? { ...current, progressLabel: label } : current,
            );
          },
        },
      );
      const finalResponse = signal?.aborted ? response : await resolveLegacyReviewIfNeeded(response, signal!);
      if (signal?.aborted) return;
      completeWithResponse(finalResponse);
    } catch (generationError) {
      if (signal?.aborted) return;
      setStudio((current) =>
        current
          ? {
              ...current,
              stage: 'error',
              error: generationError instanceof Error ? generationError.message : '简历生成失败，请稍后重试。',
            }
          : current,
      );
      setLoadingGenerate(false);
    }
  }

  async function handleGenerate() {
    if (!targetRole) {
      setError('请选择目标岗位。');
      return;
    }
    if (!selectedUploadFile && !resumeInputText.trim()) {
      setError('请上传简历或填写简历内容。');
      return;
    }

    studioAbortRef.current?.abort();
    if (studioAutoCloseRef.current !== null) window.clearTimeout(studioAutoCloseRef.current);
    const controller = new AbortController();
    studioAbortRef.current = controller;
    studioPreviewRef.current = null;
    studioGenerationStartedRef.current = false;
    studioKeyRef.current += 1;
    const startedAt = performance.now();
    setError(null);
    setIsEditing(false);
    setLoadingGenerate(true);
    setStudio({
      key: studioKeyRef.current,
      stage: 'preparing',
      plan: [],
      questions: [],
      baseMarkdown: '',
      preview: null,
      finalResult: null,
      error: null,
      progressLabel: '',
    });

    try {
      let nextResumeText = resumeInputText;
      let nextStructured = structuredResume;
      let nextAssetId = selectedResumeAssetId;
      if (selectedUploadFile) {
        setLoadingUpload(true);
        const uploadResponse = await parseResumeUpload(selectedUploadFile, targetRole, getChatSessionId());
        setUploadResult(uploadResponse);
        setResumeText(uploadResponse.extractedText);
        setSelectedResumeAssetId(uploadResponse.assetId);
        syncUploadedResume(uploadResponse, selectedUploadFile.name);
        nextAssetId = uploadResponse.assetId;
        nextStructured = uploadResponse.structuredResume ?? nextStructured;
        nextResumeText = combineResumeText(uploadResponse.extractedText, notes);
        setLoadingUpload(false);
      }
      studioAssetIdRef.current = nextAssetId;
      studioResumeInputRef.current = nextResumeText;

      const response = await generateResumeStream(
        {
          candidate: buildCandidateProfile({
            targetRole,
            structuredResume: nextStructured,
            resumeText: nextResumeText,
            skills: nextStructured.skills,
          }),
          structuredResume: null,
          structuredResumeEdited: false,
          resumeAssetId: nextAssetId ?? undefined,
          targetJobId: targetCompany ? null : targetJobId || null,
          targetCompany: targetCompany || null,
          resumeText: nextResumeText,
          phase: 'draft',
          planMode: 'preview',
        },
        { signal: controller.signal },
      );
      if (controller.signal.aborted) return;

      const remainingTransition = Math.max(0, 1100 - (performance.now() - startedAt));
      if (remainingTransition > 0) await wait(remainingTransition);
      if (controller.signal.aborted) return;

      const plan = response.optimizationPlan?.length ? response.optimizationPlan : (response.suggestions ?? []);
      if (response.status === 'needs_input') {
        const questions = response.needsUserInput?.length ? response.needsUserInput : [FIELD_FALLBACK_PLAN];
        studioPreviewRef.current = response;
        setStudio({
          key: studioKeyRef.current,
          stage: 'asking',
          plan,
          questions,
          baseMarkdown: response.baseResume?.markdown || nextResumeText,
          preview: response,
          finalResult: null,
          error: null,
          progressLabel: '',
        });
        return;
      }

      if (response.status === 'needs_review') {
        const finalResponse = await resolveLegacyReviewIfNeeded(response, controller.signal);
        if (!controller.signal.aborted) completeWithResponse(finalResponse);
        return;
      }
      completeWithResponse(response);
    } catch (generateError) {
      if (controller.signal.aborted) return;
      setStudio((current) =>
        current
          ? {
              ...current,
              stage: 'error',
              error: generateError instanceof Error ? generateError.message : '简历优化准备失败，请稍后重试。',
            }
          : current,
      );
      setLoadingGenerate(false);
      setLoadingUpload(false);
    }
  }

  async function handleExport(title: string, markdown: string, format: 'DOCX' | 'PDF', options?: PdfOptions) {
    const exportKey = `optimized-${format}`;
    setError(null);
    setLoadingExport(exportKey);
    try {
      const { blob, fileName } = await exportResume({ title, markdown, format, ...options });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = fileName;
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (exportError) {
      setError(exportError instanceof Error ? exportError.message : '简历导出失败，请稍后重试。');
    } finally {
      setLoadingExport(null);
    }
  }

  async function handleContinueInChat() {
    if (!generated || !currentResume) return;
    setContinuingInChat(true);
    setError(null);
    try {
      let targetSessionId = getChatSessionId();
      if (!targetSessionId) {
        const created = await createChatSession();
        targetSessionId = created.sessionId;
      }
      const detail = await continueResumeInChat(targetSessionId, {
        markdown: exportMarkdown,
        title: currentResume.title,
        targetRole,
        structuredResume: generated.structuredResume,
      });
      setChatSessionId(targetSessionId);
      setChatContextResumeText(detail.resumeText ?? exportMarkdown);
      setChatInput('基于当前简历修改：');
      void navigate('/chat', { state: { fromChat: true, resumeHandoff: true } });
    } catch (continueError) {
      setError(continueError instanceof Error ? continueError.message : '带回智能对话失败，请稍后重试。');
    } finally {
      setContinuingInChat(false);
    }
  }

  const modifications = generated?.modifications ?? [];
  const atsKeywords = generated?.atsKeywords ?? [];
  const qualityChecks = useMemo(() => normalizeQualityChecks(generated?.qualityChecks), [generated?.qualityChecks]);
  const factChecks = generated?.factChecks ?? [];
  const blockedFactCount = factChecks.filter((item) => !item.passed).length;
  const currentResume = generated
    ? (generated.optimizedResume ?? generated.reviewPreviewResume ?? generated.targetedResume ?? generated.baseResume)
    : null;
  const exportMarkdown = editedMarkdown || currentResume?.markdown || '';
  function openInterview() {
    void navigate('/interview', {
      state: {
        fromResume: true,
        resumeText: exportMarkdown,
        targetRole,
        targetJobId: targetCompany ? '' : targetJobId,
      },
    });
  }

  const resultTabClass = (tab: ResultTab) =>
    `rounded-lg px-3.5 py-1.5 text-xs font-medium transition-all duration-200 sm:text-sm ${
      resultTab === tab
        ? 'bg-white text-brand-700 shadow-xs dark:bg-slate-900 dark:text-brand-300'
        : 'text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white'
    }`;

  const compactInput = Boolean(currentResume) && !inputExpanded;
  const pageGridClass = compactInput
    ? 'lg:grid-cols-[300px_minmax(0,1fr)] xl:grid-cols-[320px_minmax(0,1fr)] 2xl:grid-cols-[340px_minmax(0,1fr)]'
    : currentResume
      ? 'xl:grid-cols-[minmax(380px,0.85fr)_minmax(0,1.15fr)]'
      : 'xl:grid-cols-[minmax(0,1.08fr)_minmax(0,0.92fr)]';

  const assetHistorySection = (
    <ResumeAssetHistorySection
      applyResumeAsset={applyResumeAsset}
      assetActionId={assetActionId}
      assetsLoading={assetsLoading}
      handleArchiveAsset={handleArchiveAsset}
      handleClearAllAssets={handleClearAllResumeLibrary}
      handleSetDefaultAsset={handleSetDefaultAsset}
      refreshResumeAssets={refreshResumeAssets}
      resumeAssets={resumeAssets}
      selectedResumeAssetId={selectedResumeAssetId}
      clearAllAssetsLoading={clearAllAssetsLoading}
    />
  );

  const inputFormCard = (
    <Card>
      <CardHeader>
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <CardTitle>简历优化</CardTitle>
            <CardDescription className="mt-1">先一起确认关键经历，再一次生成能直接投递的优化稿。</CardDescription>
          </div>
          {currentResume ? (
            <Button type="button" size="sm" variant="ghost" onClick={() => setInputExpanded(false)}>
              收起输入栏
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="grid gap-5 md:grid-cols-2">
          <div className="space-y-3">
            <Label htmlFor="resume-role">目标岗位</Label>
            <SearchableSelect
              id="resume-role"
              value={targetRole}
              options={roleOptions}
              placeholder="输入岗位关键词搜索"
              emptyMessage="没有匹配的岗位"
              allowCustomValue
              onInputChange={setTargetRoleQuery}
              onChange={(nextRole) => {
                setTargetRole(normalizeTargetRole(nextRole));
                setTargetRoleQuery('');
                setTargetJobId('');
              }}
            />
          </div>
          <div className="space-y-3">
            <Label htmlFor="resume-company">目标公司</Label>
            <SearchableSelect
              id="resume-company"
              value={targetCompany}
              options={companyOptions}
              placeholder={targetRole ? '输入目标公司搜索' : '输入公司后可反查岗位'}
              emptyMessage={targetRole ? '没有匹配的公司，可直接输入' : '没有匹配的公司'}
              allowCustomValue
              onInputChange={setTargetCompanyQuery}
              onChange={(nextCompany) => {
                setTargetCompany(nextCompany);
                setTargetCompanyQuery('');
                setTargetJobId('');
              }}
            />
          </div>
        </div>

        <FileDropzone
          id="resume-upload"
          label="上传简历"
          fileName={uploadedFileName || (resumeText ? '已关联简历' : '')}
          loading={loadingUpload}
          helperText={undefined}
          onFile={handleUpload}
          onError={setError}
        />

        <ResumeNotes
          value={notes}
          onChange={setNotes}
          onRemove={
            selectedUploadFile || resumeText
              ? () => {
                  setError(null);
                  setUploadedFileName('');
                  setSelectedUploadFile(null);
                  writeSessionFile(resumeUploadFileKey, null);
                  setUploadResult(null);
                  setResumeText('');
                  setSelectedResumeAssetId(null);
                  setStructuredResume(emptyStructuredResume);
                }
              : undefined
          }
        />

        {error ? <div className="rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div> : null}

        {assetHistorySection}

        {uploadResult?.warnings.length ? (
          <div className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
            {uploadResult.warnings.join('；')}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-5 dark:border-slate-800">
          <Button
            size="lg"
            variant="accent"
            onClick={() => void handleGenerate()}
            disabled={loadingUpload || loadingGenerate}
          >
            {loadingGenerate ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />}
            {loadingGenerate ? '正在共创优化中…' : '生成优化简历'}
          </Button>
          <span className="text-xs text-slate-500">左侧关键追问 · 右侧实时预览 · 可随时退出</span>
        </div>
        {clearNotice ? (
          <p role="status" className="ja-detail-in text-xs text-emerald-600 dark:text-emerald-400">
            {clearNotice}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );

  return (
    <>
      <div className={`grid min-w-0 gap-6 ${pageGridClass}`}>
        <div className={cn('grid min-w-0 content-start gap-4 self-start', compactInput && 'order-2 lg:order-none')}>
          {compactInput ? (
            <Card className="min-w-0">
              <CardHeader className="flex-row items-center justify-between gap-3 space-y-0 pb-3">
                <div className="min-w-0">
                  <CardTitle className="text-base">目标与输入</CardTitle>
                  <CardDescription className="mt-0.5 text-xs">当前优化使用的简历底稿</CardDescription>
                </div>
                <Button type="button" size="sm" variant="ghost" onClick={() => setInputExpanded(true)}>
                  <SlidersHorizontal className="size-3.5" />
                  调整输入
                </Button>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="space-y-3 rounded-2xl bg-slate-50/80 p-3.5 text-xs leading-5 dark:bg-slate-900/60">
                  <div>
                    <p className="text-slate-400">目标岗位</p>
                    <p className="mt-0.5 break-words text-sm font-medium text-slate-900 dark:text-white">
                      {targetRole || '未设置'}
                    </p>
                  </div>
                  {targetCompany ? (
                    <div>
                      <p className="text-slate-400">目标公司</p>
                      <p className="mt-0.5 break-words font-medium text-slate-700 dark:text-slate-200">
                        {targetCompany}
                      </p>
                    </div>
                  ) : null}
                  <div>
                    <p className="text-slate-400">简历来源</p>
                    <p className="mt-0.5 break-words font-medium text-slate-700 dark:text-slate-200">
                      {uploadedFileName || `文本简历（${resumeInputText.length} 字）`}
                    </p>
                  </div>
                  {notes.trim() ? (
                    <div className="border-t border-slate-200/70 pt-2.5 dark:border-slate-800">
                      <p className="text-slate-400">补充说明</p>
                      <p className="mt-1 line-clamp-3 break-words text-slate-600 dark:text-slate-300">{notes}</p>
                    </div>
                  ) : null}
                </div>

                {error ? <div className="rounded-xl bg-rose-50 px-3 py-2.5 text-xs text-rose-700">{error}</div> : null}

                <Button
                  type="button"
                  variant="outline"
                  className="w-full"
                  disabled={loadingUpload || loadingGenerate}
                  onClick={() => void handleGenerate()}
                >
                  {loadingGenerate ? <Loader2 className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5" />}
                  按当前条件重新优化
                </Button>

                <div className="border-t border-slate-100 pt-3 dark:border-slate-800">
                  <button
                    type="button"
                    className="flex w-full items-center justify-between text-xs font-medium text-slate-600 hover:text-slate-900 dark:text-slate-300"
                    onClick={() => setCompactHistoryOpen((value) => !value)}
                  >
                    <span>历史简历（{resumeAssets.length}）</span>
                    <ChevronDown
                      className={`size-3.5 transition-transform ${compactHistoryOpen ? 'rotate-180' : ''}`}
                    />
                  </button>
                  {compactHistoryOpen ? <div className="mt-3">{assetHistorySection}</div> : null}
                </div>
              </CardContent>
            </Card>
          ) : (
            inputFormCard
          )}
        </div>

        <Card className={cn('min-w-0 self-start overflow-hidden', compactInput && 'order-1 lg:order-none')}>
          {currentResume ? (
            <>
              <CardHeader className="flex flex-col gap-3 pb-4 sm:flex-row sm:items-center sm:justify-between">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <CardTitle>生成结果</CardTitle>
                    <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
                      终稿已就绪
                    </span>
                  </div>
                  <CardDescription className="mt-1 break-words">
                    {currentResume.title} · 投递前请核对个人经历与数据
                  </CardDescription>
                </div>
                <div className="flex min-w-0 flex-wrap items-center gap-2">
                  <Button type="button" size="sm" variant="outline" onClick={() => setFocusPreview(true)}>
                    <Maximize2 className="size-3.5" />
                    放大阅读
                  </Button>
                  <Button type="button" size="sm" variant="outline" onClick={openInterview}>
                    继续面试
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="accent"
                    disabled={continuingInChat}
                    onClick={() => void handleContinueInChat()}
                  >
                    {continuingInChat ? (
                      <Loader2 className="size-3.5 animate-spin" />
                    ) : (
                      <MessageSquare className="size-3.5" />
                    )}
                    {continuingInChat ? '正在带回对话…' : '继续对话修改'}
                  </Button>
                </div>
              </CardHeader>

              <div className="flex min-w-0 flex-wrap items-center justify-between gap-3 border-y border-slate-100 bg-slate-50/80 px-4 py-2.5 sm:px-6 dark:border-slate-800 dark:bg-slate-900/50">
                <div className="flex flex-wrap gap-1 rounded-xl bg-slate-200/45 p-1 dark:bg-slate-800/70">
                  <button type="button" className={resultTabClass('resume')} onClick={() => setResultTab('resume')}>
                    优化后简历
                  </button>
                  <button type="button" className={resultTabClass('changes')} onClick={() => setResultTab('changes')}>
                    修改对照{modifications.length ? ` (${Math.min(modifications.length, 99)})` : ''}
                  </button>
                  <button type="button" className={resultTabClass('advice')} onClick={() => setResultTab('advice')}>
                    投递建议
                  </button>
                </div>
                {generated?.gapAnalysis?.score != null && (
                  <span className="rounded-full bg-white px-3 py-1 text-xs font-medium text-slate-600 ring-1 ring-slate-200 dark:bg-slate-800 dark:text-slate-200 dark:ring-slate-700">
                    真实岗位匹配 {generated.gapAnalysis.score}%
                  </span>
                )}
              </div>

              <CardContent className="min-w-0 p-0">
                {generated && <ResumeQualityNotes result={generated} />}
                {resultTab === 'resume' && (
                  <div className="resume-result-desk min-w-0 bg-slate-100/80 px-3 py-5 sm:px-6 sm:py-7 md:px-10 dark:bg-slate-950/60">
                    <article className="resume-paper-sheet mx-auto w-full max-w-[920px] rounded-sm bg-white dark:bg-slate-900">
                      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-3.5 sm:px-10 dark:border-slate-800">
                        <div className="flex items-center gap-2 text-xs text-slate-500 dark:text-slate-400">
                          <FileText className="size-3.5 text-brand-500" />
                          <span>{isEditing ? '正在编辑 Markdown 源稿' : 'A4 阅读视图 · 修改会自动保存草稿'}</span>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant={isEditing ? 'secondary' : 'outline'}
                            onClick={() => setIsEditing((value) => !value)}
                          >
                            {isEditing ? <Eye className="size-3.5" /> : <Pencil className="size-3.5" />}
                            {isEditing ? '预览' : '编辑'}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            disabled={loadingExport !== null}
                            onClick={() => void handleExport(currentResume.title, exportMarkdown, 'DOCX')}
                          >
                            <Download className="size-3.5" />
                            {loadingExport === 'optimized-DOCX' ? '导出中…' : 'DOCX'}
                          </Button>
                          <PdfExportButton
                            disabled={loadingExport !== null}
                            busy={loadingExport === 'optimized-PDF'}
                            onExport={(options) =>
                              void handleExport(currentResume.title, exportMarkdown, 'PDF', options)
                            }
                          />
                        </div>
                      </div>
                      {isEditing ? (
                        <div className="p-4 sm:p-8">
                          <Textarea
                            className="min-h-[68vh] w-full resize-y rounded-xl text-[15px] leading-7"
                            value={editedMarkdown}
                            onChange={(event) => setEditedMarkdown(event.target.value)}
                          />
                        </div>
                      ) : (
                        <div className="resume-preview resume-document min-w-0 text-slate-700 dark:text-slate-200">
                          <Markdown>{exportMarkdown}</Markdown>
                        </div>
                      )}
                    </article>
                  </div>
                )}

                {resultTab === 'changes' && (
                  <section className="mx-auto grid min-w-0 w-full max-w-[1080px] gap-4 p-4 sm:p-6 lg:p-8">
                    {modifications.length ? (
                      modifications.slice(0, 30).map((item, index) => (
                        <div
                          key={`${item.original}-${index}`}
                          className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5 shadow-xs dark:border-slate-800 dark:bg-slate-900"
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
                            <span className="font-medium text-slate-600 dark:text-slate-300">修改 {index + 1}</span>
                            {item.reason?.includes('补充') && (
                              <span className="rounded-full bg-brand-50 px-2 py-0.5 text-brand-700 dark:bg-brand-500/15 dark:text-brand-300">
                                来自你的补充
                              </span>
                            )}
                          </div>
                          <div className="mt-3 grid gap-3 lg:grid-cols-2">
                            <div className="min-w-0 rounded-xl bg-rose-50/60 p-3.5 dark:bg-rose-500/10">
                              <p className="mb-1.5 text-[11px] font-medium text-rose-500 dark:text-rose-300">原文</p>
                              <p className="break-words text-sm leading-6 text-rose-900/80 dark:text-rose-100/90">
                                {item.original || '（新增内容）'}
                              </p>
                            </div>
                            <div className="min-w-0 rounded-xl bg-emerald-50/65 p-3.5 dark:bg-emerald-500/10">
                              <p className="mb-1.5 text-[11px] font-medium text-emerald-600 dark:text-emerald-300">
                                优化后
                              </p>
                              <p className="break-words text-sm font-medium leading-6 text-emerald-950 dark:text-emerald-100">
                                {item.optimized}
                              </p>
                            </div>
                          </div>
                          {item.reason ? (
                            <p className="mt-3 break-words text-xs leading-5 text-slate-500 dark:text-slate-400">
                              {item.reason}
                            </p>
                          ) : null}
                        </div>
                      ))
                    ) : (
                      <div className="rounded-2xl border border-dashed border-slate-200 p-12 text-center text-sm text-slate-500">
                        本次简历以格式清洗为主，没有大幅改写原句。
                      </div>
                    )}
                  </section>
                )}

                {resultTab === 'advice' && (
                  <div className="mx-auto grid min-w-0 w-full max-w-[1080px] gap-5 p-4 sm:p-6 lg:p-8">
                    <div className="grid gap-4 sm:grid-cols-2">
                      <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-5 dark:border-slate-800 dark:bg-slate-800/40">
                        <p className="text-xs text-slate-500">真实岗位匹配度</p>
                        <p className="mt-1 text-3xl font-semibold tracking-tight text-slate-900 dark:text-white">
                          {generated?.gapAnalysis?.score != null ? `${generated.gapAnalysis.score}%` : '—'}
                        </p>
                        <p className="mt-1 text-xs text-slate-500">只衡量已有经历，不因措辞包装虚增</p>
                      </div>
                      <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-5 dark:border-slate-800 dark:bg-slate-800/40">
                        <p className="text-xs text-slate-500">表达与事实处理</p>
                        <p className="mt-1 text-3xl font-semibold tracking-tight text-slate-900 dark:text-white">
                          {modifications.length} 处优化
                        </p>
                        <p className="mt-1 text-xs text-slate-500">
                          {blockedFactCount
                            ? `另拦截了 ${blockedFactCount} 处证据不足表达`
                            : '本轮未拦截改写，请核对实际经历'}
                        </p>
                      </div>
                    </div>

                    <div className="grid items-start gap-4 xl:grid-cols-2">
                      <article className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
                        <p className="text-sm font-semibold text-slate-900 dark:text-white">接下来值得继续完善</p>
                        <div className="mt-4 space-y-3">
                          {(generated?.suggestions ?? []).map((item, index) => (
                            <div
                              key={`${index}-${item}`}
                              className="flex items-start gap-3 text-sm leading-6 text-slate-600 dark:text-slate-300"
                            >
                              <span className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full bg-brand-100 text-[11px] font-semibold text-brand-800">
                                {index + 1}
                              </span>
                              <span className="break-words">{item}</span>
                            </div>
                          ))}
                          {!generated?.suggestions?.length && (
                            <p className="text-sm text-slate-500">当前没有额外建议，可以直接导出投递。</p>
                          )}
                        </div>
                      </article>

                      {qualityChecks.length > 0 ? (
                        <article className="min-w-0 rounded-2xl border border-emerald-100 bg-emerald-50/40 p-5 dark:border-emerald-500/20 dark:bg-emerald-500/5">
                          <div className="flex items-center gap-2 text-sm font-semibold text-emerald-900 dark:text-emerald-200">
                            <CheckCircle2 className="size-4" /> 终版检查结论
                          </div>
                          <ul className="mt-3 space-y-2 text-xs leading-6 text-emerald-900/80 dark:text-emerald-100/80">
                            {qualityChecks.map((item, index) => (
                              <li key={`${index}-${item}`} className="flex items-start gap-2">
                                <Check className="mt-1 size-3.5 shrink-0" />
                                <span className="break-words">{item}</span>
                              </li>
                            ))}
                          </ul>
                        </article>
                      ) : null}
                    </div>

                    {atsKeywords.length > 0 && (
                      <div className="min-w-0 rounded-2xl border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
                        <p className="mb-3 text-xs font-medium text-slate-500">岗位相关关键词覆盖参考</p>
                        <div className="flex flex-wrap gap-2">
                          {atsKeywords.slice(0, 10).map((keyword) => (
                            <Badge key={keyword} variant="secondary" className="max-w-full break-words">
                              {keyword}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 px-5 py-4 dark:border-slate-800">
                  <Button type="button" variant="outline" size="sm" onClick={openInterview}>
                    用这份简历练模拟面试
                  </Button>
                  {fromChatState?.fromChat && generated ? (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void navigate('/chat', { state: { fromChat: true } })}
                    >
                      <ArrowLeft className="size-4" />
                      返回对话继续
                    </Button>
                  ) : null}
                </div>
              </CardContent>
            </>
          ) : (
            <>
              <CardHeader>
                <CardTitle>生成结果</CardTitle>
                <CardDescription>最终投递稿、逐处修改对照与投递建议。</CardDescription>
              </CardHeader>
              <CardContent className="grid min-w-0 gap-4">
                <div className="flex min-h-[520px] min-w-0 items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-8 text-center dark:border-slate-800 dark:bg-slate-900/40">
                  <div className="max-w-sm">
                    <div className="mx-auto flex size-14 items-center justify-center rounded-2xl bg-brand-100 text-brand-800 dark:bg-brand-500/15 dark:text-brand-300">
                      <FileText className="size-7" />
                    </div>
                    <p className="mt-4 text-base font-semibold text-slate-900 dark:text-white">
                      一份有依据的简历，从几轮好问题开始
                    </p>
                    <p className="mt-2 text-sm leading-6 text-slate-500">
                      选择目标岗位并上传或粘贴简历后，点击「生成优化简历」。完成后这里会变成宽屏投递工作区。
                    </p>
                    <div className="mt-5 flex flex-wrap justify-center gap-2 text-xs text-slate-500">
                      <span className="rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200 dark:bg-slate-800 dark:ring-slate-700">
                        诊断计划
                      </span>
                      <span className="rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200 dark:bg-slate-800 dark:ring-slate-700">
                        逐题确认
                      </span>
                      <span className="rounded-full bg-white px-2.5 py-1 ring-1 ring-slate-200 dark:bg-slate-800 dark:ring-slate-700">
                        直接投递
                      </span>
                    </div>
                  </div>
                </div>
              </CardContent>
            </>
          )}
        </Card>
      </div>

      {focusPreview &&
        currentResume &&
        createPortal(
          <div
            role="dialog"
            aria-modal="true"
            aria-label="专注简历预览"
            className="fixed inset-0 z-[130] flex flex-col bg-slate-200/95 backdrop-blur-sm dark:bg-slate-950/95"
          >
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-4 py-3 sm:px-6 dark:border-slate-800 dark:bg-slate-900/95">
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold text-slate-900 dark:text-white">{currentResume.title}</p>
                <p className="text-xs text-slate-500">专注阅读模式 · Esc 退出</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="accent"
                  disabled={continuingInChat}
                  onClick={() => {
                    setFocusPreview(false);
                    void handleContinueInChat();
                  }}
                >
                  <MessageSquare className="size-3.5" />
                  继续对话修改
                </Button>
                <Button type="button" size="sm" variant="outline" onClick={() => setFocusPreview(false)}>
                  <X className="size-4" />
                  关闭预览
                </Button>
              </div>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-3 py-6 sm:px-8 sm:py-9">
              <article className="resume-paper-sheet mx-auto max-w-[920px] rounded-sm bg-white dark:bg-slate-900">
                <div className="resume-preview resume-document text-slate-700 dark:text-slate-200">
                  <Markdown>{exportMarkdown}</Markdown>
                </div>
              </article>
            </div>
          </div>,
          document.body,
        )}

      {studio && (
        <ResumeStudioOverlay
          key={studio.key}
          stage={studio.stage}
          targetRole={targetRole}
          targetCompany={targetCompany}
          plan={studio.plan}
          questions={studio.questions}
          baseMarkdown={studio.baseMarkdown}
          finalResult={studio.finalResult}
          error={studio.error}
          progressLabel={studio.progressLabel}
          onComplete={(clarifications) => {
            if (studioPreviewRef.current) void runStudioGeneration(studioPreviewRef.current, clarifications);
          }}
          onExit={closeStudio}
          onRetry={() => void handleGenerate()}
          onFinalAnimationSettled={handleStudioFinalSettled}
        />
      )}
    </>
  );
}
