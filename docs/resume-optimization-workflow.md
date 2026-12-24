# 简历优化工作流（Resume Optimization Workflow）

## 概述

简历优化是 JobAgent 的核心能力之一。系统接收用户上传或手动填写的简历内容，经过 **简历解析 → JD 分析 → 差距分析 → 三版生成（基础/定制/优化）→ 质量审查链（模糊检测、丰富化、语气修正、事实校验、错别字检测）→ 用户审阅 → 终版输出** 等阶段，最终输出带有结构化简历、JD 分析、差距分析、修改说明、评分分解、ATS 关键词和质量检查的优化简历。

区别于岗位匹配的"人→岗"评分，简历优化聚焦于"现有简历→目标岗位"的内容改写和质量提升，支持两阶段交互（草稿审阅 → 终版确认）。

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
  ├── 5. resume.targeted_render ── 定制版简历（基于 JD 排序调整）
  ├── 6. resume.rewrite ───────── 优化版简历（LLM 重写 + 修改说明）
  ├── 7. resume.vague_detect ──── 模糊/空泛表述检测
  ├── 8. resume.enrich ────────── 模糊表述的具体化丰富建议
  ├── 9. resume.tone_check ────── 自大/自夸/不专业语气检测与自动修正
  ├── 10. resume.fact_check ────── 优化内容的事实真实性校验
  ├── 11. resume.typo_check ───── 错别字与异常字形检测
  └── 12. resume.user_input_gate ── 检查是否需要用户补充项目信息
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
- 每个 enrichment 包含 `fabricated_details` 字段，**明确标记为虚构细节**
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

### Stage 9: 项目缺失检查（resume.user_input_gate）

- **位置**: `agent-service/app/workflows/resume.py:3602-3611`
- **内部函数**: `_check_missing_projects()`
- **行为**: 当 JD 要求技能但简历中无对应项目经历时，创建 `ResumeUserInputRequest`，提示用户补充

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

| 类型 | reviewType | 来源 | 风险级别 | 用户决策语义 |
|---|---|---|---|---|
| 改写 | `rewrite`（默认） | resume.rewrite | low/medium/high | accept→保留建议句；reject→恢复原句；supplement→用用户证据重写 |
| 丰富化 | `enrichment` | resume.enrich | medium | 同上，但明确含虚构细节 |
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

## 简历三版输出

系统最终产出三版简历，在 `ResumeResponse` 中分别返回：

| 字段 | 说明 | 内容覆盖 |
|---|---|---|
| `baseResume` | 基础版 | 纯格式清洗，无 JD 定制。标题、个人信息、教育、实习、项目、技能 |
| `targetedResume` | 定制版 | JD 排序调整，无内容改写。技能按 JD 匹配度重排，项目按相关度排序 |
| `optimizedResume` | 优化版 | LLM 全量内容改写（草稿阶段为 `reviewPreviewResume`，终版后才置于此字段） |

**草稿阶段**:
- `optimizedResume = null`，优化结果在 `reviewPreviewResume` 中
- 前端以 `InlineReviewPreview` 组件在 Markdown 预览上叠加审阅标签

**终版阶段**:
- `optimizedResume` 包含最终 Markdown
- `reviewPreviewResume = null`（如仍有未解决审阅项则不为空）

---

## Chat 对话驱动的优化流程

当用户通过聊天触发简历优化时，完整流程如下：

```
用户: "帮我优化简历"
  │
  ├── POST /api/chat/stream
  │
  ├── chat.py: iter_chat_events()
  │     ├── 从 SQLite 恢复 AgentContext
  │     ├── 检查是否有进行中的面试（有则走面试流程）
  │     └── AgentCore.run(context, message)
  │
  ├── AgentCore Phase 1: 意图识别（intent_gate.py）
  │     ├── 规则检测: user_message_requests_resume_workflow()
  │     │     └── 关键词匹配: "优化简历"、"改简历"、"简历分析"、"简历诊断" 等
  │     │     └── 复合匹配: "简历" + "帮我看/帮忙看/看一下"
  │     │     └── 英文匹配: "cv" + "optimize/rewrite/review/improve/polish"
  │     ├── LLM 分类: classify_intent()
  │     │     └── 结果: IntentGateResult(intent="resume_optimize",
  │     │           plan=["search_external_jobs", "generate_resume"])
  │     └── 核心工具强制补入（INTENT_REQUIRED_TOOLS）
  │           └── resume_optimize 必须包含 generate_resume
  │
  ├── AgentCore Phase 2: 计划生成
  │     ├── LLM 或 _react_loose_plan 生成工具序列
  │     ├── 可能有前置工具（如 search_external_jobs 获取目标岗位）
  │     └── 核心工具 enforce: generate_resume 始终在 plan 中
  │
  ├── AgentCore Phase 3: 执行
  │     ├── _decide() → {action: "tool_call", tool: "generate_resume", ...}
  │     ├── 当 tool_name == "generate_resume":
  │     │     └── 直接迭代 iter_resume_events() → 实时流式子步骤 trace
  │     │           ├── 每个子步骤 yield ("trace", TraceStep)
  │     │           ├── 最终 yield ("result", ResumeResponse.model_dump)
  │     │           └── 设置 _trace_streamed = true 避免重复入 trace
  │     ├── 结果存入 context.tool_results["generate_resume"]
  │     └── 标记 _trace_streamed 后不再次加入 all_trace_steps
  │
  ├── AgentCore Phase 4: Plan Adjustment
  │     ├── _adjust_after_generate_resume()
  │     └── 如果 gap score < 40%: 在剩余计划前插入 match_jobs
  │           └── 原因: "简历与目标岗位匹配度仅 X%，建议先重新匹配更合适的岗位"
  │
  └── AgentCore Phase 5: 生成回复
        ├── _response_generate_resume()
        └── 格式: "简历优化完成。\n- 匹配度：X%\n- 建议1\n- 建议2\n- 建议3"
```

