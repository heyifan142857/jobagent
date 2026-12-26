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
- **参数**: `query`、`preferred_skills`、`limit`、`preferred_city`、`candidate_role`
- **搜索词 `query`（`infer_match_search_query`）**：显式 `target_role`（经 `session_target_role.clean_target_role_text` 去除 `求职意向` 前缀、量词“一份/一个”和尾部“岗位/职位/相关职位/方向”噪声，并校验 `is_plausible_target_role`）> 简历推断岗位；角色含中文时直接作为搜索词，纯英文角色映射为对应中文方向词；两者都缺失时才退回按技能方向猜测（默认兜底“软件开发”）。若简历清洗函数只认少数开发后缀而返回空，但原词本身是合理岗位（如“数据分析”“数据工程”“机器学习”“安全工程”），会保留原词而不再误回退“软件开发”。简历里的 `求职意向：` 前缀和尾随的 `技能：...` 段也会在 `resume_profile_infer.normalize_target_role` 中剥离。
- **召回技能 `preferred_skills`**：候选人 `skills` 与解析简历 `skills` 去重合并（最多 20 个），因此简历里有但表单未填的技能也能参与召回。
- **召回规模**：`search_limit = min(max(limit*3, limit+15), 60)`，给后续角色兼容性过滤留出候选余量。
- **数据源**：启用真实来源时优先自在招聘，其次通用 HTTP。两者都未配置时可用 `data/external_jobs_mock.json`。真实接口失败时不会自动切换到模拟数据。详见[外部岗位检索](external-jobs-api.md)。
- **检索排序**：`job_search_score()` 按完整 query 命中标题/类型（+35）、角色特征 token 命中（+20，`_query_match_tokens` 不加入通用词 `开发`/`工程师` 或噪声 bigram，但补充了前端/后端/数据分析/嵌入式/机器学习/大数据/安全/游戏/云计算/大模型等方向特征词）、技能交集（每项 +12）、标签命中（+4）和城市精确命中（+20）打分。检索分与后续匹配分含义不同。
- **检索阶段过滤**：`is_search_hard_excluded` 只硬排除技术与非技术错向（含非技术候选对技术岗），跨技术方向（如前端对后端）保留到打分前的 `is_job_role_compatible` 统一过滤。

#### 2b. 本地岗位降级、补充与去重

`useExternalJobs=false` 或外部结果为空时，匹配工作流调用 `search_jobs` 读取 `data/jobs.json`。当返回来源明确为 `zizai` 或 `http`、已有命中但不足目标条数（`limit`）时，工作流还会尝试补入本地候选项并截断到 `search_limit`。另外，若外部候选非空（如 mock 岗位较少时个别岗位靠技能重叠入选）、但在打分阶段经 `is_job_role_compatible` 全部过滤导致 `compute_match_scores` 为空，且尚未走过本地降级，工作流会补查一次本地 `search_jobs` 重新评分，避免本地有对口岗位却返回 0 条。

去重由 `_merge_unique_jobs` 完成，综合比对 `canonicalJobId`、`provider+providerJobId`、`id` 以及归一化后的 `(title, company)`。由于 `canonicalJobId` 哈希包含 `provider`（见[约定](conventions-external-jobs-profile-hints.md)），跨来源同一岗位主要靠 `(title, company)` 去重。进入详情查询前也会先对 `search_results` 去重。

### Stage 3: 获取岗位详情（get_job_detail）

- **位置**: `agent-service/app/domain_tools/job.py` → `get_job_detail()`
- **调用次数**: 每个搜索结果调用一次（串行）
- **查询键优先级**: `canonicalJobId` > `provider + providerJobId` > `job_id`
- **数据源**: 外部详情缓存 → 本地 jobs.json → external_jobs_mock.json → HTTP 接口
- **输出**: 完整岗位行，包含 `title`、`company`、`city`、`skills`、`description` 等

### Stage 4: 匹配评分（score_match）

- **位置**: `agent-service/app/scoring/compute.py` → `compute_match_scores()`
- **方式**: 规则引擎（生产工作流调用时 `llm=None`，全部走本地规则与同义词表）。只有显式传入非 heuristic 模式的 `NarrativeEngine` 时才启用 LLM 技能同义词映射和每 6 个岗位一批的 JD 必需/加分技能分类。
- **角色兼容性前置过滤**：打分前先按 `role_family.is_job_role_compatible` 过滤明确错向的岗位（技术与非技术互斥、不相交的非技术族互斥、不相交的技术族互斥；全栈与技术岗互相兼容）。

