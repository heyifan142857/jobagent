# 简历优化工作流（Resume Optimization Workflow）

## 概述

简历优化是 JobAgent 的核心能力之一。独立简历页采用 **理解（解析 + JD + 差距分析）→ 计划与针对性追问 → 用户确认事实证据 → 改写与表达处理 → 事实守卫与自动终检 → 宽屏交付** 的流水线；对话内 Agent 基于活动简历稿续改，缺少项目事实时先在消息中追问。

区别于岗位匹配的"人→岗"评分，简历优化聚焦内容表达与真实证据。后端同时保留 `planMode="off"`、`autoReview=false` 及 `phase="finalize"` 的手动两阶段接口能力，用于兼容历史草稿和外部调用，但独立简历页与对话 Agent 默认不再走逐条手动审阅。

---

## 入口

简历优化有 **三条路径** 进入：

| 入口 | 路由 | 触发方式 |
|---|---|---|
| **Chat 对话驱动** | `POST /api/chat` 或 `/api/chat/stream` | 用户在聊天中发送"帮我优化简历"等自然语言指令 |
| **独立简历优化页面** | `POST /api/resumes/generate` 或 `/api/resumes/generate/stream` | 用户在 `/resume` 页面填写表单后提交 |
| **全流程编排** | `POST /api/workflows/full-cycle` 或 `/api/workflows/full-cycle/stream` | 用户触发"匹配→简历→面试"一站式流程 |

---

## 核心流水线

所有入口最终汇聚到 `agent-service/app/workflows/resume.py` 中的 `iter_resume_events(request)` 生成器。该流水线采用**两阶段设计**，按序执行：

### Phase 1: 草稿阶段（Draft）

```
输入: ResumeRequest { candidate, resumeText, targetJobId, structuredResume, phase="draft" }
  │
  ├── 1. resume.parse ────────── 简历结构化解析
  ├── 2. resume.jd_parse ─────── 目标岗位 JD 分析
  │     └── 前置自动检索 resume.external_jd（上下文中无岗位信息时触发）
  ├── 3. resume.gap_analysis ──── 简历与 JD 的多维匹配差距分析
  ├── 4. resume.base_render ───── 基础版简历（纯格式清洗）
  ├── 4.1 resume.user_input_gate ── 缺项目时返回基础版预览和 needs_input
  ├── 5. resume.targeted_render ── 定制版简历（基于 JD 排序调整）
  ├── 6. resume.rewrite ───────── 优化版简历（LLM 重写 + 修改说明）
  ├── 7. resume.vague_detect ──── 模糊/空泛表述检测
  ├── 8. resume.enrich ────────── 模糊表述的具体化丰富建议
  ├── 9. resume.tone_check ────── 自大/自夸/不专业语气检测与自动修正
  ├── 10. resume.fact_check ────── 优化内容的事实真实性校验
  ├── 11. resume.typo_check ───── 错别字与异常字形检测
  └── 无待审阅项，或 autoReview=true 时直接执行终版处理（事实回退/删除 + resume.ats + resume.finalize）
       │
       └── 输出: ResumeResponse(status="needs_review" | "needs_input" | "completed")
             └── 状态为 needs_review 时，reviewPreviewResume 包含待审阅的优化版 Markdown
```

### Phase 2: 终版阶段（Finalize）

```
输入: ResumeRequest { ..., phase="finalize", reviewSessionId, reviewDecisions }
  │
  ├── 1. resume.parse ────────── 从草稿会话恢复已解析简历
  ├── 2. resume.rewrite ──────── 应用用户审阅决策，重新组装优化版简历
  ├── 3. resume.fact_check ────── 重新校验终版事实真实性（去重已处理项）
  ├── 4. resume.typo_check ────── 重新检测并修复错别字
  ├── 5. resume.ats ──────────── 生成 ATS 关键词建议
  └── 6. resume.finalize ──────── 生成优化建议 + 最终质量检查
       │
       └── 输出: ResumeResponse(status="completed" | "needs_review")
             └── status="completed" 时，optimizedResume 包含最终版 Markdown
```

---

## 阶段详解

### Stage 1: 简历解析（resume.parse）

- **位置**: `agent-service/app/workflows/resume.py:3328-3385`
- **依赖**: `agent-service/app/domain_tools/resume.py` → `parse_resume_text()`、`build_resume_outline()`
- **输入**: `resume_text`（原始文本）、`structured_resume`（前端传入的结构化数据）、`candidate`（候选人档案）
- **输出**: `StructuredResume`（含 headline、summary、skills、education、projects、experience、internships）

**解析优先级**（互斥）:

1. 用户编辑过的结构化数据 — `structured_resume_edited = true` → 直接使用
2. 从 ResumeAsset 恢复的结构化数据 — `resume_asset_id != None` → 直接使用
3. `resume_text` 存在 → 调用 `PARSE_RESUME_TOOL`（LLM + 启发式兜底）
4. 仅有 `structured_resume` → 直接使用
5. 均不存在 → 调用 `PARSE_RESUME_TOOL` 空文本解析

**关键行为**:
- `_merge_user_supplements()` 将用户手动补充的项目经历（`user_supplements`）合并到解析结果中
- `build_resume_outline()` 从原始文本构建非 LLM 的通用 outline（含 title、gender、birth_date、homepage、education、internships、projects、skills）
- 即使前端传入了 `structured_resume`，只要有 `resume_text`，仍会重新执行 LLM 解析，避免沿用上传阶段可能不完整或被污染的结构化结果

### Stage 2: JD 解析（resume.jd_parse）

- **位置**: `agent-service/app/workflows/resume.py:3388-3416`
- **内部函数**: `_job_description_analysis_with_llm()`（LLM 优先）→ 兜底 `_job_description_analysis()`（规则抽取）
- **输入**: `target_job_id`、`job_snapshot`、`target_role`
- **输出**: `JobDescriptionAnalysis`（含 requiredSkills、bonusSkills、keywords、responsibilities）

**岗位上下文合并流程**（`_effective_job_context_for_resume`）:

