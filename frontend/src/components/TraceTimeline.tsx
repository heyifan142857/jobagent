import { useEffect, useMemo, useState } from 'react';
import * as Collapsible from '@radix-ui/react-collapsible';
import { AlertTriangle, CheckCircle2, ChevronRight, ExternalLink, LoaderCircle, Sparkles } from 'lucide-react';

import { fetchRuntimeStatus } from '../lib/api';
import type { TraceStep } from '../lib/types';
import { cn, formatDuration } from '../lib/utils';
import { Badge } from './ui/badge';

export const STEP_LABELS: Record<string, string> = {
  'workflow.plan': '整理本次练习流程',
  'workflow.execute_match': '岗位匹配已完成',
  'workflow.execute_resume': '简历优化已完成',
  'workflow.execute_interview': '面试准备已完成',
  'react.parse_resume': '读取简历重点',
  'react.search_jobs': '筛选合适岗位',
  'react.get_job_detail': '补充岗位细节',
  'react.score_match': '分析匹配度',
  'react.finish': '输出岗位建议',
  'resume.parse': '提取简历信息',
  'resume.semantic_review': '语义校对与事实核实',
  'interview.parse_resume': '读取简历重点',
  'resume.generate': '生成简历版本',
  'interview.plan': '生成面试开场问题',
  'interview.evaluate_answer': '点评你的回答',
  'interview.next_question': '继续追问下一题',
  'reflexion.review': '输出本轮复盘',
  'agent.bootstrap': '理解需求',
  'agent.plan': '制定计划',
  'agent.intent_gate': '识别意图',
  'agent.router': '路由到专员',
  'agent.specialist.match': '岗位匹配专员',
  'agent.specialist.resume': '简历优化专员',
  'agent.specialist.chat': '对话助理',
  'agent.specialist.orchestrator': '全流程编排专员',
  'agent.handoff': '专员接力',
  'agent.working_memory': '工作记忆',
  'agent.history_retrieval': '回忆历史',
  'agent.react.bootstrap': '补全处理步骤',
  'agent.think': '确定下一步',
  'agent.observe': '分析结果',
  'agent.continue': '分析结果',
  'agent.plan_adjust': '调整策略',
  'agent.repair': '调整策略',
  'agent.interview_choice': '选择面试入口',
  'agent.answer': '生成回答',
  'agent.tool.match_jobs': '匹配合适岗位',
  'agent.tool.generate_resume': '优化简历内容',
  'agent.tool.start_interview': '准备模拟面试',
  'agent.tool.search_jobs': '检索岗位',
  'agent.tool.search_external_jobs': '检索外部岗位',
  'agent.tool.get_job_detail': '读取岗位详情',
  'agent.tool.fetch_job_jd': '读取岗位 JD',
  'agent.tool.apply_zizai_job': '提交岗位投递',
  'agent.tool.search_interview_experiences': '检索面经',
  'agent.tool.search_interview_questions': '检索面试题',
  'agent.tool.search_knowledge': '检索知识库',
  'agent.tool.read_portrait': '读取求职档案',
  'agent.tool.read_user_profile': '读取长期档案',
  'agent.tool.propose_profile_update': '更新档案建议',
  'agent.tool.commit_profile_update': '保存档案更新',
  'agent.tool.update_portrait': '更新求职档案',
  'agent.tool.list_artifacts': '查看上下文文件',
  'agent.tool.read_artifact': '读取上下文文件',
  'agent.tool.web_search': '联网搜索',
  'agent.tool.fetch_webpage': '抓取网页内容',
  'agent.skip.match_jobs': '跳过岗位匹配',
  'agent.skip.generate_resume': '跳过简历优化',
  'agent.skip.start_interview': '跳过模拟面试',
  'chat.detect_intent': '识别你的意图',
  'chat.match': '进行岗位匹配',
  'chat.resume': '进行简历优化',
  'chat.interview': '准备模拟面试',
  // ── Resume workflow steps ──
  'resume.jd_parse': '解析目标岗位 JD',
  'resume.external_jd': '检索外部岗位 JD',
  'resume.gap_analysis': '匹配度分析',
  'resume.base_render': '生成基础简历',
  'resume.targeted_render': '生成定制简历',
  'resume.rewrite': '内容优化重写',
  'resume.tone_check': '语气问题检测',
  'resume.fact_check': '事实真实性校验',
  'resume.typo_check': '字形与标点检查',
  'resume.user_input_gate': '检查补充信息',
  'resume.ats': 'ATS 关键词强化',
  'resume.finalize': '最终输出与校验',
  'resume.parse_upload': '解析上传简历',
  'resume.preview_upload': '预览上传简历',
  'resume.review_item_rewrite': '重写审阅条目',
  // ── Interview workflow steps ──
  'interview.bank_search': '检索面试题库',
  // ── Additional agent tool steps ──
  'agent.tool.get_current_date': '获取当前日期',
  'agent.tool.pick_interview_questions': '选取面试题目',
  'agent.tool.infer_job_family': '推断岗位类别',
  'agent.tool.parse_resume_text': '解析简历文本',
  'agent.tool.score_match': '匹配评分',
  // ── Profile update steps ──
  profile_update_committed: '档案更新已保存',
  profile_update_proposed: '档案更新建议',
  profile_read: '读取档案信息',
};