#### 候选人上下文提取
1. 学历等级量化（0-4 级：无=0，大专/专科=1，本科=2，硕士=3，博士=4）。候选人有多段学历取最高等级；一段文本含多个等级（如 `大专/本科`）候选人取最高、岗位最低要求取最低。
2. 技能归一化：`profile.skills + parsed.skills` 走同义词表归一化；同时对摘要、项目、实习、经历文本做**技能词表边界匹配**（词表来自同义词表键值与本地岗位技能词），只提取已知技术词，不把整句中文切成“伪技能”。
3. 城市提取：`preferred_city` > 摘要城市关键词 > 可选 LLM 提取。**不会**把实习/项目所在地的城市直接当作期望工作城市；未明确时返回未知。
4. 经验年限：从 `experienceLevel` 解析年限（应届/在校/实习按 0 年，区间取最低年限）。

#### 岗位上下文提取
1. 技能归一化（同义词表 + 空值/数字等噪声过滤）；当岗位 `skills` 为空时，从 JD 描述中用词表边界匹配补充技能。
2. Required / Bonus 拆分：显式传入 LLM 时走批量 LLM 分析；否则走规则拆分 `_rule_split_jd_skills`——只有当某项技能在 JD 分句中的**所有**提及都带 `优先`/`加分`/`nice to have`/`preferred` 等词时才归入 bonus，其余默认 required。
3. 硬技术技能过滤：`filter_hard_technical_skills` 剔除含 `团队`/`沟通`/`协作`/`经验`/`优先` 等软性或泛化标记的技能，打分的 required/bonus 与最终优劣势共用这一过滤结果。
4. 学历要求解析（最低等级）、城市字符串、JD 最低工作年限提取（`X-Y年`/`X年以上`/`X年经验`，不匹配毕业年份）。

#### 评分公式（`_compute_single_score`）

| 维度 | 满分 | 说明 |
|---|---|---|
| 基础分 | 5 | 固定起始分 |
| Required 必需技能覆盖 | 50 | `50 × (精确命中数 + 0.3 × 仅关联技能命中数) / 必需技能数`；关联技能仅取 `_SKILL_RELATED` 中的保守映射（如 CSS↔Tailwind、JS↔TS、Vite↔Webpack），关联命中按 `RELATED_SKILL_CREDIT = 0.3` 折算。必需集为空时给中性 20 分 |
| Bonus 加分技能 | 5 | `5 × 精确命中加分技能数 / 加分技能数`；无加分技能时为 0（可抵消部分 required 缺口使总分逼近 100） |
| 岗位方向契合 | 25 | 取 `max(0, role_alignment_bonus(...))`：目标角色名完整出现在标题=25，核心角色词一致（如前端、后端，区分数据分析与数据开发）=21，同非技术族=19，同技术族=17，全栈对技术岗=15，角色词片段命中=10，方向无法识别兜底=6。不再叠加额外的标题包含分 |
| 学历匹配 | 8 | 满足/超过或岗位不限=8，低一级=4，未知=4，差距大=0 |
| 城市匹配 | 7 | 同城（去“市”后缀、多城市拆分或包含匹配）=7，岗位为远程/全国=6，未知=4，邻近城市=4，不同=0 |
| 经验年限匹配 | 5 | 达到岗位最低年限=5，低约 1 年内=3，任一侧未知（中性）=3，明显不足=0 |

- **总分范围 0–100**：各项加总四舍五入后截断到 `[0, 100]`，不再统一封顶在 98。
- **关联技能与缺口口径一致**：关联技能只提供 0.3 的部分分，不会把必需技能从 `gapAnalysis` 中抹掉。`strengths` 只列精确覆盖的 required/bonus 硬技能，`gapAnalysis` 只列未精确覆盖的 required 硬技能，顺序沿用 JD `skills` 的出现顺序（不再按字母序），最多各 3 条。
- **分数区间文案**：`score` 是综合匹配分，summary 写“综合匹配度 X 分”而非“技能匹配度 X%”：≥85“高度契合”，70–84“较为契合”，60–69“有一定契合度”，<60 明确提示“技能或条件仍有差距……可作保底参考”。

