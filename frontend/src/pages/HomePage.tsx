import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, Building2, FileText, MessageSquareMore, Sparkles, Target } from 'lucide-react';

import { MatchListPageBar, MATCH_LIST_PAGE_SIZE, sliceMatchPage } from '../components/MatchListPageBar';
import { MatchTreatmentDetailTrigger } from '../components/MatchTreatmentDetail';
import { FileDropzone } from '../components/FileDropzone';
import { SearchableSelect } from '../components/SearchableSelect';
import { TraceTimeline } from '../components/TraceTimeline';
import { SkillTagInput } from '../components/SkillTagInput';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/card';
import { Label } from '../components/ui/label';
import { Textarea } from '../components/ui/textarea';
import {
  extractResumeUploadPreview,
  fetchJobs,
  generateResumeStream,
  replyInterviewStream,
  runMatchStream,
  startInterviewStream,
} from '../lib/api';
import { readSessionFile, writeSessionFile } from '../lib/fileSession';
import { buildManualCandidateProfile, buildManualResumeText, getRoleOptions, getSkillOptions } from '../lib/profile';
import { useChatProfile, useWorkflowResumeSyncTick } from '../lib/chatContext';
import { WORKFLOW_STORE_KEYS } from '../lib/syncWorkflowStoresFromChatResume';
import { readSessionState, useSessionState } from '../lib/sessionState';
import { normalizeTargetRole } from '../lib/targetRole';
import type {
  InterviewResponse,
  JobSummary,
  MatchResponse,
  ResumeResponse,
  ResumeUploadPreviewResponse,
  TraceStep,
} from '../lib/types';
import { MATCH_RESULT_LIMIT } from '../lib/matchDefaults';
import { upsertTraceStep } from '../lib/utils';

const overviewSteps = [
  {
    icon: Target,
    title: '先看你更适合什么岗位',
    description: '会从本地岗位库里挑出更贴近你简历和技能方向的岗位。',
  },
  {
    icon: FileText,
    title: '再把简历改成更顺手的版本',
    description: '系统会先生成基础版，再给出更贴近目标岗位的表达方式。',
  },
  {
    icon: Sparkles,
    title: '最后开始模拟面试',
    description: '直接生成开场问题和面试计划，方便你马上进入练习状态。',
  },
];

type InputMode = 'upload' | 'manual';
type WorkflowAction = 'match' | 'resume' | 'interview' | null;
const startUploadFileKey = 'jobagent:start:selectedUploadFile';

