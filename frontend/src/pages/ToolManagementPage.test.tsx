import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { ToolManagementPage } from './ToolManagementPage';
import { renderWithRouter } from '../test-utils';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

vi.stubGlobal('fetch', fetchMock);

function jsonResponse(payload: unknown, status = 200) {
  return Promise.resolve(new Response(JSON.stringify(payload), { status }));
}

describe('ToolManagementPage', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    vi.spyOn(window, 'confirm').mockReturnValue(true);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders and toggles RAG database collections', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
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

    expect(await screen.findByText('RAG Databases')).toBeInTheDocument();
    expect(screen.getByText('creference')).toBeInTheDocument();
    expect(screen.getByText('C reference docs')).toBeInTheDocument();
    expect(screen.getByText('malloc')).toBeInTheDocument();
    expect(screen.getByText(/12 stored chunks/)).toBeInTheDocument();
    expect(screen.getByText(/cppreference/)).toBeInTheDocument();
    expect(screen.getByText('default')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Toggle RAG database creference' }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/rag/collections/creference',
        expect.objectContaining({ method: 'PATCH' }),
      );
    });
    expect(screen.getByRole('button', { name: 'Toggle RAG database creference' })).toHaveTextContent('Disabled');
  });

  it('deletes a RAG database collection after confirmation', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url.includes('/api/tools/agent')) {
        return jsonResponse({ tools: [] });
      }
      if (url.includes('/api/rag/imports')) {
        return jsonResponse({ tasks: [] });
      }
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
    await userEvent.click(screen.getByRole('button', { name: 'More actions for RAG database creference' }));
    await userEvent.click(screen.getByRole('button', { name: 'Delete RAG database creference' }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/rag/collections/creference',
        expect.objectContaining({ method: 'DELETE' }),
      );
    });
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining('creference'));
  });

  it('opens edit mode from the more menu and saves metadata', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url.includes('/api/tools/agent')) {
        return jsonResponse({ tools: [] });
      }
      if (url.includes('/api/rag/imports')) {
        return jsonResponse({ tasks: [] });
      }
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
    await userEvent.click(screen.getByRole('button', { name: 'More actions for RAG database career_docs' }));
    await userEvent.click(screen.getByRole('button', { name: '编辑/重新导入' }));
    expect(screen.getByLabelText('Collection name（内部 ID）')).toHaveValue('career_docs');

    await userEvent.clear(screen.getByLabelText('Description（说明）'));
    await userEvent.type(screen.getByLabelText('Description（说明）'), 'Updated docs');
    await userEvent.clear(screen.getByLabelText('Topics（主题标签）'));
    await userEvent.type(screen.getByLabelText('Topics（主题标签）'), '求职, 简历');
    await userEvent.click(screen.getByRole('button', { name: '保存修改' }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/rag/collections/career_docs',
        expect.objectContaining({ method: 'PATCH' }),
      );
    });
    expect(screen.getByText('Updated docs')).toBeInTheDocument();
  });

  it('shows an empty state when no RAG databases exist', async () => {
    fetchMock.mockImplementation((input) => {
      const url = String(input);
      if (url.includes('/api/tools/agent')) {
        return jsonResponse({ tools: [] });
      }
      if (url.includes('/api/rag/imports')) {
        return jsonResponse({ tasks: [] });
      }
      if (url.includes('/api/rag/collections')) {
        return jsonResponse({ collections: [] });
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);

    expect(await screen.findByText('No RAG databases found in the configured Chroma store.')).toBeInTheDocument();
  });

  it('submits a URL RAG import from the dialog', async () => {
    fetchMock.mockImplementation((input, init) => {
      const url = String(input);
      if (url.includes('/api/tools/agent')) {
        return jsonResponse({ tools: [] });
      }
      if (url.includes('/api/rag/imports') && init?.method === 'POST') {
        expect(init.headers).toEqual({ 'Content-Type': 'application/json' });
        expect(JSON.parse(String(init.body))).toEqual({
          collectionName: 'career_docs',
          description: 'Career pages',
          topics: 'jobs, resume',
          rebuild: false,
          urls: ['https://example.com/careers'],
        });
        return jsonResponse({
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
        }, 202);
      }
      if (url.includes('/api/rag/imports')) {
        return jsonResponse({ tasks: [] });
      }
      if (url.includes('/api/rag/collections')) {
        return jsonResponse({ collections: [] });
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ToolManagementPage />);

    await userEvent.click(await screen.findByRole('button', { name: 'Import Database' }));
    await userEvent.click(screen.getByRole('button', { name: '网页 URL' }));
    await userEvent.type(screen.getByLabelText('Collection name（内部 ID）'), 'career_docs');
    await userEvent.type(screen.getByLabelText('Topics（主题标签）'), 'jobs, resume');
    await userEvent.type(screen.getByLabelText('Description（说明）'), 'Career pages');
    await userEvent.type(screen.getByLabelText('网页 URL'), 'https://example.com/careers');
    await userEvent.click(screen.getByRole('button', { name: '开始导入' }));

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        '/api/rag/imports',
        expect.objectContaining({ method: 'POST' }),
      );
    });
    expect(screen.getByText('career_docs')).toBeInTheDocument();
    expect(screen.getAllByText('排队中').length).toBeGreaterThan(0);
  });
});