#### 角色族（`role_family.py`）

- 技术族：`frontend`、`backend`、`fullstack`、`data`、`test`、`ops`、`mobile`、`embedded`；非技术/非研发族：`sales`、`product`、`hr`、`finance`、`admin`、`design`（UI/视觉/交互/设计师归 `design`，不归 `frontend`）。
- ASCII 标记（如 `java`、`ui`、`qa`、`react`、`css`、`hr`、`ux`、`bd` 等）按词边界匹配：`java` 不会误命中 `JavaScript`；`python开发` 等中英混合标记忽略大小写。
- 岗位方向优先用标题识别，标题识别不到族时才回退用 `jobType` 识别。

### Stage 5: 结果组装（finish）

- **输出**: `MatchResponse`
  - `matches`（JSON 字段名）：每个 `MatchItem` 含 `jobId`、`score`、`summary`、`strengths`、`gapAnalysis`、`jobRef`、`jobSnapshot`、`profileUpdateHints`
  - **筛选（`select_ranked_matches`）**：优先取 `score >= 60` 的岗位最多 `limit` 个；若达标数不足 `limit`，继续按分数从高到低用 `<60` 的岗位补足 `limit`（候选总数不足 `limit` 时全部返回）。只要返回列表中存在 `<60` 的岗位，`warnings` 就会追加保底参考提示。
  - `profile_update_hints`：只从 `score >= 60` 的匹配项的 `gapAnalysis` 中提取（跳过“可继续补充……”），合并去重后最多 24 条（单岗位最多 8 条，`confidence=0.65`）。低于 60 分的保底岗位不产生技能缺口线索，避免低质量匹配污染画像线索。
  - `trace`: 所有 TraceStep
  - `warnings`: 累积的警告（含外部降级、本地补足、保底低分提示）

---

## Chat 对话驱动的匹配流程

聊天请求由 `workflows/chat.py` 恢复上下文。`MultiAgentOrchestrator` 将意图计划拆成执行阶段。查看已有结果可以走 `match_recall`，新匹配则由 `job_match` 阶段调用 `match_jobs`。需要先检索 JD 时，计划还可包含 `research` 阶段。

### 聊天入口参数优先级（`_build_match_request`）

`_run_match_jobs` 与流式 `_stream_match` 统一经 `agent-service/app/agent/tools/match_events.py` 的 `_build_match_request` 构造 `MatchRequest`：

- `target_role` 优先级：**当次显式传入的 `target_role`**（需通过合理性校验）> `resolve_effective_target_role` 解析出的会话/画像目标岗位 > 简历推断岗位。用户在画像已有前端目标时说“帮我匹配 Java 后端岗”会按当次后端目标匹配，且不会直接改写长期画像。
- `preferred_city`：显式传入时覆盖当次 `MatchRequest.candidate.preferredCity`（只作用于本次检索与打分），未传则沿用候选人画像城市。
- `use_external_jobs`：同时受工具管理开关（`search_external_jobs` 是否启用）和用户当次参数约束；显式传 `use_external_jobs=false` 时不会发起外部检索，直接走本地岗位库。

匹配阶段可以输出 `profileUpdateHints`。线索仅作为后续判断的依据，进入长期画像仍需经过画像更新质量门。排查时先区分“没有候选岗位”和“前置阶段没有可用结果”，再核对检索来源及阶段状态。见[多 Agent 架构](multi-agent-architecture.md)。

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

内置 `COMMON_SYNONYMS` 表包含 101 个技术栈同义词映射（并统一转小写查找），如:
- `react.js` → `react`，`vue3` → `vue.js`
- `golang` → `go`，`k8s` → `kubernetes`
- `ml` → `machine learning`，`大模型` → `llm`

其他规则：
- 纯数字版本号（如裸 `18`）和单字符噪声归一化为 `""`，随后由 `filter_canonical_skills` 过滤。
- `normalize_skills_with_llm` 在未传 `llm`（或为 heuristic 模式）时使用本地表，映射值同样经 `normalize_skill` 清洗。
- 同义词（等价替换）与 `_SKILL_RELATED`（相关但不等价的技术，仅在评分时给 0.3 折算）是两套机制，不要混用。

显式传入可用 `llm` 时，可对大规模技能集（每批 30 个）启用 LLM 批量增强归一化；匹配工作流默认走本地表。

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