1. 如果 `target_job_id` 存在，通过 `_target_job_context()` 从本地 `data/jobs.json` 或 sha256 规范 ID 获取岗位详情
2. 如果存在 `job_snapshot`（来自 match 结果或外部 JD 的 `summaryOrJD` + `skills`），合并其 JD 文本和技能到岗位上下文中
3. 如果 `request.job_snapshot` 和 `target_job_id` 均未提供，触发 **自动外部 JD 检索**（`_auto_external_job_snapshot`）

**自动外部 JD 检索**（resume.external_jd）:

- **触发条件**: 无 `job_snapshot`、无 `target_job_id`、但有 `target_role` 或 `target_company`
- **流程**: 调用 `search_external_jobs()` → 按公司名匹配度（+80）和标题匹配度（+40）打分 → 选择最佳岗位
- **输出**: 生成 `job_snapshot` 用于后续 JD 分析
- **兜底**: 检索失败或无结果时，仅使用 `target_role` 作为最小 JD 上下文

**LLM 解析 Schema**:

```json
{"requiredSkills": [], "bonusSkills": [], "keywords": [], "responsibilities": []}
```

- `requiredSkills`: 岗位技能字段中的硬性要求（上限 12 项）
- `bonusSkills`: 标签中非硬性技能的加分项（上限 8 项）
- `keywords`: 合并技能、加分项、岗位类型、标题和职责片段（上限 16 项）
- `responsibilities`: 从岗位描述切分的职责语句（上限 8 项）

### Stage 3: 差距分析（resume.gap_analysis）

- **位置**: `agent-service/app/workflows/resume.py:3419-3426`
- **内部函数**: `_gap_analysis_with_llm()`（LLM 优先）→ 兜底 `_gap_analysis()`（规则匹配）
- **输入**: `StructuredResume` + `JobDescriptionAnalysis` + `resume_text`
- **输出**: `ResumeGapAnalysis`（含 matched、missing、weakExpressions、score）

**评分公式**（`_gap_analysis` 规则兜底）:

| 要素 | 计算方式 |
|---|---|
| 基础分 | 45（固定起始分） |
| 技能覆盖加分 | +45 × (matched / required_skills) |
| 量化指标加分 | 包含量化指标（如 QPS、ms、%）则 +5 |
| 弱表达扣分 | -2/项，上限 -10（匹配"参与、协助、负责相关"等弱模式且无量化指标） |
| **总分区间** | **35 - 95**（强制截断） |

**无 required_skills 时的特殊处理**:
- 如果 JD 未提供硬性技能，将简历技能列表前 5 项作为 matched
- 基础分固定为 68

**评分分解**（`_score_breakdown`）:

`_score_breakdown()` 在差距分析完成后计算每个技能的匹配证据，返回 `ResumeScoreBreakdown`：

- **维度**: `skillCoverage`（技能覆盖率）、`projectRelevance`（项目相关性）、`quantifiedResults`（量化结果）、`weakExpressions`（弱表达）、`structureCompleteness`（结构完整性）
- 包含每个技能的证据句和匹配方式（exact_match / project_context）

### Stage 4: 基础版简历（resume.base_render）

- **位置**: `agent-service/app/workflows/resume.py:3429-3439`
- **内部函数**: `_build_base_resume()`
- **行为**: 纯格式清洗，不做任何 JD 定制。将 Outline 和 StructuredResume 渲染为干净的 Markdown 结构
- **输出**: `ResumeVariant`（含 title、markdown）

### Stage 4.1: 优化计划与项目追问（resume.user_input_gate）

独立简历页首次请求使用 `planMode="preview"`。基础版生成后立即进入信息门，返回 `status="needs_input"`，不保存生成版简历资产，也不创建审阅会话：

- `optimizationPlan`（同时兼容写入 `suggestions`）给出 3-4 条简短的优化计划。
- `needsUserInput` 一次返回最多 4 道针对性问题，而不只是单个表单。每道题包含单字段 `fields`、`question`、`hint`、`placeholder`、`anchorText`、`projectName`、`projectIndex` 与 `projectKey`。
- 完全没有项目/实习经历时返回 `missing_project` 系列问题（项目名 → 职责 → 技术 → 结果），共享 `projectKey` 以聚合成一个新项目。
- 已有项目时按 JD 技能命中、弱动词与结果缺失程度排序追问；例如原文含 Redis 且缺少结果时会直接追问 Redis 业务场景与效果。若无需追问则返回一个 `fields=[]` 的 `plan` 确认项。
- 预览会在正文中给出问题对应的 `anchorText`，全屏工作区据此高亮右侧原句；工具调用与原始 trace 不在简历页展示。

用户在全屏工作区逐题确认时，下一题立即出现，右栏先把答案做本地 diff 预览（原句划线 + 新内容写入），跳过的问题不产生补充事实。全部问题结束后，页面只再发起一次生成请求：

```text
planMode="continue"
autoReview=true
phase="draft"
structuredResume=预览返回的 structuredResume
clarifications=[{ questionId, field, answer, projectKey, projectName, projectIndex, originalText }]
```

后端通过 `_apply_clarifications()` 按 `projectName` / `projectIndex` / `projectKey` 把确认内容回填到 Outline 项目条目（技术栈进入 `tech_stack`，职责与结果进入 `bullets`），再执行差距分析与改写。`autoReview=true` 时不创建碎片化的审阅队列：

- 非虚构的语句润色与表达优化直接保留；
- 事实校验无对应证据的句子优先回退到 `opt_to_orig` 对应的原句，无法安全回退时删除；
- 统一执行错别字修复、ATS 关键词、建议与质量检查，最终只返回 `status="completed"`，保证所有用户都拿到完整投递报告。

事实校验按以下粒度执行：

- 指标按完整数值与单位比较并归一化等价单位（如 `ms` 与 `毫秒`），`30个接口` 不能证明 `提升30%`；
- 技术名使用边界匹配，`Java` 不会命中 `JavaScript`；
- 能映射到原句的改写优先在该原句证据内核验，而不是拿全篇任意数字/技术凑证据；用户本轮确认的答案作为显式证据语料参与校验。

