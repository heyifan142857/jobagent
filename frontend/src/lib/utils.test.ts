import { describe, expect, it } from 'vitest';

import { finalizeTrace } from './utils';
import type { TraceStep } from './types';

describe('finalizeTrace', () => {
  it('uses final server trace as authoritative output', () => {
    const current: TraceStep[] = [
      {
        step: 'agent.tool.search_knowledge',
        status: 'running',
        summary: '正在检索知识库...',
        toolCalls: ['search_knowledge'],
        warnings: [],
      },
    ];
    const finalTrace: TraceStep[] = [
      {
        step: 'agent.answer',
        status: 'completed',
        summary: '回答已生成。',
        toolCalls: [],
        warnings: [],
      },
    ];

    expect(finalizeTrace(current, finalTrace)).toEqual(finalTrace);
  });

  it('settles dangling running steps when final server trace is empty', () => {
    const current: TraceStep[] = [
      {
        step: 'agent.tool.search_knowledge',
        status: 'running',
        summary: '正在检索知识库...',
        toolCalls: ['search_knowledge'],
        warnings: [],
      },
    ];

    expect(finalizeTrace(current, [])).toEqual([
      {
        step: 'agent.tool.search_knowledge',
        status: 'completed',
        summary: '已检索知识库...',
        toolCalls: ['search_knowledge'],
        warnings: [],
      },
    ]);
  });
});
