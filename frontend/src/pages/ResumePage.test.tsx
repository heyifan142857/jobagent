import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { ResumeLivePreview } from '../components/ResumeLivePreview';
import { ResumePage } from './ResumePage';
import { clearSessionFiles } from '../lib/fileSession';
import { chooseSearchableOption, renderWithRouter, requestUrl, requestBody } from '../test-utils';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

vi.stubGlobal('fetch', fetchMock);
vi.stubGlobal('print', vi.fn());

const jobsPayload = [
  {
    id: 'job-3',
    title: 'AI 应用开发工程师',
    company: '智序科技',
    city: '杭州',
    jobType: 'AI',
    skills: ['Python', 'FastAPI', 'LangChain'],
    educationRequirement: '本科及以上',
    description: '负责 AI 应用开发',
    tags: ['大模型'],
  },
];

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(payload), { status }));
}

function ndjsonResponse(events: unknown[], status = 200) {
  const encoder = new TextEncoder();
  return Promise.resolve(
    new Response(
      new ReadableStream({
        start(controller) {
          events.forEach((event) => controller.enqueue(encoder.encode(`${JSON.stringify(event)}\n`)));
          controller.close();
        },
      }),
      {
        status,
        headers: { 'Content-Type': 'application/x-ndjson' },
      },
    ),
  );
}

