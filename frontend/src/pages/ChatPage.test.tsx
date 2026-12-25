import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';

import { ChatPage } from './ChatPage';
import { renderWithRouter, requestUrl, requestBody } from '../test-utils';
import { ChatProvider } from '../lib/chatContext';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

vi.stubGlobal('fetch', fetchMock);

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

function controlledNdjsonResponse(status = 200) {
  const encoder = new TextEncoder();
  let controller: ReadableStreamDefaultController<Uint8Array> | null = null;
  const response = Promise.resolve(
    new Response(
      new ReadableStream({
        start(streamController) {
          controller = streamController;
        },
      }),
      {
        status,
        headers: { 'Content-Type': 'application/x-ndjson' },
      },
    ),
  );
  return {
    response,
    send(event: unknown) {
      controller?.enqueue(encoder.encode(`${JSON.stringify(event)}\n`));
    },
    close() {
      controller?.close();
    },
  };
}

describe('ChatPage', () => {
  beforeEach(() => {
    fetchMock.mockReset();
    sessionStorage.clear();
    vi.restoreAllMocks();
  });

  it('continues a resume edit with selected and typed facts, retaining the target and skipping stale answers', async () => {
    let submitted: unknown;
    const context = { targetRole: '后端工程师', targetJobId: 'job-002', editInstructions: '突出缓存成果' };
    const resume = {
      status: 'needs_input', chatContext: context,
      baseResume: { title: '基础版', markdown: '缓存项目' },
      structuredResume: { skills: ['Redis'], projects: ['缓存项目'], summary: '' },
      needsUserInput: ['results', 'responsibilities', 'techStack'].map((field, i) => ({
        answerOptions: i === 0 ? ['通过缓存一致性验证'] : [],
        followUpPrompts: i === 0 ? ['补充缓存命中率或接口耗时'] : [],
        id: 'q' + i, message: '确认' + field, fields: [field], projectKey: 'outline:0', projectIndex: 0,
      })),
    };
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/stream')) {
        return ndjsonResponse([{ event: 'result', result: { message: '请确认', resume, trace: [], warnings: [] } }]);
      }
      if (url.includes('/api/resumes/generate/stream')) {
        submitted = requestBody(init);
        return ndjsonResponse([{ event: 'result', result: {
          ...resume, status: 'completed', optimizedResume: { title: '缓存优化稿', markdown: '通过缓存一致性验证' },
          trace: [], warnings: [], needsUserInput: [],
        } }]);
      }
      return jsonResponse([]);
    });
    renderWithRouter(<ChatPage />);
    await userEvent.type(await screen.findByPlaceholderText(/告诉我你想做什么/), '突出缓存成果{Enter}');
    await userEvent.click(await screen.findByRole('radio', { name: '补充缓存命中率或接口耗时' }));
    expect(screen.getByText('下一题')).toBeDisabled();
    expect(screen.getByLabelText('填写补充内容')).toHaveValue('');
    expect(screen.queryByText('项目已上线使用')).not.toBeInTheDocument();
    await userEvent.click(screen.getByLabelText('通过缓存一致性验证'));
    await userEvent.click(screen.getByText('下一题'));
    await userEvent.type(screen.getByLabelText('填写补充内容'), '设计缓存键');
    await userEvent.click(screen.getByText('下一题'));
    await userEvent.type(screen.getByLabelText('填写补充内容'), '待核实');
    await userEvent.click(screen.getByLabelText('不添加新的技术'));
    await userEvent.click(screen.getByText('确认并改写'));
    expect(await screen.findByText('缓存优化稿')).toBeInTheDocument();
    expect(submitted).toMatchObject({
      candidate: { targetRole: context.targetRole }, targetJobId: context.targetJobId, editInstructions: context.editInstructions, planMode: 'continue', autoReview: true,
      clarifications: [
        { questionId: 'q0', field: 'results', answer: '通过缓存一致性验证', projectIndex: 0 },
        { questionId: 'q1', field: 'responsibilities', answer: '设计缓存键', projectIndex: 0 },
      ],
    });
  });

  it('returns the confirmation ID of the clicked tool action', async () => {
    const action = { actionType: 'confirm_tool:match_jobs', confirmationId: 'one-use', description: '确认匹配' };
    const requests: unknown[] = [];
    fetchMock.mockImplementation((input, init) => {
      if (!requestUrl(input).includes('/api/chat/stream')) return jsonResponse([]);
      requests.push(requestBody(init));
      return ndjsonResponse([
        {
          event: 'result',
          result: {
            message: '请确认',
            actions: requests.length === 1 ? [action] : [],
            trace: [],
            warnings: [],
          },
        },
      ]);
    });
    renderWithRouter(<ChatPage />);
    await userEvent.type(await screen.findByPlaceholderText(/告诉我你想做什么/), '帮我匹配{Enter}');
    await userEvent.click(await screen.findByRole('button', { name: '确认匹配' }));
    await waitFor(() =>
      expect(requests[1]).toMatchObject({
        confirmedAction: { actionType: action.actionType, confirmationId: action.confirmationId },
      }),
    );
  });

  it('clears all sessions only after confirmation and keeps chat visible on failure', async () => {
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true);
    const deletes: string[] = [];
    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (init?.method === 'DELETE') {
        deletes.push(new URL(url, window.location.href).pathname);
        return deletes.length === 1 ? jsonResponse({}, 500) : jsonResponse({ deletedCount: 34 });
      }
      if (url.includes('/api/chat/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              message: '要清空的聊天记录',
              actions: [],
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse([]);
    });
    renderWithRouter(<ChatPage />);
    await userEvent.type(await screen.findByPlaceholderText(/告诉我你想做什么/), '你好{Enter}');
    await screen.findByText('要清空的聊天记录');
    const button = screen.getByRole('button', { name: '删除所有会话' });
    await userEvent.click(button);
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('归档'));
    expect(deletes).toHaveLength(0);
    await userEvent.click(button);
    await screen.findByText('删除所有会话失败，请重试。');
    expect(screen.getByText('要清空的聊天记录')).toBeInTheDocument();
    await userEvent.click(button);
    await waitFor(() => expect(screen.queryByText('要清空的聊天记录')).not.toBeInTheDocument());
    expect(deletes).toEqual(['/api/chat/sessions', '/api/chat/sessions']);
  });

  it('renders assistant Markdown instead of plain text', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/chat/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              message: [
                '## 匹配建议',
                '',
                '- **岗位**：前端开发工程师',
                '',
                '| 维度 | 建议 |',
                '| --- | --- |',
                '| 技能 | React |',
                '',
                '```ts',
                'const ok = true;',
                '```',
              ].join('\n'),
              actions: [],
              match: null,
              resume: null,
              interview: null,
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ChatPage />);

    const input = await screen.findByPlaceholderText(/告诉我你想做什么/);
    await userEvent.type(input, '给我建议');
    await userEvent.keyboard('{Enter}');

    await waitFor(() => expect(screen.getByRole('heading', { level: 2, name: '匹配建议' })).toBeInTheDocument());
    expect(screen.getByText('岗位')).toBeInTheDocument();
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.getByText(/const ok = true/)).toBeInTheDocument();
  });

  it('renders assistant deltas before replacing them with the final rich message', async () => {
    let stream: ReturnType<typeof controlledNdjsonResponse> | null = null;
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/chat/stream')) {
        stream = controlledNdjsonResponse();
        return stream.response;
      }
      return jsonResponse({ llmConfigured: true, zizaiMissing: false });
    });

    renderWithRouter(<ChatPage />);

    const input = await screen.findByPlaceholderText(/告诉我你想做什么/);
    await userEvent.type(input, '给我建议');
    await userEvent.keyboard('{Enter}');

    await waitFor(() => expect(stream).not.toBeNull());
    expect(await screen.findByLabelText('正在生成回复')).toBeInTheDocument();

    act(() => {
      stream?.send({ event: 'delta', delta: '第一段' });
    });
    expect(await screen.findByText('第一段')).toBeInTheDocument();
    expect(screen.queryByLabelText('正在生成回复')).not.toBeInTheDocument();

    act(() => {
      stream?.send({ event: 'delta', delta: '，第二段' });
    });
    expect(await screen.findByText('第一段，第二段')).toBeInTheDocument();

    act(() => {
      stream?.send({
        event: 'result',
        result: {
          message: '完整回复',
          actions: [{ actionType: 'match_jobs', description: '岗位匹配' }],
          match: null,
          resume: null,
          interview: null,
          trace: [],
          warnings: [],
        },
      });
      stream?.close();
    });

    expect(await screen.findByText('完整回复')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /岗位匹配/ }).length).toBeGreaterThan(0);
    expect(screen.queryByText('第一段，第二段')).not.toBeInTheDocument();
  });

  it('renders web search sources as clickable links when the answer has no inline links', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/chat/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              message: '搜索到了几个结论，核心是 AI 工程师更看重复合技能和项目落地。',
              actions: [],
              match: null,
              resume: null,
              interview: null,
              trace: [],
              warnings: [],
              sources: [
                {
                  id: 1,
                  title: 'AI 工程师趋势报告',
                  url: 'https://example.com/ai-engineer-report',
                  snippet: 'AI 工程师岗位趋势摘要',
                },
              ],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ChatPage />);

    const input = await screen.findByPlaceholderText(/告诉我你想做什么/);
    await userEvent.type(input, '搜索 AI 工程师趋势');
    await userEvent.keyboard('{Enter}');

    expect(await screen.findByText('参考来源')).toBeInTheDocument();
    const link = screen.getByRole('link', { name: /AI 工程师趋势报告/ });
    expect(link).toHaveAttribute('href', 'https://example.com/ai-engineer-report');
  });

  it('does not render the fallback source list when inline citation links are clickable', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/chat/stream')) {
        return ndjsonResponse([
          {
            event: 'result',
            result: {
              message: [
                '根据搜索结果，以下是趋势摘要。',
                '',
                '重复性创意执行岗位下降明显 [[^4]](<https://example.com/4>)。',
              ].join('\n'),
              actions: [],
              match: null,
              resume: null,
              interview: null,
              trace: [],
              warnings: [],
              sources: [
                { id: 1, title: '来源一', url: 'https://example.com/1' },
                { id: 2, title: '来源二', url: 'https://example.com/2' },
                { id: 3, title: '来源三', url: 'https://example.com/3' },
                { id: 4, title: '来源四', url: 'https://example.com/4' },
              ],
            },
          },
        ]);
      }
      return jsonResponse({ message: 'unexpected request' }, 500);
    });

    renderWithRouter(<ChatPage />);

    const input = await screen.findByPlaceholderText(/告诉我你想做什么/);
    await userEvent.type(input, '搜索 AI 工程师趋势');
    await userEvent.keyboard('{Enter}');

    const inlineCitation = await screen.findByRole('link', { name: /^\[4\]$/ });
    expect(inlineCitation).toHaveAttribute('href', 'https://example.com/4');
    expect(screen.queryByText('参考来源')).not.toBeInTheDocument();
  });

  it('shows Agent trace inline in the assistant turn and collapses it when streaming completes', async () => {
    const stream = controlledNdjsonResponse();
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/chat/stream')) {
        return stream.response;
      }
      return jsonResponse([]);
    });

    renderWithRouter(<ChatPage />);

    expect(screen.queryByRole('heading', { name: 'Agent 过程' })).not.toBeInTheDocument();
    const input = await screen.findByPlaceholderText(/告诉我你想做什么/);
    await userEvent.type(input, '帮我查一下岗位趋势{Enter}');

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    act(() => {
      stream.send({
        event: 'trace',
        traceStep: {
          step: 'agent.tool.web_search',
          status: 'completed',
          summary: '联网搜索「岗位趋势」返回 3 条结果',
          toolCalls: ['web_search'],
          warnings: [],
          metadata: { query: '岗位趋势', resultCount: 3 },
        },
      });
    });

    expect((await screen.findAllByText('联网搜索「岗位趋势」返回 3 条结果')).length).toBeGreaterThan(0);
    const runningTrigger = screen.getByRole('button', { name: /Agent 正在执行/ });
    expect(runningTrigger).toHaveAttribute('aria-expanded', 'true');

    act(() => {
      stream.send({
        event: 'result',
        result: {
          message: '这是岗位趋势结论。',
          actions: [],
          match: null,
          resume: null,
          interview: null,
          trace: [
            {
              step: 'agent.tool.web_search',
              status: 'completed',
              summary: '联网搜索「岗位趋势」返回 3 条结果',
              toolCalls: ['web_search'],
              warnings: [],
              metadata: { query: '岗位趋势', resultCount: 3 },
            },
          ],
          warnings: [],
        },
      });
      stream.close();
    });

    expect(await screen.findByText('这是岗位趋势结论。')).toBeInTheDocument();
    await waitFor(
      () => expect(screen.getByRole('button', { name: /处理耗时/ })).toHaveAttribute('aria-expanded', 'false'),
      {
        timeout: 2000,
      },
    );
    expect(screen.getByRole('button', { name: /处理耗时/ })).toHaveTextContent('1 个执行步骤 · 1 次工具调用');
  });

  it('keeps the last chat duration after leaving and returning to the chat tab', async () => {
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([]);
      }
      if (url.includes('/api/chat/stream')) {
        return ndjsonResponse([
          {
            event: 'trace',
            traceStep: {
              step: 'agent.intent_gate',
              status: 'completed',
              summary: '识别完成',
              toolCalls: [],
              warnings: [],
            },
          },
          {
            event: 'result',
            result: {
              message: '看到了，要不要优化？',
              actions: [],
              match: null,
              resume: null,
              interview: null,
              trace: [],
              warnings: [],
            },
          },
        ]);
      }
      return jsonResponse({ llmConfigured: true, zizaiMissing: false });
    });

    function Harness() {
      const [showChat, setShowChat] = useState(true);
      return (
        <MemoryRouter>
          <ChatProvider>
            <button type="button" onClick={() => setShowChat((value) => !value)}>
              切换页面
            </button>
            {showChat ? <ChatPage /> : <div>岗位匹配页面</div>}
          </ChatProvider>
        </MemoryRouter>
      );
    }

    render(<Harness />);

    const input = await screen.findByPlaceholderText(/告诉我你想做什么/);
    await userEvent.type(input, '你看得到我的简历吗');
    await userEvent.keyboard('{Enter}');

    const durationLabel = await screen.findByText(/处理耗时 \d+s/);
    expect(durationLabel).not.toHaveTextContent('处理耗时 0s');
    const durationText = durationLabel.textContent ?? '';

    await userEvent.click(screen.getByRole('button', { name: '切换页面' }));
    expect(screen.getByText('岗位匹配页面')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: '切换页面' }));
    expect(await screen.findByText(durationText)).toBeInTheDocument();
  });

  it('shows library default resume source and supports manual switch and session-only unbind', async () => {
    sessionStorage.setItem('jobagent_chat_state', JSON.stringify({ sessionId: 7 }));
    const putBodies: Array<{ mode: string; assetId?: number }> = [];

    function sessionDetail(input: { mode: string; assetId?: number }) {
      const isNone = input.mode === 'none';
      const assetId = input.mode === 'manual' ? (input.assetId ?? 2) : isNone ? null : 1;
      const fileName = assetId === 2 ? 'other.pdf' : assetId === 1 ? 'default.pdf' : undefined;
      const text = isNone ? null : assetId === 2 ? '外企简历正文' : '默认简历正文';
      return {
        id: 7,
        sessionId: 7,
        title: '测试会话',
        summary: '',
        createdAt: '',
        updatedAt: '',
        messages: [],
        completedWorkflows: [],
        resumeText: text,
        activeResumeAssetId: assetId,
        resumeBindingMode: input.mode,
        displayProfile: {
          name: '同学',
          targetRole: '后端工程师',
          skills: [],
          resumeUploaded: !isNone,
          uploadFileName: fileName,
          memorySummary: '',
        },
      };
    }

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/resumes')) {
        return jsonResponse([
          { id: 1, title: '默认简历', fileName: 'default.pdf', sourceType: 'UPLOAD', isDefault: true, createdAt: '' },
          { id: 2, title: '外企简历', fileName: 'other.pdf', sourceType: 'UPLOAD', isDefault: false, createdAt: '' },
        ]);
      }
      if (url.includes('/api/memory/pending')) return jsonResponse({ items: [] });
      if (url.includes('/api/memory/config')) {
        return jsonResponse({ config: { shared_memory: true, profile_write: true } });
      }
      if (url.includes('/api/chat/sessions/7/resume') && init?.method === 'PUT') {
        const body = requestBody<{ mode: string; assetId?: number }>(init);
        putBodies.push(body);
        return jsonResponse(sessionDetail(body));
      }
      if (url.includes('/api/chat/sessions/7')) {
        return jsonResponse(sessionDetail({ mode: 'auto' }));
      }
      if (url.includes('/api/chat/sessions')) return jsonResponse([]);
      return jsonResponse([]);
    });

    renderWithRouter(<ChatPage />);

    const select = await screen.findByLabelText('当前对话简历');
    expect(await screen.findByText('简历库默认')).toBeInTheDocument();
    expect(screen.getByText('已就绪「default.pdf」')).toBeInTheDocument();
    expect(select).toHaveValue('__auto__');

    await userEvent.selectOptions(select, '__none__');
    await waitFor(() => expect(putBodies[0]).toEqual({ mode: 'none' }));
    expect(await screen.findByText('当前对话不使用简历')).toBeInTheDocument();
    expect(select).toHaveValue('__none__');

    await userEvent.selectOptions(select, 'asset:2');
    await waitFor(() => expect(putBodies[1]).toEqual({ mode: 'manual', assetId: 2 }));
    expect(await screen.findByText('已就绪「other.pdf」')).toBeInTheDocument();
    expect(screen.getByText('当前会话专用')).toBeInTheDocument();
    expect(select).toHaveValue('asset:2');
  });

  it('shows clean completed resume card and prefills chat continuation instruction', async () => {
    sessionStorage.setItem('jobagent_chat_state', JSON.stringify({ sessionId: 7 }));
    const resumeResult = {
      status: 'completed',
      structuredResume: { headline: '后端', summary: '', skills: ['Java'], education: [], projects: ['订单'], experience: [], internships: [] },
      baseResume: { title: '基础', markdown: '# 基础' },
      targetedResume: { title: '基础', markdown: '# 基础' },
      optimizedResume: { title: '对话里的优化终稿', markdown: '# 对话里的优化终稿\n\n- 使用 Redis 优化缓存。' },
      suggestions: [], modifications: [], reviewItems: [], trace: [], warnings: [],
    };
    fetchMock.mockImplementation((input) => {
      const url = requestUrl(input);
      if (url.includes('/api/resumes')) return jsonResponse([]);
      if (url.includes('/api/memory/config')) return jsonResponse({ config: { shared_memory: true, profile_write: true } });
      if (url.includes('/api/chat/sessions/7')) {
        return jsonResponse({
          id: 7, sessionId: 7, title: '简历会话', summary: '', createdAt: '', updatedAt: '',
          messages: [{ role: 'assistant', content: '已优化完成' }], completedWorkflows: [],
          resumeText: resumeResult.optimizedResume.markdown, resumeResult,
          displayProfile: { name: '同学', targetRole: 'Java 后端', skills: [], resumeUploaded: true, uploadFileName: 'a.md', memorySummary: '' },
        });
      }
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([{ id: 7, sessionId: 7, title: '简历会话', summary: '', createdAt: '', updatedAt: '', messageCount: 1 }]);
      }
      return jsonResponse([]);
    });

    renderWithRouter(<ChatPage />);
    expect((await screen.findAllByText('对话里的优化终稿')).length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: '同意' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '继续对话修改' }));
    expect(screen.getByPlaceholderText(/简历已上传|告诉我你想做什么/)).toHaveValue('基于当前简历修改：');
  });

  it('renders redesigned session cards with active badge, time and working pin/rename actions', async () => {
    sessionStorage.setItem('jobagent_chat_state', JSON.stringify({ sessionId: 11 }));
    const s11 = {
      id: 11,
      title: '已激活的前端岗位讨论',
      summary: '聊聊 React 匹配',
      pinnedAt: '2026-12-25T09:00:00Z',
      createdAt: '2026-12-25T08:00:00Z',
      updatedAt: new Date().toISOString(),
    };
    const s12 = {
      id: 12,
      title: 'Java 后端简历优化',
      summary: '',
      pinnedAt: null,
      createdAt: '',
      updatedAt: '',
    };
    const patches: Array<{ url: string; body: unknown }> = [];

    function detail(id: number) {
      const item = id === 11 ? s11 : s12;
      return {
        ...item,
        sessionId: id,
        messages: [],
        completedWorkflows: [],
        resumeText: '',
        displayProfile: { name: '同学', targetRole: '', skills: [], resumeUploaded: false, memorySummary: '' },
      };
    }

    fetchMock.mockImplementation((input, init) => {
      const url = requestUrl(input);
      if (url.includes('/api/resumes')) return jsonResponse([]);
      if (url.includes('/api/memory/config')) {
        return jsonResponse({ config: { shared_memory: true, profile_write: true } });
      }
      if (url.includes('/api/memory/pending')) return jsonResponse({ items: [] });
      if (url.endsWith('/api/chat/sessions/11') || url.endsWith('/api/chat/sessions/12')) {
        const id = url.endsWith('/11') ? 11 : 12;
        if (init?.method === 'PATCH') {
          const body = requestBody<{ title?: string; pinned?: boolean }>(init);
          patches.push({ url, body });
          if (body.title) (id === 11 ? s11 : s12).title = body.title;
          return jsonResponse(detail(id));
        }
        return jsonResponse(detail(id));
      }
      if (url.includes('/api/chat/sessions')) {
        return jsonResponse([s11, s12]);
      }
      return jsonResponse([]);
    });

    renderWithRouter(<ChatPage />);

    expect(await screen.findByText('已激活的前端岗位讨论')).toBeInTheDocument();
    expect(screen.getByText('Java 后端简历优化')).toBeInTheDocument();
    expect(screen.getByText('当前')).toBeInTheDocument();
    expect(screen.getByText('聊聊 React 匹配')).toBeInTheDocument();
    expect(screen.getByText('会话 #12')).toBeInTheDocument();
    expect(screen.getAllByTitle('重命名会话')).toHaveLength(2);
    expect(screen.getAllByTitle('归档会话')).toHaveLength(2);
    expect(screen.getAllByTitle('删除会话')).toHaveLength(2);
    expect(screen.getByTitle('取消置顶')).toBeInTheDocument();
    expect(screen.getByTitle('置顶会话')).toBeInTheDocument();
    expect(screen.getAllByTitle('删除会话')[0].closest('.session-card-actions')).not.toBeNull();
    expect(screen.getAllByTitle('删除会话')[0].closest('.session-item')).not.toBeNull();

    await userEvent.click(screen.getByTitle('置顶会话'));
    await waitFor(() => expect(patches).toContainEqual(expect.objectContaining({ body: { pinned: true } })));

    const renameButtons = screen.getAllByTitle('重命名会话');
    await userEvent.click(renameButtons[1]);
    const input = screen.getByDisplayValue('Java 后端简历优化');
    await userEvent.clear(input);
    await userEvent.type(input, '后端专项讨论{Enter}');
    await waitFor(() => expect(patches.some((p) => JSON.stringify(p.body).includes('后端专项讨论'))).toBe(true));
  });
});