对话内的 `generate_resume` 在常规优化、补充成果等场景使用内部模式 `chat`。有待确认事实时返回 `needs_input`，没有问题时直接改写。单纯精简等编辑保留原流程，明确跳过和组合任务使用 `continue`。追问卡片按项目显示原句、备选答案和自由输入框。可直接选用的 `answerOptions` 来自当前项目的结构化原句或技术名，按岗位技能相关度排序，最多三条。选择已有原句会优先展示该要点，不重复追加。`followUpPrompts` 根据项目技术提示可以补充的方向，最多两条。例如 Redis 项目可补充缓存命中率或接口耗时。提示需要手填具体事实才能提交，跳过时不作为证据。提交时携带项目定位、目标岗位和原修改指令，请求 `/api/resumes/generate/stream`，使用 `planMode="continue"` 和 `autoReview=true`。修改指令仅指导改写，不能单独作为事实依据。

对话工具支持两个可选参数：

- `modification_request`：用户本轮修改要求，写入 `editInstructions` 并传给 bullet 改写与终稿润色提示词；没有显式传入时，如果会话已有优化终稿且最近一条用户消息不是“帮我优化”类泛化指令，会自动取该条用户消息。
- `supplement_text`：用户在对话里补充的新事实，会追加到解析语料后再生成。

每次 `generate_resume` 返回 `completed` 时，`AgentContext.add_tool_result()` 会把当前会话活动简历文本与简历 artifact 同步为最新优化稿，保证下一轮修改是在最新版上继续，而不是回到最初上传的简历。

独立简历页终稿右侧提供「继续对话修改」：调用 `POST /api/chat/sessions/{session_id}/continue-resume`（无会话时前端先创建会话），将结果页当前 Markdown（含用户手动编辑）保存为新的 `GENERATED_OPTIMIZED` 简历资产并手动绑定为该会话活动简历，同时追加一条承接消息、写入 `tool_results.generate_resume`。前端随后跳转智能对话，预填 `基于当前简历修改：` 并聚焦输入框。

其他入口默认 `planMode="off"`、`autoReview=false`，保留原有手动审阅与 `phase="finalize"` 能力（例如对话内审阅卡片）。只有 `planMode="off"` 且缺项目时才提前返回旧的单个 `missing_project` 请求。

### Stage 5: 定制版简历（resume.targeted_render）

- **位置**: `agent-service/app/workflows/resume.py:3442-3452`
- **内部函数**: `_build_targeted_resume()`
- **行为**: JD-aware 排序调整，不做 LLM 内容改写。技能按 JD 关键词匹配度重新排序，项目按相关度排序
- **输出**: `ResumeVariant`

### Stage 6: 优化版简历（resume.rewrite）

- **位置**: `agent-service/app/workflows/resume.py:3455-3468`
- **内部函数**: `_build_optimized_resume_with_sections()`
- **行为**: 这是**计算最密集**的阶段，使用 `ThreadPoolExecutor`（4 个工作线程）并行调用 LLM 重写各板块

**并行 LLM 重写任务**:

| 子任务 | 函数 | 输入 |
|---|---|---|
| 个人简介重写 | `_render_summary()` | 原始 summary + JD 关键词 + 技能列表 |
| 实习经历重写 | `_batch_rewrite_bullets()` | 实习 bullet 列表 |
| 项目经历重写 | `_batch_rewrite_bullets()` + `_batch_project_descriptions()` | 项目 bullet + 项目描述 |
| 技能描述重写 | `_batch_skill_descriptions()` | 技能列表 + JD 匹配 |

**LLM 改写原则**:
- 使用「动作动词 + 技术/职责 + 结果」句式
- 弱化"参与、协助、负责、完成"等空泛开头
- **必须保留原文已有数字指标**
- **不得新增**未给出的数字、公司、奖项或经历
- 注意语气谦虚客观，避免自夸或贬低

**后处理**:
1. `_polish_markdown_with_llm()` — LLM 终稿润色，要求保持原有标题结构和事实边界
2. `_final_review()` — 确定性后处理：修正兼容字符、重复标点、越界加粗、占位符

**启发式改写兜底**（`_rewrite_bullet`）:

内置针对后端开发常见场景的规则（约 20 条），包括：
- Redis 缓存 → "使用 Redis 缓存商品详情页数据，提升高并发访问处理能力"
- RabbitMQ/消息队列 → "引入 RabbitMQ 消息队列..."
- Nginx + Tomcat → "使用 Nginx 反向代理并搭建 Tomcat 集群，缓解前台页面高并发访问压力"
- 需求分析 → "拆解 X 需求并设计技术方案..."
- 电商购物系统 → "负责电商购物系统架构设计与后端开发..."
- 通用改写 → `_rewrite_action()` + 内容 + `_rewrite_result()` 拼接

### Stage 6.5: 模糊表述检测（resume.vague_detect）

- **位置**: `agent-service/app/workflows/resume.py:3471-3478`
- **内部函数**: `_detect_vague_content()`（LLM 优先）→ 兜底 `_detect_vague_heuristic()`
- **输入**: 优化后简历 Markdown
- **输出**: `list[ResumeVagueCheck]`

**启发式检测的 6 种模糊类型**:

| 类型 | 正则模式 |
|---|---|
| `weak_verb` | "参与"、"协助"、"负责"、"完成"等弱动词 |
| `no_metric` | "提高了系统稳定性"、"优化了代码质量"等无指标表述 |
| `cliche_self_assessment` | "工作认真负责"、"学习能力强"、"团队合作精神"等模板化自我褒奖 |
| `generic_skill_level` | "了解/熟悉/掌握 X" 等泛化技能陈述 |
| `missing_specifics` | "获得过奖学金"、"参加过比赛"等缺少具体细节的表述 |
| `generic_project` | "完成了CRUD功能"、"参与了项目开发"等泛化项目描述 |

### Stage 6.6: 丰富化（resume.enrich）

