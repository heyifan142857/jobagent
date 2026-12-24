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
输入: MatchRequest { candidate, resumeText, targetRole, limit }
  │
  ├── Stage 1: parse_resume ── 简历结构化解析
  ├── Stage 2: search_external_jobs ── 外部岗位搜索
  │     └── (无结果时降级) search_jobs ── 本地岗位搜索
  ├── Stage 3: get_job_detail ── 逐个获取岗位详情
  ├── Stage 4: score_match ── 多维匹配评分
  └── Stage 5: finish ── 组装 MatchResponse 返回
```

### Stage 1: 简历解析（parse_resume）

- **位置**: `agent-service/app/tools.py` → `parse_resume_text()`
- **输入**: 用户上传/填写的原始简历文本 + `CandidateProfile`
- **输出**: `StructuredResume`（含教育、实习、项目、技能等结构化字段）
- **依赖**: 如果用户未提供 resume_text，则尝试从会话上下文中获取

### Stage 2: 岗位搜索

#### 2a. 外部岗位搜索（search_external_jobs）

- **位置**: `agent-service/app/tools.py` → `search_external_jobs()`
- **参数**: `query`（目标岗位）、`preferred_skills`、`limit`、`preferred_city`
- **数据源优先级**:

```
1. Zizai API（自在招聘）  ── ZAI_API_KEY + ZIZAI_JOBS_ENABLED=true 时启用
2. 通用 HTTP 搜索         ── EXTERNAL_JOBS_HTTP_ENABLED 时启用
3. Mock 数据              ── data/external_jobs_mock.json（无 API key 时兜底）
```

- **内部排序**: 使用 `_job_search_score()` 启发式打分（标题匹配 +35，技能重叠 +12/项，同城 +20）
- **输出**: `{"jobs": [...], "count": N, "query": "...", "warnings": [...]}`

#### 2b. 本地岗位降级（search_jobs）

- **触发条件**: 外部搜索返回 0 个结果
- **位置**: `agent-service/app/tools.py` → `search_jobs()`
- **数据源**: `data/jobs.json`，通过 `DataStore.load_jobs()` 加载
- **标记**: 降级时添加警告 "外部岗位库无命中，已降级使用本地 jobs.json"

### Stage 3: 获取岗位详情（get_job_detail）

- **位置**: `agent-service/app/tools.py` → `get_job_detail()`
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

当用户通过聊天触发匹配时，完整流程如下：

```
用户: "帮我匹配岗位"
  │
  ├── POST /api/chat/stream
  │
  ├── chat.py: iter_chat_events()
  │     ├── 从 SQLite 恢复 AgentContext
  │     ├── 检查是否有进行中的面试（有则走面试流程）
  │     └── AgentCore.run(context, message)
  │
  ├── AgentCore Phase 1: 意图识别（intent_gate.py）
  │     ├── 规则检测: user_message_requests_match_workflow()
  │     │     └── 关键词匹配: "岗位推荐"、"找岗位"、"匹配职位" 等
  │     └── LLM 分类: classify_intent()
  │           └── 结果: IntentGateResult(intent="job_match", plan=["match_jobs"])
  │
  ├── AgentCore Phase 2: 执行
  │     ├── _decide() → {action: "tool_call", tool: "match_jobs", ...}
  │     ├── _execute_tool("match_jobs", args, context)
  │     │     └── registry.execute("match_jobs", args)
  │     │           └── _run_match_jobs() → iter_match_events_as_dict()
  │     │                 └── 进入上述 5 阶段流水线
  │     ├── _check_plan_adjustment("match_jobs", result)
  │     │     └── 如果 0 个匹配: 替换剩余计划为 ["search_jobs"]
  │     └── 结果存入 context.tool_results["match_jobs"]
  │
  └── AgentCore Phase 3: 生成回复
        ├── matches > 0: LLM 或启发式格式化结果
        └── matches = 0: 提示用户完善信息或使用搜索
```

### 意图识别的关键词规则

在 `intent_gate.py` 的 `user_message_requests_match_workflow()` 中：

**正向匹配**（任意一项即触发）:
- "岗位推荐"、"职位推荐"、"找岗位"、"找工作"、"投递岗位"
- "岗位匹配"、"职位匹配"
- "外部岗位"、"外部招聘"、"自在招聘"
- "重新匹配"、"再匹配"、"刷新匹配"
- "匹配" + ("岗位"/"职位"/"工作"/"岗"/"求职"/"推荐")
- "匹配" + ("帮我"/"给我"/"重新"/"再"/"继续"/"更多")

**负向阻断**:
- "不要匹配"、"不匹配" → 不触发匹配意图

### Plan Adjustment（零结果时自动重定向）

当 `match_jobs` 返回 0 个匹配时，`_adjust_after_match_jobs()` 会将剩余计划替换为 `["search_jobs"]`，让用户改用关键词搜索获取候选岗位。

---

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
  │     ├── run_match(request) → iter_match_events()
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
| `agent-service/app/workflows/chat.py` | Chat 入口，AgentCore 集成 |
| `agent-service/app/workflows/workflow.py` | 全流程编排（match→resume→interview） |
| `agent-service/app/agent/core.py` | AgentCore 执行循环 |
| `agent-service/app/agent/intent_gate.py` | 意图识别（规则 + LLM） |
| `agent-service/app/agent/tools/__init__.py` | Tool 注册，`_run_match_jobs`，plan adjustment |
| `agent-service/app/agent/tools/match_events.py` | 匹配事件工具包装 |
| `agent-service/app/agent/context.py` | AgentContext 状态管理 |
| `agent-service/app/scoring/compute.py` | 多维评分引擎 |
| `agent-service/app/scoring/normalize.py` | 技能同义词归一化 |
| `agent-service/app/tools.py` | search_jobs, search_external_jobs, get_job_detail, parse_resume_text |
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
| `ZIZAI_JOBS_ENABLED` | false | 是否启用自在招聘搜索 |
| `EXTERNAL_JOBS_HTTP_ENABLED` | false | 是否启用通用 HTTP 搜索 |
| `external_jobs_search_url` | 无 | 通用 HTTP 搜索 URL |
| `AGENT_REACT_ON_EMPTY_PLAN` | false | 计划为空时是否启用关键词兜底 |
| `AGENT_MAX_ITERATIONS` | 15 | 最大执行步数 |
| `AGENT_MAX_REPAIR_ATTEMPTS` | 2 | 工具失败最大重试次数 |
| `MATCH_RESULT_LIMIT` | 15 | 匹配结果上限 |

---

## 常见流程

**用户说"匹配岗位" → 无简历 → 无结果:**
```
意图识别 → job_match → match_jobs 执行
  → 无 resume_text → 用 CandidateProfile 中的 summary 替代
  → search_external_jobs → 可能返回 0 结果
  → compute_match_scores → 0 匹配
  → plan_adjustment → 改为 search_jobs
  → 用户被告知可搜索或完善信息
```

**用户说"帮我匹配 → 然后生成简历 → 再面试":**
意图识别 → full_workflow → plan: ["match_jobs", "generate_resume", "start_interview"]
→ 依次执行三个工具，每个工具的结果传递给下一个
