import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { ToolManagementPage } from './ToolManagementPage';
import { renderWithRouter, requestUrl, requestBody } from '../test-utils';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

vi.stubGlobal('fetch', fetchMock);

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(payload), { status }));
}

describe('ToolManagementPage', () => {
  let confirmSpy: ReturnType<typeof vi.spyOn>;

  beforeEach(() => {
    fetchMock.mockReset();
    confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders Chinese knowledge base rows and toggles collections via switches', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/tools/agent')) {
        return jsonResponse({
          tools: [
            {
              name: 'web_search',
              displayName: '联网搜索',
              description: 'Search the web.',
              category: 'query',
              risk: 'medium',
              tags: ['web', 'external'],
              llmExposed: true,
              requiresConfirmation: false,
              enabled: false,
            },
          ],
        });
      }
      if (url.includes('/api/rag/collections/creference') && init?.method === 'PATCH') {
        expect(init.body).toBe(JSON.stringify({ enabled: false }));
        return jsonResponse({
          collection: {
            name: 'creference',
            enabled: false,
            isDefault: true,
            documentCount: 12,
            description: 'C reference docs',
            topics: ['C', 'stdlib', 'malloc'],
            source: 'cppreference',
            metadata: { kind: 'jobagent_rag' },
          },
        });
      }
      if (url.includes('/api/rag/imports')) {
        return jsonResponse({ tasks: [] });
      }
      if (url.includes('/api/rag/collections')) {
        return jsonResponse({
          collections: [
            {
              name: 'creference',
              enabled: true,
              isDefault: true,
              documentCount: 12,
              description: 'C reference docs',
              topics: ['C', 'stdlib', 'malloc'],
              source: 'cppreference',
              metadata: { kind: 'jobagent_rag' },
            },
          ],
        });
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);

    expect(await screen.findByText('知识库管理')).toBeInTheDocument();
    expect(screen.getByText('creference')).toBeInTheDocument();
    expect(screen.getByText('C reference docs')).toBeInTheDocument();
    expect(screen.getByText(/12 个向量片段/)).toBeInTheDocument();
    expect(screen.getByText('默认')).toBeInTheDocument();
    expect(screen.queryByText('malloc')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '查看知识库 creference 详情' }));
    expect(await screen.findByText('malloc')).toBeInTheDocument();
    expect(screen.getByText(/cppreference/)).toBeInTheDocument();

    const toggle = screen.getByRole('switch', { name: '启用或停用知识库 creference' });
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    await userEvent.click(toggle);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/rag/collections/creference',
        expect.objectContaining({ method: 'PATCH' }),
      );
    });
    expect(screen.getByRole('switch', { name: '启用或停用知识库 creference' })).toHaveAttribute(
      'aria-checked',
      'false',
    );
  });

  it('shows clean tool summaries with expandable scenarios and toggles tools', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/tools/agent/web_search') && init?.method === 'PATCH') {
        return jsonResponse({
          tool: {
            name: 'web_search',
            displayName: '联网搜索',
            description: 'When to use: ...',
            category: 'query',
            risk: 'medium',
            tags: ['web', 'external'],
            llmExposed: true,
            requiresConfirmation: false,
            enabled: true,
          },
        });
      }
      if (url.includes('/api/tools/agent')) {
        return jsonResponse({
          tools: [
            {
              name: 'web_search',
              displayName: '联网搜索',
              description: 'When to use: 查找最新外部事实。When NOT to use: 纯岗位匹配任务。',
              category: 'query',
              risk: 'medium',
              tags: ['web', 'external'],
              llmExposed: true,
              requiresConfirmation: false,
              enabled: false,
            },
          ],
        });
      }
      if (url.includes('/api/rag/imports')) return jsonResponse({ tasks: [] });
      if (url.includes('/api/rag/collections')) return jsonResponse({ collections: [] });
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);

    expect(await screen.findByText('通过 Tavily 联网检索最新资讯、行业趋势、公司动态等实时信息。')).toBeInTheDocument();
    expect(screen.queryByText(/When to use/)).not.toBeInTheDocument();
    expect(screen.queryByText('适用场景')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '查看工具 联网搜索 详情' }));
    expect(await screen.findByText('适用场景')).toBeInTheDocument();
    expect(screen.getByText('不适用场景')).toBeInTheDocument();
    expect(screen.getByText('web_search')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('switch', { name: '启用或停用工具 联网搜索' }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/tools/agent/web_search',
        expect.objectContaining({ method: 'PATCH' }),
      );
    });
    expect(screen.getByRole('switch', { name: '启用或停用工具 联网搜索' })).toHaveAttribute('aria-checked', 'true');
  });

  it('deletes a knowledge base after confirmation', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/tools/agent')) return jsonResponse({ tools: [] });
      if (url.includes('/api/rag/imports')) return jsonResponse({ tasks: [] });
      if (url.includes('/api/rag/collections/creference') && init?.method === 'DELETE') {
        return jsonResponse({ collection: { name: 'creference', deleted: true } });
      }
      if (url.includes('/api/rag/collections')) {
        return jsonResponse({
          collections: [
            {
              name: 'creference',
              enabled: true,
              isDefault: true,
              documentCount: 12,
              description: 'C reference docs',
              topics: [],
              source: 'cppreference',
              metadata: { kind: 'jobagent_rag' },
            },
          ],
        });
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);

    expect(await screen.findByText('creference')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '更多操作 creference' }));
    await userEvent.click(screen.getByRole('button', { name: '删除知识库 creference' }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/rag/collections/creference',
        expect.objectContaining({ method: 'DELETE' }),
      );
    });
    expect(confirmSpy).toHaveBeenCalledWith(expect.stringContaining('creference'));
  });

  it('opens edit mode from the more menu and saves metadata', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/tools/agent')) return jsonResponse({ tools: [] });
      if (url.includes('/api/rag/imports')) return jsonResponse({ tasks: [] });
      if (url.includes('/api/rag/collections/career_docs') && init?.method === 'PATCH') {
        expect(init.body).toBe(JSON.stringify({ description: 'Updated docs', topics: '求职, 简历' }));
        return jsonResponse({
          collection: {
            name: 'career_docs',
            enabled: true,
            isDefault: false,
            documentCount: 4,
            description: 'Updated docs',
            topics: ['求职', '简历'],
            source: 'user_import',
            metadata: { kind: 'jobagent_rag' },
          },
        });
      }
      if (url.includes('/api/rag/collections')) {
        return jsonResponse({
          collections: [
            {
              name: 'career_docs',
              enabled: true,
              isDefault: false,
              documentCount: 4,
              description: 'Career docs',
              topics: ['jobs'],
              source: 'user_import',
              metadata: { kind: 'jobagent_rag' },
            },
          ],
        });
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);

    expect(await screen.findByText('career_docs')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '更多操作 career_docs' }));
    await userEvent.click(screen.getByText('编辑资料 / 重新导入'));
    expect(screen.getByLabelText('知识库名称（英文标识）')).toHaveValue('career_docs');

    await userEvent.clear(screen.getByLabelText('知识库简介'));
    await userEvent.type(screen.getByLabelText('知识库简介'), 'Updated docs');
    await userEvent.clear(screen.getByLabelText('主题标签（逗号分隔）'));
    await userEvent.type(screen.getByLabelText('主题标签（逗号分隔）'), '求职, 简历');
    await userEvent.click(screen.getByRole('button', { name: '保存修改' }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/rag/collections/career_docs',
        expect.objectContaining({ method: 'PATCH' }),
      );
    });
    expect(screen.getByText('Updated docs')).toBeInTheDocument();
  });

  it('shows a Chinese empty state when no knowledge bases exist', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/tools/agent')) return jsonResponse({ tools: [] });
      if (url.includes('/api/rag/imports')) return jsonResponse({ tasks: [] });
      if (url.includes('/api/rag/collections')) return jsonResponse({ collections: [] });
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);
    expect(await screen.findByText('未找到可用知识库')).toBeInTheDocument();
  });

  it('submits a URL knowledge base import from the dialog', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/tools/agent')) return jsonResponse({ tools: [] });
      if (url.includes('/api/rag/imports') && init?.method === 'POST') {
        expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
        expect(requestBody(init)).toEqual({
          collectionName: 'career_docs',
          description: 'Career pages',
          topics: 'jobs, resume',
          rebuild: false,
          urls: ['https://example.com/careers'],
        });
        return jsonResponse(
          {
            task: {
              taskId: 'task-1',
              status: 'queued',
              collectionName: 'career_docs',
              sourceType: 'url',
              totalItems: 1,
              processedItems: 0,
              documentCount: 0,
              chunkCount: 0,
              error: '',
              createdAt: '2026-06-12 10:00:00',
              updatedAt: '2026-06-12 10:00:00',
            },
          },
          202,
        );
      }
      if (url.includes('/api/rag/imports')) return jsonResponse({ tasks: [] });
      if (url.includes('/api/rag/collections')) return jsonResponse({ collections: [] });
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);

    await userEvent.click(await screen.findByRole('button', { name: '导入知识库' }));
    await userEvent.click(screen.getByRole('button', { name: '网页 URL' }));
    await userEvent.type(screen.getByLabelText('知识库名称（英文标识）'), 'career_docs');
    await userEvent.type(screen.getByLabelText('主题标签（逗号分隔）'), 'jobs, resume');
    await userEvent.type(screen.getByLabelText('知识库简介'), 'Career pages');
    await userEvent.type(screen.getByLabelText('网页链接（每行一个）'), 'https://example.com/careers');
    await userEvent.click(screen.getByRole('button', { name: '开始导入' }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith('/api/rag/imports', expect.objectContaining({ method: 'POST' }));
    });
    expect(await screen.findByText('career_docs')).toBeInTheDocument();
    expect(screen.getAllByText('排队中').length).toBeGreaterThan(0);
  });
});