- **位置**: `agent-service/app/workflows/resume.py:3481-3504`
- **内部函数**: `_enrich_vague_content()`
- **输入**: 上一步的 `VagueCheck` 列表
- **输出**: `list[ResumeEnrichment]`

**关键行为**:
- 仅按原句改写，丢弃 `fabricatedDetails` 非空的建议
- 以 `reviewType: "enrichment"` 的 `ResumeReviewItem` 加入审阅队列
- **必须用户审阅确认**后才能保留，不接受自动应用
- 风险等级固定为 `medium`

### Stage 6.7: 语气检查与修正（resume.tone_check）

- **位置**: `agent-service/app/workflows/resume.py:3508-3538`
- **内部函数**: `_detect_tone_issues()`（LLM 优先）→ 兜底 `_detect_tone_heuristic()` → `_correct_tone_issues()`
- **行为**: 与 enrich/fact_check 不同，语气修正是**直接自动应用**的（不改变事实，无需用户审阅）

**启发式检测的 6 类语气问题**:

| 类别 | 示例模式 |
|---|---|
| `arrogant_comparison` | "远超"、"吊打"、"碾压"、"秒杀"、"我实际水平" |
| `informal_filler` | "说白了"、"其实就是"、"你懂的"、"刚学的"、"临时学" |
| `unprofessional_judgment` | "烂代码"、"垃圾代码"、"代码太强"、"不便公开" |
| `defensive` | "不是技术的问题"、"只是数据问题"、"模型架构没问题" |
| `entitled` | "大材小用"、"不被重视"、"怀才不遇"、"屈才" |
| `self_aggrandizement` | "看过我 GitHub"、"都知道"、"公认的"、"不服来辩" |

**修正方式**:
- 对 `optimized_resume.markdown` 直接做字符串替换
- 同时更新 `raw_sections` 以保持终版阶段的一致性
- 每处修正添加一条 `ResumeModification`（original → optimized + reason）
- 修正顺序按匹配模式的 specificity 排序（最具体先匹配）

### Stage 7: 事实校验（resume.fact_check）

- **位置**: `agent-service/app/workflows/resume.py:3541-3590`
- **内部函数**: `_fact_check_optimized()`
- **输入**: 优化后 Markdown + 原始语料（resume_text + 结构化字段 + user_supplements）+ opt→orig 映射
- **输出**: `list[ResumeFactCheck]`

**校验流程**:

1. 构建原始语料库（拼接 resume_text、structured 所有字段、user_supplements）
2. 从优化后 Markdown 中逐行提取 claims：
   - 数字指标（百分比、QPS、时间、数量等）
   - 技术栈声明（如 "使用 Redis 实现..."）
   - 改进型声明（"提升了...""降低了..."）
   - 定性声明（"深有研究""精通"）
3. 对每个 claim，在原始语料中搜索证据：
   - **有证据**: passed=true
   - **无证据**: 判断风险等级
4. 风险等级判定：
   - `HIGH`: 与原始语料存在**矛盾**（如原文说 Python，优化后改为 Java）
   - `MEDIUM`: 无法在原始语料中验证的润色/扩展
   - `LOW`: 可验证但证据不充分
5. 未通过的校验以 `reviewType: "fact_check"` 的 `ResumeReviewItem` 加入审阅队列

**opt→orig 映射**:
构建 `optimized_text → original_text` 映射表，使前端能在审阅卡片中同时展示"优化后的表述"和"原始表述"，帮助用户判断事实变化。

### Stage 8: 错别字检测（resume.typo_check）

- **位置**: `agent-service/app/workflows/resume.py:3593-3599`
- **内部函数**: `_detect_typos()`
- **输入**: 优化后 Markdown
- **输出**: `list[ResumeTypoCheck]`

**检测范围**:
- 常见技术名称拼写错误（`Mysql`→`MySQL`、`Springboot`→`Spring Boot`、`Javascript`→`JavaScript`）
- 中文错别字
- 全角/半角兼容字符问题
- 重复标点
- 重复单词
- 自动修复标为 `auto_fixed=true`，前端展示修复记录

---

## 草稿会话存储

- **位置**: `agent-service/app/workflows/resume.py:1586-1616`
- **机制**: 模块级内存字典 `_draft_sessions: dict[str, dict]`
- **键**: `reviewSessionId`（UUID hex[:12]）
- **TTL**: 3600 秒（1 小时）
- **过期清理**: `_evict_expired_drafts()` 在每次存/取时触发

**存储内容**（draft state dict）:

```python
{
    "structured": StructuredResume,
    "jd": JobDescriptionAnalysis,
    "gap": ResumeGapAnalysis,
    "outline": {...},  # 序列化的 outline 数据
    "base_resume": ResumeVariant,
    "targeted_resume": ResumeVariant,
    "modifications": [ResumeModification],
    "review_items": [ResumeReviewItem],
    "vague_checks": [ResumeVagueCheck],
    "enrichments": [ResumeEnrichment],
    "tone_checks": [ResumeToneCheck],
    "tone_corrections": [ResumeToneCorrection],
    "resolved_fact_review_ids": [str],  # 已处理的 fact_check ID
    "raw_sections": list[str],           # Markdown 行数组，用于 apply_review_decisions
    "review_preview_markdown": str,      # 当前审阅预览文本
    "title": str,
    "request": { ... },  # 原始请求参数副本
    "_stored_at": float, # time.time()
}
```

**过期间复**:
终版阶段如果 `_load_draft_state()` 返回 `None`，返回 `status="needs_review"` 的错误响应，提示"草稿会话已过期，请重新生成草稿"。

---

## 审阅决策系统

### 审阅项类型

> 本节仅适用于手动兼容链路（`autoReview=false` 或显式 `phase="finalize"`）。`autoReview=true` 与对话工具默认路径不会把审阅项推给用户逐条确认。

