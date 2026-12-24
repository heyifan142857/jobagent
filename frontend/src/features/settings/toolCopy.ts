import type { AgentToolInfo } from '@/lib/types';

export type ToolCopy = {
  title: string;
  summary: string;
  useWhen: string;
  avoidWhen: string;
};

type ToolCopyEntry = Omit<ToolCopy, 'title'> & { title?: string };

const KNOWN_TOOL_COPY: Record<string, ToolCopyEntry> = {
  match_jobs: {
    summary: '根据你的简历、技能和求职偏好推荐匹配岗位，并给出匹配度分析。',
    useWhen: '需要按个人画像推荐岗位、比较岗位契合度或对候选职位排序时。',
    avoidWhen: '只想按明确的公司、城市或关键词查找在招职位时（优先用「外部岗位检索」）。',
  },
  generate_resume: {
    summary: '结合当前会话与目标岗位要求，生成定制简历草稿并支持逐项审阅修改。',
    useWhen: '已有简历基础或明确的目标岗位，需要针对性改写和润色经历表达时。',
    avoidWhen: '只想提取上传文件的文字，或已经拿到草稿仅需微调单句时。',
  },
  start_interview: {
    summary: '围绕目标岗位和你的简历背景，启动多轮模拟面试与回答点评。',
    useWhen: '准备进入岗位专项练习、项目深挖或技术基础问答时。',
    avoidWhen: '只是想先浏览面试题库或面经资料时。',
  },
  search_jobs: {
    summary: '按关键词和技能偏好，在本地岗位示例库中检索职位。',
    useWhen: '演示、测试或离线环境下快速查找本地岗位数据时。',
    avoidWhen: '查找真实在招岗位时（建议用「外部岗位检索」）。',
  },
  get_job_detail: {
    summary: '根据岗位 ID 读取单个职位的详细信息。',
    useWhen: '已经确定具体岗位，需要查看完整职责、要求和薪资信息时。',
    avoidWhen: '尚未找到岗位或没有岗位 ID 时（请先搜索岗位）。',
  },
  search_external_jobs: {
    summary: '按城市、公司、岗位或技术栈，检索外部招聘平台的真实在招职位。',
    useWhen: '寻找真实在招岗位，或按公司、城市、行业等明确条件查职位时（需配置自在招聘 API）。',
    avoidWhen: '希望基于个人画像做综合匹配评分时（用「岗位匹配」）。',
  },
  fetch_job_jd: {
    title: '拉取岗位 JD',
    summary: '获取指定岗位的完整招聘 JD（职位描述），并生成结构化岗位快照。',
    useWhen: '需要完整 JD 原文，用于简历针对性改写或深度岗位分析时。',
    avoidWhen: '只需要岗位名称、公司等简要信息时（用「岗位详情」更轻量）。',
  },
  apply_zizai_job: {
    summary: '向自在招聘平台提交指定岗位的求职申请（每次投递前都需你确认）。',
    useWhen: '你已明确决定投递某个自在招聘岗位时。',
    avoidWhen: '仍在比较岗位或尚未确认投递意向时。',
  },
  search_interview_experiences: {
    summary: '检索真实面试经验、公司面试流程与面经分享。',
    useWhen: '想了解目标公司的面试轮次、流程风格或过来人的面试经验时。',
    avoidWhen: '想直接找具体技术题目练习时（用「面试题检索」）。',
  },
  search_interview_questions: {
    summary: '按岗位方向或知识主题检索常见面试题目与练习题。',
    useWhen: '准备技术基础题、项目问答或专项面试练习时。',
    avoidWhen: '查询公司整体面试流程或面经故事时（用「面经检索」）。',
  },
  search_interview_knowledge: {
    title: '面试官知识库',
    summary: '检索用于出题、提问设计与评价参考的专业知识，服务于面试官视角。',
    useWhen: '生成面试计划、设计追问问题或制定答案评价标准时。',
    avoidWhen: '求职者直接查练习题时（优先用「面试题检索」或「知识库检索」）。',
  },
  search_knowledge: {
    summary: '在已导入的知识库中检索稳定的技术概念、函数用法与规范文档。',
    useWhen: '询问知识库已覆盖的编程概念、标准库用法或内部文档内容时。',
    avoidWhen: '询问最新新闻、实时岗位或外部动态时（用「联网搜索」）。',
  },
  web_search: {
    summary: '通过 Tavily 联网检索最新资讯、行业趋势、公司动态等实时信息。',
    useWhen: '需要最新外部事实、行业新闻、时效性数据或公司近况时。',
    avoidWhen: '本地知识库已覆盖的稳定编程知识，或纯岗位匹配任务。',
  },
  fetch_webpage: {
    summary: '读取指定网页 URL 的正文内容，支持静态抓取与 JS 渲染兜底。',
    useWhen: '你提供了具体网页链接，想让 Agent 阅读、总结或提取内容时。',
    avoidWhen: '只有搜索关键词、还没有明确网页链接时（先用「联网搜索」）。',
  },
  get_current_date: {
    summary: '获取当前日期与时间，辅助判断信息的时效性。',
    useWhen: '需要确认今天日期、计算时间范围或判断招聘信息的发布时间时。',
    avoidWhen: '普通问答不涉及日期与时间时无需调用。',
  },
  read_portrait: {
    summary: '读取当前会话中已保存的个人画像摘要。',
    useWhen: '需要确认本会话已记录的目标岗位、技能或偏好时。',
    avoidWhen: '需要跨会话的长期档案时（用「读取长期画像」）。',
  },
  read_user_profile: {
    title: '读取长期画像',
    summary: '读取跨会话沉淀的长期用户档案与历史求职偏好。',
    useWhen: '希望结合过往对话形成的长期画像提供个性化建议时。',
    avoidWhen: '你已在对话或设置中关闭跨会话记忆读取时。',
  },
  propose_profile_update: {
    summary: '生成长期档案的修改建议，先交给你确认而不立即写入。',
    useWhen: '对话中出现值得长期保留的新目标、技能或偏好变化时。',
    avoidWhen: '仅需修改本轮会话的临时上下文时。',
  },
  commit_profile_update: {
    summary: '在你确认后，将档案更新建议正式写入长期档案并记录变更。',
    useWhen: '已有待生效的画像更新建议，且你明确同意保存时。',
    avoidWhen: '尚未获得你确认的画像变更。',
  },
  update_portrait: {
    summary: '更新当前会话内的用户画像信息（不影响跨会话长期档案）。',
    useWhen: '本轮对话明确了目标岗位或偏好，需要同步到当前会话上下文时。',
    avoidWhen: '希望持久保存到未来所有会话时。',
  },
  list_artifacts: {
    summary: '列出当前会话已上传的文件与上下文产物清单（仅基本信息）。',
    useWhen: '需要确认当前会话里有哪些简历或文档文件可用时。',
    avoidWhen: '已知具体文件 ID 并需要读取正文时（用「读取会话文件」）。',
  },
  read_artifact: {
    title: '读取会话文件',
    summary: '按文件 ID 读取会话中某个文件或上下文产物的完整内容。',
    useWhen: '需要引用已上传的简历或文档原文进行分析时。',
    avoidWhen: '还不知道文件 ID 时（先用「查看会话文件」）。',
  },
};

