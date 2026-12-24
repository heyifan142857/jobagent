# 岗位匹配工作流（Job Matching Workflow）

## 概述

岗位匹配是 JobAgent 的核心能力之一。用户通过聊天或独立匹配页面输入求职意向和个人信息，系统经过 **简历解析 → 岗位搜索 → 详情获取 → 多维评分** 四个阶段，输出带有匹配分数、优势分析和差距分析的推荐岗位列表。

---

## 入口

岗位匹配有 **三条路径** 进入：

| 入口 | 路由 | 触发方式 |
|---|---|---|
| **Chat 对话驱动** | `POST /api/chat` 或 `/api/chat/stream` | 用户在聊天中发送"帮我匹配岗位"等自然语言指令 |
| **独立匹配页面** | `POST /api/jobs/match` 或 `/api/jobs/match/stream` | 用户在 `/match` 页面填写表单后提交 |
| **全流程编排** | `POST /api/workflows/full-cycle` 或 `/api/workflows/full-cycle/stream` | 用户触发"匹配→简历→面试"一站式流程 |

---

## 核心流水线

所有入口最终汇聚到 `agent-service/app/workflows/matching.py` 中的 `iter_match_events(request)` 生成器。该流水线分为 5 个阶段，按序执行：

```
输入: MatchRequest { candidate, resumeText, limit, conversationSessionId, useExternalJobs }
  │
  ├── Stage 1: parse_resume ── 简历结构化解析
  ├── Stage 2: search_external_jobs ── 外部岗位搜索
  │     └── (无结果时降级) search_jobs ── 本地岗位搜索
  ├── Stage 3: get_job_detail ── 逐个获取岗位详情
  ├── Stage 4: score_match ── 多维匹配评分
  └── Stage 5: finish ── 组装 MatchResponse 返回
```

### Stage 1: 简历解析（parse_resume）

- **位置**: `agent-service/app/domain_tools/resume.py` → `parse_resume_text()`
- **输入**: 用户上传/填写的原始简历文本 + `CandidateProfile`
- **输出**: `StructuredResume`（含教育、实习、项目、技能等结构化字段）
- **依赖**: 聊天入口恢复当前会话的简历，独立页面通过请求传入候选人和可选简历文本

### Stage 2: 岗位搜索

#### 2a. 外部岗位搜索（search_external_jobs）

- **位置**: `agent-service/app/domain_tools/job.py` → `search_external_jobs()`
- **参数**: `query`（目标岗位）、`preferred_skills`、`limit`、`preferred_city`
- **数据源**：启用真实来源时优先自在招聘，其次通用 HTTP。两者都未配置时可用 `data/external_jobs_mock.json`。真实接口失败时不会自动切换到模拟数据。详见[外部岗位检索](external-jobs-api.md)。
- **检索排序**：`job_search_score()` 考虑标题、岗位类型、技能交集、标签和城市。检索分与后续匹配分含义不同。

#### 2b. 本地岗位降级与补充

`useExternalJobs=false` 或外部结果为空时，匹配工作流调用 `search_jobs` 读取 `data/jobs.json`。当返回来源明确为 `zizai` 或 `http`、已有命中但不足目标条数时，工作流还会尝试补入本地候选项并去重。

### Stage 3: 获取岗位详情（get_job_detail）

- **位置**: `agent-service/app/domain_tools/job.py` → `get_job_detail()`
- **调用次数**: 每个搜索结果调用一次（串行）
- **查询键优先级**: `canonicalJobId` > `provider + providerJobId` > `job_id`
- **数据源**: 外部详情缓存 → 本地 jobs.json → external_jobs_mock.json → HTTP 接口
- **输出**: 完整岗位行，包含 `title`、`company`、`city`、`skills`、`description` 等

### Stage 4: 匹配评分（score_match）

- **位置**: `agent-service/app/scoring/compute.py` → `compute_match_scores()`
- **方式**: 纯规则引擎 + 可选的 LLM 前置处理（非注册 Tool，直接函数调用）
- **流程**:

#### 候选人上下文提取
1. 学历等级量化（0-4 级：无=0，本科=2，硕士=3，博士=4）
2. 技能归一化（硬编码同义词表覆盖约 150 个 CS 技术栈变体）
3. 城市提取（preferred_city > 摘要关键词 > LLM > 关键词扫描）

#### 岗位上下文提取
1. 技能归一化（同上同义词表）
2. 批量 JD 技能分析（每 6 个岗位一组，LLM 分类 required vs bonus）
3. 学历要求解析、城市提取

#### 评分公式（`_compute_single_score`）

| 维度 | 满分 | 说明 |
|---|---|---|
| 基础分 | 25 | 每个岗位的起始分 |
| Required 技能匹配 | 32 | +8/项，上限 32 |
| Bonus 技能匹配 | 6 | +2/项，上限 6 |
| 技能缺口 | -15 | -5/项未满足的 required 技能，下限 -15 |
| 岗位标题匹配 | 12 | 目标岗位关键词出现在 JD 标题中则 +12 |
| 岗位类型匹配 | 6 | 目标岗位出现在 JD 的 job_type 字段中则 +6 |
| 学历匹配 | 10 | 满足/超过=10，低一级=5，未知=5，差距大=0 |
| 城市匹配 | 8 | 同城=8，附近城市=5，未知=4，不同=0 |

**总分上限为 98**（不会出现满分 100）。