export const TOOL_LABELS: Record<string, string> = {
  search_jobs: '岗位检索',
  get_job_detail: '岗位详情',
  parse_resume_text: '简历提取',
  score_match: '匹配评分',
  match_jobs: '岗位匹配',
  generate_resume: '简历生成',
  start_interview: '面试启动',
  infer_job_family: '岗位分类',
  pick_interview_questions: '面试题选取',
  search_interview_experiences: '面经检索',
  search_interview_questions: '面试题检索',
  search_interview_knowledge: '面试知识库检索',
  search_knowledge: '知识库检索',
  web_search: '联网搜索',
  fetch_webpage: '网页抓取',
};

type PlannedStep = {
  step: string;
  summary: string;
};

type TimelineStatus = 'completed' | 'warning' | 'fallback' | 'running' | 'pending';

type TraceTimelineProps = {
  trace: TraceStep[];
  expectedSteps?: PlannedStep[];
  isRunning?: boolean;
  durationMs?: number | null;
  emptyMessage?: string;
};

function renderStatusIcon(status: TimelineStatus) {
  if (status === 'running') {
    return <LoaderCircle className="size-4 animate-spin text-slate-900" />;
  }
  if (status === 'warning' || status === 'fallback') {
    return <AlertTriangle className="size-4 text-amber-600" />;
  }
  if (status === 'completed') {
    return <CheckCircle2 className="size-4 text-emerald-600" />;
  }
  return <Sparkles className="size-4 text-slate-300" />;
}

function statusVariant(status: TimelineStatus): 'secondary' | 'accent' | 'success' | 'warning' {
  if (status === 'warning' || status === 'fallback') {
    return 'accent';
  }
  if (status === 'completed') {
    return 'success';
  }
  return 'secondary';
}

function statusLabel(status: TimelineStatus) {
  if (status === 'running') {
    return '处理中';
  }
  if (status === 'pending') {
    return '等待中';
  }
  if (status === 'fallback') {
    return '启发式';
  }
  if (status === 'warning') {
    return '有提醒';
  }
  return '已完成';
}

function metadataText(value: unknown) {
  return typeof value === 'string' ? value.trim() : '';
}

