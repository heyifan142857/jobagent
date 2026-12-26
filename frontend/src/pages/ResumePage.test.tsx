import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { fireEvent } from '@testing-library/react';
import { vi } from 'vitest';

import { ResumeLivePreview } from '../components/ResumeLivePreview';
import { Routes, Route, useLocation } from 'react-router-dom';
import { ResumePage } from './ResumePage';
import { useChatContext } from '../lib/chatContext';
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

const structuredBase = {
  headline: 'AI 应用方向学生',
  summary: '做过面试助手原型。',
  skills: ['Python'],
  education: ['软件工程本科在读'],
  projects: ['订单系统'],
  experience: [],
  internships: [],
};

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
      { status, headers: { 'Content-Type': 'application/x-ndjson' } },
    ),
  );
}

function streamResult(result: Record<string, unknown>, traceStep?: Record<string, unknown>) {
  return ndjsonResponse([...(traceStep ? [{ event: 'trace', traceStep }] : []), { event: 'result', result }]);
}

function completedPayload(markdown = '# 优化终稿\n\n- 独立负责订单接口开发并完成上线。') {
  return {
    candidateId: 1,
    baseResumeAssetId: 11,
    targetedResumeAssetId: 12,
    optimizedResumeAssetId: 13,
    status: 'completed',
    structuredResume: structuredBase,
    baseResume: { title: '基础简历', markdown: '# 简历\n\n## 项目\n\n- 参与 Java 接口开发。' },
    targetedResume: { title: '基础简历', markdown: '' },
    optimizedResume: { title: '优化后简历', markdown },
    gapAnalysis: { matched: ['Python'], missing: ['LangChain'], weakExpressions: [], score: 78 },
    modifications: [
      {
        original: '参与 Java 接口开发。',
        optimized: '独立负责订单接口开发并完成上线。',
        reason: '明确个人职责与交付结果',
      },
    ],
    reviewItems: [],
    factChecks: [],
    typoChecks: [],
    scoreBreakdown: null,
    needsUserInput: [],
    atsKeywords: ['Python', 'FastAPI'],
    qualityChecks: ['所有保留的事实声明均找到对应依据。'],
    suggestions: ['面试前准备订单模块的展开讲解。'],
    optimizationPlan: [],
    trace: [
      {
        step: 'resume.finalize',
        status: 'completed',
        summary: '完成最终输出。',
        toolCalls: [],
        warnings: [],
      },
    ],
    warnings: [],
  };
}

