import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { HomePage } from './HomePage';
import { clearSessionFiles } from '../lib/fileSession';
import { chooseSearchableOption, renderWithRouter } from '../test-utils';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

vi.stubGlobal('fetch', fetchMock);

const jobsPayload = [
  {
    id: 'job-1',
    title: '前端开发工程师',
    company: '星河智联',
    city: '南京',
    jobType: '前端',
    skills: ['React', 'TypeScript', 'CSS'],
    educationRequirement: '本科及以上',
    description: '负责前端开发',
    tags: ['组件化'],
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

describe('HomePage', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    sessionStorage.clear();
    clearSessionFiles();
  });

  it('runs the guided workflow step by step', async () => {
    let previewCalls = 0;

    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/extract-upload-preview')) {
        previewCalls += 1;
        return jsonResponse({
          extractedText: '我负责过校园平台改版，使用 React 和 TypeScript 开发页面。',
          structuredResume: {
            headline: '前端方向学生',
            summary: '做过校园平台改版和课程管理系统前端页面。',
            skills: ['React', 'TypeScript'],
            education: ['软件工程本科在读'],
            projects: ['校园活动平台'],
            experience: ['负责组件封装与联调'],
          },
          trace: [],
          warnings: [],
        });
      }
      if (url.includes('/api/jobs/match/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'react.parse_resume',
              status: 'running',
              summary: '正在读取简历重点。',
              toolCalls: ['parse_resume_text'],
              warnings: [],
            },
          },
          {
            event: 'result',
            result: {
              candidateId: 1,
              matches: [
                {
                  job: jobsPayload[0],
                  score: 92,
                  summary: '你的项目经历和技能结构与岗位方向比较贴近。',
                  strengths: ['React 经验较匹配'],
                  gapAnalysis: ['可以补充性能优化案例'],
                },
              ],
              trace: [
                {
                  step: 'react.parse_resume',
                  status: 'completed',
                  summary: '简历重点整理完成。',
                  toolCalls: ['parse_resume_text'],
                  warnings: [],
                },
              ],
              warnings: [],
            },
          },
        ]);
      }
      if (url.includes('/api/resumes/generate/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'resume.generate',
              status: 'running',
              summary: '正在生成基础版和岗位定制版简历。',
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
              structuredResume: {
                headline: '前端方向学生',
                summary: '做过校园平台改版和课程管理系统前端页面。',
                skills: ['React', 'TypeScript'],
                education: ['软件工程本科在读'],
                projects: ['校园活动平台'],
                experience: ['负责组件封装与联调'],
              },
              baseResume: { title: '基础版简历', markdown: 'base markdown' },
              targetedResume: { title: '岗位定制简历', markdown: 'targeted markdown preview' },
              suggestions: ['把项目结果写得更具体'],
              trace: [
                {
                  step: 'resume.generate',
                  status: 'completed',
                  summary: '岗位定制版简历生成完成。',
                  toolCalls: [],
                  warnings: [],
                },
              ],
              warnings: [],
            },
          },
        ]);
      }
      if (url.includes('/api/interviews/start/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'interview.plan',
              status: 'running',
              summary: '正在生成面试计划。',
              toolCalls: [],
              warnings: [],
            },
          },
          {
            event: 'result',
            result: {
              sessionId: 1,
              status: 'in_progress',
              planSummary: '本轮会先从项目经历开始发问。',
              nextQuestion: '请介绍一个你最有代表性的前端项目。',
              overallScore: 0,
              turns: [{ speaker: 'agent', content: '请介绍一个你最有代表性的前端项目。' }],
              trace: [
                {
                  step: 'interview.plan',
                  status: 'completed',
                  summary: '面试开场问题准备完成。',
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

    renderWithRouter(<HomePage />);

    await chooseSearchableOption('目标岗位', '前端开发工程师');
    await userEvent.upload(screen.getByLabelText('上传简历'), new File(['resume'], 'resume.txt', { type: 'text/plain' }));
    await waitFor(() => expect(previewCalls).toBe(1));
    expect(screen.getByRole('button', { name: /React/ })).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '开始第 1 步：岗位匹配' }));

    await waitFor(() => expect(screen.getByText(/岗位匹配结果/)).toBeInTheDocument());
    expect(previewCalls).toBe(1);
    expect(screen.getByText('继续第 2 步：优化简历')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '继续第 2 步：优化简历' }));
    await waitFor(() => expect(screen.getByText(/优化后的简历重点/)).toBeInTheDocument());
    expect(screen.getByText('继续第 3 步：开始模拟面试')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '继续第 3 步：开始模拟面试' }));
    await waitFor(() => {
      const qs = screen.queryAllByText('请介绍一个你最有代表性的前端项目。');
      expect(qs.length).toBeGreaterThan(0);
    });
  });
});
