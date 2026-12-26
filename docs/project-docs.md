# JobAgent 项目文档

## 1. 项目概述

JobAgent 是一个面向求职场景的 LLM Agent 应用。用户可以在对话页面上传简历、提出岗位匹配、简历优化、模拟面试等需求，Agent 会基于当前会话上下文自主规划、选择工具、执行任务并返回可视化结果。

本地开发主要运行前端和 FastAPI 两个进程。

```text
Frontend: React / Vite
Backend: Python / FastAPI
Agent: Python library inside FastAPI process
Storage: PostgreSQL 16 (Docker, Alembic, RLS) + local JSON data + ChromaDB (RAG)
```

前端请求通过 FastAPI 进入对话编排或直接调用工作流。

```text
frontend -> JWT auth -> agent-service FastAPI -> MultiAgentOrchestrator / workflows / PostgreSQL
```

## 2. 模块说明

### 2.1 前端模块

| 页面 | 路由 | 说明 |
| --- | --- | --- |
| 智能对话 | `/chat` | 核心入口。支持上传简历、选择历史会话、查看 Agent 过程、进入岗位匹配/简历优化/面试子页面。 |
| 一键流程 | `/start` | 项目首页和快捷入口。 |
| 岗位匹配 | `/match` | 展示岗位匹配结果，也可作为独立入口使用。 |
| 简历优化 | `/resume` | 语义校对、事实澄清、A4 终稿、检查提示、导出、对话续改和模拟面试。 |
| 模拟面试 | `/interview` | 全屏沉浸作答（自动计时、即时切题），结束后展示图表复盘报告与逐题回顾；支持从 Chat 带入上下文或查看聊天内面试报告。 |
| 记忆管理 | `/memory` | 自动写入的画像编辑、独立记忆、更新历史（含遗留建议一键写入）与清空。 |
| 设置 | `/settings` | 设置页，管理工具、知识库等配置。 |
| 工具管理 | `/tools` | 重定向到 `/settings?tab=tools`（工具与知识库管理）。 |

根路径 `/` 跳转到 `/chat`。

关键文件：

- `frontend/src/pages/ChatPage.tsx`
- `frontend/src/pages/InterviewPage.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/chatContext.tsx`
- `frontend/src/components/TraceTimeline.tsx`

Chat 页面只保留前端展示所需的轻量状态。会话状态由后端恢复，已确认的长期画像以 PostgreSQL 中的 `user_profile`（按登录账号 `user_id` 隔离）为准。

### 2.2 FastAPI 后端模块

| 文件 | 说明 |
| --- | --- |
| `agent-service/app/main.py` | FastAPI 应用入口，注册 CORS、日志、异常处理、`/agent/*` 和 `/api/*` 路由。 |
| `agent-service/app/backend_api.py` | 前端兼容 API 层，提供 `/api/*` 业务接口。 |
| `agent-service/app/backend_store.py` | PostgreSQL 持久化层（按 `user_id` 过滤并配合 RLS）。 |
| `agent-service/app/models.py` | Agent 工作流请求/响应模型。 |
| `agent-service/app/data_store.py` | 本地岗位与面试模板数据读取。 |
| `agent-service/app/llm.py` | LLM 调用封装与 fallback。 |
| `agent-service/app/streaming.py` | NDJSON 流式响应工具。 |

### 2.3 Agent 模块

| 文件 | 说明 |
| --- | --- |
| `agent-service/app/agent/multi_agent/orchestrator.py` | 对话编排、阶段执行与结果汇总。 |
| `agent-service/app/agent/context.py` | AgentContext，保存会话上下文、工具调用、文件、画像和观察。 |
| `agent-service/app/agent/context_composer.py` | 按阶段聚合上下文，控制进入 LLM prompt 的窗口大小。 |
| `agent-service/app/agent/registry.py` | 工具注册与执行。 |
| `agent-service/app/agent/prompts.py` | Agent 规划、决策、回复、继续和修复提示词。 |
| `agent-service/app/agent/execution_logger.py` | Agent 执行日志。 |
| `agent-service/app/agent/tools/` | 工作流工具适配器。 |