function previewPayload(questions: Array<Record<string, unknown>>) {
  return {
    ...completedPayload(),
    status: 'needs_input',
    optimizedResume: null,
    optimizedResumeAssetId: null,
    baseResume: {
      title: '原始简历',
      markdown:
        '# 候选人简历\n\n## 项目\n\n### 订单系统\n\n- 参与 Java 接口开发。\n\n## 技能\n\n- **Python** - 熟悉 FastAPI',
    },
    needsUserInput: questions,
    suggestions: ['突出订单项目的接口交付成果'],
    optimizationPlan: ['突出订单项目的接口交付成果', '无依据的技能不硬凑'],
  };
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

  it('opens immersive studio, advances questions immediately, animates edits, and delivers a final resume once', async () => {
    const submissions: Array<{
      planMode?: string;
      autoReview?: boolean;
      phase?: string;
      clarifications?: Array<{ field: string; answer: string }>;
    }> = [];
    const finalGate: { release?: (value: Response) => void } = {};
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (url.includes('/api/jobs/external-search')) return jsonResponse({ jobs: [] });
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      const payload = requestBody<(typeof submissions)[number]>(init);
      submissions.push(payload);
      if (payload.planMode === 'preview') {
        return streamResult(
          previewPayload([
            {
              id: 'q-results',
              type: 'project_detail',
              message: '订单系统最后交付了什么结果？',
              question: '订单系统最后交付了什么结果？',
              hint: '有真实数据最好，没有也可以跳过。',
              placeholder: '写下真实结果',
              followUpPrompts: ['补充接口耗时'],
              fields: ['results'],
              projectName: '订单系统',
              projectIndex: 0,
              projectKey: 'outline:0',
              anchorText: '参与 Java 接口开发。',
            },
            {
              id: 'q-tech',
              type: 'project_detail',
              message: '订单模块用了哪些数据库？',
              question: '订单模块用了哪些数据库？',
              fields: ['techStack'],
              answerOptions: ['MySQL 和 Redis'],
              projectName: '订单系统',
              projectIndex: 0,
              projectKey: 'outline:0',
              anchorText: '参与 Java 接口开发。',
            },
          ]),
        );
      }
      return new Promise<Response>((resolve) => {
        finalGate.release = resolve;
      });
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), '项目经历：参与 Java 接口开发。');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    expect(screen.getByRole('dialog', { name: '简历共创工作区' })).toBeInTheDocument();
    const answerInput = await screen.findByLabelText('你的回答', {}, { timeout: 5000 });
    expect(screen.getByText('订单系统最后交付了什么结果？')).toBeInTheDocument();
    expect(screen.getByRole('progressbar', { name: '简历共创进度' })).toHaveAttribute('aria-valuenow', '0');
    expect(screen.getByRole('progressbar', { name: '简历共创进度' }).firstElementChild).toHaveClass('from-brand-400');
    expect(screen.getByRole('button', { name: '确认，下一题' })).toHaveClass('bg-brand-500');
    expect(screen.queryByText(/resume\.user_input_gate/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('radio', { name: '补充接口耗时' }));
    expect(answerInput).toHaveValue('');
    expect(screen.getByRole('button', { name: '确认，下一题' })).toBeDisabled();
    await userEvent.click(screen.getByRole('radio', { name: '自己填写' }));
    await userEvent.type(answerInput, '接口上线并服务 200 名用户');
    await userEvent.click(screen.getByRole('button', { name: '确认，下一题' }));

    // Next question appears immediately; no generation request is fired per question.
    expect(await screen.findByText('订单模块用了哪些数据库？')).toBeInTheDocument();
    expect(submissions).toHaveLength(1);
    expect(screen.getByRole('progressbar', { name: '简历共创进度' })).toHaveAttribute('aria-valuenow', '50');
    await waitFor(
      () => expect(document.querySelector('.studio-paper')?.textContent).toContain('接口上线并服务 200 名用户'),
      { timeout: 3000 },
    );

    await userEvent.click(screen.getByRole('radio', { name: 'MySQL 和 Redis' }));
    expect(screen.getByLabelText('你的回答')).toHaveValue('MySQL 和 Redis');
    await userEvent.click(screen.getByRole('button', { name: '完成补充，开始优化' }));

    expect(screen.getByText('正在生成终版简历')).toBeInTheDocument();
    finalGate.release?.(
      await ndjsonResponse([
        {
          event: 'trace',
          traceStep: {
            step: 'resume.finalize',
            status: 'completed',
            summary: '完成终检。',
            toolCalls: [],
            warnings: [],
          },
        },
        { event: 'result', result: completedPayload() },
      ]),
    );
    const viewFinalButton = await screen.findByRole('button', { name: '查看最终简历' }, { timeout: 5000 });
    expect(submissions).toHaveLength(2);
    expect(submissions[1].planMode).toBe('continue');
    expect(submissions[1].autoReview).toBe(true);
    expect(submissions[1].clarifications?.map((item) => item.answer)).toEqual([
      '接口上线并服务 200 名用户',
      'MySQL 和 Redis',
    ]);
    expect(submissions.every((item) => item.phase !== 'finalize')).toBe(true);

    await userEvent.click(viewFinalButton);
    expect(screen.queryByRole('dialog', { name: '简历共创工作区' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '按当前条件重新优化' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '优化终稿' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '基础版' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '定制版' })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /^修改对照/ }));
    expect(screen.getByText('明确个人职责与交付结果')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '投递建议' }));
    expect(screen.getByText('真实岗位匹配度')).toBeInTheDocument();
    expect(screen.getByText('面试前准备订单模块的展开讲解。')).toBeInTheDocument();
    expect(screen.queryByText('技能命中明细')).not.toBeInTheDocument();
  }, 20000);

  it('allows skipping a question without fabricating supplements', async () => {
    const submissions: Array<{ planMode?: string; clarifications?: unknown[] }> = [];
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      const payload = requestBody<(typeof submissions)[number]>(init);
      submissions.push(payload);
      if (payload.planMode === 'preview') {
        return streamResult(
          previewPayload([
            {
              id: 'q0',
              type: 'project_detail',
              message: '负责什么工作？',
              fields: ['responsibilities'],
              answerOptions: ['开发接口'],
            },
            { id: 'q1', type: 'project_detail', message: '有可靠的性能数据吗？', fields: ['results'] },
          ]),
        );
      }
      return streamResult(completedPayload('# 直接完成的简历'));
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'Python 项目开发');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await userEvent.click(await screen.findByRole('radio', { name: '开发接口' }, { timeout: 5000 }));
    await userEvent.click(screen.getByRole('button', { name: '确认，下一题' }));
    await userEvent.click(screen.getByRole('button', { name: '上一题' }));
    expect(screen.getByRole('radio', { name: '开发接口' })).toBeChecked();
    await userEvent.click(screen.getByRole('button', { name: '没有数据，跳过' }));
    await screen.findByRole('button', { name: '跳过这题并完成' }, { timeout: 5000 });
    await userEvent.click(screen.getByRole('button', { name: '跳过这题并完成' }));
    await userEvent.click(await screen.findByRole('button', { name: '查看最终简历' }, { timeout: 5000 }));

    await waitFor(() => expect(submissions).toHaveLength(2));
    expect(submissions[1].clarifications).toEqual([]);
    expect(screen.getByRole('heading', { name: '直接完成的简历' })).toBeInTheDocument();
  }, 15000);

  it('replaces a disputed fact in place and submits its original anchor', async () => {
    const original = '参与 Java 接口开发。';
    const answer = '协助测试接口。';
    const submissions: unknown[] = [];
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      const payload = requestBody<{ planMode: string; clarifications: unknown[] }>(init);
      if (payload.planMode === 'preview') {
        return streamResult(
          previewPayload([
            {
              id: 'semantic-1',
              type: 'missing_evidence',
              message: '你在接口工作中承担什么职责？',
              fields: ['fact'],
              projectKey: 'projects:1',
              anchorText: original,
              answerOptions: [original],
            },
            { id: 'q2', type: 'project_detail', message: '有什么成果？', fields: ['results'] },
          ]),
        );
      }
      submissions.push(payload.clarifications);
      return streamResult(completedPayload());
    });
    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), original);
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));
    await userEvent.click(await screen.findByRole('radio', { name: original }, { timeout: 5000 }));
    const editor = screen.getByLabelText('你的回答');
    await userEvent.clear(editor);
    await userEvent.type(editor, answer);
    await userEvent.click(screen.getByRole('button', { name: '确认，下一题' }));
    await waitFor(() => expect(document.querySelector('.studio-paper')?.textContent).toContain(answer));
    await userEvent.click(screen.getByRole('button', { name: '跳过这题并完成' }));
    await waitFor(() =>
      expect(submissions).toEqual([
        [
          expect.objectContaining({
            questionId: 'semantic-1',
            field: 'fact',
            projectKey: 'projects:1',
            originalText: original,
            answer,
          }),
        ],
      ]),
    );
  }, 15000);

  it('deletes original text with strike-through and types the replacement in place', async () => {
    const original = '参与 Java 接口开发。';
    const answer = '协助测试接口。';
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      return streamResult(
        previewPayload([
          {
            id: 'fact-1',
            type: 'missing_evidence',
            message: '实际职责是什么？',
            fields: ['fact'],
            projectKey: 'projects:1',
            anchorText: original,
            answerOptions: [original],
          },
          { id: 'q2', type: 'project_detail', message: '有什么成果？', fields: ['results'] },
        ]),
      );
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), original);
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));
    await userEvent.click(await screen.findByRole('radio', { name: original }, { timeout: 5000 }));
    const editor = screen.getByLabelText('你的回答');
    await userEvent.clear(editor);
    await userEvent.type(editor, answer);
    await userEvent.click(screen.getByRole('button', { name: '确认，下一题' }));

    await waitFor(() => {
      expect(document.querySelector('.studio-paper .live-mark-strike, .studio-paper .live-removed')).not.toBeNull();
      expect(document.querySelector('.studio-paper .studio-caret')).not.toBeNull();
    });
    expect(document.querySelector('.studio-paper del, .studio-paper ins')).toBeNull();

    await waitFor(() => expect(document.querySelector('.studio-paper')?.textContent).toContain(answer));
    expect(document.querySelector('.studio-paper del, .studio-paper ins')).toBeNull();
  }, 15000);

  it('combines user input with the matching original bullet in place instead of replacing it', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      return streamResult(
        previewPayload([
          {
            id: 'resp-1',
            type: 'project_detail',
            message: '你具体做了什么？',
            fields: ['responsibilities'],
            projectName: '订单系统',
            anchorText: '参与 Java 接口开发。',
          },
          { id: 'q2', type: 'project_detail', message: '有什么成果？', fields: ['results'] },
        ]),
      );
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'Python 项目开发');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));
    await userEvent.click(await screen.findByRole('radio', { name: '自己填写' }, { timeout: 5000 }));
    await userEvent.type(screen.getByLabelText('你的回答'), '独立负责接口设计与上线');
    await userEvent.click(screen.getByRole('button', { name: '确认，下一题' }));

    await waitFor(
      () => {
        const text = document.querySelector('.studio-paper')?.textContent || '';
        expect(text).toContain('参与 Java 接口开发');
        expect(text).toContain('独立负责接口设计与上线');
      },
      { timeout: 3000 },
    );
    const text = document.querySelector('.studio-paper')?.textContent || '';
    expect(text.split('独立负责接口设计与上线').length - 1).toBe(1);
  }, 15000);

  it('supports delegating clarification to AI creative drafting without fabricating local preview text', async () => {
    const submissions: Array<{ clarifications?: Array<{ creative?: boolean; field: string }> }> = [];
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      const payload = requestBody<(typeof submissions)[number]>(init);
      if (payload.planMode === 'preview') {
        return streamResult(
          previewPayload([
            { id: 'q-creative', type: 'project_detail', message: '有什么成果指标？', fields: ['results'] },
          ]),
        );
      }
      submissions.push(payload);
      return streamResult(completedPayload('# 创作完成的简历'));
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'Python 项目开发');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    const creativeRadio = await screen.findByRole('radio', { name: /让 AI 结合原文帮我补写/ }, { timeout: 5000 });
    await userEvent.click(creativeRadio);
    const confirmBtn = screen.getByRole('button', { name: '完成补充，开始优化' });
    expect(confirmBtn).toBeEnabled();
    await userEvent.click(confirmBtn);

    expect(await screen.findByRole('button', { name: '查看最终简历' }, { timeout: 5000 })).toBeInTheDocument();
    await waitFor(() => expect(submissions).toHaveLength(1));
    expect(submissions[0].clarifications?.[0]).toMatchObject({ field: 'results', creative: true });
  }, 15000);

  it('can exit fullscreen immediately and restores page scrolling', async () => {
    const previewGate: { release?: (value: Response) => void } = {};
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      return new Promise<Response>((resolve) => {
        previewGate.release = resolve;
      });
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'Python 简历正文');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    expect(screen.getByRole('dialog', { name: '简历共创工作区' })).toBeInTheDocument();
    expect(document.body.style.overflow).toBe('hidden');
    await userEvent.click(screen.getByRole('button', { name: /退出全屏/ }));
    expect(screen.queryByRole('dialog', { name: '简历共创工作区' })).not.toBeInTheDocument();
    expect(document.body.style.overflow).toBe('');
    expect(screen.getByRole('button', { name: '生成优化简历' })).toBeInTheDocument();

    previewGate.release?.(await ndjsonResponse([{ event: 'result', result: previewPayload([]) }]));
  });

  it('uploads resume once and generates from the parsed text with notes', async () => {
    let uploadCalls = 0;
    const generatePayloads: Array<{
      resumeAssetId?: number;
      resumeText?: string;
      planMode?: string;
      autoReview?: boolean;
    }> = [];

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (url.includes('/api/jobs/external-search')) return jsonResponse({ jobs: [] });
      if (url.includes('/api/resumes/parse-upload')) {
        uploadCalls += 1;
        return jsonResponse({
          assetId: 3,
          extractedText: '我用 Python 和 FastAPI 做过面试助手原型。',
          structuredResume: structuredBase,
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/resumes/generate/stream')) {
        const payload = requestBody<(typeof generatePayloads)[number]>(init);
        generatePayloads.push(payload);
        if (payload.planMode === 'preview') {
          return streamResult(
            previewPayload([
              {
                id: 'upload-q1',
                type: 'project_detail',
                message: '你独立负责哪个模块？',
                fields: ['responsibilities'],
              },
            ]),
          );
        }
        return streamResult(completedPayload('# 上传优化终稿\n\n- 设计并实现接口模块。'));
      }
      return jsonResponse([]);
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

    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));
    await screen.findByLabelText('你的回答', {}, { timeout: 5000 });
    expect(uploadCalls).toBe(1);
    expect(generatePayloads[0].resumeAssetId).toBe(3);
    expect(generatePayloads[0].resumeText).toBe(
      '我用 Python 和 FastAPI 做过面试助手原型。\n\n【用户补充】\n新增项目成果',
    );
    expect(notes).toHaveValue('新增项目成果');

    await userEvent.click(screen.getByRole('button', { name: '跳过这题并完成' }));
    await userEvent.click(await screen.findByRole('button', { name: '查看最终简历' }, { timeout: 5000 }));
    expect(generatePayloads).toHaveLength(2);
    expect(generatePayloads[1].autoReview).toBe(true);
    expect(screen.getByRole('heading', { name: '上传优化终稿' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'PDF' })).toBeInTheDocument();
  }, 20000);

  it('handles a directly completed preview response and supports markdown preview', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      return streamResult(completedPayload('markdown body'));
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'AI 应用方向学生面试助手原型');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    await userEvent.click(await screen.findByRole('button', { name: '查看最终简历' }, { timeout: 5000 }));
    expect(await screen.findByRole('button', { name: '优化后简历' })).toBeInTheDocument();
    expect(screen.getByText('markdown body')).toBeInTheDocument();
  }, 10000);

  it('renders original markdown semantically inside the fullscreen preview', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (!url.includes('/api/resumes/generate/stream')) return jsonResponse([]);
      return streamResult(previewPayload([{ id: 'q-md', type: 'plan', message: '可以开始吗？', fields: [] }]));
    });

    renderWithRouter(<ResumePage />);
    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), 'AI 应用方向学生');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));

    const dialog = await screen.findByRole('dialog', { name: '简历共创工作区' });
    await screen.findByRole('heading', { name: '技能' }, { timeout: 5000 });
    expect(dialog).toContainElement(screen.getByRole('heading', { name: '技能' }));
    expect(screen.getAllByText('Python').some((node) => node.tagName === 'STRONG')).toBe(true);
    await userEvent.click(screen.getByRole('button', { name: '按计划开始优化' }));
  }, 10000);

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
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (url.includes('/api/resumes/parse-upload')) {
        uploadCalls += 1;
        return jsonResponse({
          assetId: 3,
          extractedText: '我用 Python 和 FastAPI 做过面试助手原型。',
          structuredResume: structuredBase,
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/resumes/generate/stream')) {
        return streamResult(completedPayload());
      }
      return jsonResponse([]);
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
    await userEvent.click(await screen.findByRole('button', { name: '查看最终简历' }, { timeout: 5000 }));
    expect(uploadCalls).toBe(1);
  }, 10000);

  it('keeps restored chat results constrained to the simplified right column', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      return jsonResponse([]);
    });

    renderWithRouter(<ResumePage />, {
      routerProps: {
        initialEntries: [
          {
            pathname: '/',
            state: {
              fromChat: true,
              resumeResult: {
                ...completedPayload('# 终稿\n\n- ' + '非常长的项目描述'.repeat(20)),
                gapAnalysis: { matched: ['Python'.repeat(30)], missing: [], weakExpressions: [], score: 88 },
                reviewItems: [
                  {
                    id: 'review-long',
                    section: 'project',
                    originalSentence: '原始句子',
                    suggestedSentence: '建议句子',
                    reason: '原因',
                    status: 'accepted',
                    evidence: [],
                    riskLevel: 'low',
                    index: 0,
                    decision: 'accept',
                  },
                ],
              },
            },
          },
        ],
      },
    });

    const resultHeading = await screen.findByRole('heading', { name: '生成结果' });
    const resultCard = resultHeading.closest('.self-start') as HTMLElement;
    const pageGrid = resultCard?.parentElement;
    expect(pageGrid).toHaveClass('lg:grid-cols-[300px_minmax(0,1fr)]', 'min-w-0');
    expect(screen.getByText('目标与输入')).toBeInTheDocument();
    expect(screen.queryByLabelText('目标岗位')).not.toBeInTheDocument();
    expect(pageGrid?.firstElementChild).toHaveClass('min-w-0');
    expect(resultCard).toHaveClass('min-w-0', 'self-start');
    expect(screen.getByText(/很长|非常长的项目描述/)).toBeInTheDocument();
    expect(screen.queryByText('审阅决策汇总（1 条）')).not.toBeInTheDocument();
    expect(screen.queryByText('技能命中明细')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /^修改对照/ }));
    expect(screen.getByText('明确个人职责与交付结果')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '调整输入' }));
    expect(screen.getByLabelText('目标岗位')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '收起输入栏' }));
    expect(screen.getByText('目标与输入')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '放大阅读' }));
    expect(screen.getByRole('dialog', { name: '专注简历预览' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '关闭预览' }));
    expect(screen.queryByRole('dialog', { name: '专注简历预览' })).not.toBeInTheDocument();
  });

  it('renders live resume preview with internal width constraints', () => {
    renderWithRouter(
      <ResumeLivePreview
        isRunning={true}
        snapshot={{
          phase: 'finalized',
          title: '实时预览标题'.repeat(30),
          markdown: '# 实时预览\n\n| 很长表头 |',
        }}
      />,
    );
    const markdown = screen.getByRole('heading', { name: '实时预览' }).parentElement;
    expect(markdown).toHaveClass('min-w-0');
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
        return streamResult(completedPayload());
      }
      return jsonResponse([]);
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

  it('continues editing a completed resume in smart chat with current markdown bound', async () => {
    const continueCalls: Array<{ url: string; body: { markdown?: string } }> = [];
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) return jsonResponse(jobsPayload);
      if (url.includes('/api/resumes/generate/stream')) return streamResult(completedPayload('# 初版终稿'));
      if (url.endsWith('/api/chat/sessions') && init?.method === 'POST') {
        return jsonResponse({ sessionId: 88, messages: [] });
      }
      if (url.includes('/api/chat/sessions/88/continue-resume')) {
        continueCalls.push({ url, body: requestBody(init) });
        return jsonResponse({
          sessionId: 88,
          messages: [{ role: 'assistant', content: '已设为当前底稿' }],
          resumeText: continueCalls[0].body.markdown,
          activeResumeAssetId: 99,
          resumeBindingMode: 'manual',
        });
      }
      return jsonResponse([]);
    });

    function ChatTarget() {
      const location = useLocation();
      const { sessionId } = useChatContext();
      return (
        <div>
          {(location.state as { resumeHandoff?: boolean })?.resumeHandoff ? `handoff-${sessionId}` : 'no-handoff'}
        </div>
      );
    }

    renderWithRouter(
      <Routes>
        <Route path="/resume" element={<ResumePage />} />
        <Route path="/chat" element={<ChatTarget />} />
      </Routes>,
      { routerProps: { initialEntries: ['/resume'] } },
    );

    await chooseSearchableOption('目标岗位', 'AI 应用开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), '项目经历：订单接口');
    await userEvent.click(screen.getByRole('button', { name: '生成优化简历' }));
    await userEvent.click(await screen.findByRole('button', { name: '查看最终简历' }, { timeout: 5000 }));

    await userEvent.click(screen.getByRole('button', { name: '编辑' }));
    fireEvent.change(screen.getByDisplayValue('# 初版终稿'), { target: { value: '# 手动微调后的终稿' } });
    await userEvent.click(screen.getByRole('button', { name: '继续对话修改' }));

    expect(await screen.findByText('handoff-88')).toBeInTheDocument();
    expect(continueCalls).toHaveLength(1);
    expect(continueCalls[0].body.markdown).toBe('# 手动微调后的终稿');
  }, 15000);
});
