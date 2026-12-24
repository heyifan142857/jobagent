import { fireEvent, render, screen, waitFor } from '@testing-library/react';

import type { TraceStep } from '@/lib/types';
import { AgentTraceBlock, formatLiveDuration, getCompactMetaPills } from './AgentTraceBlock';

function traceStep(overrides: Partial<TraceStep>): TraceStep {
  return {
    step: 'agent.plan',
    status: 'completed',
    summary: '已制定执行计划。',
    toolCalls: [],
    warnings: [],
    ...overrides,
  };
}

describe('AgentTraceBlock', () => {
  it('formats live durations and compact metadata pills', () => {
    expect(formatLiveDuration(0)).toBe('0.0s');
    expect(formatLiveDuration(1250)).toBe('1.3s');
    expect(formatLiveDuration(65000)).toBe('1m 5s');
    expect(getCompactMetaPills({ query: '前端开发', resultCount: 3, statusCode: 200 })).toEqual([
      { key: 'query', text: '前端开发', mono: true },
      { key: 'count', text: '3 条结果' },
      { key: 'http', text: 'HTTP 200', mono: true },
    ]);
  });

  it('opens during execution with rich tool visuals and toggles per-step raw details', () => {
    const trace = [
      traceStep({
        step: 'agent.tool.web_search',
        status: 'running',
        summary: '正在联网搜索「AI 工程师趋势」…',
        toolCalls: ['web_search'],
        metadata: { query: 'AI 工程师趋势', resultCount: 2 },
      }),
    ];

    const { container } = render(<AgentTraceBlock trace={trace} isRunning />);

    const trigger = screen.getByRole('button', { name: /Agent 正在执行/ });
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getAllByText('联网搜索').length).toBeGreaterThan(0);
    expect(screen.getByText('「AI 工程师趋势」')).toBeInTheDocument();
    expect(container.querySelector('[data-active-step="true"]')).not.toBeNull();

    fireEvent.click(screen.getAllByRole('button', { name: /详情/ })[0]);
    expect(screen.getByText('agent.tool.web_search')).toBeInTheDocument();
    expect(screen.getByText('web_search()')).toBeInTheDocument();
    expect(screen.getByText('已找到 2 条结果')).toBeInTheDocument();
  });

  it('auto-collapses after running finishes and can be reopened', async () => {
    const trace = [
      traceStep({
        step: 'agent.tool.search_jobs',
        status: 'running',
        summary: '正在检索岗位',
        toolCalls: ['search_jobs'],
      }),
    ];

    const { rerender } = render(<AgentTraceBlock trace={trace} isRunning durationMs={null} />);
    const trigger = screen.getByRole('button', { name: /Agent 正在执行/ });
    expect(trigger).toHaveAttribute('aria-expanded', 'true');

    rerender(
      <AgentTraceBlock
        trace={[{ ...trace[0], status: 'completed', summary: '已找到岗位' }]}
        isRunning={false}
        durationMs={3200}
      />,
    );

    await waitFor(() => expect(screen.getByText('处理耗时 4s')).toBeInTheDocument(), { timeout: 2000 });
    await waitFor(
      () => expect(screen.getByRole('button', { name: /处理耗时 4s/ })).toHaveAttribute('aria-expanded', 'false'),
      {
        timeout: 2000,
      },
    );

    fireEvent.click(screen.getByRole('button', { name: /处理耗时 4s/ }));
    expect(screen.getByRole('button', { name: /处理耗时 4s/ })).toHaveAttribute('aria-expanded', 'true');
  });

  it('renders completed trace blocks collapsed by default and supports manual close', () => {
    render(
      <AgentTraceBlock
        trace={[traceStep({ step: 'agent.think', summary: '已完成需求分析' })]}
        isRunning={false}
        durationMs={100}
      />,
    );

    const trigger = screen.getByRole('button', { name: /处理耗时/ });
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText('已完成需求分析')).toBeInTheDocument();
    fireEvent.click(trigger);
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
  });
});