| 类型 | reviewType | 来源 | 风险级别 | 用户决策语义 |
|---|---|---|---|---|
| 改写 | `rewrite`（默认） | resume.rewrite | low/medium/high | accept→保留建议句；reject→恢复原句；supplement→用用户证据重写 |
| 丰富化 | `enrichment` | resume.enrich | low（仅手动链路入队；`autoReview` 直接应用无虚构改写） | 手动链路同改写；autoReview 直接应用 |
| 事实校验 | `fact_check` | resume.fact_check | medium/high | accept→保留声明；reject→从 Markdown **删除该句**；supplement→用用户证据重写 |

### 决策应用流程（`_apply_review_decisions`）

- **位置**: `agent-service/app/workflows/resume.py:1666-1820`
- **输入**: draft_state + review_decisions + user_supplements
- **输出**: (optimized_resume, modifications, updated_review_items, raw_sections)

**正则项处理**:
1. accept → `markdown.replace(original, suggestedSentence)`
2. reject → `markdown.replace(suggested, originalSentence)`
3. supplement → LLM 以用户提供的 evidence 重写该句

**fact_check 项处理**:
1. accept → 保留 claim（标记为已验证）
2. reject → 从 Markdown **删除该句**（整行删除）
3. supplement → LLM 用用户证据重写

**文本匹配**（`_replace_review_text`）:
由于 Markdown 经过 LLM 润色后可能与原始字符串不完全一致，匹配采用多层兜底：
1. 精确字符串匹配
2. 归一化 bullet body 匹配（去标点、去空格、去前缀）
3. 按 index 取 line 的归一化 body 匹配

### 终版去重逻辑

终版阶段的 fact_check 会：
1. 收集已处理的 fact_check ID（来自 `resolved_fact_review_ids` + 本次 review_decisions）
2. 收集已 reject 的规范化句子（避免重新检出已删除的内容）
3. 跳过已处理 ID 和已 reject 句子的再次校验
4. 新发现未通过校验的 claim 更新到 draft state 中，供下一轮 finalize 继续处理

---

## 内部简历变体字段与前端展示

`ResumeResponse` 为接口兼容仍包含三个变体字段，但前端不再把它们做成三个并列 tab 让用户来回切换：

| 字段 | 后端含义 | 当前前端使用方式 |
|---|---|---|
| `baseResume` | 纯格式清洗的基础稿 | 预览追问阶段作为右侧原始简历底稿；聊天缺项目时作参考 |
| `targetedResume` | JD 排序调整稿 | 内部组装与旧接口兼容；新流程直出终稿时填充终稿内容 |
| `optimizedResume` | 终稿 | 仅在通过终版流程后填充；结果页、聊天卡片与导出的唯一默认稿 |

- 独立页预览返回 `status="needs_input"`、`baseResume` 和 `needsUserInput`（最多 4 题），此时不保存生成资产。
- `autoReview=true` 在完成追问或无需追问后返回 `status="completed"` 与 `optimizedResume`，`reviewItems` 为空，`atsKeywords`、`qualityChecks`、`suggestions` 均已生成。
- 旧接口在 `autoReview=false` 且存在审阅项时仍会返回 `needs_review` 和 `reviewPreviewResume`；历史数据由聊天卡片的一键「自动整理为终稿」收尾。

---

## Chat 对话驱动的优化流程

`POST /api/chat/stream` 会恢复当前会话和简历。对话编排器根据意图计划调度 `resume_optimize` 阶段，由 `WorkflowExecutor` 调用 `generate_resume`。若请求明确要求先匹配、再针对某个结果优化，阶段之间可以声明依赖。只询问当前简历内容时，计划也可以只读取上下文。

上传保存的简历资产可以直接参与本次优化。长期画像在开启 `profile_write`（自动写入）时自动同步并记录审计，关闭时不写入，详见[记忆管理说明](memory-agent-implementation-guide.md)。排查时查看本轮阶段、工具结果及缺失输入，不要依赖固定关键词或某个分数自动触发重新匹配。

## 独立简历优化页面流程

```
```text
用户在 /resume 页面填写表单 / 上传简历
  │
  ├── 点击「生成优化简历」→ Portal 全屏过渡动画（可退出）
  ├── POST /api/resumes/generate/stream { planMode: "preview" }
  │     └── 返回 needs_input + baseResume + optimizationPlan + needsUserInput（最多 4 题）
  ├── 全屏共创（ResumeStudioOverlay）
  │     ├── 左栏：进度条、计划折叠卡、当前问题、原文提示、回答/跳过；下一题立即切换
  │     └── 右栏：anchorText 原句高亮；答案触发原句划线 + 新内容逐字 diff 动画
  ├── 最后一题完成 → 仅再发一次请求
  │     └── { planMode: "continue", autoReview: true, clarifications, structuredResume }
  ├── 后端：clarifications 按项目回填 Outline → 改写 → 无证据句回退原句/删除 → 错别字/ATS/终检
  ├── 右栏播放终稿多行 diff → 自动退出全屏（也可手动点击立即查看）
  └── 宽屏投递工作区（结果优先布局）
        ├── 左侧：紧凑「目标与输入」摘要卡（可展开表单、查看历史简历）
        ├── 右侧：A4 纸面视图（优化后简历 | 修改对照 | 投递建议）+ 放大阅读 + DOCX/PDF
        └── 「继续对话修改」：POST /api/chat/sessions/{id}/continue-resume → 跳回 /chat 续改
```

### 前端页面与组件

| 组件 | 文件 | 功能 |
|---|---|---|
| ResumePage | `frontend/src/pages/ResumePage.tsx` | 输入与目标设置、全屏会话编排、结果优先宽屏工作区（A4 预览、修改对照、投递建议、放大阅读、对话续改） |
| ResumeStudioOverlay | `frontend/src/features/resume/components/ResumeStudioOverlay.tsx` | 全屏过渡、左栏逐题问答与进度、右栏高亮与划线/写入 diff、终稿多行 diff |
| 聊天简历卡 | `frontend/src/features/chat/components/MessageBubble.tsx` | 对话内终稿预览、修改对照、导出、「继续对话修改」；历史草稿一键整理终稿；缺项目时引导对话补充 |

---

## LLM 集成模式

系统使用 `NarrativeEngine`（`agent-service/app/llm.py`）封装 `langchain_openai.ChatOpenAI`，支持统一的 LLM 调用模式：

### LLM 优先、规则兜底

每个关键分析阶段遵循以下模式：

```python
def _some_analysis_with_llm(engine, ...) -> Result:
    fallback = _some_analysis(...)  # 先计算规则兜底
    rendered = engine.render(
        system_message="...",
        human_message="... schema + input data",
        fallback=lambda: fallback.model_dump_json(by_alias=True),
    )
    payload = _extract_json_object(rendered)
    if not payload: return fallback
    return Result.from_payload(payload)