### 意图识别的关键词规则

在 `intent_gate.py` 的 `user_message_requests_resume_workflow()` 中：

**直接动作短语**（任意一项即触发 resume_optimize 意图）:
- "优化简历"、"改简历"、"生成简历"、"简历优化"
- "定制简历"、"写简历"、"润色简历"、"改写简历"
- "完善简历"、"调整简历"、"修改简历"
- "分析简历"、"诊断简历"、"评价简历"、"检查简历"
- "简历诊断"、"简历分析"
- "简历建议"、"简历问题"
- "简历有什么问题"、"简历哪里有问题"

**复合匹配**:
- "简历" + ("帮我看" / "帮忙看" / "看一下" / "看下" / "看看" / "过一下")

**英文匹配**:
- "cv" + ("optimize" / "rewrite" / "review" / "improve" / "polish")

**负向阻断**（不触发，走 chat 意图）:
- `user_message_asks_resume_visibility()` — 仅问"我的简历"而不要求修改

### Plan Adjustment（匹配度不足时自动重定向）

当 `generate_resume` 返回的 `gapAnalysis.score < 40%` 时，`_adjust_after_generate_resume()` 将剩余计划替换为 `["match_jobs"]`，让用户先匹配更合适的岗位。

### 独立简历优化页面流程

```
用户在 /resume 页面填写表单 / 上传简历
  │
  ├── 上传阶段: POST /api/resumes/parse-upload
  │     ├── 提取文件文本（PDF/DOCX/TXT）
  │     ├── 保存 ResumeAsset
  │     └── 返回结构化草稿供页面回填
  │
  ├── 填写/确认: 用户可编辑自动抽取的简历内容
  │
  ├── 点击"生成优化简历":
  │     ├── 构建 ResumeRequest（含 candidate, resumeText, structuredResume,
  │     │     targetJobId, phase="draft"）
  │     ├── POST /api/resumes/generate/stream
  │     │     └── backend_api.py → iter_resume_events(request)
  │     │           └── 流式返回 NDJSON: trace → result
  │     └── 前端展示:
  │           ├── 实时 Trace 进度（解析→JD 分析→差距分析→各版生成→各项审查）
  │           ├── 差距分析卡片（匹配/缺失/弱表达 + 分数）
  │           ├── 评分分解（各维度证据句）
  │           └── 三版简历（基础版/定制版/优化版）tab 切换
  │
  ├── 审阅阶段:
  │     ├── 内联审阅标签（改写/丰富化/事实校验）
  │     ├── 用户逐项 accept / reject / supplement
  │     ├── 支持即时重写单个审阅项: POST /api/resumes/review-item/rewrite
  │     └── 所有决策解决后自动触发终版:
  │           └── 构建 ResumeRequest(..., phase="finalize", reviewSessionId, reviewDecisions)
  │
  └── 完成阶段:
        ├── 三版简历 tab 展示（含 ATS 关键词、质量检查、优化建议）
        ├── 导出: POST /api/resumes/export → DOCX / PDF
        └── 保存为 ResumeAsset: 历史版本可查看/设为默认/归档
```

### 前端页面与组件

