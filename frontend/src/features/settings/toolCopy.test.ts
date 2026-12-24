import { describeAgentTool } from './toolCopy';

describe('describeAgentTool', () => {
  it('uses curated Chinese copy instead of LLM prompt text for known tools', () => {
    const result = describeAgentTool({
      name: 'web_search',
      displayName: '联网搜索',
      description: 'When to use: Search the web for latest news. When NOT to use: Job matching.',
    });
    expect(result.summary).toContain('Tavily');
    expect(result.summary).not.toContain('When to use');
    expect(result.useWhen).toContain('最新外部事实');
    expect(result.avoidWhen).toBeTruthy();
  });

  it('extracts clean Chinese sentences from unknown bilingual tool descriptions', () => {
    const result = describeAgentTool({
      name: 'custom_tool',
      displayName: '自定义工具',
      description:
        'When to use: 用户明确要求同步日历事件时使用该工具。This is condition-based retrieval, not personal. When NOT to use: 用户只是想查看时间或日期时，请改用日期工具。',
    });
    expect(result.summary).toBe('用户明确要求同步日历事件时使用该工具。');
    expect(result.useWhen).toBe('用户明确要求同步日历事件时使用该工具。');
    expect(result.avoidWhen).toBe('用户只是想查看时间或日期时，请改用日期工具。');
  });
});