```

### 采用此模式的所有阶段

| 阶段 | LLM 函数 | 兜底函数 |
|---|---|---|
| resume.jd_parse | `_job_description_analysis_with_llm` | `_job_description_analysis` |
| resume.gap_analysis | `_gap_analysis_with_llm` | `_gap_analysis` |
| resume.rewrite (bullets) | `_batch_rewrite_bullets` | `_rewrite_bullet`（逐个启发式） |
| resume.rewrite (projects) | `_batch_project_descriptions` | `_project_description` |
| resume.rewrite (skills) | `_batch_skill_descriptions` | `_skill_description` |
| resume.rewrite (summary) | `_render_summary` | 启发式头部句式 |
| resume.vague_detect | `_detect_vague_content` | `_detect_vague_heuristic` |
| resume.tone_check | `_detect_tone_issues` | `_detect_tone_heuristic` |
| resume.ats | `_ats_keywords_with_llm` | `_ats_keywords` |
| resume.finalize (suggestions) | engine.render (NarrativeEngine) | `_default_suggestions` |
| resume.finalize (quality) | `_quality_checks_with_llm` | `_quality_checks` |

### 异常处理

| 场景 | 处理方式 |
|---|---|
| LLM 未配置（LLM_BASE_URL/API_KEY/MODEL 为空） | engine.mode="heuristic"，全程走兜底逻辑 |
| LLM 超时/鉴权失败/限流 | engine 记录 warning，当前阶段退回兜底 |
| LLM 返回非 JSON 或字段缺失 | `_extract_json_object` 返回 None → 使用兜底 |
| LLM 终稿润色破坏 Markdown 结构 | 丢弃润色结果，保留本地 Markdown 草稿 |
| LLM 改写注入占位符（如 [公司名称]） | `_final_review` 的 `_check_placeholders` 检测并告警 |

---

## ATS 关键词

- **位置**: `agent-service/app/workflows/resume.py:_ats_keywords_with_llm()`
- **输入**: JD + gap_analysis + structured_resume
- **输出**: 8-12 个关键词（字符串列表）

**LLM 提示要求**: 结合 JD、匹配分析和候选技能，输出适合自然覆盖在简历中的关键词。

**规则兜底**（`_ats_keywords`）:
- 合并 missing_skills、required_skills、bonus_skills、JD_keywords
- 对部分关键词增加同义变体：
  - `Python` → 追加 `Python3`
  - `JavaScript` → 追加 `ES6`
  - `SQL` → 追加 `MySQL`
  - `Docker` → 追加 `容器化`
  - `Spring Boot` → 追加 `Spring`
  - `RESTful API` → 追加 `REST API`
- 上限 12 个

---

## 质量检查与最终输出

### 最终质量检查（`_quality_checks_with_llm`）

- **位置**: `agent-service/app/workflows/resume.py:3198-3226`
- **输入**: gap_analysis + modifications + review_checks + finalized Markdown
- **输出**: 3-6 条结构化检查结论

**检查维度**:
- ATS 兼容性（Markdown 结构是否标准）
- 事实风险（是否新增未经原文支持的数字结果）
- 格式规范性
- 弱表达重写情况
- JD 缺失技能的真实性提醒
- 手动检查要点

### 最终响应字段（ResumeResponse）

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | str | `"completed"` / `"needs_review"` / `"needs_input"` |
| `structuredResume` | StructuredResume | 结构化简历 |
| `baseResume` | ResumeVariant | 基础版简历（Markdown） |
| `targetedResume` | ResumeVariant | 定制版简历（Markdown） |
| `optimizedResume` | ResumeVariant\|null | 优化版简历（终版完成后才非空） |
| `reviewPreviewResume` | ResumeVariant\|null | 待审阅的优化版预览（草稿/补充阶段） |
| `jobDescription` | JobDescriptionAnalysis | JD 分析结果 |
| `gapAnalysis` | ResumeGapAnalysis | 差距分析（matched/missing/weakExpressions/score） |
| `scoreBreakdown` | ResumeScoreBreakdown\|null | 逐技能评分分解与证据 |
| `modifications` | list[ResumeModification] | 所有修改说明（原句→优化句→原因） |
| `reviewItems` | list[ResumeReviewItem] | 手动兼容链路的审阅项；autoReview 返回空数组 |
| `factChecks` | list[ResumeFactCheck] | 事实校验明细 |
| `typoChecks` | list[ResumeTypoCheck] | 错别字检测结果 |
| `vagueChecks` | list[ResumeVagueCheck] | 模糊表述检测结果 |
| `enrichments` | list[ResumeEnrichment] | 丰富化建议 |
| `toneChecks` | list[ResumeToneCheck] | 语气检测结果 |
| `toneCorrections` | list[ResumeToneCorrection] | 语气修正记录 |
| `atsKeywords` | list[str] | ATS 关键词 |
| `qualityChecks` | list[str] | 质量检查结论 |
| `suggestions` | list[str] | AI 进一步优化建议 |
| `needsUserInput` | list[ResumeUserInputRequest] | 需要用户补充的信息请求 |
| `reviewSessionId` | str\|null | 审阅会话 ID（终版阶段使用） |
| `reviewPhase` | str | `"draft"` / `"supplementary"` |
| `trace` | list[TraceStep] | 完整处理过程 |
| `warnings` | list[str] | LLM 兜底、解析异常等警告 |

---

## 流式事件格式

`/api/resumes/generate/stream` 返回 NDJSON，每行是一个 JSON 对象。

**trace 事件**:
```json
{
  "event": "trace",
  "traceStep": {
    "step": "resume.gap_analysis",
    "status": "completed",
    "summary": "匹配分析完成：匹配度 78%，已匹配 5 项，缺失 2 项。",
    "toolCalls": [],
    "warnings": [],
    "metadata": {}
  }
}
```

**result 事件**:
```json
{
  "event": "result",
  "result": {
    "status": "needs_review",
    "structuredResume": {},
    "baseResume": {"title": "基础版", "markdown": "# ..."},
    "targetedResume": {"title": "定制版", "markdown": "# ..."},
    "reviewPreviewResume": {"title": "优化版", "markdown": "# ..."},
    "gapAnalysis": {},
    "modifications": [],
    "reviewItems": [],
    "reviewSessionId": "abc123def456",
    "reviewPhase": "draft",
    "trace": [],
    "warnings": []
  }
}
```

**error 事件**:
```json
{
  "event": "error",
  "error": "简历生成流式处理失败，请稍后重试"
}
```

---

## 技能归一化与表达模板

### 技能归一化（共享于匹配和简历工作流）

- **位置**: `agent-service/app/scoring/normalize.py`
- 硬编码同义词表覆盖约 150 个 CS 技术栈变体

### 角色表达模板

- **位置**: `agent-service/app/resume_phrases.py`
- 按角色族分类（backend、frontend、mobile、data）
- `summary_phrases_for_role(role)` — 返回各角色的摘要常用句式
- `expression_references_for_role(role)` — 返回各角色的项目描述参考句式
- `PROJECT_ACTION_PATTERNS` — 正则匹配 → 动作动词规则（约 20 条）
- `PROJECT_RESULT_PATTERNS` — 正则匹配 → 结果表达规则（约 15 条）

### 过滤逻辑

- `SUMMARY_SELF_TRAITS` — "动手能力"、"热情"、"学习能力"等个人特质词 → 从技能列表过滤，转移到 profile summary
- `SUMMARY_PROJECT_SIGNALS` — 以项目描述开头的异常摘要检测信号
- `SUMMARY_SECTION_SIGNALS` — 含有"教育背景"等板块词 → 异常摘要，避免整段正文被纳入 summary

---

## 关键文件索引

| 文件 | 作用 |
|---|---|
| `agent-service/app/workflows/resume.py` | 简历优化流水线核心（4023 行）——两阶段生成器、所有子步骤实现 |
| `agent-service/app/domain_tools/resume.py` | 简历解析工具（parse_resume_text、build_resume_outline） |
| `agent-service/app/resume_phrases.py` | 角色表达模板、项目动作/结果规则 |
| `agent-service/app/models.py` | Pydantic 模型（ResumeRequest/Response、StructuredResume、ResumeVariant、ResumeReviewItem 等） |
| `agent-service/app/agent/tools/__init__.py` | Tool 注册，`_run_generate_resume`、`_build_resume_request`、`_adjust_after_generate_resume`、summary/response handlers |
| `agent-service/app/agent/tools/catalog.py` | `generate_resume` 的 ToolSpec 定义 |
| `agent-service/app/agent/tools/schemas.py` | `RESUME_TOOL_SCHEMA` JSON Schema 定义 |
| `agent-service/app/agent/tools/resume_events.py` | 简历事件工具包装 |
| `agent-service/app/agent/workflow_executor.py` | 执行简历工作流阶段 |
| `agent-service/app/agent/intent_gate.py` | 意图识别（`resume_optimize` 规则 + LLM） |
| `agent-service/app/agent/context.py` | AgentContext 状态管理 |
| `agent-service/app/backend_api.py` | REST 端点（简历生成、解析上传、导出、审阅重写、CRUD） |
| `agent-service/app/llm.py` | NarrativeEngine LLM 封装 |
| `agent-service/app/scoring/compute.py` | 岗位匹配评分引擎（简历工作流不直接使用） |
| `agent-service/app/scoring/normalize.py` | 技能同义词归一化 |
| `agent-service/app/backend_api.py` | `_extract_upload_text` 提取 PDF、DOCX、MD 文本 |
| `frontend/src/pages/ResumePage.tsx` | 前端简历优化页面 |
| `frontend/src/components/ResumeLivePreview.tsx` | 实时解析预览组件 |
| `frontend/src/components/TraceTimeline.tsx` | 实时 Trace 进度组件 |
| `frontend/src/lib/api.ts` | 前端 API 客户端（generateResumeStream、parseResumeUpload、exportResume 等） |
| `frontend/src/lib/types.ts` | TypeScript 类型定义 |
| `docs/archive/resume-agent-flow.md` | 存档版架构文档（含旧版 Java 后端信息） |

---

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `LLM_BASE_URL` | 无 | LLM API 地址，未设置时引擎进入 heuristic 模式 |
| `LLM_API_KEY` | 无 | LLM API 密钥 |
| `LLM_MODEL` | 无 | LLM 模型名 |
| `SILICONFLOW_API_KEY` | 无 | SiliconFlow 嵌入 API（仅 RAG 知识库需要） |
| `ZAI_API_KEY` | 无 | 自在招聘 API 密钥（自动外部 JD 检索使用） |
| `ZIZAI_JOBS_ENABLED` | true | 是否启用自在招聘搜索 |
| `EXTERNAL_JOBS_HTTP_ENABLED` | false | 是否启用通用 HTTP 搜索 |
| `AGENT_REACT_ON_EMPTY_PLAN` | true | 计划为空时是否启用关键词兜底 |
| `AGENT_MAX_ITERATIONS` | 8 | 最大执行步数 |
| `AGENT_MAX_REPAIR_ATTEMPTS` | 2 | 工具失败最大重试次数 |
| `RAG_CHROMA_DIR` | ./rag/chroma | Chroma 持久化目录 |

---

## 导出流程

- **端点**: `POST /api/resumes/export`
- **格式**: `DOCX` / `PDF`
- **请求**:
  ```json
  { "title": "优化后简历", "markdown": "# ...", "format": "DOCX" }
  ```
- **后端处理**: `agent-service/app/backend_api.py` — 使用 python-docx 生成 DOCX，PDF 优先用 ReportLab 渲染文本，失败时回退到图片版
- **前端触发**: 结果卡片中的"导出 DOCX/PDF"按钮

---

## API 端点汇总

| 端点 | 方法 | 说明 |
|---|---|---|
| `/api/resumes/parse-upload` | POST | 上传简历文件，文本抽取，返回结构化草稿 |
| `/api/resumes/extract-upload-preview` | POST | 上传预览（不持久化） |
| `/api/resumes/generate` | POST | 同步简历生成 |
| `/api/resumes/generate/stream` | POST | 流式简历生成（NDJSON） |
| `/api/resumes/review-item/rewrite` | POST | 即时重写单个审阅项（含用户补充证据） |
| `/api/resumes/export` | POST | 导出简历为 DOCX/PDF |
| `/api/resumes` | GET | 列出简历资产 |
| `/api/resumes/{asset_id}` | GET | 获取单个简历资产 |
| `/api/resumes/{asset_id}` | PATCH | 更新简历资产 |
| `/api/resumes/{asset_id}/default` | POST | 设为默认简历 |
| `/api/resumes/{asset_id}/archive` | POST | 归档简历 |
| `/api/resumes/{asset_id}/restore` | POST | 恢复归档简历 |

---

## 常见流程

**独立简历页共创流程（`ResumePage`）:**
```
点击「生成优化简历」
  → 全屏过渡动画（可退出）
  → planMode="preview"：解析 → JD → 差距分析 → 基础版预览 → 优化计划 + 最多 4 道追问
  → 逐题回答/跳过：下一题立即显示，右栏高亮 anchorText 并播放划线/写入 diff
  → 最后一题完成：planMode="continue" + autoReview=true + clarifications
  → 事实回填与改写 → 无证据声明回退/删除 → 错别字/ATS/终检 → status="completed"
  → 终稿多行 diff 后自动退出全屏
  → 宽屏结果优先页：左侧可折叠输入摘要，右侧 A4 纸面「优化后简历 | 修改对照 | 投递建议」
  → 点击「继续对话修改」：绑定当前稿到会话并跳回 /chat，预填“基于当前简历修改：”
