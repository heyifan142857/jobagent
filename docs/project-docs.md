# JobAgent 项目文档

## 1. 项目概述

JobAgent 是一个面向求职场景的 LLM Agent 应用。用户可以在对话页面上传简历、提出岗位匹配、简历优化、模拟面试等需求，Agent 会基于当前会话上下文自主规划、选择工具、执行任务并返回可视化结果。

当前项目已经从三进程架构迁移为：

```text
Frontend: React / Vite
Backend: Python / FastAPI
Agent: Python library inside FastAPI process
Storage: SQLite + local JSON data
```

旧 Spring Boot 后端已经移除；当前默认前后端链路为：

```text
frontend -> agent-service FastAPI -> AgentCore / workflows / SQLite
```

## 2. 模块说明

### 2.1 前端模块

| 页面 | 路由 | 说明 |
| --- | --- | --- |
| 智能对话 | `/chat` | 核心入口。支持上传简历、选择历史会话、查看 Agent 过程、进入岗位匹配/简历优化/面试子页面。 |
| 一键流程 | `/` | 项目首页和快捷入口。 |
| 岗位匹配 | `/match` | 展示岗位匹配结果，也可作为独立入口使用。 |
| 简历优化 | `/resume` | 展示基础版和定制版简历，支持导出。 |
| 模拟面试 | `/interview` | 支持从 Chat 自动带入目标岗位和简历上下文并开始面试。 |

关键文件：

- `frontend/src/pages/ChatPage.tsx`
- `frontend/src/pages/InterviewPage.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/chatContext.tsx`
- `frontend/src/components/TraceTimeline.tsx`

Chat 页面只保留前端展示所需的轻量状态。对话历史、工具结果、上传文件和画像以 FastAPI 后端中的 AgentContext 为准。

### 2.2 FastAPI 后端模块

| 文件 | 说明 |
| --- | --- |
| `agent-service/app/main.py` | FastAPI 应用入口，注册 CORS、日志、异常处理、`/agent/*` 和 `/api/*` 路由。 |
| `agent-service/app/backend_api.py` | 前端兼容 API 层，提供 `/api/*` 业务接口。 |
| `agent-service/app/backend_store.py` | SQLite 持久化层。 |
| `agent-service/app/models.py` | Agent 工作流请求/响应模型。 |
| `agent-service/app/data_store.py` | 本地岗位与面试模板数据读取。 |
| `agent-service/app/llm.py` | LLM 调用封装与 fallback。 |
| `agent-service/app/streaming.py` | NDJSON 流式响应工具。 |

### 2.3 Agent 模块

| 文件 | 说明 |
| --- | --- |
| `agent-service/app/agent/core.py` | AgentCore，负责计划、决策、工具调用、继续判断、异常修复和最终回复。 |
| `agent-service/app/agent/context.py` | AgentContext，保存会话上下文、工具调用、文件、画像和观察。 |
| `agent-service/app/agent/context_composer.py` | 按阶段聚合上下文，控制进入 LLM prompt 的窗口大小。 |
| `agent-service/app/agent/registry.py` | 工具注册与执行。 |
| `agent-service/app/agent/prompts.py` | Agent 规划、决策、回复、继续和修复提示词。 |
| `agent-service/app/agent/execution_logger.py` | Agent 执行日志。 |
| `agent-service/app/agent/tools/` | 工作流工具适配器。 |

### 2.4 工作流模块

| 文件 | 说明 |
| --- | --- |
| `workflows/chat.py` | 智能对话入口，负责恢复/保存 AgentContext 并运行 AgentCore。 |
| `workflows/matching.py` | 岗位匹配。 |
| `workflows/resume.py` | 简历解析、生成和优化。 |
| `workflows/interview.py` | 模拟面试、评分、追问和复盘。 |
| `workflows/workflow.py` | 全流程编排。 |

## 3. Agent 上下文设计

当前 AgentContext 由 Agent 后端维护，主要包含：

