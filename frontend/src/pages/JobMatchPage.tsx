import { useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowLeft, ArrowRight, BriefcaseBusiness } from 'lucide-react';

import { FileDropzone } from '../components/FileDropzone';
import { SearchableSelect } from '../components/SearchableSelect';
import { SkillTagInput } from '../components/SkillTagInput';
import { MatchListPageBar, MATCH_LIST_PAGE_SIZE, sliceMatchPage } from '../components/MatchListPageBar';
import { MatchTreatmentDetailTrigger } from '../components/MatchTreatmentDetail';
import { TraceTimeline } from '../components/TraceTimeline';
import { Badge } from '../components/ui/badge';
import { Button } from '../components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '../components/ui/card';
import { Label } from '../components/ui/label';
import { Textarea } from '../components/ui/textarea';
import { extractResumeUploadPreview, fetchJobs, runMatchStream } from '../lib/api';
import { useChatProfile, useWorkflowResumeSyncTick } from '../lib/chatContext';
import { readSessionState } from '../lib/sessionState';
import { WORKFLOW_STORE_KEYS } from '../lib/syncWorkflowStoresFromChatResume';
import { buildManualCandidateProfile, buildManualResumeText, getRoleOptions, getSkillOptions } from '../lib/profile';
import { useSessionState } from '../lib/sessionState';
import type { JobSummary, MatchResponse, ResumeUploadPreviewResponse, TraceStep } from '../lib/types';
import { MATCH_RESULT_LIMIT } from '../lib/matchDefaults';
import { normalizeTargetRole } from '../lib/targetRole';
import { upsertTraceStep } from '../lib/utils';

type InputMode = 'upload' | 'manual';