```

**对话 Agent 简历流程（按需追问，自动终检）:**
```
用户在 /chat 说“帮我优化简历”或“把第二个项目精简一点”
  → 意图规划 → generate_resume 工具（读取会话 active_resume_text 最新底稿）
  → 缺少项目依据时返回 needs_input，用户可选答、自填或跳过
  → 继续生成并自动终检，返回 status="completed"
     → 无证据句自动回退/删除，统一完成 ATS 与终检
  → context.add_tool_result 把活动简历稿推进到最新优化版
  → 聊天消息展示简洁简历卡（预览 / 修改对照 / 继续对话修改 / 导出），无逐条审阅按钮
  → 用户继续对话修改：modification_request 作为 editInstructions 传入改写与润色
```

**手动两阶段兼容接口（仅历史草稿或显式 `autoReview=false` / `phase="finalize"`）:**
```
外部调用方显式请求 planMode="off" + autoReview=false 且命中待审项
  → 返回 status="needs_review" + reviewPreviewResume + reviewItems + reviewSessionId
  → 调用方提交 POST /api/resumes/generate (phase="finalize", reviewSessionId, reviewDecisions)
  → 应用 accept/reject/supplement 后重新事实校验与终检 → completed
```

**独立页缺少任何项目/实习信息时:**
```
preview 阶段发现 JD 有技能要求但无项目、工作、实习经历
  → 返回 missing_project 系列问题（项目名、职责、技术栈、成果，共享 projectKey）
  → 全屏左栏逐题引导补充；允许单题跳过
  → 提交后 clarifications 聚合为一个新项目写入 Outline，再统一生成终稿