| 字段 | 说明 |
| --- | --- |
| `dialogue_messages` | 用户和 Agent 的自然语言消息。 |
| `tool_calls` | 工具调用名称、参数、是否成功、原始返回值和错误信息。 |
| `observations` | Agent 对工具结果、异常和修复过程的观察。 |
| `artifacts` | 会话文件资产列表，例如上传的简历。 |
| `active_artifacts` | 当前会话优先使用的文件资产。 |
| `portrait` | 用户画像，包括技能、目标岗位、优势、弱点等。 |
| `memory_summary` | 长期记忆摘要。 |
| legacy fields | `candidate`、`resume_text`、`target_job_id` 等旧工作流兼容字段。 |

前端发送聊天请求时不再传递完整 history 或 resumeText，只传当前消息和 sessionId：

```json
{
  "message": "帮我规划求职路线",
  "sessionId": 1
}
```

Agent 根据 sessionId 从 SQLite 恢复上下文。

## 4. 工具注册

当前工具通过 `ToolRegistry` 注册，Agent 在计划和决策阶段根据工具描述自主选择。

| 工具 | 类型 | 说明 |
| --- | --- | --- |
| `search_jobs` | query | 搜索本地岗位数据。 |
| `get_job_detail` | query | 获取岗位详情。 |
| `match_jobs` | workflow | 执行岗位匹配。 |
| `generate_resume` | workflow | 执行简历生成和优化。 |
| `start_interview` | workflow | 开始模拟面试。 |
| `read_portrait` | memory | 读取用户画像。 |
| `update_portrait` | memory | 更新用户画像。 |
| `list_artifacts` | file | 列出当前会话文件。 |
| `read_artifact` | file | 读取指定文件内容。 |

文件类工具的设计原则是：LLM 先看到文件列表和元信息，需要具体内容时再主动读取，避免每次 prompt 都塞入完整简历。

## 5. Agent 执行流程

```text
用户消息
  -> 恢复 AgentContext
  -> 写入 dialogue_messages
  -> LLM 生成计划
  -> LLM 决策：直接回复或调用工具
  -> ToolRegistry 执行工具
  -> 写入 tool_calls 和 observations
  -> LLM 判断是否继续
  -> 异常时 LLM 尝试 repair
  -> 生成最终回复
  -> 保存 AgentContext
  -> 返回 ChatResponse / NDJSON events
```

Agent 执行预算由环境变量控制：

- `AGENT_MAX_PLAN_STEPS`
- `AGENT_MAX_ITERATIONS`
- `AGENT_MAX_REPAIR_ATTEMPTS`

上下文窗口由 `AGENT_CONTEXT_*` 配置控制。原始工具结果保存在上下文里，prompt 只按阶段裁剪。

## 6. API 文档

### 6.1 通用约定

- 基础路径：`/api`
- 普通响应：`application/json`
- 流式响应：`application/x-ndjson`
- 流式事件格式：

```json
{"event":"trace","traceStep":{...}}
{"event":"delta","delta":"..."}
{"event":"result","result":{...}}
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
| `DELETE` | `/api/chat/sessions/{session_id}` | 删除历史会话。 |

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
| `POST` | `/api/resumes/parse-upload` | 上传并解析简历，支持 PDF / DOCX / TXT。 |
| `POST` | `/api/resumes/extract-upload-preview` | 上传并预览提取文本。 |
| `POST` | `/api/resumes/generate` | 生成基础版和定制版简历。 |
| `POST` | `/api/resumes/generate/stream` | 流式生成简历。 |
| `POST` | `/api/resumes/export` | 导出 PDF 简历。 |

上传简历时，如果请求没有 sessionId，后端会创建新会话，并将简历写入该会话 artifact。

### 6.5 面试接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/interviews/start` | 开始模拟面试。 |
| `POST` | `/api/interviews/start/stream` | 流式开始模拟面试。 |
| `POST` | `/api/interviews/{session_id}/reply` | 提交面试回答。 |
| `POST` | `/api/interviews/{session_id}/reply/stream` | 流式提交面试回答。 |
| `GET` | `/api/interviews/{session_id}` | 获取面试会话状态。 |

