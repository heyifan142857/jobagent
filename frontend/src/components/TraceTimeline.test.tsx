import { render, screen } from '@testing-library/react';
import { vi } from 'vitest';

import { TraceTimeline } from './TraceTimeline';

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(payload), { status }));
}

describe('TraceTimeline', () => {
  it('uses a user-facing elapsed-time label and never rounds positive work down to zero', () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse({
          llmConfigured: true,
          llmModel: 'test',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        }),
      ),
    );

    render(
      <TraceTimeline
        trace={[
          {
            step: 'agent.tool.get_job_detail',
            status: 'completed',
            summary: '已读取岗位详情：示例公司 - 后端工程师',
            toolCalls: ['get_job_detail'],
            warnings: [],
          },
        ]}
        durationMs={1}
      />,
    );

    expect(screen.getByText('处理耗时 1s')).toBeInTheDocument();
    expect(screen.queryByText(/Worked for/)).not.toBeInTheDocument();
  });

  it('shows missing runtime API notices for every timeline instance', async () => {
    const fetchMock = vi.fn(() =>
      jsonResponse({
        llmConfigured: false,
        llmModel: '',
        zizaiJobsEnabled: true,
        zizaiConfigured: false,
        zizaiMissing: true,
      }),
    );
    vi.stubGlobal('fetch', fetchMock);

    render(
      <div>
        <TraceTimeline
          trace={[
            {
              step: 'agent.plan',
              status: 'completed',
              summary: '完成计划。',
              toolCalls: [],
              warnings: [],
            },
          ]}
        />
        <TraceTimeline trace={[]} emptyMessage="还没有记录。" />
      </div>,
    );

    expect(await screen.findAllByText('未接入大模型 API，当前使用本地启发式模式。')).toHaveLength(2);
    expect(await screen.findAllByText('未配置自在招聘 API，当前使用本地岗位 mock。')).toHaveLength(2);
    expect(screen.getByText('还没有记录。')).toBeInTheDocument();
  });

  it('renders trace metadata for web search activity', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse({
          llmConfigured: true,
          llmModel: 'test',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        }),
      ),
    );

    render(
      <TraceTimeline
        isRunning
        trace={[
          {
            step: 'agent.tool.web_search',
            status: 'completed',
            summary: '联网搜索「AI 工程师趋势」返回 1 条结果',
            toolCalls: ['web_search'],
            warnings: [],
            metadata: {
              query: 'AI 工程师趋势',
              resultCount: 1,
              results: [{ title: 'AI 工程师趋势报告', url: 'https://example.com/report' }],
            },
          },
        ]}
      />,
    );

    expect(await screen.findByText('AI 工程师趋势')).toBeInTheDocument();
    expect(screen.getByText('已找到 1 条结果')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /AI 工程师趋势报告/ });
    expect(link).toHaveAttribute('href', 'https://example.com/report');
  });

  it('renders webpage fetch metadata with a wrapped source link', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse({
          llmConfigured: true,
          llmModel: 'test',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        }),
      ),
    );

    const url = 'https://join.qq.com/post.html?query=p_2,p_1';

    render(
      <TraceTimeline
        isRunning
        trace={[
          {
            step: 'agent.tool.fetch_webpage',
            status: 'completed',
            summary: '已抓取网页「岗位投递 | 腾讯校招」(1212 字符，JS 渲染)',
            toolCalls: ['fetch_webpage'],
            warnings: [],
            metadata: {
              toolName: 'fetch_webpage',
              title: '岗位投递 | 腾讯校招',
              url,
              statusCode: 200,
              contentLength: 1212,
              renderMethod: 'js_fallback',
            },
          },
        ]}
      />,
    );

    expect(await screen.findByText('抓取网页内容')).toBeInTheDocument();
    expect(screen.getByText('岗位投递 | 腾讯校招')).toBeInTheDocument();
    expect(screen.getByText('1212 字符')).toBeInTheDocument();
    expect(screen.getByText('JS 渲染')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: url });
    expect(link).toHaveAttribute('href', url);
    expect(link).toHaveClass('break-all');
  });

  it('shows a running placeholder before backend trace arrives', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse({
          llmConfigured: true,
          llmModel: 'test',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        }),
      ),
    );

    render(
      <TraceTimeline isRunning trace={[]} expectedSteps={[{ step: 'agent.plan', summary: '正在理解你的问题' }]} />,
    );

    expect(screen.getByText('正在理解你的问题')).toBeInTheDocument();
    expect(screen.getByText('处理中')).toBeInTheDocument();
  });

  it('renders empty search metadata as no effective results', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse({
          llmConfigured: true,
          llmModel: 'test',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        }),
      ),
    );

    render(
      <TraceTimeline
        isRunning
        trace={[
          {
            step: 'agent.tool.web_search',
            status: 'warning',
            summary: '联网搜索「不存在的主题」暂时没有找到有效结果',
            toolCalls: ['web_search'],
            warnings: ['暂时没有找到有效结果。'],
            metadata: {
              query: '不存在的主题',
              resultCount: 0,
            },
          },
        ]}
      />,
    );

    expect(await screen.findByText('暂时没有找到有效结果')).toBeInTheDocument();
    expect(screen.getByText('有提醒')).toBeInTheDocument();
  });

  it('uses readable labels for RAG knowledge search steps', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse({
          llmConfigured: true,
          llmModel: 'test',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        }),
      ),
    );

    render(
      <TraceTimeline
        isRunning
        trace={[
          {
            step: 'agent.tool.search_knowledge',
            status: 'warning',
            summary: '知识库检索暂不可用',
            toolCalls: ['search_knowledge'],
            warnings: ['知识库已关闭。'],
            metadata: {
              query: 'malloc 怎么用',
              resultCount: 0,
            },
          },
        ]}
      />,
    );

    expect(await screen.findByText('检索知识库')).toBeInTheDocument();
    expect(screen.getByText('知识库检索')).toBeInTheDocument();
    expect(screen.queryByText('agent.tool.search_knowledge')).not.toBeInTheDocument();
  });

  it('renders interview retrieval metadata with concrete questions and knowledge hits', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        jsonResponse({
          llmConfigured: true,
          llmModel: 'test',
          zizaiJobsEnabled: false,
          zizaiConfigured: false,
          zizaiMissing: false,
        }),
      ),
    );

    render(
      <TraceTimeline
        isRunning
        trace={[
          {
            step: 'interview.next_question',
            status: 'completed',
            summary: '根据本轮回答质量继续追问。',
            toolCalls: ['search_interview_questions', 'search_interview_knowledge'],
            warnings: [],
            metadata: {
              questionBank: {
                query: 'Backend',
                topic: 'spring transaction failed',
                hitCount: 2,
                sampleQuestions: ['事务为什么会失效？', '如何验证代理是否生效？'],
              },
              knowledge: {
                query: 'Backend technical_basic Spring transaction',
                collectionsSearched: ['javaguide'],
                hitCount: 1,
                hits: [
                  {
                    title: 'Spring 事务',
                    section: '事务传播',
                    collection: 'javaguide',
                    score: 0.82,
                    url: 'https://example.com/spring',
                    snippet: '自调用会绕过代理，可能导致事务失效。',
                  },
                ],
              },
            },
          },
        ]}
      />,
    );

    expect((await screen.findAllByText('面试题检索')).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('事务为什么会失效？')).toBeInTheDocument();
    expect(screen.getAllByText('面试知识库检索').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/自调用会绕过代理/)).toBeInTheDocument();
    expect(screen.getByText('score 0.82')).toBeInTheDocument();
  });
});
