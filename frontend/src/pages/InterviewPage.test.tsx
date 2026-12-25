import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { StrictMode } from 'react';
import { vi } from 'vitest';

import { InterviewPage } from './InterviewPage';
import { ChatProvider } from '../lib/chatContext';
import { clearSessionFiles } from '../lib/fileSession';
import { chooseSearchableOption, renderWithRouter, requestUrl, requestBody } from '../test-utils';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

vi.stubGlobal('fetch', fetchMock);

const jobsPayload = [
  {
    id: 'job-4',
    title: '产品经理',
    company: '星图互动',
    city: '上海',
    jobType: '产品',
    skills: ['需求分析', 'PRD', '数据分析'],
    educationRequirement: '本科及以上',
    description: '负责产品规划',
    tags: ['B端产品'],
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

describe('InterviewPage', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    sessionStorage.clear();
    clearSessionFiles();
  });

  it('从简历共创进入面试时使用当前稿，清除旧简历及补充说明', async () => {
    sessionStorage.setItem('jobagent:interview:manualResumeText', JSON.stringify('旧简历'));
    sessionStorage.setItem('jobagent:interview:notes', JSON.stringify('旧补充'));
    fetchMock.mockImplementation((input) =>
      requestUrl(input).includes('/api/interviews/start/stream')
        ? ndjsonResponse([])
        : jsonResponse(requestUrl(input).includes('/api/jobs') ? jobsPayload : []),
    );
    renderWithRouter(<ChatProvider><InterviewPage /></ChatProvider>, {
      routerProps: { initialEntries: [{
        pathname: '/interview',
        state: { fromResume: true, targetRole: '产品经理', resumeText: '刚编辑的简历' },
      }] },
    });
    await userEvent.click(await screen.findByRole('button', { name: '开始模拟面试' }));
    const call = fetchMock.mock.calls.find(([input]) => requestUrl(input).includes('/api/interviews/start/stream'));
    expect(requestBody<{ resumeText: string }>(call?.[1]).resumeText).toBe('刚编辑的简历');
  });

  it('starts interview and submits answer', async () => {
    let uploadCalls = 0;

    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes?')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/interviews?')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/resumes/parse-upload')) {
        uploadCalls += 1;
        return jsonResponse({
          assetId: 5,
          extractedText: '我做过活动平台改版和实习复盘。',
          structuredResume: {
            headline: '产品方向学生',
            summary: '有活动平台改版和实习复盘经验。',
            skills: ['需求分析', 'PRD'],
            education: ['信息管理本科在读'],
            projects: ['活动平台改版'],
            experience: ['负责需求梳理和方案推进'],
          },
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/interviews/start/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'interview.plan',
              status: 'running',
              summary: '正在生成本轮模拟面试计划与开场问题。',
              toolCalls: [],
              warnings: [],
            },
          },
          {
            event: 'result',
            result: {
              sessionId: 1,
              status: 'in_progress',
              planSummary: '本轮会围绕产品岗位展开三轮提问。',
              nextQuestion: '请介绍一个你最有代表性的产品项目。',
              overallScore: 0,
              turns: [{ speaker: 'agent', content: '请介绍一个你最有代表性的产品项目。' }],
              trace: [
                {
                  step: 'interview.plan',
                  status: 'completed',
                  summary: '生成本轮模拟面试计划与开场问题。',
                  toolCalls: [],
                  warnings: [],
                },
              ],
              warnings: [],
            },
          },
        ]);
      }
      if (url.includes('/api/interviews/1/reply/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'interview.evaluate_answer',
              status: 'running',
              summary: '正在分析你的回答表现。',
              toolCalls: [],
              warnings: [],
            },
          },
          {
            event: 'result',
            result: {
              sessionId: 1,
              status: 'completed',
              planSummary: '本轮模拟面试已完成。',
              nextQuestion: null,
              overallScore: 82,
              turns: [{ speaker: 'agent', content: '反馈', feedback: '建议补充量化成果', score: 82 }],
              reflection: {
                weakPoints: ['量化结果不足'],
                suggestions: '使用 STAR 结构作答',
                nextFocus: '准备 2 个项目案例',
              },
              trace: [
                {
                  step: 'interview.evaluate_answer',
                  status: 'completed',
                  summary: '对用户本轮回答进行评分并生成改进反馈。',
                  toolCalls: [],
                  warnings: [],
                },
                {
                  step: 'reflexion.review',
                  status: 'completed',
                  summary: '复盘本轮回答质量，识别薄弱点并生成下一轮改进方向。',
                  toolCalls: [],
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

    renderWithRouter(
      <ChatProvider>
        <InterviewPage />
      </ChatProvider>,
    );

    await chooseSearchableOption('目标岗位', '产品经理');
    await chooseSearchableOption('练习方向（可选）', '星图互动 · 产品经理 · 上海');
    const notes = screen.getByLabelText('简历内容或补充说明');
    await userEvent.type(notes, '新增项目成果');
    await userEvent.upload(
      screen.getByLabelText('上传简历'),
      new File(['resume'], 'resume.md', { type: 'text/markdown' }),
    );
    expect(uploadCalls).toBe(0);

    await userEvent.click(screen.getByRole('button', { name: '开始模拟面试' }));
    await waitFor(() => expect(screen.getByText('请介绍一个你最有代表性的产品项目。')).toBeInTheDocument());
    const submitted = fetchMock.mock.calls.find(([input]) =>
      requestUrl(input).includes('/api/interviews/start/stream'),
    );
    expect(requestBody<{ resumeText: string }>(submitted?.[1]).resumeText).toBe(
      '我做过活动平台改版和实习复盘。\n\n【用户补充】\n新增项目成果',
    );
    expect(notes).toHaveValue('新增项目成果');

    expect(uploadCalls).toBe(1);

    await userEvent.type(screen.getByLabelText('你的回答'), '我负责活动平台改版，推进了关键流程优化。');
    await userEvent.click(screen.getByRole('button', { name: '提交并结束' }));

    await waitFor(() => expect(screen.getByText('面试复盘')).toBeInTheDocument());
    expect(screen.getByText('量化结果不足')).toBeInTheDocument();
  }, 10_000);

  it('shows answer box after loading an in-progress history interview', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes?')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/interviews/42')) {
        return jsonResponse({
          sessionId: 42,
          status: 'ongoing',
          planSummary: '历史进行中面试',
          nextQuestion: '请继续介绍你的项目经历。',
          overallScore: null,
          turns: [{ speaker: 'agent', content: '请继续介绍你的项目经历。' }],
          reflection: null,
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/interviews?')) {
        return jsonResponse([
          {
            sessionId: 42,
            status: 'ongoing',
            planSummary: '历史进行中面试',
            nextQuestion: '请继续介绍你的项目经历。',
            overallScore: null,
            updatedAt: '2026-06-03T00:00:00',
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(
      <ChatProvider>
        <InterviewPage />
      </ChatProvider>,
    );

    await userEvent.click(await screen.findByRole('button', { name: '历史资料' }));
    await userEvent.click(await screen.findByRole('button', { name: '载入' }));

    expect(await screen.findByLabelText('你的回答')).toBeInTheDocument();
    expect(screen.getByText('请继续介绍你的项目经历。')).toBeInTheDocument();
  });

  it('does not abandon the linked in-progress interview when loading completed history', async () => {
    let abandonCalls = 0;
    sessionStorage.setItem('jobagent:interview:linkedChatSessionId', '9');

    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/sessions/9/abandon-interview')) {
        abandonCalls += 1;
        return jsonResponse({ ok: true, sessionId: 9 });
      }
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes?')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/interviews/77')) {
        return jsonResponse({
          sessionId: 77,
          status: 'completed',
          planSummary: '已完成历史面试',
          nextQuestion: null,
          overallScore: 86,
          turns: [
            { speaker: 'agent', content: '请介绍你的项目经历。' },
            { speaker: 'candidate', content: '我负责活动平台改版。' },
          ],
          reflection: {
            weakPoints: ['可以补充量化结果'],
            suggestions: '继续练习 STAR 表达。',
            nextFocus: '项目结果',
          },
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/interviews?')) {
        return jsonResponse([
          {
            sessionId: 77,
            status: 'completed',
            planSummary: '已完成历史面试',
            nextQuestion: null,
            overallScore: 86,
            updatedAt: '2026-06-03T00:00:00',
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(
      <ChatProvider>
        <InterviewPage />
      </ChatProvider>,
    );

    await userEvent.click(await screen.findByRole('button', { name: '历史资料' }));
    await userEvent.click(await screen.findByRole('button', { name: '载入' }));

    expect(await screen.findByText('面试复盘')).toBeInTheDocument();
    expect(abandonCalls).toBe(0);
  });

  it.each([false, true])('starts once under StrictMode (confirm first: %s)', async (structured) => {
    let startCalls = 0;
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes?')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/interviews?')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/interviews/start/stream')) {
        startCalls += 1;
        const body = requestBody<{ metadata?: Record<string, unknown> }>(init);
        expect(body.metadata?.launchId).toBe('launch-from-chat-1');
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              sessionId: 88,
              status: 'in_progress',
              planSummary: '面试计划',
              nextQuestion: '请介绍一个你最有代表性的项目。',
              overallScore: null,
              turns: [{ speaker: 'agent', content: '请介绍一个你最有代表性的项目。' }],
              reflection: null,
              trace: [],
              warnings: [],
              metadata: body.metadata,
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(
      <StrictMode>
        <InterviewPage />
      </StrictMode>,
      {
        routerProps: {
          initialEntries: [
            {
              pathname: '/interview',
              state: {
                fromChat: true,
                reset: true,
                chatSessionId: 9,
                targetRole: '前端开发工程师',
                resumeText: 'React 项目经验。',
                skills: ['React'],
                launchMode: structured ? 'page_structured' : undefined,
                interviewLaunchId: 'launch-from-chat-1',
              },
            },
          ],
        },
      },
    );

    if (structured) {
      const start = await screen.findByRole('button', { name: '开始模拟面试' });
      expect(startCalls).toBe(0);
      await userEvent.click(start);
    }
    expect(await screen.findByText('请介绍一个你最有代表性的项目。')).toBeInTheDocument();
    await waitFor(() => expect(startCalls).toBe(1));
  });
});