| 组件 | 文件 | 功能 |
|---|---|---|
| ResumePage | `frontend/src/pages/ResumePage.tsx` | 简历优化主页面（1769 行）——上传/手动输入、目标岗位选择、流式生成、内联审阅、三版展示、导出 |
| ResumeLivePreview | `frontend/src/components/ResumeLivePreview.tsx` | 实时解析预览——骨架加载、结构摘要卡片（技能/教育/项目/实习数）、中间态 Markdown 预览 |
| InlineReviewPreview | 内嵌于 ResumePage 的审阅层 | 在 Markdown 预览上叠加审阅标签：改写/丰富化/事实校验 |
| TraceTimeline | `frontend/src/components/TraceTimeline.tsx` | 实时 Trace 进度时间线 |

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
| `reviewItems` | list[ResumeReviewItem] | 待处理审阅项（前端逐项展示） |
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
| `agent-service/app/agent/tools/resume_events.py` | 匹配事件工具包装（`iter_resume_events_as_dict`） |
| `agent-service/app/agent/core.py` | AgentCore 执行循环（`generate_resume` 分支直接迭代 iter_resume_events） |
| `agent-service/app/agent/intent_gate.py` | 意图识别（`resume_optimize` 规则 + LLM） |
| `agent-service/app/agent/context.py` | AgentContext 状态管理 |
| `agent-service/app/backend_api.py` | REST 端点（简历生成、解析上传、导出、审阅重写、CRUD） |
| `agent-service/app/llm.py` | NarrativeEngine LLM 封装 |
| `agent-service/app/scoring/compute.py` | 岗位匹配评分引擎（简历工作流不直接使用） |
| `agent-service/app/scoring/normalize.py` | 技能同义词归一化 |
| `agent-service/app/domain_tools/text_extract.py` | PDF/DOCX/TXT 文本抽取 |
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
| `ZIZAI_JOBS_ENABLED` | false | 是否启用自在招聘搜索 |
| `EXTERNAL_JOBS_HTTP_ENABLED` | false | 是否启用通用 HTTP 搜索 |
| `AGENT_REACT_ON_EMPTY_PLAN` | false | 计划为空时是否启用关键词兜底 |
| `AGENT_MAX_ITERATIONS` | 15 | 最大执行步数 |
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
- **后端处理**: `agent-service/app/backend_api.py` — 使用 python-docx（DOCX）或 reportlab/Markdown→PDF 渲染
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

**用户说"优化简历" → 有简历文本 → 有目标岗位:**
```
意图识别 → resume_optimize → plan: [search_external_jobs, generate_resume]
  → generate_resume(phase="draft")
  → resume.parse: 从 resume_text 解析结构化简历
  → resume.jd_parse: 从 target_job_id 获取 JD 并分析
  → resume.gap_analysis: 匹配度 78%
  → resume.base_render: 清洗格式
  → resume.targeted_render: JD 排序
  → resume.rewrite: 4 线程并行重写，产生 12 条修改
  → resume.vague_detect: 检出 3 处模糊表述
  → resume.enrich: 生成具体化建议
  → resume.tone_check: 自动修正 1 处语气
  → resume.fact_check: 校验 8 项，1 项无证据
  → resume.typo_check: 无错误
  → resume.user_input_gate: 无需补充
  → status="needs_review"，5 个审阅项等待用户
  → 前端展示内联审阅标签
  → 用户逐项 accept/reject/supplement
  → 自动触发 finalize:
    → generate_resume(phase="finalize", reviewSessionId, reviewDecisions)
    → 应用决策，重新组装
    → 重新事实校验（去重已处理项）
    → ATS 关键词 + 最终质量检查
    → status="completed"
  → 前端展示三版简历 + ATS 关键词 + 质量检查
```

**用户说"优化简历" → 无简历文本 → 需要用户输入:**
```
意图识别 → resume_optimize → generate_resume(phase="draft")
  → resume.parse: 空 resume_text + candidate.skills=[], projects=[]
  → resume.jd_parse: 自动检索外部 JD 成功
  → resume.gap_analysis: 匹配度 35%（只有基础分）
  → resume.rewrite: 修改数 0
  → resume.vague_detect: 0
  → resume.tone_check: 0
  → resume.fact_check: 无内容可校验
  → resume.user_input_gate: 检测到 JD 有技能要求但无项目
    → 创建 ResumeUserInputRequest: "请补充你最相关的项目经历"
  → status="needs_input"
  → 前端展示信息补充表单
```

**全流程（匹配→简历→面试）:**
```
意图识别 → full_workflow → plan: ["match_jobs", "generate_resume", "start_interview"]
  → match_jobs: 匹配出 8 个岗位
  → generate_resume: 从 match 结果的 top-1 获取 job_snapshot 作为目标
    → 草稿阶段 → 审阅 → 终版阶段
  → start_interview: 以优化后的简历为基础开始模拟面试
```

**Plan Adjustment 触发（匹配度 < 40%）:**
```
generate_resume 返回 gapAnalysis.score = 32%
  → _adjust_after_generate_resume:
    → 原因: "简历与目标岗位匹配度仅 32%，建议先重新匹配更合适的岗位"
    → 新 plan: ["match_jobs"] + [剩余原有计划]
  → 用户被引导到岗位匹配流程
```

---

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