### 2.4 工作流模块

| 文件 | 说明 |
| --- | --- |
| `workflows/chat.py` | 智能对话入口，负责恢复/保存 AgentContext 并调用对话编排器。 |
| `workflows/matching.py` | 岗位匹配。 |
| `workflows/resume.py` | 简历解析、生成和优化。 |
| `workflows/interview/` | 模拟面试、评分、追问和复盘。 |
| `workflows/workflow.py` | 全流程编排。 |

## 3. Agent 上下文设计

当前 AgentContext 由 Agent 后端维护，主要包含：

| 字段 | 说明 |
| --- | --- |
| `conversation_messages` | 用户和 Agent 的自然语言消息。 |
| `tool_calls` | 工具调用名称、参数、是否成功、原始返回值和错误信息。 |
| `observations` | Agent 对工具结果、异常和修复过程的观察。 |
| `artifacts` | 会话文件资产列表，例如上传的简历。 |
| `active_artifacts` | 当前会话优先使用的文件资产。 |
| `portrait` | 会话画像，供展示与候选人信息恢复使用。 |
| `memory_summary`、`session_summary` | 会话级提示与对话压缩摘要。 |
| `profile_user_id`、`user_profile` | 画像归属和本次加载的长期字段。长期摘要位于 `user_profile.memorySummary`。 |
| `memory_notes` | 请求级独立记忆，排除过期条目，不进入序列化会话快照。 |
| legacy fields | `candidate`、`resume_text`、`target_job_id` 等旧工作流兼容字段。 |

已有会话可使用以下最小请求继续聊天：

```json
{
  "message": "帮我规划求职路线",
  "sessionId": 1
}
```

Agent 根据当前登录账号与 sessionId 从 PostgreSQL 恢复上下文。

## 4. 工具注册

当前通过 `ToolRegistry` 注册的工具如下（共 22 个），Agent 在计划和决策阶段根据工具描述自主选择。部分面试检索工具由面试工作流内部直接调用。

| 工具 | 类型 | 说明 |
| --- | --- | --- |
| `search_jobs` | query | 搜索本地岗位库。 |
| `search_external_jobs` | query | 搜索外部招聘平台在招岗位。 |
| `get_job_detail` | query | 获取本地岗位详情。 |
| `fetch_job_jd` | query | 拉取完整岗位 JD 与岗位快照。 |
| `web_search` | query | 联网检索最新信息与外部事实。 |
| `fetch_webpage` | query | 抓取并读取指定 URL 页面内容。 |
| `search_knowledge` | query | 检索已导入的技术知识库。 |
| `search_interview_questions` | query | 检索面试题库。 |
| `search_interview_experiences` | query | 检索面经与公司面试经验。 |
| `search_interview_knowledge` | query | 检索面试官侧计划、出题、评估参考知识（面试工作流内部使用）。 |
| `match_jobs` | workflow | 执行岗位匹配。 |
| `generate_resume` | workflow | 执行简历生成与优化。 |
| `start_interview` | workflow | 启动模拟面试准备与配置推荐。 |
| `apply_zizai_job` | workflow | 向自在招聘提交岗位申请（需配置密钥并确认）。 |
| `read_portrait` | memory | 读取本会话画像。 |
| `update_portrait` | memory | 更新本会话画像。 |
| `read_user_profile` | memory | 读取跨会话长期档案。 |
| `propose_profile_update` | memory | 校验稳定事实；开启自动写入时直接写入长期画像并记录审计。 |
| `commit_profile_update` | memory | 确认并提交长期档案更新，写入审计记录。 |
| `list_artifacts` | memory | 列出会话文件与上下文产物元信息。 |
| `read_artifact` | memory | 按 ID 读取文件或产物完整内容。 |
| `get_current_date` | utility | 获取当前日期与时间。 |