function metadataNumber(value: unknown) {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === 'string' && value.trim()) {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function metadataRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

export function TraceMetadata({
  metadata,
  compact = false,
}: {
  metadata?: Record<string, unknown>;
  compact?: boolean;
}) {
  if (!metadata) {
    return null;
  }

  const fileName = metadataText(metadata.fileName);
  const query = metadataText(metadata.query);
  const toolName = metadataText(metadata.toolName);
  const pageTitle = metadataText(metadata.title);
  const pageUrl = metadataText(metadata.url);
  const renderMethod = metadataText(metadata.renderMethod);
  const jsRenderError = metadataText(metadata.jsRenderError);
  const jsRenderSkipped = metadataText(metadata.jsRenderSkipped);
  const statusCode = metadataNumber(metadata.statusCode);
  const contentLength = metadataNumber(metadata.contentLength);
  const resultCount = metadataNumber(metadata.resultCount);
  const questionBank = metadataRecord(metadata.questionBank);
  const knowledge = metadataRecord(metadata.knowledge);
  const questionBankQuery = metadataText(questionBank?.query);
  const questionBankTopic = metadataText(questionBank?.topic);
  const questionBankCount = metadataNumber(questionBank?.hitCount);
  const sampleQuestions = (Array.isArray(questionBank?.sampleQuestions) ? questionBank.sampleQuestions : [])
    .map((item) => metadataText(item))
    .filter(Boolean)
    .slice(0, 5);
  const knowledgeQuery = metadataText(knowledge?.query);
  const knowledgeCount = metadataNumber(knowledge?.hitCount);
  const knowledgeCollections = (Array.isArray(knowledge?.collectionsSearched) ? knowledge.collectionsSearched : [])
    .map((item) => metadataText(item))
    .filter(Boolean)
    .slice(0, 8);
  const knowledgeHits = (Array.isArray(knowledge?.hits) ? knowledge.hits : [])
    .map((item) => {
      const record = metadataRecord(item);
      if (!record) {
        return null;
      }
      const title = metadataText(record.title);
      const section = metadataText(record.section);
      const collection = metadataText(record.collection);
      const url = metadataText(record.url);
      const snippet = metadataText(record.snippet);
      const score = metadataNumber(record.score);
      return { title, section, collection, url, snippet, score };
    })
    .filter(
      (
        item,
      ): item is {
        title: string;
        section: string;
        collection: string;
        url: string;
        snippet: string;
        score: number | null;
      } => Boolean(item && (item.title || item.snippet || item.url)),
    )
    .slice(0, 5);
  const rawResults = Array.isArray(metadata.results) ? metadata.results : [];
  const decisionSource = metadataText(metadata.decisionSource);
  const planStep = metadataRecord(metadata.currentPlanStep);
  const planObjective = metadataText(planStep?.objective);
  const planStepIndex = metadataNumber(planStep?.stepIndex);
  const score = metadataNumber(metadata.score);
  const covered =
    metadataText(metadata.covered) === 'true'
      ? '已覆盖'
      : metadataText(metadata.covered) === 'false'
        ? '需补充'
        : metadataText(metadata.covered);
  const coverage = metadataNumber(metadata.coverage);
  const results = rawResults
    .map((item) => {
      if (!item || typeof item !== 'object') {
        return null;
      }
      const record = item as Record<string, unknown>;
      const title = metadataText(record.title);
      const url = metadataText(record.url);
      if (!title && !url) {
        return null;
      }
      return { title: title || url, url };
    })
    .filter((item): item is { title: string; url: string } => Boolean(item));
  const renderMethodLabel =
    renderMethod === 'js_fallback' ? 'JS 渲染' : renderMethod === 'static' ? '静态抓取' : renderMethod;
  const hasPageMetadata =
    toolName === 'fetch_webpage' ||
    Boolean(pageTitle) ||
    Boolean(pageUrl) ||
    Boolean(renderMethod) ||
    statusCode !== null ||
    contentLength !== null ||
    Boolean(jsRenderError) ||
    Boolean(jsRenderSkipped);

  const hasInterviewRetrievalMetadata = Boolean(
    questionBank || knowledge || sampleQuestions.length || knowledgeHits.length,
  );

  if (
    !fileName &&
    !query &&
    resultCount === null &&
    results.length === 0 &&
    !hasPageMetadata &&
    !hasInterviewRetrievalMetadata &&
    !decisionSource &&
    !planObjective &&
    score === null &&
    !covered &&
    coverage === null
  ) {
    return null;
  }

  return (
    <div
      className={cn(
        'min-w-0 max-w-full space-y-2 overflow-hidden border border-slate-100 bg-slate-50 text-xs text-slate-600 [overflow-wrap:anywhere]',
        compact ? 'mt-0 rounded-xl px-2.5 py-2' : 'mt-3 rounded-2xl px-3 py-2',
      )}
    >
      {fileName ? (
        <p className="min-w-0">
          <span className="font-medium text-slate-800">文件：</span>
          {fileName}
        </p>
      ) : null}
      {query ? (
        <p className="min-w-0">
          <span className="font-medium text-slate-800">搜索：</span>
          {query}
        </p>
      ) : null}
      {resultCount !== null ? (
        <p className="min-w-0">
          <span className="font-medium text-slate-800">结果：</span>
          {resultCount > 0 ? `已找到 ${resultCount} 条结果` : '暂时没有找到有效结果'}
        </p>
      ) : null}
      {hasPageMetadata ? (
        <div className="min-w-0 space-y-1">
          {pageTitle ? (
            <p className="min-w-0">
              <span className="font-medium text-slate-800">页面：</span>
              {pageTitle}
            </p>
          ) : null}
          {pageUrl ? (
            <p className="min-w-0">
              <span className="font-medium text-slate-800">来源：</span>
              <a
                href={pageUrl}
                target="_blank"
                rel="noreferrer"
                className="break-all text-amber-700 underline decoration-amber-300 underline-offset-2 hover:text-amber-800"
              >
                {pageUrl}
              </a>
              <ExternalLink className="ml-1 inline size-3 align-[-1px] text-amber-700" />
            </p>
          ) : null}
          <div className="flex min-w-0 flex-wrap gap-x-3 gap-y-1">
            {statusCode !== null ? (
              <span>
                <span className="font-medium text-slate-800">状态：</span>
                HTTP {statusCode}
              </span>
            ) : null}
            {contentLength !== null ? (
              <span>
                <span className="font-medium text-slate-800">正文：</span>
                {contentLength} 字符
              </span>
            ) : null}
            {renderMethodLabel ? (
              <span>
                <span className="font-medium text-slate-800">方式：</span>
                {renderMethodLabel}
              </span>
            ) : null}
          </div>
          {jsRenderError ? (
            <p className="min-w-0 text-amber-800">
              <span className="font-medium">JS 渲染失败：</span>
              {jsRenderError}
            </p>
          ) : null}
          {jsRenderSkipped ? <p className="min-w-0 text-amber-800">{jsRenderSkipped}</p> : null}
        </div>
      ) : null}
      {results.length ? (
        <div className="space-y-1">
          {results.map((result, index) =>
            result.url ? (
              <a
                key={`${result.url}-${index}`}
                href={result.url}
                target="_blank"
                rel="noreferrer"
                className="flex min-w-0 items-center gap-1.5 text-slate-700 hover:text-amber-700"
              >
                <span className="truncate">{result.title}</span>
                <ExternalLink className="size-3 shrink-0" />
              </a>
            ) : (
              <p key={`${result.title}-${index}`} className="truncate text-slate-700">
                {result.title}
              </p>
            ),
          )}
        </div>
      ) : null}
      {questionBank || sampleQuestions.length ? (
        <div className="min-w-0 space-y-1">
          <p className="font-medium text-slate-800">面试题检索</p>
          <div className="flex min-w-0 flex-wrap gap-x-3 gap-y-1">
            {questionBankQuery ? (
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">查询：{questionBankQuery}</span>
            ) : null}
            {questionBankTopic ? (
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">主题：{questionBankTopic}</span>
            ) : null}
            {questionBankCount !== null ? <span>命中：{questionBankCount} 题</span> : null}
          </div>
          {sampleQuestions.length ? (
            <ul className="list-disc space-y-1 pl-4">
              {sampleQuestions.map((question, index) => (
                <li key={`${question}-${index}`} className="min-w-0 [overflow-wrap:anywhere]">
                  {question}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      {knowledge || knowledgeHits.length ? (
        <div className="min-w-0 space-y-1">
          <p className="font-medium text-slate-800">面试知识库检索</p>
          <div className="flex min-w-0 flex-wrap gap-x-3 gap-y-1">
            {knowledgeQuery ? (
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">查询：{knowledgeQuery}</span>
            ) : null}
            {knowledgeCount !== null ? <span>命中：{knowledgeCount} 条片段</span> : null}
            {knowledgeCollections.length ? (
              <span className="min-w-0 break-words [overflow-wrap:anywhere]">
                库：{knowledgeCollections.join('、')}
              </span>
            ) : null}
          </div>
          {knowledgeHits.length ? (
            <div className="min-w-0 space-y-1">
              {knowledgeHits.map((hit, index) => {
                const title = [
                  hit.collection ? `[${hit.collection}]` : '',
                  hit.title,
                  hit.section ? `/ ${hit.section}` : '',
                ]
                  .filter(Boolean)
                  .join(' ');
                return (
                  <div
                    key={`${hit.url || hit.title}-${index}`}
                    className="min-w-0 max-w-full overflow-hidden rounded-xl bg-white px-2 py-1 text-slate-700"
                  >
                    <p className="font-medium [overflow-wrap:anywhere]">
                      {title || hit.url || `片段 ${index + 1}`}
                      {hit.score !== null ? (
                        <span className="ml-2 font-normal text-slate-500">score {hit.score.toFixed(2)}</span>
                      ) : null}
                    </p>
                    {hit.snippet ? (
                      <p className="mt-0.5 text-slate-600 [overflow-wrap:anywhere]">{hit.snippet}</p>
                    ) : null}
                    {hit.url ? (
                      <a
                        href={hit.url}
                        target="_blank"
                        rel="noreferrer"
                        className="mt-0.5 inline-flex max-w-full min-w-0 items-center gap-1 text-amber-700 hover:text-amber-800"
                      >
                        <span className="truncate">{hit.url}</span>
                        <ExternalLink className="size-3 shrink-0" />
                      </a>
                    ) : null}
                  </div>
                );
              })}
            </div>
          ) : null}
          {decisionSource ? (
            <p className="min-w-0">
              <span className="font-medium text-slate-800">决策方式：</span>
              <span
                className={`ml-1 rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                  decisionSource === 'llm'
                    ? 'bg-blue-100 text-blue-700'
                    : decisionSource === 'fallback'
                      ? 'bg-amber-100 text-amber-700'
                      : 'bg-slate-100 text-slate-600'
                }`}
              >
                {decisionSource === 'llm' ? 'LLM' : decisionSource === 'fallback' ? '兜底' : '启发式'}
              </span>
            </p>
          ) : null}
          {planObjective ? (
            <p className="min-w-0">
              <span className="font-medium text-slate-800">考察目标：</span>
              {planObjective}
              {planStepIndex !== null ? <span className="text-slate-400">（第 {planStepIndex + 1} 步）</span> : null}
            </p>
          ) : null}
          {coverage !== null ? (
            <div className="flex items-center gap-2">
              <span className="font-medium text-slate-800">能力覆盖：</span>
              <div className="h-1.5 flex-1 rounded-full bg-slate-200">
                <div
                  className="h-full rounded-full bg-emerald-500 transition-[width] duration-500 ease-out"
                  style={{ width: `${Math.round(coverage * 100)}%` }}
                />
              </div>
              <span className="text-slate-500">{Math.round(coverage * 100)}%</span>
            </div>
          ) : null}
          {score !== null ? (
            <p className="min-w-0">
              <span className="font-medium text-slate-800">评分：</span>
              <span className={score >= 70 ? 'text-emerald-700' : 'text-amber-700'}>{score} 分</span>
              {covered ? <span className="ml-2 text-slate-500">· {covered}</span> : null}
            </p>
          ) : covered ? (
            <p className="min-w-0">
              <span className="font-medium text-slate-800">覆盖：</span>
              {covered}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function LlmMissingNotice({ className }: { className?: string }) {
  return (
    <div
      role="alert"
      className={cn(
        'flex gap-3 rounded-2xl border-2 border-amber-300 bg-amber-50 px-4 py-3 text-amber-950 shadow-sm shadow-amber-100',
        className,
      )}
    >
      <AlertTriangle className="mt-0.5 size-5 shrink-0 text-amber-700" />
      <div>
        <p className="text-sm font-semibold">未接入大模型 API，当前使用本地启发式模式。</p>
        <p className="mt-1 text-xs leading-5 text-amber-900">
          配置 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL 后，Timeline 会展示真实模型推理链路。
        </p>
      </div>
    </div>
  );
}

function ZizaiMissingNotice({ className }: { className?: string }) {
  return (
    <div
      role="alert"
      className={cn(
        'flex gap-3 rounded-2xl border-2 border-amber-300 bg-amber-50 px-4 py-3 text-amber-950 shadow-sm shadow-amber-100',
        className,
      )}
    >
      <AlertTriangle className="mt-0.5 size-5 shrink-0 text-amber-700" />
      <div>
        <p className="text-sm font-semibold">未配置自在招聘 API，当前使用本地岗位 mock。</p>
        <p className="mt-1 text-xs leading-5 text-amber-900">
          在 agent-service/.env 配置 ZAI_API_KEY 后，岗位匹配会优先检索真实自在招聘岗位。
        </p>
      </div>
    </div>
  );
}

export function TraceTimeline({
  trace,
  expectedSteps = [],
  isRunning = false,
  durationMs,
  emptyMessage = '这里还没有过程记录。',
}: TraceTimelineProps) {
  const [open, setOpen] = useState(isRunning);
  const [animatedIndex, setAnimatedIndex] = useState(0);
  const [llmConfigured, setLlmConfigured] = useState<boolean | null>(null);
  const [zizaiMissing, setZizaiMissing] = useState(false);

  useEffect(() => {
    let active = true;

    fetchRuntimeStatus()
      .then((status) => {
        if (active) {
          setLlmConfigured(status.llmConfigured);
          setZizaiMissing(status.zizaiMissing);
        }
      })
      .catch(() => {
        if (active) {
          setLlmConfigured(null);
          setZizaiMissing(false);
        }
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const timeoutId = window.setTimeout(() => {
      if (isRunning) {
        setOpen(true);
        setAnimatedIndex(0);
        return;
      }
      if (trace.length) {
        setOpen(false);
      }
    }, 0);

    return () => window.clearTimeout(timeoutId);
  }, [isRunning, trace.length]);

  useEffect(() => {
    if (!isRunning || expectedSteps.length <= 1) {
      return undefined;
    }

    const intervalId = window.setInterval(() => {
      setAnimatedIndex((current) => {
        const nextIndex = current + 1;
        return nextIndex >= expectedSteps.length ? current : nextIndex;
      });
    }, 1300);

    return () => window.clearInterval(intervalId);
  }, [expectedSteps.length, isRunning]);

  const items = useMemo<
    Array<
      (TraceStep & { displayStatus: TimelineStatus }) | (Omit<TraceStep, 'status'> & { displayStatus: TimelineStatus })
    >
  >(() => {
    if (trace.length) {
      return trace.map((item) => ({
        ...item,
        displayStatus: item.status,
      }));
    }

    if (!expectedSteps.length) {
      return [];
    }

    return expectedSteps.map((item, index) => ({
      step: item.step,
      summary: item.summary,
      toolCalls: [],
      warnings: [],
      displayStatus: index < animatedIndex ? 'completed' : index === animatedIndex ? 'running' : 'pending',
    }));
  }, [animatedIndex, expectedSteps, trace]);

  const showLlmMissingNotice = llmConfigured === false;
  const showZizaiMissingNotice = zizaiMissing;
  const showRuntimeNotice = showLlmMissingNotice || showZizaiMissingNotice;

  if (!items.length) {
    if (!showRuntimeNotice) {
      return <p className="text-sm text-slate-500">{emptyMessage}</p>;
    }

    return (
      <div className="rounded-2xl border border-amber-200 bg-amber-50/40 p-4">
        <div className="mb-3 space-y-3">
          {showLlmMissingNotice ? <LlmMissingNotice /> : null}
          {showZizaiMissingNotice ? <ZizaiMissingNotice /> : null}
        </div>
        <p className="text-sm text-slate-500">{emptyMessage}</p>
      </div>
    );
  }

  const workedLabel = isRunning ? '正在处理中…' : `处理耗时 ${formatDuration(durationMs)}`;

  return (
    <Collapsible.Root
      open={open}
      onOpenChange={setOpen}
      className={cn(
        'min-w-0 max-w-full overflow-hidden rounded-2xl border bg-slate-50/80 transition-colors duration-300',
        isRunning ? 'border-brand-200 shadow-sm shadow-brand-100/60' : 'border-slate-200/80',
      )}
    >
      <Collapsible.Trigger className="flex w-full min-w-0 items-center justify-between gap-3 px-5 py-4 text-left transition-colors duration-200 hover:bg-white/70">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <p className={cn('text-sm font-semibold text-slate-900', isRunning && 'agent-shimmer-text')}>
              {workedLabel}
            </p>
            {showLlmMissingNotice ? (
              <Badge variant="accent" className="border border-amber-300 bg-amber-200 text-amber-950">
                大模型 API 未接入
              </Badge>
            ) : null}
            {showZizaiMissingNotice ? (
              <Badge variant="accent" className="border border-amber-300 bg-amber-200 text-amber-950">
                自在招聘 API 未配置
              </Badge>
            ) : null}
          </div>
          <p className="text-xs text-slate-500">{isRunning ? '每一步都会自动展开显示' : '点击可以查看本次处理过程'}</p>
        </div>
        <ChevronRight
          className={cn('size-4 shrink-0 text-slate-500 transition-transform duration-300', open && 'rotate-90')}
        />
      </Collapsible.Trigger>

      {showRuntimeNotice ? (
        <div className="space-y-3 px-5 pb-4">
          {showLlmMissingNotice ? <LlmMissingNotice /> : null}
          {showZizaiMissingNotice ? <ZizaiMissingNotice /> : null}
        </div>
      ) : null}

      <Collapsible.Content className="collapsible-content min-w-0 border-t border-slate-200/80">
        <div className="min-w-0 space-y-4 px-5 py-5">
          {items.map((item, index) => (
            <div
              key={`${item.step}-${index}`}
              className="ja-step-item relative min-w-0 pl-10"
              style={{ animationDelay: `${Math.min(index, 10) * 35}ms` }}
            >
              {index < items.length - 1 ? (
                <span className="absolute left-[11px] top-6 h-[calc(100%+12px)] w-px bg-slate-200" aria-hidden="true" />
              ) : null}

              <span className="absolute left-0 top-1 flex size-6 items-center justify-center rounded-full border border-slate-200 bg-white shadow-sm shadow-slate-200/60">
                {renderStatusIcon(item.displayStatus)}
              </span>

              <div
                className={cn(
                  'min-w-0 max-w-full overflow-hidden rounded-xl border bg-white/85 p-4 shadow-sm shadow-slate-100/80 transition-all duration-300',
                  item.displayStatus === 'running'
                    ? 'border-brand-200 ring-2 ring-brand-500/5'
                    : 'border-slate-200/80 hover:border-slate-300/80',
                )}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 space-y-1">
                    <p className="text-sm font-semibold text-slate-900 [overflow-wrap:anywhere]">
                      {STEP_LABELS[item.step] ?? item.step}
                    </p>
                    <p className="text-sm leading-6 text-slate-600 [overflow-wrap:anywhere]">{item.summary}</p>
                  </div>
                  <Badge variant={statusVariant(item.displayStatus)}>{statusLabel(item.displayStatus)}</Badge>
                </div>

                {item.toolCalls.length ? (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {item.toolCalls.map((tool) => (
                      <Badge key={tool} variant="secondary">
                        {TOOL_LABELS[tool] ?? tool}
                      </Badge>
                    ))}
                  </div>
                ) : null}

                <TraceMetadata metadata={item.metadata} />

                {item.warnings.length ? (
                  <div className="mt-3 min-w-0 rounded-2xl bg-amber-50 px-3 py-2 text-sm text-amber-900 [overflow-wrap:anywhere]">
                    {item.warnings.join('；')}
                  </div>
                ) : null}
              </div>
            </div>
          ))}
        </div>
      </Collapsible.Content>
    </Collapsible.Root>
  );
}