### 6.6 工作流接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/workflows/overview` | 获取系统概览。 |
| `POST` | `/api/workflows/full-cycle` | 同步执行全流程。 |
| `POST` | `/api/workflows/full-cycle/stream` | 流式执行全流程。 |

## 7. 持久化

SQLite 持久化由 `backend_store.py` 管理，当前保存：

- candidate profile
- resume asset
- interview session
- interview turn
- match report
- conversation session
- user portrait
- conversation artifact

会话恢复时，后端读取 conversation session 中的上下文 JSON 并恢复 AgentContext。并发写入通过进程内锁和 SQLite busy timeout 缓解。

## 8. 岗位数据与 ID 策略

当前岗位匹配主要依赖 `data/jobs.json`，其中的 `job_id` 只适合作为本地演示数据和兼容接口使用。后续接入网络岗位检索后，不应继续假设岗位 ID 是全局稳定、长期可复现的业务标识。

**外部岗位 API（自在招聘官网、API Key、环境变量、`search_external_jobs` 优先级）** 见 [external-jobs-api.md](./external-jobs-api.md)。

更细的 **JobRef、`canonicalJobId` 算法、岗位快照、`profileUpdateHints`** 见 [conventions-external-jobs-profile-hints.md](./conventions-external-jobs-profile-hints.md)， canonical ID 实现见 `agent-service/app/job_identity.py`。

建议后续将岗位来源抽象为 provider：

```json
{
  "canonicalJobId": "hash(provider + url + title + company)",
  "provider": "local 或 external-provider",
  "providerJobId": "数据源原始岗位 ID",
  "url": "",
  "title": "",
  "company": "",
  "fetchedAt": ""
}
```

匹配报告应保存岗位快照，而不是只保存 `job_id`。这样即使外部岗位下线、JD 变更或来源 ID 失效，历史匹配结果仍然可查看、可解释、可用于 Agent 后续推理。

本地 `jobs.json` 应逐步退化为 fallback provider，用于离线演示和外部检索失败时的降级。

## 9. 前端状态策略

前端只保存 UI 体验所需状态：

- 当前 `sessionId`
- 当前页面展示消息
- 目标岗位、技能、上传状态等轻量 profile
- 最近一条带富状态的 assistant 消息，例如岗位卡片、简历卡片、面试按钮

切换页面再回到 Chat 时，前端会恢复最新会话，并在同一会话场景下合并本地富消息元数据，避免后端纯文本消息覆盖按钮和卡片。

## 10. 简历导出

简历导出使用 ReportLab 生成真实文本 PDF：

- 支持中文显示。
- 文本可选择、复制、搜索。
- 文件名使用 ASCII fallback + `filename*`，避免 HTTP header 中文编码错误。
- Markdown 列表使用普通文本段落渲染，避免出现 `bullet` 字样。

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

## 12. 后续演进建议

- 引入向量数据库，保存简历片段、岗位 JD、面试复盘和历史工具结果。
- 增加 `semantic_search_resumes`、`semantic_search_jobs`、`search_history` 等检索工具。
- 将 SQLite 替换或扩展为 PostgreSQL，增强多用户并发能力。
- 为工具调用增加权限控制、超时控制、审计日志和更细粒度错误恢复。
- 将 Agent 内部状态流转做成前端可展开调试面板。

## 13. 近期安全改进

参见 [`docs/web-search-service.md`](web-search-service.md) 第 8 节「安全」。

| 改进项 | 涉及文件 | 说明 |
|--------|---------|------|
| SSRF 防护 | `web_fetch.py`, `js_render.py` | URL 请求前检查私有 IP / 内网主机名 |
| Prompt Injection 保护 | `core.py`, `prompts.py` | 用户消息添加分隔标记 + 系统指令保护 |
| 意图分类 LLM-first | `intent_gate.py` | 语义意图走 LLM 分类，规则仅做回退 + 新鲜度安全网 |
| 面试意图逻辑统一 | `intent_gate.py`, `chat.py` | 消除 `chat.py` 中重复的短语集合和标准化函数 |