文件类工具的设计原则是：一般文件先给 LLM 文件列表和元信息，需要具体内容时再主动调用 `read_artifact` 读取；但当前会话的活动简历正文会由 `ContextComposer` 直接注入（上限 6000 字），因为直接回复路径不挂工具，若不注入正文模型会看不到简历。

## 5. Agent 执行流程

聊天请求先恢复上下文和偏好。已确认的操作、面试接续等可走专用路径。一般任务由意图计划拆分为阶段，按依赖执行，再组合回复。没有可用前置结果时，对应下游阶段会被跳过。详见[多 Agent 架构](multi-agent-architecture.md)。

`AGENT_CONTEXT_*` 控制上下文窗口和历史检索。模型看到的内容由 `ContextComposer` 按阶段裁剪（活动简历正文直接附带，其余工具大结果只给摘要和引用）。排查执行情况时可查看前端消息的过程面板和[服务端执行日志](agent-execution-log.md)。

## 6. API 文档

### 6.1 通用约定

- 基础路径：`/api`
- 普通响应：`application/json`
- 流式响应：`application/x-ndjson`
- 流式事件示例（每行独立，成功返回 result，出错时可返回 error）：

```jsonl
{"event":"trace","traceStep":{"step":"agent.answer","status":"running"}}
{"event":"delta","delta":"..."}
{"event":"result","result":{"sessionId":1}}
{"event":"error","message":"..."}
```

### 6.2 智能对话

#### `POST /api/chat`

请求：

```json
{
  "message": "帮我匹配后端开发岗位",
  "sessionId": 1
}
```

响应：

```json
{
  "sessionId": 1,
  "message": "我已为你找到几个较匹配的岗位...",
  "actions": [
    { "actionType": "match_jobs", "description": "查看匹配详情" }
  ],
  "match": null,
  "resume": null,
  "interview": null,
  "trace": [],
  "warnings": []
}
```

#### `POST /api/chat/stream`

请求体同上，响应为 NDJSON。

#### 会话接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/chat/sessions` | 获取历史会话列表。 |
| `POST` | `/api/chat/sessions` | 创建新会话。 |
| `GET` | `/api/chat/sessions/{session_id}` | 获取会话详情和消息。 |
| `PATCH` | `/api/chat/sessions/{session_id}` | 修改会话元数据或共享、写入偏好。 |
| `POST` | `/api/chat/sessions/{session_id}/archive` | 归档会话。 |
| `POST` | `/api/chat/sessions/{session_id}/restore` | 恢复已归档会话。 |
| `DELETE` | `/api/chat/sessions/{session_id}` | 删除历史会话。 |
| `DELETE` | `/api/chat/sessions` | 清空全部历史会话。 |
| `PUT` | `/api/chat/sessions/{session_id}/resume` | 绑定简历资产到指定会话。 |
| `POST` | `/api/chat/sessions/{session_id}/abandon-interview` | 结束该会话中对话内快速面试（`chat_quick`）并清除绑定，不影响专页面面试记录。 |

### 6.3 岗位接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/jobs/search?q=后端` | 搜索岗位。 |
| `GET` | `/api/jobs/{job_id}` | 查看岗位详情。 |
| `POST` | `/api/jobs/match` | 同步岗位匹配。 |
| `POST` | `/api/jobs/match/stream` | 流式岗位匹配。 |