### Stage 5: 结果组装（finish）

- **输出**: `MatchResponse`
  - `match_items`: 每个 `MatchItem` 含 `jobId`、`score`、`summary`、`strengths`、`gapAnalysis`、`jobRef`、`jobSnapshot`
  - `profile_update_hints`: 从所有高分匹配中聚合的技能补强建议（去重，最多 24 条）
  - `trace`: 所有 TraceStep
  - `warnings`: 累积的警告

---

## Chat 对话驱动的匹配流程

聊天请求由 `workflows/chat.py` 恢复上下文。`MultiAgentOrchestrator` 将意图计划拆成执行阶段。查看已有结果可以走 `match_recall`，新匹配则由 `job_match` 阶段调用 `match_jobs`。需要先检索 JD 时，计划还可包含 `research` 阶段。

匹配阶段可以输出 `profileUpdateHints`。线索仅作为后续判断的依据，长期画像建议需要用户确认。排查时先区分“没有候选岗位”和“前置阶段没有可用结果”，再核对检索来源及阶段状态。见[多 Agent 架构](multi-agent-architecture.md)。

## 独立匹配页面流程

用户在前端 `/match` 页面填写表单后：

```
填写表单 → 点击"开始匹配"
  │
  ├── 构建 MatchApiPayload（CandidateProfile + resumeText）
  ├── POST /api/jobs/match/stream
  ├── backend_api.py: match_jobs_stream()
  │     ├── 保存 Candidate 到数据库
  │     ├── 校验并归一化 Candidate
  │     ├── 创建 MatchRequest
  │     ├── iter_match_events(request)
  │     └── _match_response() 后处理:
  │           ├── 用本地岗位地图补充每个 match 的 job summary
  │           └── 持久化每个 match 的 MatchReport
  │
  └── 前端展示:
        ├── 实时 Trace 进度（解析→搜索→评分）
        └── 结果卡片（岗位名、公司、匹配分、优势、差距分析）
```

### 前端页面

| 组件 | 文件 | 功能 |
|---|---|---|
| JobMatchPage | `frontend/src/pages/JobMatchPage.tsx` | 表单 + 结果展示主页面 |
| MatchListPageBar | `frontend/src/components/MatchListPageBar.tsx` | 分页（每页 5 条） |
| MatchTreatmentDetail | `frontend/src/components/MatchTreatmentDetail.tsx` | 薪资/福利详情弹窗 |
| TraceTimeline | `frontend/src/components/TraceTimeline.tsx` | 实时进度时间线 |

---

## 技能归一化

**位置**: `agent-service/app/scoring/normalize.py`

硬编码的同义词表覆盖约 150 个技术栈变体，如:
- `react.js` → `react`，`vue3` → `vue.js`
- `golang` → `go`，`k8s` → `kubernetes`
- `机器学习` → `ml`，`大模型` → `llm`

对大规模技能集（每批 30 个）可启用 LLM 批量增强归一化。

---

## 关键文件索引

| 文件 | 作用 |
|---|---|
| `agent-service/app/workflows/matching.py` | 匹配流水线核心（5 阶段生成器） |
| `agent-service/app/workflows/chat.py` | 聊天请求与会话恢复 |
| `agent-service/app/workflows/workflow.py` | 全流程编排（match→resume→interview） |
| `agent-service/app/agent/workflow_executor.py` | 执行匹配工作流阶段 |
| `agent-service/app/agent/intent_planner.py` | 生成意图计划 |
| `agent-service/app/agent/tools/__init__.py` | Tool 注册，`_run_match_jobs`，plan adjustment |
| `agent-service/app/agent/tools/match_events.py` | 匹配事件工具包装 |
| `agent-service/app/agent/context.py` | AgentContext 状态管理 |
| `agent-service/app/scoring/compute.py` | 多维评分引擎 |
| `agent-service/app/scoring/normalize.py` | 技能同义词归一化 |
| `agent-service/app/domain_tools/job.py` | search_jobs, search_external_jobs, get_job_detail |
| `agent-service/app/backend_api.py` | REST 端点（匹配相关） |
| `agent-service/app/models.py` | Pydantic 模型（MatchRequest / MatchResponse / MatchItem） |
| `frontend/src/pages/JobMatchPage.tsx` | 前端匹配页面 |
| `frontend/src/lib/api.ts` | 前端 API 客户端（runMatchStream / runMatch） |
| `frontend/src/lib/types.ts` | TypeScript 类型定义 |
| `frontend/src/lib/matchDefaults.ts` | MATCH_RESULT_LIMIT = 15 |

---

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `ZAI_API_KEY` | 无 | 自在招聘 API 密钥 |
| `ZIZAI_JOBS_ENABLED` | true | 启用自在招聘，实际请求还需要配置密钥 |
| `EXTERNAL_JOBS_HTTP_ENABLED` | false | 是否使用通用 HTTP 检索 |
| `EXTERNAL_JOBS_SEARCH_URL` | 无 | 通用 HTTP 检索地址 |
| `AGENT_JOBS_LIST_MIN_LIMIT` | 15 | Agent 岗位列表工具的最小请求条数，不保证实际命中数量 |

前端的 `MATCH_RESULT_LIMIT` 是 `frontend/src/lib/matchDefaults.ts` 中的常量。数据源选择和降级行为见[外部岗位 API](external-jobs-api.md)。
