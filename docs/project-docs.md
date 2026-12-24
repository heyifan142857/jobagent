# JobAgent 项目文档

## 1. 项目概述

JobAgent 是一个面向求职场景的 LLM Agent 应用。用户可以在对话页面上传简历、提出岗位匹配、简历优化、模拟面试等需求，Agent 会基于当前会话上下文自主规划、选择工具、执行任务并返回可视化结果。

本地开发主要运行前端和 FastAPI 两个进程。

```text
Frontend: React / Vite
Backend: Python / FastAPI
Agent: Python library inside FastAPI process
Storage: SQLite + local JSON data + ChromaDB (RAG)
```

前端请求通过 FastAPI 进入对话编排或直接调用工作流。

```text
frontend -> agent-service FastAPI -> MultiAgentOrchestrator / workflows / SQLite
```

## 2. 模块说明

### 2.1 前端模块

| 页面 | 路由 | 说明 |
| --- | --- | --- |
| 智能对话 | `/chat` | 核心入口。支持上传简历、选择历史会话、查看 Agent 过程、进入岗位匹配/简历优化/面试子页面。 |
| 一键流程 | `/start` | 项目首页和快捷入口。 |
| 岗位匹配 | `/match` | 展示岗位匹配结果，也可作为独立入口使用。 |
| 简历优化 | `/resume` | 全屏追问共创、A4 宽屏终稿、修改对照、放大阅读、导出与对话续改。 |
| 模拟面试 | `/interview` | 支持从 Chat 自动带入目标岗位和简历上下文并开始面试。 |
| 记忆管理 | `/memory` | 自动写入的画像编辑、独立记忆、更新历史（含遗留建议一键写入）与清空。 |
| 工具管理 | `/tools` | 管理工具与知识库。设置页版本会重定向到 `/settings?tab=tools`。 |

根路径 `/` 跳转到 `/chat`。

关键文件：

- `frontend/src/pages/ChatPage.tsx`
- `frontend/src/pages/InterviewPage.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/chatContext.tsx`
- `frontend/src/components/TraceTimeline.tsx`

Chat 页面只保留前端展示所需的轻量状态。会话状态由后端恢复，已确认的长期画像以 SQLite 中的 `user_profile` 为准。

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
| `read_portrait` | memory | 读取会话画像。 |
| `update_portrait` | memory | 更新会话画像。 |
| `read_user_profile` | memory | 读取长期画像。 |
| `propose_profile_update` | memory | 校验稳定事实；开启自动写入时直接写入长期画像并记录审计。 |
| `list_artifacts` | file | 列出当前会话文件。 |
| `read_artifact` | file | 读取指定文件内容。 |

文件类工具的设计原则是：LLM 先看到文件列表和元信息，需要具体内容时再主动读取，避免每次 prompt 都塞入完整简历。

## 5. Agent 执行流程

聊天请求先恢复上下文和偏好。已确认的操作、面试接续等可走专用路径。一般任务由意图计划拆分为阶段，按依赖执行，再组合回复。没有可用前置结果时，对应下游阶段会被跳过。详见[多 Agent 架构](multi-agent-architecture.md)。

`AGENT_CONTEXT_*` 控制上下文窗口和历史检索。模型看到的内容由 `ContextComposer` 按阶段裁剪。排查执行情况时可查看前端消息的过程面板和[服务端执行日志](agent-execution-log.md)。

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

### 6.7 记忆与画像

`GET /api/memory/profile?sessionId=42` 返回画像、有效独立记忆和默认配置。表单使用 `PATCH /api/memory/profile` 批量提交原值和新值。简历上传与复盘建议需要确认。接口参数、冲突处理、删除范围和开关说明见[记忆管理指南](memory-agent-implementation-guide.md)。

### 6.8 工具和知识库

工具清单使用 `GET /api/tools/agent`，按名称修改使用 `PATCH /api/tools/agent/{tool_name}`。知识库集合与导入任务分别通过 `/api/rag/collections` 和 `/api/rag/imports` 管理。完整路由见 [runtime.py](../agent-service/app/api/routes/runtime.py)。

## 7. 持久化

SQLite 由 `backend_store.py` 管理，数据库位于日志目录的父目录。候选人、简历、面试、匹配报告及会话分别保存。对话恢复会读取 `conversation_session.context_json` 和当前绑定的画像。会话写入使用版本校验，画像批量编辑与确认使用事务。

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

## 10. 简历导出

`POST /api/resumes/export` 接受 `title`、`markdown` 和 `format`。默认导出 DOCX。选择 PDF 时先用 ReportLab 渲染文本，失败时回退到图片版 PDF，图片版可能无法复制或搜索文字。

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
| Prompt Injection 保护 | `core.py`, `prompts.py` | 用户消息添加分隔标记 + 系统指令保护 |
| 意图分类 LLM-first | `intent_gate.py` | 语义意图走 LLM 分类，规则仅做回退 + 新鲜度安全网 |
| 面试意图逻辑统一 | `intent_gate.py`, `chat.py` | 消除 `chat.py` 中重复的短语集合和标准化函数 |