const CATEGORY_COPY: Record<string, { label: string; description: string }> = {
  workflow: { label: '核心流程', description: '触发岗位匹配、简历优化与模拟面试三大求职流程' },
  query: { label: '检索查询', description: '搜索岗位、面经、题库、网页与已导入的知识库' },
  memory: { label: '记忆档案', description: '读写会话画像、跨会话长期档案与已上传文件' },
  utility: { label: '基础工具', description: '日期时间等通用辅助能力' },
  other: { label: '其他工具', description: '其他未归类的扩展工具' },
};

export const CATEGORY_ORDER = ['workflow', 'query', 'memory', 'utility', 'other'];

export function categoryCopy(category: string): { label: string; description: string } {
  return CATEGORY_COPY[category] ?? CATEGORY_COPY.other;
}

function isMostlyChinese(text: string): boolean {
  const cjk = (text.match(/[\u4e00-\u9fa5]/g) ?? []).length;
  const latin = (text.match(/[A-Za-z]/g) ?? []).length;
  return cjk >= 8 && cjk / Math.max(1, cjk + latin) >= 0.4;
}

function chineseSentences(text: string, limit: number): string {
  return text
    .split(/。+/)
    .map((part) => part.replace(/^[\s·,，;；:：-]+/, '').trim())
    .filter((part) => isMostlyChinese(part))
    .slice(0, limit)
    .map((part) => `${part.replace(/[，,；;\s]+$/, '')}。`)
    .join('');
}

export function describeAgentTool(tool: Pick<AgentToolInfo, 'name' | 'displayName' | 'description'>): ToolCopy {
  const known = KNOWN_TOOL_COPY[tool.name];
  const fallbackTitle = (tool.displayName || tool.name).replace(/JD/g, ' JD').replace(/\s+/g, ' ').trim();
  const title = (known?.title ?? fallbackTitle).replace(/岗位\s*JD/, '岗位 JD');

  if (known) {
    return {
      title: known.title ?? title,
      summary: known.summary,
      useWhen: known.useWhen,
      avoidWhen: known.avoidWhen,
    };
  }

  const raw = (tool.description || '').trim();
  const useMatch = raw.match(/When to use\s*[:：]\s*([\s\S]*?)(?=\s*When NOT to use\s*[:：]|$)/i);
  const avoidMatch = raw.match(/When NOT to use\s*[:：]\s*([\s\S]*?)$/i);
  const useWhen = useMatch ? chineseSentences(useMatch[1], 2) : '';
  const avoidWhen = avoidMatch ? chineseSentences(avoidMatch[1], 1) : '';

  return {
    title,
    summary: useWhen || chineseSentences(raw, 1) || raw.slice(0, 100) || `调用「${title}」完成对应的辅助任务。`,
    useWhen,
    avoidWhen,
  };
}