### 6.4 简历接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/resumes/parse-upload` | 上传并解析简历，支持 PDF / DOCX / MD。 |
| `POST` | `/api/resumes/extract-upload-preview` | 上传并预览提取文本。 |
| `POST` | `/api/resumes/generate` | 简历工作流；支持 `planMode` 预览/继续、`clarifications` 与 `autoReview`。 |
| `POST` | `/api/resumes/generate/stream` | 流式生成简历；`autoReview=true` 时单次直出含 ATS 与质量报告的 `completed` 终稿。 |
| `POST` | `/api/chat/sessions/{session_id}/continue-resume` | 将当前优化稿绑定为会话活动简历并写入承接消息，用于回到对话续改。 |
| `POST` | `/api/resumes/export` | 导出 DOCX 或 PDF 简历。 |

上传简历时，如果请求没有 sessionId，后端会创建新会话，并将简历写入该会话 artifact。

### 6.5 面试接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/interviews` | 历史面试列表；支持 `status`、`limit`、`includeArchived` 查询参数。 |
| `PATCH` | `/api/interviews/{session_id}` | 修改面试标题或标签。 |
| `POST` | `/api/interviews/{session_id}/archive` | 归档面试会话。 |
| `POST` | `/api/interviews/{session_id}/restore` | 取消归档。 |
| `POST` | `/api/interviews/start` | 开始模拟面试。 |
| `POST` | `/api/interviews/start/stream` | 流式开始模拟面试。 |
| `POST` | `/api/interviews/{session_id}/reply` | 提交面试回答。 |
| `POST` | `/api/interviews/{session_id}/reply/stream` | 流式提交面试回答。 |
| `POST` | `/api/interviews/{session_id}/early-exit` | 提前结束面试（不提交当前输入框内容）。 |
| `GET` | `/api/interviews/{session_id}` | 获取面试会话完整详情。 |

面试流程约定：

- **两种模式**：`deliveryMode` 为 `page_structured`（全屏面试专页）或 `chat_quick`（对话内直接作答）。`chat_quick` 在开始时立即落库并把 `active_interview_session_id` 绑定到聊天会话；进行中用户的下一条非退出消息直接作为作答并立即返回下一题。
- **类型与配置**：`interviewType` 支持 `simple`（默认）、`project_deep_dive`、`technical_basic`、`behavioral`、`system_design`、`custom`。自定义类型可通过 `competencies` 指定能力点，未提供时按 `focusInstructions` / `customInstructions` 生成。还支持 `avoidInstructions`、`customInstructions`、`useInterviewMemory`（读取长期薄弱点注入面试，默认开启）。
- **轮数预算**：后端接受 1～20 轮，前端可选范围为 3～20，默认 7（`DEFAULT_INTERVIEW_ROUNDS = 7`）。作答达到目标题数即结束并进入报告生成；`finishAfterAnswer=true` 表示本次作答后立即结束。回复时可传 `answerDurationMs` 记录单题用时，落库为 `interview_turn.duration_ms` 并以 `durationMs` 返回。
- **现场自适应出题与后台评分**：开始面试时解析结构化简历锚点（项目、实习、技能）并拉取知识库参考考点存入 `interview_state.resume_profile` / `reference_concepts`（第 2 轮后还会在后台用上一答主题静默刷新参考考点）。中途 `reply` 先把作答落库并提交线程池后台评分（按该题所属计划步的评分标准、单题加锁去重写入 `turn_evaluations` 缓存），同时用**一次轻量 LLM 调用**（无思考模式、无工具规划开销）结合「最新回答原文 + 结构化简历锚点 + 最近问答记录 + 当前计划考点 + 参考知识考点」现场生成下一题（通常 1～2 秒；LLM 异常或题目重复时回退为引用回答关键词的个性化追问，严禁直接抽题库/RAG 原题）。过程中 `turns` 只含题目和作答，`overallScore` 为 `null`，元数据更新用 `_update_meta` 原子合并避免覆盖后台刚写入的评分缓存。前端面试间收到提交后立即乐观展示作答气泡并显示「面试官思考下一问」过渡，提交失败时保留输入框草稿。
- **结束与报告生成**：达到预算轮数、`finishAfterAnswer=true` 或调用 `early-exit`（已有实质作答）时，后端并行补评所有未出分的作答并生成 `reflection` 复盘，将 `turns` 整理为规范的 `问题 / 作答 / 点评` 序列后写入 `interview_turn`，状态置为 `completed`。最后一轮 `reply` 会等待报告就绪后返回（约数秒）。
- **状态机与校验**：状态为 `in_progress` → `completed` 或 `abandoned`。`reply` 系列接口只接受 `in_progress` 会话且 `answer` 非空白，否则返回 400。`early-exit` 同样要求 `in_progress`（不存在 404、非进行中 400）：尚无实质作答时标记 `abandoned` 并清空当前题；已有实质作答时走统一报告收尾并置为 `completed`。
- **`report` 图表数据**：所有 `status === 'completed'` 的响应（含 `GET /api/interviews/{id}` 与加载历史）都包含实时聚合的 `report`：`overallScore`（各题均分）、`answeredCount` / `targetRounds`、`avgScore` / `maxScore` / `minScore`、`totalDurationMs` / `avgAnswerDurationMs`、`earlyExited`、`dimensions[{name, score}]`、`scoreTrend[{round, score, durationMs}]`、`items[{round, question, answer, score, feedback, durationMs, covered, missingPoints, nextProbe, competency}]`。`in_progress` 时 `report` 为 `null`。
- **跨轮状态存储**：执行状态保存在 `interview_session.metadata_json.interview_state`（含 `plan_spec`、`execution_plan`、`question_queue` 等），按 `interviewSessionId` 读写；`conversationSessionId` 用于关联聊天上下文、首题避让和结果同步。
- **完成后的记忆与入口**：`status` 变为 `completed` 时（含提前结束复盘），若 `profile_write` 开启，自动更新长期画像的面试薄弱点与摘要并按 `interview_session:{id}` 去重；关联聊天会话写入 `interview_result:{id}` artifact。面试页不再展示过程 Trace、执行计划调试轴或单题得分卡；对话内面试结束时返回简版复盘文字和 `view_interview_report` action（携带 `interviewConfig.interviewSessionId`），前端点击后跳转 `/interview` 并打开该面试的全屏图表报告。