export function HomePage() {
  const navigate = useNavigate();
  const workflowResumeSyncTick = useWorkflowResumeSyncTick();
  const { profile: chatProfile, resumeText: chatResumeText } = useChatProfile();
  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [targetRole, setTargetRole] = useSessionState('jobagent:start:targetRole', '');
  const [inputMode, setInputMode] = useSessionState<InputMode>('jobagent:start:inputMode', 'upload');
  const [selectedSkills, setSelectedSkills] = useSessionState<string[]>('jobagent:start:selectedSkills', []);
  const [uploadPreview, setUploadPreview] = useSessionState<ResumeUploadPreviewResponse | null>(
    'jobagent:start:uploadPreview',
    null,
  );
  const [uploadedFileName, setUploadedFileName] = useSessionState('jobagent:start:uploadedFileName', '');
  const [selectedUploadFile, setSelectedUploadFile] = useState<File | null>(() => readSessionFile(startUploadFileKey));
  const [manualSummary, setManualSummary] = useSessionState('jobagent:start:manualSummary', '');
  const [manualProjects, setManualProjects] = useSessionState('jobagent:start:manualProjects', '');
  const [manualResumeText, setManualResumeText] = useSessionState('jobagent:start:manualResumeText', '');
  const [loadingUpload, setLoadingUpload] = useState(false);
  const [activeAction, setActiveAction] = useState<WorkflowAction>(null);
  const [error, setError] = useState<string | null>(null);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [matchResult, setMatchResult] = useSessionState<MatchResponse | null>('jobagent:start:matchResult', null);
  const [resumeResult, setResumeResult] = useSessionState<ResumeResponse | null>('jobagent:start:resumeResult', null);
  const [interviewResult, setInterviewResult] = useSessionState<InterviewResponse | null>(
    'jobagent:start:interviewResult',
    null,
  );
  const [interviewAnswer, setInterviewAnswer] = useState('');
  const [interviewReplyBusy, setInterviewReplyBusy] = useState(false);
  const [streamTrace, setStreamTrace] = useState<TraceStep[]>([]);
  const [matchListPage, setMatchListPage] = useState(1);
  const workflowStartedAtRef = useRef<number | null>(null);

  useEffect(() => {
    fetchJobs()
      .then(setJobs)
      .catch(() => setJobs([]));
  }, []);

  /** 对话内上传简历后同步到本页 sessionStorage；已挂载时靠 tick 拉取最新预览 */
  useEffect(() => {
    if (workflowResumeSyncTick === 0) {
      return;
    }
    const preview = readSessionState<ResumeUploadPreviewResponse | null>('jobagent:start:uploadPreview', null);
    if (!preview?.extractedText?.trim()) {
      return;
    }
    setUploadPreview(preview);
    setUploadedFileName(readSessionState('jobagent:start:uploadedFileName', ''));
    setSelectedSkills(readSessionState('jobagent:start:selectedSkills', []));
    setInputMode('upload');
    const tr = readSessionState('jobagent:start:targetRole', '');
    if (tr.trim()) {
      setTargetRole(normalizeTargetRole(tr));
    }
  }, [setInputMode, setSelectedSkills, setTargetRole, setUploadPreview, setUploadedFileName, workflowResumeSyncTick]);

  /** 对话里已有简历正文但 sessionStorage 被清空或未同步时，用手动模式回填，避免一键开始仍提示未上传 */
  useEffect(() => {
    const text = (chatResumeText ?? '').trim();
    if (!text) {
      return;
    }
    const preview = readSessionState<ResumeUploadPreviewResponse | null>(WORKFLOW_STORE_KEYS.startUploadPreview, null);
    if (preview?.extractedText?.trim()) {
      return;
    }
    setInputMode('manual');
    setManualResumeText(text);
    const tr = normalizeTargetRole(chatProfile.targetRole?.trim() || '');
    if (tr) {
      setTargetRole(tr);
    }
    if (chatProfile.resumeUploaded) {
      setUploadedFileName((prev) => prev || chatProfile.uploadFileName || '来自对话');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    chatResumeText,
    chatProfile.resumeUploaded,
    chatProfile.targetRole,
    chatProfile.skills,
    chatProfile.uploadFileName,
  ]);

  const roleOptions = useMemo(() => getRoleOptions(jobs), [jobs]);
  const skillOptions = useMemo(() => getSkillOptions(jobs, targetRole), [jobs, targetRole]);
  const currentJobId = matchResult?.matches[0]?.job.id ?? null;

  useEffect(() => {
    setMatchListPage(1);
  }, [matchResult]);

  const pagedMatchItems = useMemo(
    () => sliceMatchPage(matchResult?.matches ?? [], matchListPage, MATCH_LIST_PAGE_SIZE),
    [matchListPage, matchResult?.matches],
  );

  async function handleUpload(file: File) {
    if (!targetRole) {
      setError('先选择目标岗位，再上传简历会更准确。');
      return;
    }

    setError(null);
    setLoadingUpload(true);
    try {
      const response = await extractResumeUploadPreview(file, targetRole);
      setSelectedUploadFile(file);
      setUploadedFileName(file.name);
      writeSessionFile(startUploadFileKey, file);
      setUploadPreview(response);
      setSelectedSkills(response.structuredResume.skills);
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : '简历读取失败，请稍后重试。');
    } finally {
      setLoadingUpload(false);
    }
  }

  function buildFlowInput() {
    const candidate =
      inputMode === 'upload' && uploadPreview
        ? buildManualCandidateProfile({
            targetRole,
            summary: uploadPreview.structuredResume.summary ?? '',
            projectsText: (uploadPreview.structuredResume.projects ?? []).join('\n'),
            resumeText: uploadPreview.extractedText,
            skills: selectedSkills,
          })
        : buildManualCandidateProfile({
            targetRole,
            summary: manualSummary,
            projectsText: manualProjects,
            resumeText: manualResumeText,
            skills: selectedSkills,
          });
    const resumeText =
      inputMode === 'upload' && uploadPreview
        ? uploadPreview.extractedText
        : buildManualResumeText(manualSummary, manualProjects, manualResumeText);

    return {
      candidate,
      resumeText,
      structuredResume: null,
    };
  }

  function ensureFlowReady() {
    if (!targetRole) {
      setError('请先选择目标岗位。');
      return false;
    }
    if (inputMode === 'upload' && !uploadPreview?.extractedText?.trim() && !selectedUploadFile) {
      setError('请先上传简历。');
      return false;
    }
    if (inputMode === 'manual' && !manualSummary.trim() && !manualProjects.trim() && !manualResumeText.trim()) {
      setError('请至少填写一段个人介绍、项目经历或简历文本。');
      return false;
    }
    return true;
  }

  function updateDuration() {
    const startedAt = workflowStartedAtRef.current ?? performance.now();
    workflowStartedAtRef.current = startedAt;
    setDurationMs(performance.now() - startedAt);
  }

  function mergeTrace(trace: TraceStep[]) {
    setStreamTrace((current) => trace.reduce((next, step) => upsertTraceStep(next, step), current));
  }

  async function handleRunMatch() {
    if (!ensureFlowReady()) {
      return;
    }

    setError(null);
    setMatchResult(null);
    setResumeResult(null);
    setInterviewResult(null);
    setStreamTrace([]);
    setActiveAction('match');
    workflowStartedAtRef.current = performance.now();
    setDurationMs(null);

    try {
      const flowInput = buildFlowInput();
      const response = await runMatchStream(
        {
          candidate: flowInput.candidate,
          resumeText: flowInput.resumeText,
          limit: MATCH_RESULT_LIMIT,
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
        },
      );
      setMatchResult(response);
      mergeTrace(response.trace);
      updateDuration();
    } catch (workflowError) {
      updateDuration();
      setError(workflowError instanceof Error ? workflowError.message : '暂时无法完成岗位匹配，请稍后再试。');
    } finally {
      setLoadingUpload(false);
      setActiveAction(null);
    }
  }

  async function handleRunResume() {
    if (!matchResult || !ensureFlowReady()) {
      return;
    }

    setError(null);
    setResumeResult(null);
    setInterviewResult(null);
    setActiveAction('resume');

    try {
      const flowInput = buildFlowInput();
      const response = await generateResumeStream(
        {
          candidate: flowInput.candidate,
          structuredResume: flowInput.structuredResume,
          targetJobId: currentJobId,
          resumeText: flowInput.resumeText,
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
        },
      );
      setResumeResult(response);
      mergeTrace(response.trace);
      updateDuration();
    } catch (resumeError) {
      updateDuration();
      setError(resumeError instanceof Error ? resumeError.message : '暂时无法完成简历优化，请稍后再试。');
    } finally {
      setLoadingUpload(false);
      setActiveAction(null);
    }
  }

  async function handleRunInterview() {
    if (!resumeResult || !ensureFlowReady()) {
      return;
    }

    setError(null);
    setInterviewResult(null);
    setInterviewAnswer('');
    setActiveAction('interview');

    try {
      const flowInput = buildFlowInput();
      const response = await startInterviewStream(
        {
          candidate: flowInput.candidate,
          targetJobId: currentJobId,
          resumeText: flowInput.resumeText,
          rounds: 7,
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
        },
      );
      setInterviewResult(response);
      mergeTrace(response.trace);
      updateDuration();
    } catch (interviewError) {
      updateDuration();
      setError(interviewError instanceof Error ? interviewError.message : '暂时无法开始模拟面试，请稍后再试。');
    } finally {
      setLoadingUpload(false);
      setActiveAction(null);
    }
  }

  async function handleInterviewReply(mode: 'continue' | 'finish') {
    if (!interviewResult?.sessionId) {
      return;
    }
    if (!interviewAnswer.trim()) {
      setError('请先写下你对当前问题的回答，再提交。');
      return;
    }

    setError(null);
    setInterviewReplyBusy(true);
    try {
      const response = await replyInterviewStream(
        interviewResult.sessionId,
        {
          answer: interviewAnswer.trim(),
          finishAfterAnswer: mode === 'finish',
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
        },
      );
      setInterviewResult(response);
      mergeTrace(response.trace);
      setInterviewAnswer('');
      updateDuration();
    } catch (replyErr) {
      setError(replyErr instanceof Error ? replyErr.message : '提交回答失败，请稍后再试。');
    } finally {
      setInterviewReplyBusy(false);
    }
  }

  return (
    <div className="grid gap-6">
      <section className="grid gap-4 lg:grid-cols-3">
        {overviewSteps.map(({ icon: Icon, title, description }, index) => (
          <Card key={title} className="overflow-hidden">
            <CardContent className="p-5">
              <div className="flex items-start justify-between gap-4">
                <div>
                  <Badge variant="accent" className="mb-4">{`步骤 ${index + 1}`}</Badge>
                  <h2 className="text-lg font-semibold text-slate-950">{title}</h2>
                  <p className="mt-2 text-sm leading-6 text-slate-600">{description}</p>
                </div>
                <span className="rounded-xl bg-brand-50 p-2.5 text-brand-600">
                  <Icon className="size-5" />
                </span>
              </div>
            </CardContent>
          </Card>
        ))}
      </section>

      <div className="grid gap-6 xl:grid-cols-[1.2fr_0.8fr]">
        <Card className="overflow-hidden">
          <CardHeader>
            <CardTitle>一键开始</CardTitle>
            <CardDescription>
              先选择想练习的目标岗位，再决定上传简历或手动填写。系统会先完成岗位匹配，展示结果后再由你决定是否继续下一步。
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-6">
            <div className="grid gap-5 md:grid-cols-2">
              <div className="space-y-3">
                <Label htmlFor="home-role">目标岗位</Label>
                <SearchableSelect
                  id="home-role"
                  value={targetRole}
                  options={roleOptions}
                  placeholder="输入岗位关键词搜索"
                  emptyMessage="没有匹配的岗位"
                  onChange={(nextRole) => {
                    setTargetRole(normalizeTargetRole(nextRole));
                    setUploadPreview(null);
                  }}
                />
              </div>

              <div className="space-y-3">
                <Label>填写方式</Label>
                <div className="flex w-fit flex-wrap rounded-lg bg-slate-100 p-1">
                  <button
                    type="button"
                    className={
                      inputMode === 'upload'
                        ? 'rounded-md bg-white px-3 py-1.5 text-sm font-medium text-slate-900 shadow-sm'
                        : 'rounded-md px-3 py-1.5 text-sm font-medium text-slate-600 hover:text-slate-900'
                    }
                    onClick={() => {
                      setInputMode('upload');
                      setError(null);
                    }}
                  >
                    上传简历
                  </button>
                  <button
                    type="button"
                    className={
                      inputMode === 'manual'
                        ? 'rounded-md bg-white px-3 py-1.5 text-sm font-medium text-slate-900 shadow-sm'
                        : 'rounded-md px-3 py-1.5 text-sm font-medium text-slate-600 hover:text-slate-900'
                    }
                    onClick={() => {
                      setInputMode('manual');
                      setError(null);
                    }}
                  >
                    手动填写
                  </button>
                </div>
              </div>
            </div>

            {inputMode === 'upload' ? (
              <FileDropzone
                id="home-upload"
                label="上传简历"
                fileName={uploadedFileName}
                loading={loadingUpload}
                helperText="上传后会先用本地规则提取技能标签"
                onFile={(file) => {
                  void handleUpload(file);
                }}
                onError={setError}
              />
            ) : (
              <div className="grid gap-5">
                <div className="space-y-3">
                  <Label htmlFor="home-summary">个人介绍</Label>
                  <Textarea
                    id="home-summary"
                    placeholder="简单介绍一下你的方向、做过的项目或你最想突出的能力。"
                    value={manualSummary}
                    onChange={(event) => setManualSummary(event.target.value)}
                  />
                </div>
                <div className="space-y-3">
                  <Label htmlFor="home-projects">项目 / 经历亮点</Label>
                  <Textarea
                    id="home-projects"
                    placeholder="每行写一段项目经历或亮点，例如：负责课程系统前端重构。"
                    value={manualProjects}
                    onChange={(event) => setManualProjects(event.target.value)}
                  />
                </div>
                <div className="space-y-3">
                  <Label htmlFor="home-resume-text">补充简历文本</Label>
                  <Textarea
                    id="home-resume-text"
                    placeholder="如果你想补充更完整的经历，也可以直接把简历文字贴进来。"
                    value={manualResumeText}
                    onChange={(event) => setManualResumeText(event.target.value)}
                  />
                </div>
              </div>
            )}

            {error ? <div className="rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div> : null}

            <SkillTagInput
              label="技能标签"
              hint={inputMode === 'upload' ? '上传后会自动带出，也可以手动修正' : '手动填写时也可以直接添加技能标签'}
              value={selectedSkills}
              suggestions={skillOptions}
              onChange={setSelectedSkills}
            />

            {inputMode === 'upload' && uploadPreview ? (
              <div className="rounded-2xl border border-slate-200 bg-slate-50/90 p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <p className="text-sm font-semibold text-slate-950">简历已就绪</p>
                    <p className="mt-1 text-sm leading-6 text-slate-600">
                      已用本地规则提取技能标签，开始第 1 步后会直接进入岗位匹配。
                    </p>
                  </div>
                  <Badge variant="success">已上传</Badge>
                </div>

                {uploadPreview.warnings.length ? (
                  <div className="mt-4 rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                    {uploadPreview.warnings.join('；')}
                  </div>
                ) : null}
              </div>
            ) : null}

            {inputMode === 'manual' ? (
              <div className="rounded-2xl border border-slate-200 bg-slate-50/90 p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <p className="text-sm font-semibold text-slate-950">手动填写内容已就绪</p>
                    <p className="mt-1 text-sm leading-6 text-slate-600">
                      {manualSummary.trim() || manualProjects.trim() || manualResumeText.trim()
                        ? '这些内容会直接作为后续岗位匹配、简历优化和面试准备的输入。'
                        : '你可以先写一段个人介绍或项目经历，再开始第 1 步岗位匹配。'}
                    </p>
                  </div>
                  <Badge variant="success">可手动填写</Badge>
                </div>
              </div>
            ) : null}

            <Button
              size="lg"
              variant="accent"
              onClick={handleRunMatch}
              disabled={loadingUpload || activeAction !== null}
            >
              {activeAction === 'match'
                ? '正在进行岗位匹配…'
                : matchResult
                  ? '重新从岗位匹配开始'
                  : '开始第 1 步：岗位匹配'}
              <ArrowRight className="size-4" />
            </Button>
          </CardContent>
        </Card>

        <Card className="border-brand-200/70 bg-brand-50/40 self-start">
          <CardHeader>
            <CardTitle>这次会依次完成什么</CardTitle>
            <CardDescription>每完成一步都会先展示结果，再由你决定是否继续下一步。</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="rounded-xl border border-brand-100 bg-white p-4">
              <p className="text-sm font-medium text-slate-900">1. 岗位匹配</p>
              <p className="mt-1 text-sm leading-6 text-slate-500">先看哪些岗位更贴近你当前的项目经历和技能标签。</p>
            </div>
            <div className="rounded-xl border border-brand-100 bg-white p-4">
              <p className="text-sm font-medium text-slate-900">2. 简历优化</p>
              <p className="mt-1 text-sm leading-6 text-slate-500">
                会自动接着上一步结果，把简历改成更适合目标方向的版本。
              </p>
            </div>
            <div className="rounded-xl border border-brand-100 bg-white p-4">
              <p className="text-sm font-medium text-slate-900">3. 模拟面试</p>
              <p className="mt-1 text-sm leading-6 text-slate-500">最后给出面试计划和开场问题，让你马上能接着练。</p>
            </div>
          </CardContent>
        </Card>
      </div>

      <TraceTimeline
        trace={streamTrace}
        isRunning={activeAction !== null}
        durationMs={durationMs}
        emptyMessage={activeAction ? '正在等待服务端返回实时进度…' : '开始岗位匹配后，这里会实时显示每一步处理进度。'}
      />

      {matchResult || resumeResult || interviewResult ? (
        <section className="ja-page-enter grid gap-6 xl:grid-cols-[1.15fr_0.85fr]">
          <Card>
            <CardHeader>
              <CardTitle>第 1 步：岗位匹配结果</CardTitle>
              <CardDescription>先看看哪些岗位更贴近你当前的方向，再决定要不要继续优化简历。</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4">
              {matchResult && matchResult.matches.length > 0 ? (
                <>
                  <MatchListPageBar
                    className="mb-2"
                    page={matchListPage}
                    totalItems={matchResult.matches.length}
                    pageSize={MATCH_LIST_PAGE_SIZE}
                    onPageChange={setMatchListPage}
                  />
                  {pagedMatchItems.map((item, index) => {
                    const globalIndex = (matchListPage - 1) * MATCH_LIST_PAGE_SIZE + index;
                    return (
                      <article key={item.job.id} className="rounded-2xl border border-slate-200 bg-slate-50/80 p-5">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div>
                            <p className="text-lg font-semibold text-slate-950">{item.job.title}</p>
                            <p className="mt-1 text-sm text-slate-500">{`${item.job.company} · ${item.job.city}`}</p>
                          </div>
                          <div className="flex flex-wrap gap-2">
                            {globalIndex === 0 ? <Badge variant="accent">后续默认使用</Badge> : null}
                            <Badge variant="success">{`匹配分 ${item.score}`}</Badge>
                          </div>
                        </div>
                        <p className="mt-4 text-sm leading-6 text-slate-600">{item.summary}</p>
                        <div className="mt-4 flex flex-wrap gap-2">
                          {item.strengths.slice(0, 3).map((strength) => (
                            <Badge key={strength} variant="secondary">
                              {strength}
                            </Badge>
                          ))}
                        </div>
                        <MatchTreatmentDetailTrigger item={item} />
                      </article>
                    );
                  })}
                </>
              ) : (
                <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-5 text-sm leading-6 text-slate-500">
                  完成岗位匹配后，这里会展示推荐结果。
                </div>
              )}

              {matchResult?.warnings.length ? (
                <div className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                  {matchResult.warnings.join('；')}
                </div>
              ) : null}

              {matchResult && !resumeResult ? (
                <Button size="lg" onClick={handleRunResume} disabled={activeAction !== null}>
                  {activeAction === 'resume' ? '正在优化简历…' : '继续第 2 步：优化简历'}
                  <ArrowRight className="size-4" />
                </Button>
              ) : null}
            </CardContent>
          </Card>

          <div className="grid gap-6">
            <Card>
              <CardHeader>
                <CardTitle>第 2 步：优化后的简历重点</CardTitle>
                <CardDescription>完成简历优化后，这里会展示更贴近目标岗位的版本。</CardDescription>
              </CardHeader>
              <CardContent>
                {resumeResult ? (
                  <div className="space-y-4">
                    <div className="max-h-[min(70vh,520px)] overflow-y-auto rounded-2xl border border-slate-200 bg-slate-50/80 p-5">
                      <pre className="whitespace-pre-wrap break-words text-sm leading-6 text-slate-700">
                        {(resumeResult.optimizedResume ?? resumeResult.targetedResume).markdown}
                      </pre>
                    </div>

                    <div className="flex flex-wrap gap-2">
                      {resumeResult.suggestions.slice(0, 4).map((item) => (
                        <Badge key={item} variant="secondary">
                          {item}
                        </Badge>
                      ))}
                    </div>

                    {resumeResult.warnings.length ? (
                      <div className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                        {resumeResult.warnings.join('；')}
                      </div>
                    ) : null}

                    {!interviewResult ? (
                      <Button size="lg" onClick={handleRunInterview} disabled={activeAction !== null}>
                        {activeAction === 'interview' ? '正在准备模拟面试…' : '继续第 3 步：开始模拟面试'}
                        <ArrowRight className="size-4" />
                      </Button>
                    ) : null}
                  </div>
                ) : (
                  <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-5 text-sm leading-6 text-slate-500">
                    你确认继续后，这里会展示岗位定制版简历的预览内容。
                  </div>
                )}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>第 3 步：模拟面试开场</CardTitle>
                <CardDescription>确认继续后，系统会生成第一问，方便你马上进入练习。</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                {interviewResult ? (
                  <>
                    <div className="rounded-2xl border border-slate-200 bg-slate-50/80 p-5">
                      <p className="text-sm font-medium text-slate-900">{interviewResult.planSummary}</p>
                      {interviewResult.nextQuestion ? (
                        <p className="mt-3 text-base leading-7 text-slate-700">{interviewResult.nextQuestion}</p>
                      ) : (
                        <p className="mt-3 text-sm text-slate-500">本轮问答已结束，可查看下方对话记录与复盘。</p>
                      )}
                    </div>

                    {interviewResult.turns.length > 0 ? (
                      <div className="space-y-2 rounded-2xl border border-slate-200 bg-white p-4">
                        <p className="text-xs font-medium text-slate-500">对话记录</p>
                        {interviewResult.turns.map((turn, index) => (
                          <article
                            key={`${turn.speaker}-${index}`}
                            className={`rounded-2xl px-3 py-2 text-sm leading-6 ${
                              turn.speaker === 'agent' ? 'bg-slate-50 text-slate-800' : 'ml-4 bg-slate-950 text-white'
                            }`}
                          >
                            <div className="mb-1 flex items-center gap-2 text-xs opacity-80">
                              {turn.speaker === 'agent' ? (
                                <MessageSquareMore className="size-3.5" />
                              ) : (
                                <Building2 className="size-3.5" />
                              )}
                              <strong>{turn.speaker === 'agent' ? '面试官' : '你'}</strong>
                            </div>
                            <p>{turn.content}</p>
                            {turn.feedback ? <p className="mt-2 text-xs opacity-90">{turn.feedback}</p> : null}
                          </article>
                        ))}
                      </div>
                    ) : null}

                    {interviewResult.status === 'in_progress' && interviewResult.nextQuestion ? (
                      <div className="space-y-3">
                        <Label htmlFor="home-interview-answer">你的回答</Label>
                        <Textarea
                          id="home-interview-answer"
                          placeholder="结合经历与结果作答，尽量具体。"
                          value={interviewAnswer}
                          onChange={(e) => setInterviewAnswer(e.target.value)}
                          className="min-h-[100px]"
                        />
                        <div className="flex flex-wrap gap-2">
                          <Button
                            type="button"
                            size="sm"
                            onClick={() => {
                              void handleInterviewReply('continue');
                            }}
                            disabled={interviewReplyBusy || activeAction !== null}
                          >
                            {interviewReplyBusy ? '提交中…' : '提交并下一题'}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            onClick={() => {
                              void handleInterviewReply('finish');
                            }}
                            disabled={interviewReplyBusy || activeAction !== null}
                          >
                            提交并结束面试
                          </Button>
                        </div>
                      </div>
                    ) : null}

                    {interviewResult.status === 'completed' && interviewResult.reflection ? (
                      <div className="rounded-2xl border border-slate-200 bg-slate-50 p-5 text-slate-900">
                        <p className="text-sm font-semibold">面试复盘</p>
                        <div className="mt-3 flex flex-wrap gap-2">
                          {interviewResult.reflection.weakPoints.map((item) => (
                            <Badge key={item} variant="accent">
                              {item}
                            </Badge>
                          ))}
                        </div>
                        <p className="mt-4 text-sm leading-6 text-slate-700">
                          {interviewResult.reflection.suggestions}
                        </p>
                        <p className="mt-2 text-sm text-slate-500">{interviewResult.reflection.nextFocus}</p>
                        <Badge variant="success" className="mt-4">{`综合评分 ${interviewResult.overallScore}`}</Badge>
                      </div>
                    ) : null}

                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="w-full"
                      onClick={() =>
                        navigate('/interview', {
                          state: {
                            fromChat: false,
                            reset: true,
                            targetRole,
                            resumeText:
                              inputMode === 'upload' && uploadPreview
                                ? uploadPreview.extractedText
                                : buildManualResumeText(manualSummary, manualProjects, manualResumeText),
                            skills: selectedSkills,
                            interviewData: interviewResult,
                          },
                        })
                      }
                    >
                      在模拟面试专页继续练习（可选）
                    </Button>

                    {interviewResult.warnings.length ? (
                      <div className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                        {interviewResult.warnings.join('；')}
                      </div>
                    ) : null}
                  </>
                ) : (
                  <div className="rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-5 text-sm leading-6 text-slate-500">
                    完成简历优化后，你可以决定是否继续生成模拟面试计划和开场问题。
                  </div>
                )}
              </CardContent>
            </Card>
          </div>
        </section>
      ) : null}
    </div>
  );
}
