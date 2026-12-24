import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';

import { MessageBubble } from './MessageBubble';
import { renderWithRouter, requestBody, requestUrl } from '@/test-utils';
import type { MessageMeta } from '@/lib/chatContext';
import type { ResumeResponse } from '@/lib/types';

const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();
vi.stubGlobal('fetch', fetchMock);

function completedResume(): ResumeResponse {
  return {
    candidateId: 1,
    baseResumeAssetId: 1,
    targetedResumeAssetId: 2,
    optimizedResumeAssetId: 3,
    status: 'completed',
    structuredResume: {
      headline: '后端学生',
      summary: '',
      skills: ['Java', 'Redis'],
      education: [],
      projects: ['订单系统'],
      experience: [],
      internships: [],
    },
    baseResume: { title: '基础', markdown: '# 基础' },
    targetedResume: { title: '基础', markdown: '# 基础' },
    optimizedResume: { title: '优化终稿', markdown: '# 优化终稿\n\n- 使用 Redis 缓存商品详情。' },
    modifications: [
      { original: '做过缓存', optimized: '使用 Redis 缓存商品详情。', reason: '补充具体场景' },
    ],
    suggestions: ['准备缓存一致性讲解'],
    trace: [],
    warnings: [],
    reviewItems: [],
  };
}

function renderBubble(msg: MessageMeta, onPrefillInput = vi.fn(), onMessageUpdate = vi.fn()) {
  renderWithRouter(
    <MessageBubble
      msg={msg}
      messageIndex={0}
      loading={false}
      sessionId={5}
      resumeText="原始简历"
      profile={{ name: '林同学', targetRole: 'Java 后端', skills: ['Java'] }}
      onAction={vi.fn()}
      onNavigate={vi.fn()}
      onPrefillInput={onPrefillInput}
      onMessageUpdate={onMessageUpdate}
      onStreamTrace={vi.fn()}
    />,
  );
  return { onPrefillInput, onMessageUpdate };
}

describe('MessageBubble resume card', () => {
  beforeEach(() => fetchMock.mockReset());

  it('renders a clean final resume card and offers conversational editing without review checkboxes', async () => {
    const onPrefillInput = vi.fn();
    const msg: MessageMeta = {
      role: 'assistant',
      content: '简历优化完成',
      actions: [{ actionType: 'generate_resume', description: '优化简历' }],
      resumeData: completedResume(),
    };
    renderWithRouter(
      <MessageBubble
        msg={msg}
        messageIndex={0}
        loading={false}
        sessionId={5}
        resumeText="原始简历"
        profile={{ name: '林同学', targetRole: 'Java 后端', skills: ['Java'] }}
        onAction={vi.fn()}
        onNavigate={vi.fn()}
        onPrefillInput={onPrefillInput}
        onMessageUpdate={vi.fn()}
        onStreamTrace={vi.fn()}
      />,
    );

    expect(screen.getAllByText('优化终稿').length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: '继续对话修改' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '同意' })).not.toBeInTheDocument();
    expect(screen.queryByText(/AI 虚构细节/)).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /^修改对照/ }));
    expect(screen.getByText('补充具体场景')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '继续对话修改' }));
    expect(onPrefillInput).toHaveBeenCalledWith('基于当前简历修改：');
  });

  it('auto-finalizes legacy pending review drafts in one click', async () => {
    const payload = completedResume();
    payload.status = 'needs_review';
    payload.optimizedResume = null;
    payload.reviewSessionId = 'legacy-session';
    payload.reviewPreviewResume = { title: '旧草稿', markdown: '# 旧草稿\n\n- 性能提升 99%' };
    payload.reviewItems = [
      {
        id: 'fact-1',
        section: 'fact_check',
        originalSentence: '做过缓存',
        suggestedSentence: '性能提升 99%',
        reason: '无证据',
        status: 'needs_evidence',
        evidence: [],
        riskLevel: 'medium',
        reviewType: 'fact_check',
        index: 0,
      },
    ];
    fetchMock.mockImplementation((input) => {
      if (requestUrl(input).includes('/api/resumes/generate/stream')) {
        return Promise.resolve(
          new Response(`${JSON.stringify({ event: 'result', result: completedResume() })}\n`, {
            headers: { 'Content-Type': 'application/x-ndjson' },
          }),
        );
      }
      return Promise.resolve(Response.json({}));
    });
    const onMessageUpdate = vi.fn();
    renderBubble({ role: 'assistant', content: '旧草稿', resumeData: payload }, vi.fn(), onMessageUpdate);

    await userEvent.click(screen.getByRole('button', { name: '自动整理为终稿' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const submitted = requestBody<{ reviewDecisions: Array<{ decision: string }> }>(fetchMock.mock.calls[0][1]);
    expect(submitted.reviewDecisions).toEqual([{ itemId: 'fact-1', decision: 'reject' }]);
    expect(onMessageUpdate).toHaveBeenCalled();
  });
});