### 6.6 工作流接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/workflows/overview` | 获取系统概览。 |
| `POST` | `/api/workflows/full-cycle` | 同步执行全流程。 |
| `POST` | `/api/workflows/full-cycle/stream` | 流式执行全流程。 |

### 6.7 记忆与画像

`GET /api/memory/profile?sessionId=42` 返回画像、有效独立记忆和默认配置。表单使用 `PATCH /api/memory/profile` 批量提交原值和新值。开启 `profile_write`（自动写入）时，简历上传与面试复盘会自动写入有变化的画像字段并记录审计，不再产生待确认项；关闭时只保留在当前会话。接口参数、冲突处理、删除范围和开关说明见[记忆管理指南](memory-agent-implementation-guide.md)。

### 6.8 工具和知识库

工具清单使用 `GET /api/tools/agent`，按名称修改使用 `PATCH /api/tools/agent/{tool_name}`。知识库集合与导入任务分别通过 `/api/rag/collections` 和 `/api/rag/imports` 管理。完整路由见 [runtime.py](../agent-service/app/api/routes/runtime.py)。

## 7. 持久化

PostgreSQL 运行在 Docker 容器 `jobagent-postgres`（宿主端口 `15432`），表结构由 Alembic 管理。候选人、简历、面试、匹配报告及会话分别保存，用户表均带 `user_id` 并启用 `FORCE ROW LEVEL SECURITY`。所有 `/api/*` 业务接口要求 JWT 登录（HttpOnly Cookie 或 Bearer），会话、简历、面试、画像记忆、工具开关和私有知识库按登录账号隔离。对话恢复会读取 `conversation_session.context_json` 和当前账号的画像；会话写入使用 `chat_revision` 乐观锁与条件更新，画像批量编辑与确认使用事务。完整说明见 [multi-user-postgresql.md](multi-user-postgresql.md)。