export function JobMatchPage() {
  const location = useLocation();
  const navigate = useNavigate();
  const fromChatState = location.state as {
    fromChat?: boolean;
    reset?: boolean;
    targetRole?: string;
    resumeText?: string;
    skills?: string[];
    matchResult?: MatchResponse;
  } | null;
  const { profile: chatProfile, resumeText: chatResumeText } = useChatProfile();
  const workflowResumeSyncTick = useWorkflowResumeSyncTick();

  const hasChatResume = !!(fromChatState?.resumeText ?? chatResumeText);

  const [jobs, setJobs] = useState<JobSummary[]>([]);
  const [targetRole, setTargetRole] = useSessionState(
    'jobagent:match:targetRole',
    fromChatState?.targetRole ?? chatProfile.targetRole ?? '',
  );
  const [inputMode, setInputMode] = useSessionState<InputMode>(
    'jobagent:match:inputMode',
    hasChatResume ? 'manual' : 'upload',
  );
  const [selectedSkills, setSelectedSkills] = useSessionState<string[]>(
    'jobagent:match:selectedSkills',
    fromChatState?.skills ?? chatProfile.skills ?? [],
  );
  const [uploadPreview, setUploadPreview] = useState<ResumeUploadPreviewResponse | null>(null);
  const [uploadedFileName, setUploadedFileName] = useState(
    chatProfile.resumeUploaded ? (chatProfile.uploadFileName ?? '来自对话') : '',
  );
  const [selectedUploadFile, setSelectedUploadFile] = useState<File | null>(null);
  const [manualSummary, setManualSummary] = useSessionState('jobagent:match:manualSummary', '');
  const [manualProjects, setManualProjects] = useSessionState('jobagent:match:manualProjects', '');
  const [manualResumeText, setManualResumeText] = useSessionState(
    'jobagent:match:manualResumeText',
    chatResumeText ?? '',
  );
  const [result, setResult] = useSessionState<MatchResponse | null>('jobagent:match:result', null);
  const [loadingUpload, setLoadingUpload] = useState(false);
  const [loadingMatch, setLoadingMatch] = useState(false);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [streamTrace, setStreamTrace] = useState<TraceStep[]>([]);
  const [matchListPage, setMatchListPage] = useState(1);

  useEffect(() => {
    fetchJobs()
      .then(setJobs)
      .catch(() => setJobs([]));
  }, []);

  /** 对话内上传简历后写入 sessionStorage；已挂载时靠 tick 同步匹配页表单 */
  useEffect(() => {
    if (workflowResumeSyncTick === 0) {
      return;
    }
    const text = readSessionState<string>(WORKFLOW_STORE_KEYS.matchManualResumeText, '');
    if (!text.trim()) {
      return;
    }
    setManualResumeText(text);
    setManualSummary(readSessionState(WORKFLOW_STORE_KEYS.matchManualSummary, ''));
    setManualProjects(readSessionState(WORKFLOW_STORE_KEYS.matchManualProjects, ''));
    setSelectedSkills(readSessionState<string[]>(WORKFLOW_STORE_KEYS.matchSelectedSkills, []));
    setInputMode(readSessionState<InputMode>(WORKFLOW_STORE_KEYS.matchInputMode, 'manual'));
    const tr = readSessionState<string>(WORKFLOW_STORE_KEYS.matchTargetRole, '');
    if (tr.trim()) {
      setTargetRole(normalizeTargetRole(tr));
    }
    setUploadPreview(null);
    setUploadedFileName(readSessionState(WORKFLOW_STORE_KEYS.startUploadedFileName, ''));
    setSelectedUploadFile(null);
    setResult(null);
    setError(null);
    setStreamTrace([]);
    setDurationMs(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workflowResumeSyncTick]);

  // 从 Chat 页面跳入并携带匹配结果时，直接展示
  useEffect(() => {
    if (fromChatState?.fromChat && fromChatState.matchResult) {
      setResult(fromChatState.matchResult);
      setStreamTrace(fromChatState.matchResult.trace ?? []);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromChatState?.matchResult]);

  // 从 Chat 重新跳入时，重置非持久化状态
  useEffect(() => {
    if (fromChatState?.reset) {
      setUploadPreview(null);
      setUploadedFileName(chatProfile.resumeUploaded ? (chatProfile.uploadFileName ?? '来自对话') : '');
      setSelectedUploadFile(null);
      setError(null);
      setStreamTrace([]);
      setDurationMs(null);
      setLoadingUpload(false);
      setLoadingMatch(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromChatState?.reset]);

  const roleOptions = useMemo(() => getRoleOptions(jobs), [jobs]);
  const skillOptions = useMemo(() => getSkillOptions(jobs, targetRole), [jobs, targetRole]);

  useEffect(() => {
    setMatchListPage(1);
  }, [result]);

  const pagedMatchItems = useMemo(
    () => sliceMatchPage(result?.matches ?? [], matchListPage, MATCH_LIST_PAGE_SIZE),
    [matchListPage, result?.matches],
  );

  async function handleUpload(file: File) {
    if (!targetRole) {
      setError('先选择目标岗位，再上传简历会更准确。');
      return;
    }
    const maxMb = 8;
    if (file.size > maxMb * 1024 * 1024) {
      setError(`文件超过 ${maxMb}MB，请压缩或换较小文件后再上传。`);
      return;
    }

    setError(null);
    setLoadingUpload(true);
    try {
      const response = await extractResumeUploadPreview(file, targetRole);
      setSelectedUploadFile(file);
      setUploadedFileName(file.name);
      setUploadPreview(response);
      setSelectedSkills(response.structuredResume.skills);
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : '暂时无法读取简历，请稍后重试。');
    } finally {
      setLoadingUpload(false);
    }
  }

  async function handleSubmit() {
    if (!targetRole) {
      setError('请选择目标岗位。');
      return;
    }
    if (inputMode === 'upload' && !selectedUploadFile) {
      setError('请先上传简历。');
      return;
    }
    if (inputMode === 'manual' && !manualSummary.trim() && !manualProjects.trim() && !manualResumeText.trim()) {
      setError('请至少填写一段个人介绍、项目经历或简历文本。');
      return;
    }

    setError(null);
    setResult(null);
    setStreamTrace([]);
    setLoadingMatch(true);
    const startedAt = performance.now();

    try {
      const response = await runMatchStream(
        {
          candidate:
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
                }),
          resumeText:
            inputMode === 'upload' && uploadPreview
              ? uploadPreview.extractedText
              : buildManualResumeText(manualSummary, manualProjects, manualResumeText),
          limit: MATCH_RESULT_LIMIT,
        },
        {
          onTraceStep: (step) => setStreamTrace((current) => upsertTraceStep(current, step)),
        },
      );
      setResult(response);
      setStreamTrace(response.trace);
      setDurationMs(performance.now() - startedAt);
    } catch (matchError) {
      setDurationMs(performance.now() - startedAt);
      setError(matchError instanceof Error ? matchError.message : '岗位匹配失败，请稍后重试。');
    } finally {
      setLoadingUpload(false);
      setLoadingMatch(false);
    }
  }

  return (
    <div className="grid gap-6 xl:grid-cols-[1.02fr_0.98fr]">
      <div className="grid gap-6">
        <Card>
          <CardHeader>
            <CardTitle>岗位匹配</CardTitle>
            <CardDescription>
              你可以上传简历，也可以手动填写经历内容。外部岗位搜索通常在约 10 秒内返回；条数不足时可换关键词重试。
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-6">
            <div className="grid gap-5 md:grid-cols-2">
              <div className="space-y-3">
                <Label htmlFor="match-role">目标岗位</Label>
                <SearchableSelect
                  id="match-role"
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
                id="match-upload"
                label="上传简历"
                fileName={uploadedFileName}
                loading={loadingUpload}
                helperText="① 提取文本 ② 快速结构化 ③ 生成技能标签（通常数秒内完成）"
                onFile={(file) => {
                  void handleUpload(file);
                }}
                onError={setError}
              />
            ) : (
              <div className="grid gap-5">
                <div className="space-y-3">
                  <Label htmlFor="match-summary">个人介绍</Label>
                  <Textarea
                    id="match-summary"
                    placeholder="简单介绍一下你的方向、做过的项目或最想突出的能力。"
                    value={manualSummary}
                    onChange={(event) => setManualSummary(event.target.value)}
                  />
                </div>
                <div className="space-y-3">
                  <Label htmlFor="match-projects">项目 / 经历亮点</Label>
                  <Textarea
                    id="match-projects"
                    placeholder="每行写一段项目经历或亮点，例如：做过课程系统后端接口设计。"
                    value={manualProjects}
                    onChange={(event) => setManualProjects(event.target.value)}
                  />
                </div>
                <div className="space-y-3">
                  <Label htmlFor="match-resume-text">补充简历文本</Label>
                  <Textarea
                    id="match-resume-text"
                    placeholder="如果你已经整理过一段简历文字，也可以直接贴到这里。"
                    value={manualResumeText}
                    onChange={(event) => setManualResumeText(event.target.value)}
                  />
                </div>
              </div>
            )}

            {error ? <div className="rounded-2xl bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div> : null}

            <SkillTagInput
              label="技能标签"
              hint={inputMode === 'upload' ? '可直接修改系统提取出的技能' : '手动填写时也可以直接添加技能标签'}
              value={selectedSkills}
              suggestions={skillOptions}
              onChange={setSelectedSkills}
            />

            {inputMode === 'upload' && uploadPreview ? (
              <div className="rounded-2xl border border-slate-200 bg-slate-50/90 p-5">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <p className="text-sm font-semibold text-slate-950">已识别到的简历重点</p>
                    <p className="mt-2 text-sm leading-6 text-slate-600">
                      已用本地规则提取技能标签，开始匹配后会直接进入岗位分析。
                    </p>
                  </div>
                  <Badge variant="success">准备完成</Badge>
                </div>

                {uploadPreview.warnings.length ? (
                  <div className="mt-4 rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">
                    {uploadPreview.warnings.join('；')}
                  </div>
                ) : null}
              </div>
            ) : inputMode === 'upload' ? (
              <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-5 text-sm leading-6 text-slate-500">
                上传简历后会先用本地规则提取技能标签，你也可以手动再调整。
              </div>
            ) : (
              <div className="rounded-2xl border border-slate-200 bg-slate-50/70 p-5 text-sm leading-6 text-slate-500">
                手动填写时，这里会作为预留确认区。写好个人介绍或项目经历后，就可以直接开始匹配。
              </div>
            )}

            <Button size="lg" onClick={handleSubmit} disabled={loadingUpload || loadingMatch}>
              {loadingMatch ? '正在匹配岗位…' : '开始匹配'}
              <ArrowRight className="size-4" />
            </Button>
          </CardContent>
        </Card>

        <TraceTimeline
          trace={streamTrace}
          isRunning={loadingMatch}
          durationMs={durationMs}
          emptyMessage={loadingMatch ? '正在等待服务端返回实时进度…' : '开始匹配后，这里会实时显示服务端处理进度。'}
        />
      </div>

      <Card className="ja-page-enter">
        <CardHeader>
          <CardTitle>匹配结果</CardTitle>
          <CardDescription>你可以先看更适合练习的岗位，再决定后续重点准备哪一类问题。</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          {result?.matches.length ? (
            <>
              <MatchListPageBar
                className="mb-1"
                page={matchListPage}
                totalItems={result.matches.length}
                pageSize={MATCH_LIST_PAGE_SIZE}
                onPageChange={setMatchListPage}
              />
              {pagedMatchItems.map((item) => (
                <article key={item.job.id} className="rounded-2xl border border-slate-200 bg-slate-50/85 p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2">
                        <BriefcaseBusiness className="size-4 text-slate-500" />
                        <p className="text-lg font-semibold text-slate-950">{item.job.title}</p>
                      </div>
                      <p className="mt-1 text-sm text-slate-500">{`${item.job.company} · ${item.job.city}`}</p>
                    </div>
                    <Badge variant="success">{`匹配分 ${item.score}`}</Badge>
                  </div>

                  <p className="mt-4 text-sm leading-6 text-slate-600">{item.summary}</p>

                  <div className="mt-4 flex flex-wrap gap-2">
                    {item.strengths.map((strength) => (
                      <Badge key={strength} variant="secondary">
                        {strength}
                      </Badge>
                    ))}
                  </div>

                  <div className="mt-4 rounded-2xl bg-white px-4 py-3 text-sm text-slate-600">
                    <p className="font-medium text-slate-900">接下来可以补强</p>
                    <p className="mt-2 leading-6">{item.gapAnalysis.join('；')}</p>
                  </div>

                  <MatchTreatmentDetailTrigger item={item} />
                </article>
              ))}
            </>
          ) : (
            <div className="flex min-h-[460px] items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-slate-50/70 p-8 text-center text-sm leading-6 text-slate-500">
              先上传简历并开始匹配，这里会展示更适合你的岗位方向和技能补强建议。
            </div>
          )}

          {result?.warnings.length ? (
            <div className="rounded-2xl bg-amber-50 px-4 py-3 text-sm text-amber-900">{result.warnings.join('；')}</div>
          ) : null}

          {fromChatState?.fromChat ? (
            <Button size="lg" variant="accent" onClick={() => navigate('/chat', { state: { fromChat: true } })}>
              <ArrowLeft className="size-4" />
              返回对话继续
            </Button>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
