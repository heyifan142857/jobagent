import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { JobMatchPage } from './JobMatchPage';
import { chooseSearchableOption, renderWithRouter, requestUrl, requestBody } from '../test-utils';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

vi.stubGlobal('fetch', fetchMock);

const jobsPayload = [
  {
    id: 'job-2',
    title: 'Java后端开发工程师',
    company: '云帆科技',
    city: '苏州',
    jobType: '后端',
    skills: ['Java', 'Spring Boot', 'Redis'],
    educationRequirement: '本科及以上',
    description: '负责服务端开发',
    tags: ['接口设计'],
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

describe('JobMatchPage', () => {
  it('uploads resume and renders matching results', async () => {
    let previewCalls = 0;

    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/extract-upload-preview')) {
        previewCalls += 1;
        return jsonResponse({
          extractedText: '我用 Java 和 Spring Boot 做过课程管理系统。',
          structuredResume: {
            headline: '后端方向学生',
            summary: '做过课程管理系统与实验室预约系统。',
            skills: ['Java', 'Spring Boot'],
            education: ['计算机本科在读'],
            projects: ['课程管理系统'],
            experience: ['负责接口设计与数据库建模'],
            internships: [],
          },
          warnings: [],
          trace: [],
        });
      }
      if (url.includes('/api/jobs/match/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'react.parse_resume',
              status: 'running',
              summary: '正在解析简历。',
              toolCalls: ['parse_resume_text'],
              warnings: [],
            },
          },
          {
            event: 'trace',
            traceStep: {
              step: 'react.parse_resume',
              status: 'completed',
              summary: '简历解析完成。',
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
                  score: 90,
                  summary: '命中后端开发方向',
                  strengths: ['已覆盖技能：Java'],
                  gapAnalysis: ['待补强：Redis'],
                },
              ],
              trace: [
                {
                  step: 'react.parse_resume',
                  status: 'completed',
                  summary: '简历解析完成。',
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

    renderWithRouter(<JobMatchPage />);

    await chooseSearchableOption('目标岗位', 'Java后端开发工程师');
    const notes = screen.getByLabelText('简历内容或补充说明');
    await userEvent.type(notes, '新增项目成果');
    await userEvent.upload(
      screen.getByLabelText('上传简历'),
      new File(['resume'], 'resume.md', { type: 'text/markdown' }),
    );
    await waitFor(() => expect(previewCalls).toBe(1));
    expect(notes).toHaveValue('新增项目成果');

    await userEvent.click(screen.getByRole('button', { name: '开始匹配' }));

    await waitFor(() => expect(screen.getByText('命中后端开发方向')).toBeInTheDocument());
    const submitted = fetchMock.mock.calls.find(([input]) => requestUrl(input).includes('/api/jobs/match/stream'));
    expect(requestBody<{ resumeText: string }>(submitted?.[1]).resumeText).toBe(
      '我用 Java 和 Spring Boot 做过课程管理系统。\n\n【用户补充】\n新增项目成果',
    );
    expect(notes).toHaveValue('新增项目成果');

    expect(previewCalls).toBe(1);
    expect(screen.getByText('待补强：Redis')).toBeInTheDocument();
  });

  it('renders request error when matching fails', async () => {
    let previewCalls = 0;

    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/resumes/extract-upload-preview')) {
        previewCalls += 1;
        return jsonResponse({
          extractedText: 'resume Java',
          structuredResume: {
            headline: '',
            summary: '',
            skills: ['Java'],
            education: [],
            projects: [],
            experience: [],
            internships: [],
          },
          warnings: [],
          trace: [],
        });
      }
      if (url.includes('/api/jobs/match/stream')) {
        return ndjsonResponse([
          {
            event: 'error',
            message: 'Agent 服务调用失败，请检查 Python 服务是否正常启动',
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<JobMatchPage />);

    await chooseSearchableOption('目标岗位', 'Java后端开发工程师');
    await userEvent.upload(
      screen.getByLabelText('上传简历'),
      new File(['resume'], 'resume.md', { type: 'text/markdown' }),
    );
    await waitFor(() => expect(previewCalls).toBe(1));

    await userEvent.click(screen.getByRole('button', { name: '开始匹配' }));

    await waitFor(() =>
      expect(screen.getByText('Agent 服务调用失败，请检查 Python 服务是否正常启动')).toBeInTheDocument(),
    );
    expect(previewCalls).toBe(1);
  });

  it('supports manual input instead of uploading a resume', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/jobs/search')) {
        return jsonResponse(jobsPayload);
      }
      if (url.includes('/api/jobs/match/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'react.search_jobs',
              status: 'running',
              summary: '正在检索岗位。',
              toolCalls: ['search_jobs'],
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
                  score: 88,
                  summary: '根据手动填写的经历，后端方向匹配度较高。',
                  strengths: ['已覆盖技能：Java'],
                  gapAnalysis: ['待补强：Redis'],
                },
              ],
              trace: [
                {
                  step: 'react.search_jobs',
                  status: 'completed',
                  summary: '岗位检索完成。',
                  toolCalls: ['search_jobs'],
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

    renderWithRouter(<JobMatchPage />);

    await chooseSearchableOption('目标岗位', 'Java后端开发工程师');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), '做过课程管理系统与实验室预约系统。');
    await userEvent.type(screen.getByLabelText('简历内容或补充说明'), '负责接口设计与数据库建模');

    await userEvent.click(screen.getByRole('button', { name: '开始匹配' }));

    await waitFor(() => expect(screen.getByText('根据手动填写的经历，后端方向匹配度较高。')).toBeInTheDocument());
  });
});