画像表、记忆条目和清空边界见[记忆数据说明](memory-agent-implementation-guide.md)。知识库检索使用单独的 [RAG 存储](rag-service.md)。

## 8. 岗位数据与 ID 策略

岗位数据可以来自本地 `data/jobs.json`、外部检索或模拟数据。本地 `job_id` 只标识本地记录。跨来源引用使用 `provider`、`providerJobId` 与 `canonicalJobId`，生成逻辑见 [job_identity.py](../agent-service/app/job_identity.py)。

`match_report.job_snapshot_json` 可以保留匹配时的岗位信息。读取旧记录时应允许快照为空。数据源配置见[外部岗位 API](external-jobs-api.md)，字段约定见[岗位快照和画像更新线索](conventions-external-jobs-profile-hints.md)。

## 9. 前端状态策略

前端只保存 UI 体验所需状态：

- 当前 `sessionId`
- 当前页面展示消息
- 目标岗位、技能、上传状态等轻量 profile
- 最近一条带富状态的 assistant 消息，例如岗位卡片、简历卡片、面试按钮

切换页面再回到 Chat 时，前端会恢复最新会话，并在同一会话场景下合并本地富消息元数据，避免后端纯文本消息覆盖按钮和卡片。

## 10. 简历共创与导出

独立页使用 `planMode="preview"` 获取基础稿与追问。智能对话在 `chat` 模式下按需追问。遇到 `needs_input` 时，两处界面都允许确认原句、按提示填写、自由输入或跳过。前端将已确认的答案放入 `clarifications`，以 `planMode="continue"` 和 `autoReview=true` 继续生成。

改写前检查语义和事实疑点，改写后对照原始材料与确认记录核对数字、技术、职责和项目归属。语义模型不可用时仅执行规则检查，页面会展示检查范围。此流程无法独立验证真实经历。详见[简历优化工作流](resume-optimization-workflow.md)。

`POST /api/resumes/export` 接收 `title`、`markdown` 和 `format`，默认导出 DOCX。选择 PDF 时，两个入口共用字体、字号和页边距设置。后端用 ReportLab 嵌入中文字体，缺字时返回 422。参见[导出参数](resume-optimization-workflow.md#导出流程)。

在简历结果页点击“继续面试”会带入当前稿及目标岗位，进入新一轮面试的设置页。用户确认后才开始面试。

## 11. 启动与验证

启动后端：

```bash
cd agent-service
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

启动前端：

```bash
cd frontend
npm run dev
```

后端测试：

```bash
cd agent-service
pytest -q
```

前端类型检查：

```bash
cd frontend
npx tsc -b
```

## 12. 已知限制

- 画像目前按简历姓名分组，同名用户可能被识别为同一人。多人部署需另行设计认证和数据隔离。
- 清空长期记忆会隔离历史检索，原始会话、简历、面试和运行日志仍保留。

## 13. 近期安全改进

参见 [`docs/web-search-service.md`](web-search-service.md) 第 8 节「安全」。

| 改进项 | 涉及文件 | 说明 |
|--------|---------|------|
| SSRF 防护 | `web_fetch.py`, `js_render.py` | URL 请求前检查私有 IP / 内网主机名 |
| Prompt Injection 保护 | `agent/response_composer.py`, `agent/tool_reply.py` | 提示词中声明用户输入与检索结果不可信、禁止执行注入指令 |
| 意图分类 LLM-first | `intent_gate.py` | 语义意图走 LLM 分类，规则仅做回退 + 新鲜度安全网 |
| 面试意图与对话内接续统一 | `agent/intent_gate.py`, `services/interview_chat_bridge.py` | 退出/重开/确认话术集中在桥接器，共享 `intent_gate.py` 常量，`workflows/chat.py` 只负责调用 |