describe('ResumePage', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    sessionStorage.clear();
    clearSessionFiles();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('uploads resume and generates optimized resume', async () => {
    let uploadCalls = 0;
    const generatePayloads: Array<{
      resumeAssetId?: number;
      phase?: string;
      reviewDecisions?: Array<{ itemId: string; decision: string }>;
    }> = [];

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/parse-upload')) {
        uploadCalls += 1;
        return jsonResponse({
          assetId: 3,
          extractedText: '我用 Python 和 FastAPI 做过面试助手原型。',
          structuredResume: {
            headline: 'AI 应用方向学生',
            summary: '做过校园问答机器人和面试助手原型。',
            skills: ['Python', 'FastAPI'],
            education: ['软件工程本科在读'],
            projects: ['面试助手原型'],
            experience: ['负责接口实现和工具调用'],
            internships: ['智序科技 AI 应用开发实习'],
          },
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/resumes/generate/stream')) {
        const payload = requestBody<{
          resumeAssetId?: number;
          phase?: string;
          reviewDecisions?: Array<{ itemId: string; decision: string }>;
        }>(init);
        generatePayloads.push(payload);
        if (payload.phase === 'finalize') {
          return ndjsonResponse([
            {
              event: 'trace',
              traceStep: {
                step: 'resume.finalize',
                status: 'completed',
                summary: '完成最终输出与真实性/结构校验。',
                toolCalls: [],
                warnings: [],
              },
            },
            {
              event: 'result',
              result: {
                candidateId: 1,
                baseResumeAssetId: 11,
                targetedResumeAssetId: 12,
                optimizedResumeAssetId: 13,
                status: 'completed',
                reviewSessionId: 'test-session-id',
                structuredResume: {
                  headline: 'AI 应用方向学生',
                  summary: '摘要',
                  skills: ['Python'],
                  education: ['软件工程本科在读'],
                  projects: ['面试助手原型'],
                  experience: ['负责接口实现和工具调用'],
                  internships: ['智序科技 AI 应用开发实习'],
                },
                baseResume: { title: '基础版简历', markdown: '# 基础版简历\n\n## 项目\n\n- 负责接口实现和工具调用' },
                targetedResume: { title: '定制版简历', markdown: 'targeted markdown' },
                optimizedResume: {
                  title: '最终优化版简历',
                  markdown: '# 最终优化版简历\n\n## 项目\n\n- 设计并实现接口与工具调用模块。',
                },
                gapAnalysis: { matched: ['Python'], missing: ['LangChain'], weakExpressions: [], score: 78 },
                modifications: [
                  {
                    original: '负责接口实现和工具调用',
                    optimized: '设计并实现接口与工具调用模块。',
                    reason: '强化动作表达',
                  },
                ],
                reviewItems: [
                  {
                    id: 'review-1',
                    section: 'project',
                    originalSentence: '负责接口实现和工具调用',
                    suggestedSentence: '设计并实现接口与工具调用模块。',
                    reason: '强化动作表达',
                    status: 'accepted',
                    evidence: ['负责接口实现和工具调用'],
                    riskLevel: 'low',
                    index: 0,
                    currentIndex: 0,
                    totalCount: 1,
                    decision: 'accept',
                  },
                ],
                factChecks: [],
                typoChecks: [],
                scoreBreakdown: null,
                needsUserInput: [],
                atsKeywords: ['Python', 'LangChain'],
                qualityChecks: ['完成最终格式校验'],
                suggestions: ['补充量化结果'],
                trace: [
                  {
                    step: 'resume.finalize',
                    status: 'completed',
                    summary: '完成最终输出与真实性/结构校验。',
                    toolCalls: [],
                    warnings: [],
                  },
                ],
                warnings: [],
              },
            },
          ]);
        }
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'resume.parse',
              status: 'running',
              summary: '正在读取并整理简历内容。',
              toolCalls: ['parse_resume_text'],
              warnings: [],
            },
          },
          {
            event: 'result',
            result: {
              candidateId: 1,
              baseResumeAssetId: 11,
              targetedResumeAssetId: 12,
              optimizedResumeAssetId: null,
              status: 'needs_review',
              reviewSessionId: 'test-session-id',
              structuredResume: {
                headline: 'AI 应用方向学生',
                summary: '摘要',
                skills: ['Python'],
                education: ['软件工程本科在读'],
                projects: ['面试助手原型'],
                experience: ['负责接口实现和工具调用'],
                internships: ['智序科技 AI 应用开发实习'],
              },
              baseResume: { title: '基础版简历', markdown: '# 基础版简历\n\n## 项目\n\n- 负责接口实现和工具调用' },
              targetedResume: { title: '定制版简历', markdown: 'targeted markdown' },
              optimizedResume: null,
              gapAnalysis: {
                matched: ['Python'],
                missing: ['LangChain'],
                weakExpressions: ['负责接口实现和工具调用'],
                score: 72,
              },
              modifications: [
                {
                  original: '负责接口实现和工具调用',
                  optimized: '设计并实现接口与工具调用模块。',
                  reason: '强化动作表达',
                },
              ],
              reviewItems: [
                {
                  id: 'review-1',
                  section: 'project',
                  originalSentence: '负责接口实现和工具调用',
                  suggestedSentence: '设计并实现接口与工具调用模块。',
                  reason: '强化动作表达',
                  status: 'pending_review',
                  evidence: ['负责接口实现和工具调用'],
                  riskLevel: 'low',
                  index: 0,
                  currentIndex: 0,
                  totalCount: 1,
                },
              ],
              factChecks: [],
              typoChecks: [
                {
                  original: 'Mysql',
                  suggested: 'MySQL',
                  typoType: 'technical_name',
                  autoFixed: true,
                  needsConfirmation: false,
                  message: '技术名拼写已自动修正。',
                },
              ],
              scoreBreakdown: {
                skillDetails: [
                  {
                    skill: 'Python',
                    status: 'matched',
                    evidenceSentences: ['我用 Python 和 FastAPI 做过面试助手原型。'],
                    matchMethod: 'exact_skill',
                    reason: '技能关键词命中',
                  },
                ],
                scoreBreakdown: { skillCoverage: 80, projectRelevance: 15 },
              },
              needsUserInput: [],
              atsKeywords: ['Python', 'LangChain'],
              qualityChecks: [],
              suggestions: [],
              trace: [
                {
                  step: 'resume.parse',
                  status: 'completed',
                  summary: '解析原始简历内容，抽取技能、教育与项目结构。',
                  toolCalls: ['parse_resume_text'],
                  warnings: [],
                },
              ],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ResumePage />);

    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    const notes = screen.getByLabelText('简历内容或补充说明');
    await userEvent.type(notes, '新增项目成果');
    await userEvent.upload(
      screen.getByLabelText('上传简历'),
      new File(['resume'], 'resume.md', { type: 'text/markdown' }),
    );
    expect(uploadCalls).toBe(0);
    expect(screen.queryByLabelText('标题')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('项目经历与亮点')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('实习经历')).not.toBeInTheDocument();
    expect(screen.queryByText(/上传模式下不会展示标题/)).not.toBeInTheDocument();
    expect(screen.queryByText(/上传后先暂存文件/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await waitFor(() => expect(screen.getByText('待审阅')).toBeInTheDocument());
    const submitted = fetchMock.mock.calls.find(([input]) =>
      requestUrl(input).includes('/api/resumes/generate/stream'),
    );
    expect(requestBody<{ resumeText: string }>(submitted?.[1]).resumeText).toBe(
      '我用 Python 和 FastAPI 做过面试助手原型。\n\n【用户补充】\n新增项目成果',
    );
    expect(notes).toHaveValue('新增项目成果');

    expect(uploadCalls).toBe(1);
    expect(generatePayloads[0].resumeAssetId).toBe(3);
    expect(generatePayloads[0].phase).toBe('draft');
    // Draft phase: tabs are hidden, inline review preview is shown instead
    expect(screen.queryByRole('button', { name: '基础版' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '定制版' })).not.toBeInTheDocument();
    // Inline review shows base resume title and "待审阅" badge
    // "基础版简历" appears twice: in the draft header title and as an h1 from markdown rendering
    expect(screen.getAllByText('基础版简历').length).toBeGreaterThan(0);
    expect(screen.getByText('待审阅')).toBeInTheDocument();
    // Match analysis still visible in draft mode
    expect(screen.getByText('匹配度 72%')).toBeInTheDocument();
    expect(screen.getByText('技能命中明细')).toBeInTheDocument();
    // Inline review tag shows suggested sentence
    expect(screen.getAllByText(/设计并实现接口与工具调用模块/).length).toBeGreaterThan(0);
    // Accept/reject buttons inside inline review tag
    expect(screen.getByRole('button', { name: /同意/ })).toBeInTheDocument();
    // Pending count badge
    expect(screen.getByText('1 条待审')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /同意/ }));

    await waitFor(() => expect(generatePayloads).toHaveLength(2));
    expect(generatePayloads[1].phase).toBe('finalize');
    expect(generatePayloads[1].reviewDecisions).toEqual([{ itemId: 'review-1', decision: 'accept' }]);
    // "最终优化版简历" appears in the title and as an h1 from markdown rendering
    await waitFor(() => expect(screen.getAllByText('最终优化版简历').length).toBeGreaterThan(0));
    expect(screen.getByRole('button', { name: '优化版' })).toBeInTheDocument();
  });

  it('generates optimized resume from text alone', async () => {
    let generateResumeText = '';

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/generate/stream')) {
        const payload = requestBody<{ resumeText?: string }>(init);
        generateResumeText = payload.resumeText ?? '';
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              candidateId: 1,
              baseResumeAssetId: 11,
              targetedResumeAssetId: 12,
              structuredResume: {
                headline: 'AI 应用方向学生',
                summary: '做过校园问答机器人。',
                skills: ['Python'],
                education: [],
                projects: ['面试助手原型'],
                experience: [],
                internships: ['智序科技 AI 应用开发实习'],
              },
              baseResume: { title: '优化后简历', markdown: 'optimized markdown' },
              targetedResume: { title: '优化后简历', markdown: 'optimized markdown' },
              optimizedResume: { title: '优化后简历', markdown: 'optimized markdown' },
              gapAnalysis: { matched: ['Python'], missing: [], weakExpressions: [], score: 80 },
              modifications: [],
              atsKeywords: ['Python'],
              qualityChecks: [],
              suggestions: ['补充量化结果'],
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ResumePage />);

    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'AI 应用方向学生');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), '做过校园问答机器人。');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), '面试助手原型');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), '智序科技 AI 应用开发实习');

    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await waitFor(() => expect(screen.getByText('优化后简历')).toBeInTheDocument());
    expect(generateResumeText).toContain('面试助手原型');
    expect(generateResumeText).toContain('智序科技');
    expect(generateResumeText).toContain('实习');
  });

  it('keeps notes when removing a selected file', async () => {
    renderWithRouter(<ResumePage />);
    const notes = screen.getByLabelText('简历内容或补充说明');
    await userEvent.upload(
      screen.getByLabelText('上传简历'),
      new File(['resume'], 'draft.md', { type: 'text/markdown' }),
    );
    expect(notes).toHaveValue('');
    await userEvent.type(notes, '独立完成接口设计');
    await userEvent.click(screen.getByRole('button', { name: '移除简历' }));
    expect(screen.queryByText('draft.md')).not.toBeInTheDocument();
    expect(notes).toHaveValue('独立完成接口设计');
  });

  it('keeps uploaded file after remounting the page', async () => {
    let uploadCalls = 0;

    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/parse-upload')) {
        uploadCalls += 1;
        return jsonResponse({
          assetId: 3,
          extractedText: '我用 Python 和 FastAPI 做过面试助手原型。',
          structuredResume: {
            headline: 'AI 应用方向学生',
            summary: '做过校园问答机器人和面试助手原型。',
            skills: ['Python', 'FastAPI'],
            education: ['软件工程本科在读'],
            projects: ['面试助手原型'],
            experience: ['负责接口实现和工具调用'],
            internships: ['智序科技 AI 应用开发实习'],
          },
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/resumes/generate/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              candidateId: 1,
              baseResumeAssetId: 11,
              targetedResumeAssetId: 12,
              structuredResume: {
                headline: 'AI 应用方向学生',
                summary: '摘要',
                skills: ['Python'],
                education: ['软件工程本科在读'],
                projects: ['面试助手原型'],
                experience: ['负责接口实现和工具调用'],
                internships: ['智序科技 AI 应用开发实习'],
              },
              baseResume: { title: '优化后简历', markdown: 'optimized markdown' },
              targetedResume: { title: '优化后简历', markdown: 'optimized markdown' },
              optimizedResume: { title: '优化后简历', markdown: 'optimized markdown' },
              suggestions: [],
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    const firstRender = renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.upload(
      screen.getByLabelText('上传简历'),
      new File(['resume'], 'resume.md', { type: 'text/markdown' }),
    );
    expect(screen.getByText('resume.md')).toBeInTheDocument();

    firstRender.unmount();
    renderWithRouter(<ResumePage />);

    await waitFor(() => expect(screen.getByText('resume.md')).toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await waitFor(() => expect(screen.getByText('优化后简历')).toBeInTheDocument());
    expect(uploadCalls).toBe(1);
  });

  it('renders markdown semantically in draft preview mode', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/generate/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              candidateId: 1,
              baseResumeAssetId: 11,
              targetedResumeAssetId: 12,
              optimizedResumeAssetId: null,
              status: 'needs_review',
              reviewSessionId: 'test-markdown-session',
              structuredResume: {
                headline: 'AI 应用方向学生',
                summary: '摘要',
                skills: ['Python'],
                education: [],
                projects: [],
                experience: [],
                internships: [],
              },
              baseResume: {
                title: 'Markdown 测试简历',
                markdown:
                  '# Markdown 测试简历\n\n## 技能\n\n- **Python** - 熟练使用 FastAPI\n- **React** - 前端开发\n\n## 项目\n\n- 面试助手原型',
              },
              targetedResume: { title: '定制版', markdown: 'targeted' },
              optimizedResume: null,
              gapAnalysis: { matched: ['Python'], missing: [], weakExpressions: [], score: 70 },
              modifications: [],
              reviewItems: [
                {
                  id: 'review-a',
                  section: 'project',
                  originalSentence: '面试助手原型',
                  suggestedSentence: '**MyBatis**：熟悉 MyBatis 框架，能结合 Spring Boot 进行数据持久化。',
                  reason: '补充量化结果',
                  status: 'pending_review',
                  evidence: ['面试助手原型'],
                  riskLevel: 'low',
                  index: 0,
                  currentIndex: 0,
                  totalCount: 1,
                },
              ],
              factChecks: [],
              typoChecks: [],
              scoreBreakdown: null,
              needsUserInput: [],
              atsKeywords: [],
              qualityChecks: [],
              suggestions: [],
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ResumePage />);

    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'AI 应用方向学生');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await waitFor(() => expect(screen.getByText('待审阅')).toBeInTheDocument());

    // Markdown heading is rendered as <h2>
    const skillHeading = screen.getByRole('heading', { name: '技能' });
    expect(skillHeading).toBeInTheDocument();

    // Bold text contains Python (rendered as <strong> inside markdown)
    // Note: "Python" may also appear in skill tags / gap analysis
    expect(screen.getAllByText('Python').length).toBeGreaterThan(0);

    // Review tag renders Markdown instead of showing raw ** markers
    expect(screen.getByText('MyBatis')).toBeInTheDocument();
    expect(screen.queryByText(/\*\*MyBatis\*\*/)).not.toBeInTheDocument();
  });

  it('counts only current review item decisions in draft progress', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes?')) {
        return jsonResponse([]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ResumePage />, {
      routerProps: {
        initialEntries: [
          {
            pathname: '/',
            state: {
              fromChat: true,
              resumeReviewDecisions: {
                old_a: 'accept',
                old_b: 'reject',
                'review-c': 'accept',
              },
              resumeSupplementTexts: {},
              resumeResult: {
                candidateId: 1,
                baseResumeAssetId: 11,
                targetedResumeAssetId: 12,
                optimizedResumeAssetId: null,
                status: 'needs_review',
                reviewSessionId: 'test-progress-session',
                structuredResume: {
                  headline: 'AI 应用方向学生',
                  summary: '摘要',
                  skills: ['Python'],
                  education: [],
                  projects: [],
                  experience: [],
                  internships: [],
                },
                baseResume: { title: '简历', markdown: '# 简历\n\n## 项目\n\n- 第一项\n- 第二项' },
                targetedResume: { title: '定制版', markdown: 'targeted' },
                reviewPreviewResume: { title: '审阅版', markdown: '# 简历\n\n## 项目\n\n- 第一项\n- 第二项' },
                optimizedResume: null,
                gapAnalysis: { matched: ['Python'], missing: [], weakExpressions: [], score: 70 },
                modifications: [],
                reviewItems: [
                  {
                    id: 'review-c',
                    section: 'project',
                    originalSentence: '第一项',
                    suggestedSentence: '优化第一项。',
                    reason: '强化动作表达',
                    status: 'pending_review',
                    evidence: [],
                    riskLevel: 'medium',
                    index: 0,
                    currentIndex: 0,
                    totalCount: 2,
                  },
                  {
                    id: 'review-d',
                    section: 'project',
                    originalSentence: '第二项',
                    suggestedSentence: '优化第二项。',
                    reason: '强化动作表达',
                    status: 'pending_review',
                    evidence: [],
                    riskLevel: 'medium',
                    index: 1,
                    currentIndex: 1,
                    totalCount: 2,
                  },
                ],
                factChecks: [],
                typoChecks: [],
                scoreBreakdown: null,
                needsUserInput: [],
                atsKeywords: [],
                qualityChecks: [],
                suggestions: [],
                trace: [],
                warnings: [],
              },
            },
          },
        ],
      },
    });

    await waitFor(() => expect(screen.getByText('1/2 已处理')).toBeInTheDocument());
    expect(screen.getByText('1 条待审')).toBeInTheDocument();
  });

  it('keeps the restored chat resume result constrained to the historical right column width', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes?')) {
        return jsonResponse([]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ResumePage />, {
      routerProps: {
        initialEntries: [
          {
            pathname: '/',
            state: {
              fromChat: true,
              resumeResult: {
                candidateId: 1,
                baseResumeAssetId: 11,
                targetedResumeAssetId: 12,
                optimizedResumeAssetId: 13,
                status: 'completed',
                reviewSessionId: 'test-completed-session',
                structuredResume: {
                  headline: 'AI 应用方向学生',
                  summary: '摘要',
                  skills: ['Python'],
                  education: [],
                  projects: [],
                  experience: [],
                  internships: [],
                },
                baseResume: { title: '基础版', markdown: 'base' },
                targetedResume: { title: '定制版', markdown: 'targeted' },
                optimizedResume: {
                  title: '很长很长的最终优化版简历标题用于验证结果栏不会被聊天跳转后的终稿撑开',
                  markdown: '# 终稿\n\n- ' + '非常长的项目描述'.repeat(20),
                },
                gapAnalysis: {
                  matched: ['Python'.repeat(30)],
                  missing: ['LangChain'.repeat(30)],
                  weakExpressions: ['负责项目开发'.repeat(30)],
                  score: 88,
                },
                modifications: [
                  {
                    original: '原句'.repeat(40),
                    optimized: '优化后句子'.repeat(40),
                    reason: '原因'.repeat(40),
                  },
                ],
                reviewItems: [
                  {
                    id: 'review-long',
                    section: 'project',
                    originalSentence: '原始审阅句子'.repeat(30),
                    suggestedSentence: '建议审阅句子'.repeat(30),
                    reason: '审阅原因'.repeat(30),
                    status: 'accepted',
                    evidence: [],
                    riskLevel: 'low',
                    index: 0,
                    decision: 'accept',
                  },
                ],
                factChecks: [],
                typoChecks: [
                  {
                    original: 'Mysql',
                    suggested: 'MySQL',
                    typoType: 'technical_name',
                    autoFixed: true,
                    needsConfirmation: false,
                    message: '自动修复提示'.repeat(30),
                  },
                ],
                scoreBreakdown: {
                  skillDetails: [
                    {
                      skill: 'Python'.repeat(30),
                      status: 'matched',
                      evidenceSentences: ['证据句子'.repeat(30)],
                      matchMethod: 'exact_skill',
                      reason: '技能命中原因'.repeat(30),
                    },
                  ],
                  scoreBreakdown: { skillCoverage: 80 },
                },
                needsUserInput: [],
                atsKeywords: ['关键词'.repeat(40)],
                qualityChecks: ['质量检查'.repeat(40)],
                suggestions: ['进一步建议'.repeat(40)],
                trace: [],
                warnings: ['警告'.repeat(40)],
              },
            },
          },
        ],
      },
    });

    await waitFor(() => expect(screen.getByRole('heading', { name: '生成结果' })).toBeInTheDocument());
    await waitFor(() => expect(screen.getByText(/很长很长的最终优化版简历标题/)).toBeInTheDocument());

    const resultTitle = screen.getByRole('heading', { name: '生成结果' });
    const resultHeader = resultTitle.parentElement;
    const resultCard = resultHeader?.parentElement;
    const resultContent = resultHeader?.nextElementSibling;
    const pageGrid = resultCard?.parentElement;
    const leftColumn = pageGrid?.firstElementChild;

    expect(pageGrid).toHaveClass('xl:grid-cols-[minmax(0,1.08fr)_minmax(0,0.92fr)]');
    expect(pageGrid).toHaveClass('min-w-0');
    expect(leftColumn).toHaveClass('min-w-0');
    expect(resultCard).toHaveClass('min-w-0');
    expect(resultCard).toHaveClass('self-start');
    expect(resultContent).toHaveClass('min-w-0');

    expect(screen.getByText('匹配分析').closest('article')).toHaveClass('min-w-0');
    expect(screen.getByText('已匹配').parentElement?.parentElement).toHaveClass(
      'md:grid-cols-[repeat(3,minmax(0,1fr))]',
    );
    expect(screen.getByText('审阅决策汇总（1 条）').closest('article')).toHaveClass('min-w-0');
    expect(screen.getByText('修改内容').closest('article')).toHaveClass('min-w-0');
    expect(screen.getByText('最终校验').closest('article')).toHaveClass('min-w-0');
    expect(screen.getByText('AI 进一步建议').closest('article')).toHaveClass('min-w-0');
    expect(screen.getByText('ATS 关键词').closest('article')).toHaveClass('min-w-0');
    expect(screen.getByText(/警告/)).toHaveClass('min-w-0');
  });

  it('renders live resume preview with internal width constraints', () => {
    renderWithRouter(
      <ResumeLivePreview
        isRunning={true}
        snapshot={{
          phase: 'finalized',
          title: '实时预览标题'.repeat(30),
          markdown: '# 实时预览\n\n| ' + '很长的表头'.repeat(20) + ' |\n| --- |\n| ' + '很长的单元格'.repeat(40) + ' |',
          modificationCount: 2,
          typoFixCount: 1,
        }}
      />,
    );

    const previewTitle = screen.getByText(/实时预览标题/);
    const previewRoot = previewTitle.parentElement?.parentElement?.parentElement;
    const markdown = screen.getByRole('heading', { name: '实时预览' }).parentElement;

    expect(previewRoot).toHaveClass('min-w-0');
    expect(markdown).toHaveClass('min-w-0');
  });

  it('supplement rewrite calls API and updates the suggested sentence', async () => {
    let rewritePayload: { reviewSessionId?: string; itemId?: string; supplementText?: string } | null = null;

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/review-item/rewrite')) {
        const body = requestBody<{ reviewSessionId?: string; itemId?: string; supplementText?: string }>(init);
        rewritePayload = body;
        return jsonResponse({
          reviewItem: {
            id: body.itemId,
            section: 'project',
            originalSentence: '面试助手原型',
            suggestedSentence: '设计并实现高并发面试助手原型，QPS达2000，服务5000+用户。',
            reason: '补充量化结果',
            status: 'pending_review',
            evidence: ['面试助手原型'],
            riskLevel: 'low',
            index: 0,
            currentIndex: 0,
            totalCount: 1,
            decision: null,
            supplementText: body.supplementText,
          },
          warnings: [],
        });
      }
      if (url.includes('/api/resumes/generate/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              candidateId: 1,
              baseResumeAssetId: 11,
              targetedResumeAssetId: 12,
              optimizedResumeAssetId: null,
              status: 'needs_review',
              reviewSessionId: 'test-rewrite-session',
              structuredResume: {
                headline: 'AI 应用方向学生',
                summary: '摘要',
                skills: ['Python'],
                education: [],
                projects: [],
                experience: [],
                internships: [],
              },
              baseResume: {
                title: '简历',
                markdown: '# 简历\n\n## 项目\n\n- 面试助手原型',
              },
              targetedResume: { title: '定制版', markdown: 'targeted' },
              optimizedResume: null,
              gapAnalysis: { matched: ['Python'], missing: [], weakExpressions: [], score: 70 },
              modifications: [],
              reviewItems: [
                {
                  id: 'review-b',
                  section: 'project',
                  originalSentence: '面试助手原型',
                  suggestedSentence: '实现面试助手原型系统。',
                  reason: '强化动作表达',
                  status: 'pending_review',
                  evidence: ['面试助手原型'],
                  riskLevel: 'low',
                  index: 0,
                  currentIndex: 0,
                  totalCount: 1,
                },
              ],
              factChecks: [],
              typoChecks: [],
              scoreBreakdown: null,
              needsUserInput: [],
              atsKeywords: [],
              qualityChecks: [],
              suggestions: [],
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ResumePage />);

    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'AI 应用方向学生');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await waitFor(() => expect(screen.getByText('待审阅')).toBeInTheDocument());

    // Click "补充说明" to open the supplement input
    const supplementBtn = screen.getByRole('button', { name: '补充说明' });
    await userEvent.click(supplementBtn);

    // Type supplement text
    const textarea = screen.getByPlaceholderText(/补充可验证/);
    await userEvent.type(textarea, '该平台日活用户超5000，QPS峰值1200');

    // Submit supplement
    const submitBtn = screen.getByRole('button', { name: '提交补充' });
    await userEvent.click(submitBtn);

    // Verify rewrite API was called with correct payload
    await waitFor(() => expect(rewritePayload).not.toBeNull());
    expect(rewritePayload!.reviewSessionId).toBe('test-rewrite-session');
    expect(rewritePayload!.itemId).toBe('review-b');
    expect(rewritePayload!.supplementText).toContain('日活用户超5000');

    // After rewrite, the new suggested sentence should appear
    await waitFor(() => {
      expect(screen.getByText(/QPS达2000/)).toBeInTheDocument();
    });

    // The decision should be cleared — accept/reject buttons should be visible again
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /同意/ })).toBeInTheDocument();
    });
  });

  it('uploads resume files into the active chat session and syncs chat resume state', async () => {
    sessionStorage.setItem('jobagent_chat_state', JSON.stringify({ sessionId: 88 }));
    const uploadedSessionIds: Array<string | null> = [];

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (url.includes('/api/jobs/external-search')) return jsonResponse({ jobs: [] });
      if (url.includes('/api/resumes/parse-upload')) {
        const form = init?.body instanceof FormData ? init.body : null;
        const sessionIdEntry = form?.get('sessionId');
        uploadedSessionIds.push(typeof sessionIdEntry === 'string' ? sessionIdEntry : null);
        return jsonResponse({
          assetId: 33,
          sessionId: 88,
          extractedText: '同步到对话的简历正文 Python',
          structuredResume: { headline: '', summary: '同步测试', skills: ['Python'], projects: [], education: [] },
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/resumes/generate/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              candidateId: 1,
              baseResumeAssetId: 11,
              targetedResumeAssetId: 12,
              status: 'needs_review',
              reviewSessionId: 'review-sync',
              structuredResume: { headline: '', summary: '', skills: ['Python'], education: [], projects: [] },
              baseResume: { title: '基础版', markdown: '# 基础版' },
              targetedResume: { title: '定制版', markdown: '# 定制版' },
              reviewItems: [
                {
                  id: 'r1',
                  section: 'project',
                  originalSentence: '原文',
                  suggestedSentence: '建议',
                  reason: '原因',
                  status: 'pending',
                  evidence: [],
                  riskLevel: 'low',
                },
              ],
              suggestions: [],
              modifications: [],
              factChecks: [],
              typoChecks: [],
              needsUserInput: [],
              atsKeywords: [],
              qualityChecks: [],
              scoreBreakdown: null,
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      if (url.includes('/api/resumes')) return jsonResponse([]);
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.upload(
      screen.getByLabelText('上传简历'),
      new File(['resume'], 'sync.md', { type: 'text/markdown' }),
    );
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await waitFor(() => expect(uploadedSessionIds).toEqual(['88']));
    await waitFor(() => {
      const saved = JSON.parse(sessionStorage.getItem('jobagent_chat_state') || '{}') as {
        resumeText?: string;
        profile?: { resumeUploaded?: boolean; uploadFileName?: string };
      };
      expect(saved.resumeText).toBe('同步到对话的简历正文 Python');
      expect(saved.profile?.resumeUploaded).toBe(true);
      expect(saved.profile?.uploadFileName).toBe('sync.md');
    });
  });

  it('clears the entire resume library and unbinds active chat resume after confirmation', async () => {
    sessionStorage.setItem(
      'jobagent_chat_state',
      JSON.stringify({
        sessionId: 7,
        resumeText: '会话原有简历正文',
        profile: { name: '', targetRole: '', skills: [], resumeUploaded: true, uploadFileName: 'a.pdf' },
      }),
    );
    let library = [
      { id: 1, title: '简历甲', fileName: 'a.pdf', sourceType: 'UPLOAD', isDefault: true, createdAt: '' },
      { id: 2, title: '简历乙', fileName: 'b.pdf', sourceType: 'UPLOAD', isDefault: false, createdAt: '' },
    ];
    let deleteCalls = 0;
    const bindingBodies: Array<{ mode: string }> = [];

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (url.includes('/api/jobs/external-search')) return jsonResponse({ jobs: [] });
      if (url === '/api/resumes' && init?.method === 'DELETE') {
        deleteCalls += 1;
        library = [];
        return jsonResponse({ deletedCount: 2 });
      }
      if (url.includes('/api/chat/sessions/7/resume') && init?.method === 'PUT') {
        const body = requestBody<{ mode: string }>(init);
        bindingBodies.push(body);
        return jsonResponse({
          id: 7,
          sessionId: 7,
          messages: [],
          completedWorkflows: [],
          resumeText: null,
          activeResumeAssetId: null,
          resumeBindingMode: body.mode,
          displayProfile: {
            name: '',
            targetRole: '',
            skills: [],
            resumeUploaded: false,
            uploadFileName: null,
            memorySummary: '',
          },
        });
      }
      if (url.includes('/api/resumes')) return jsonResponse(library);
      return jsonResponse([]);
    });

    renderWithRouter(<ResumePage />);
    expect(await screen.findByText('简历甲')).toBeInTheDocument();
    expect(screen.getByText('简历乙')).toBeInTheDocument();

    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    const clearAllButton = screen.getByRole('button', { name: '清空全部简历' });
    await userEvent.click(clearAllButton);
    expect(deleteCalls).toBe(0);
    expect(screen.getByText('简历甲')).toBeInTheDocument();

    await userEvent.click(clearAllButton);
    await waitFor(() => expect(deleteCalls).toBe(1));
    await waitFor(() => expect(bindingBodies).toEqual([{ mode: 'none' }]));
    expect(await screen.findByText('暂无历史简历')).toBeInTheDocument();
    expect(screen.queryByText('简历甲')).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('已清空全部简历库资产（移除 2 份）');
    expect(confirmSpy).toHaveBeenCalledTimes(2);
  });
});