```

**组合请求示例**

用户提出“先匹配岗位，再针对第一条优化简历，最后练习面试”时，先核对匹配结果是否可用，再检查简历阶段引用的岗位与输入。聊天中启动模拟面试需要用户确认。独立全流程接口见[项目文档](project-docs.md)。

## 设计原则

1. **LLM 优先、规则兜底** — 能提升理解、判断和表达质量的节点都优先调用 LLM，不可用时平滑降级
2. **不虚构数字** — 没有原文支持的量化指标不会强行编造（fact_check 专门检测此问题）
3. **保留真实经历** — 优化表达时尽量重写原有内容，不生成与原文无关的新经历
4. **面向岗位** — 优先围绕目标岗位的技能、职责和关键词优化
5. **兼顾 ATS** — 输出标准 Markdown 标题和 bullet，减少复杂排版对机器解析的影响
6. **可观察** — 每个关键阶段都有 trace，前端可实时展示进度
7. **用户参与决策** — 所有 AI 润色、丰富化、事实声明变更都需要用户审阅确认
8. **两阶段设计** — 草稿阶段可独立审阅确认，终版阶段才应用决策生成终稿，避免一次性大量 LLM 调用的不可逆风险
9. **语气自动修正** — 自大/自夸/不专业语气直接自动纠正（不改变事实），无需用户干预
10. **可兜底** — 没有 LLM 或 Agent 短暂不可用时，仍返回可编辑的结构化内容、规则化简历和建议

---

## 后续扩展点

- 为不同岗位族维护更细的改写模板（前端、算法、产品、测试、运维）
- 简历版本管理与 diff 对比
- 支持用户粘贴自定义 JD 文本（不依赖本地岗位库）
- 增加简历真实性风险标记（如"疑似新增未经证明的结果"）
- LLM 各阶段 token 使用量和兜底率指标
- 导出模板样式增强（多模板选择、分页控制）
- 批量为多个目标岗位生成简历
- 增量优化（仅重写用户不满意的板块，不复用全文 LLM 调用）
