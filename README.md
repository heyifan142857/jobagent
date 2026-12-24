<div align="center">
  <img src="./assets/JobAgent.png" alt="JobAgent" width="360" />
  <h1>JobAgent</h1>
</div>

JobAgent 是一个面向计算机相关专业学生的求职 Agent 应用，覆盖岗位匹配、简历优化、模拟面试和智能对话。当前架构为 React 前端 + Python/FastAPI 一体化后端，采用编排式 Multi-Agent（Router + Specialist + Handoff）处理复杂求职流程。

## 文档入口

- 当前架构与接口：[docs/project-docs.md](docs/project-docs.md)
- 外部岗位 API 配置：[docs/external-jobs-api.md](docs/external-jobs-api.md)
- 联网搜索与网页抓取配置：[docs/web-search-service.md](docs/web-search-service.md)
- RAG 知识库配置：[docs/rag-service.md](docs/rag-service.md)
- 外部岗位字段约定：[docs/conventions-external-jobs-profile-hints.md](docs/conventions-external-jobs-profile-hints.md)
- 演示视频说明：[docs/demo-video.md](docs/demo-video.md)
- 历史迁移和迭代材料：[docs/archive/](docs/archive/)

## 功能概览

- **智能对话**：用户通过自然语言提出求职需求，Agent 自主规划、选择工具、执行并返回结果。前端展示 Agent 的计划、思考、工具调用、观察、修复和最终响应。
- **Multi-Agent 编排**：Router 根据意图分派到 Match / Resume / Chat / Orchestrator 四种专员，专员间通过 Handoff 接力（如匹配完成后建议简历优化或面试）。
- **岗位匹配**：基于目标岗位、技能、简历和本地/外部岗位数据生成匹配结果，含岗位族过滤和规则打分。
- **简历优化**：支持 PDF / DOCX / TXT 上传解析，生成基础版和定制版简历，支持 PDF 导出。
- **模拟面试**：根据岗位和简历生成面试问题，支持多轮回答、评分、追问和复盘。
- **四层上下文记忆**：短期对话 → 工作记忆 → 会话摘要 → 长期档案，滑动窗口 + LLM 语义压缩控制上下文膨胀。
- **跨会话记忆共享**：用户可控制是否读取长期求职档案，以及是否允许本会话沉淀长期记忆。记忆更新需用户确认后写入。
- **记忆管理**：独立的记忆管理页面，可编辑长期档案、查看待确认更新（含证据来源）、确认/拒绝记忆写入。
- **工具管理**：按类别启用/禁用工具，管理 RAG 知识库（上传文件、URL 导入、重建），实时跟踪导入进度。
- **语音输入**：支持讯飞语音听写流式输入（需配置讯飞 API Key）。

## 当前技术栈

| 层级 | 技术 |
| --- | --- |
| Frontend | React 19, Vite, TypeScript, Tailwind CSS, Radix UI, Vitest |
| Backend / Agent | Python 3.10, FastAPI, Pydantic 2, LangChain/LangGraph, SQLite, ChromaDB |
| LLM | OpenAI-compatible Chat API |
| Embeddings | SiliconFlow (BAAI/bge-m3) |
| Speech | 讯飞语音听写（流式版） |
| Local data | `data/jobs.json`, `data/interview_templates.json` |

## 仓库结构

```text
frontend/        React + Vite 前端
agent-service/   FastAPI 后端、Agent runtime、Multi-Agent 编排、SQLite + ChromaDB 持久化
data/            本地岗位数据与面试模板
docs/            当前项目文档与 archive 历史资料
eval/            上下文评估用例与报告
scripts/         辅助脚本
assets/          项目静态资源
```

## 架构说明

```text
React frontend
  → Vite proxy /api → FastAPI
      → backend_api.py（业务接口）
      → MultiAgentOrchestrator（Multi-Agent 编排）
          → Router（意图分类 → Match / Resume / Chat / Orchestrator）
          → Specialist AgentCore（专业工具链）
          → Handoff（专员接力建议）
      → backend_store.py（SQLite 持久化）
      → ChromaDB（RAG 向量检索）
```

FastAPI 同时提供：

- `/api/*`：前端使用的业务接口。
- `/agent/*`：Agent 工作流接口，保留用于测试和直接调用。

Agent 侧维护四层上下文：短期对话 → 工作记忆（current task, activeJobRef, activeResume）→ 会话摘要（session_summary + 滑动窗口压缩）→ 长期档案（user_profile，受跨会话共享开关控制）。前端聊天请求只需传递当前消息和 `sessionId`。

## 环境变量

### 后端（agent-service/.env）

参考 [agent-service/.env.example](agent-service/.env.example)。

常用变量：

| 变量 | 说明 |
| --- | --- |
| `LLM_BASE_URL` | OpenAI-compatible API Base URL |
| `LLM_API_KEY` | LLM API Key |
| `LLM_MODEL` | 模型名称 |
| `LLM_ENABLE_REASONING` | DeepSeek 官方接口显式开关思考模式，默认 `false`，其他兼容接口开启时发送 `reasoning_effort=medium` |
| `LLM_TIMEOUT_SECONDS` | 单次 LLM 调用超时 |
| `LLM_MAX_RETRIES` | LLM 调用失败重试次数 |
| `JOBAGENT_DATA_DIR` | 本地数据目录，默认 `../data` |
| `JOBAGENT_AGENT_LOG_DIR` | 后端日志目录 |
| `JOBAGENT_LOG_LEVEL` | 日志级别 |
| `AGENT_MAX_PLAN_STEPS` | Agent 最大计划步骤数 |
| `AGENT_MAX_ITERATIONS` | Agent 最大执行迭代数 |
| `AGENT_MAX_REPAIR_ATTEMPTS` | 工具异常后的最大修复尝试次数 |
| `AGENT_CONTEXT_*` | 各阶段上下文窗口与压缩配置 |
| `AGENT_CONTEXT_CROSS_SESSION_ENABLED` | 是否启用跨会话历史检索 |
| `WEB_SEARCH_*` | 联网搜索配置，含 Tavily API Key、超时、结果数、代理 |
| `WEB_FETCH_*` | 网页抓取配置，含静态抓取、代理和 Playwright 动态渲染 |
| `RAG_*` / `SILICONFLOW_*` | RAG 知识库与 SiliconFlow Embeddings 配置 |
| `ZIZAI_*` / `ZAI_API_KEY` | 自在招聘外部岗位 API 配置 |

如果未配置 `LLM_*`，系统会回退到启发式逻辑，页面仍可用于本地演示。

### 前端（frontend/.env）

参考 [frontend/.env.example](frontend/.env.example)。

| 变量 | 说明 |
| --- | --- |
| `VITE_API_BASE_URL` | 后端 API 地址，开发环境默认 `http://localhost:8000` |
| `VITE_XF_APPID` | 讯飞语音听写 AppID（可选，不配置则无语音输入） |
| `VITE_XF_API_KEY` | 讯飞语音听写 API Key |
| `VITE_XF_API_SECRET` | 讯飞语音听写 API Secret |

前端开发模式下 Vite 自动将 `/api` 请求代理到 `http://127.0.0.1:8000`。如需修改代理目标，编辑 [frontend/vite.config.ts](frontend/vite.config.ts)。

## 本地启动

### 1. 启动 FastAPI 后端

Windows PowerShell：

```powershell
cd agent-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

macOS / Linux：

```bash
cd agent-service
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

网页抓取工具默认对 JavaScript 动态页面启用浏览器渲染；如果跳过 `playwright install chromium`，动态页面可能只能抓到空内容。完整说明见 [联网搜索与网页抓取配置](docs/web-search-service.md)。

如需首次初始化 RAG 知识库（例如导入 C 标准库参考文档）：

```bash
python -m app.rag_ingest.creference --collection creference --rebuild
```

### 2. 可选：接入自在招聘外部岗位 API

在 `agent-service/.env` 中配置：

```env
ZIZAI_JOBS_ENABLED=true
ZAI_API_KEY=your_zizai_api_key_here
ZIZAI_API_BASE_URL=https://zizai.work/api/v3
ZIZAI_WORK_LIST_PATH=/work/list
ZIZAI_API_KEY_HEADER=zai-api-key
```

API Key 可在 [自在招聘用户中心](https://zizai.work/user/apikey) 申请。未配置时系统回退到 `data/external_jobs_mock.json`。

### 3. 启动前端

```bash
cd frontend
npm install
npm run dev
```

默认访问：

- Frontend: `http://localhost:5173`
- FastAPI: `http://127.0.0.1:8000`
- Health check: `http://127.0.0.1:8000/health`

### 4. 可选：配置语音输入

在 `frontend/.env` 中配置讯飞语音听写凭据：

```env
VITE_XF_APPID=your_appid_here
VITE_XF_API_KEY=your_api_key_here
VITE_XF_API_SECRET=your_api_secret_here
```

凭据可在 [讯飞开放平台控制台](https://console.xfyun.cn/app/myapp) 创建应用并开通"语音听写"服务后获取。

## 页面路由

| 页面 | 路由 | 说明 |
| --- | --- | --- |
| 一键开始 | `/start` | 项目首页和快捷入口 |
| 智能对话 | `/chat` | 核心入口，支持上传简历、多轮对话、语音输入、跨会话共享开关 |
| 岗位匹配 | `/match` | 展示岗位匹配结果，可独立使用 |
| 简历优化 | `/resume` | 展示基础版和定制版简历，支持 PDF 导出 |
| 模拟面试 | `/interview` | 支持从 Chat 自动带入目标岗位和简历上下文 |
| 记忆管理 | `/memory` | 编辑长期档案、确认/拒绝待确认更新、查看审计历史 |
| 工具管理 | `/tools` | 启用/禁用工具、管理 RAG 知识库 |

## LLM API 接入

在 `agent-service/.env` 中配置：

```env
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=your_api_key_here
LLM_MODEL=deepseek-flash
LLM_ENABLE_REASONING=false
LLM_TIMEOUT_SECONDS=60
LLM_MAX_RETRIES=2
JOBAGENT_DATA_DIR=../data
JOBAGENT_AGENT_LOG_DIR=./logs
JOBAGENT_LOG_LEVEL=DEBUG
```

Python 服务通过 `langchain_openai.ChatOpenAI` 调用模型，因此支持 OpenAI 官方接口和兼容 OpenAI API 格式的模型服务。

## 主要接口

| 能力 | 接口 |
| --- | --- |
| 健康检查 | `GET /health` |
| 智能对话 | `POST /api/chat`、`POST /api/chat/stream` |
| 对话会话 | `GET/POST /api/chat/sessions`、`GET/DELETE /api/chat/sessions/{id}` |
| 岗位搜索 | `GET /api/jobs/search?q=...` |
| 岗位详情 | `GET /api/jobs/{job_id}` |
| 岗位匹配 | `POST /api/jobs/match`、`POST /api/jobs/match/stream` |
| 简历上传解析 | `POST /api/resumes/parse-upload` |
| 简历生成 | `POST /api/resumes/generate`、`POST /api/resumes/generate/stream` |
| 简历导出 | `POST /api/resumes/export` |
| 面试开始 | `POST /api/interviews/start`、`POST /api/interviews/start/stream` |
| 面试回答 | `POST /api/interviews/{id}/reply`、`POST /api/interviews/{id}/reply/stream` |
| 记忆管理 | `GET/POST /api/memory/pending-updates`、`POST /api/memory/pending-updates/{id}/accept`、`POST /api/memory/pending-updates/{id}/reject` |
| 档案管理 | `GET /api/profile`、`POST /api/profile`、`POST /api/profile/clear` |
| 知识库管理 | `POST /api/rag/create-collection`、`POST /api/rag/import`、`POST /api/rag/import/url`、`POST /api/rag/rebuild`、`GET /api/rag/tasks/{id}`、`GET /api/rag/tasks` |
| 工具管理 | `GET /api/tools`、`POST /api/tools/enable`、`POST /api/tools/disable` |

流式接口返回 `application/x-ndjson`。

## 测试与验证

### 后端

```bash
cd agent-service
pytest -q
```

### 前端

```bash
cd frontend
npx tsc -b
npm run build
```

### 手动验证

1. 打开 `http://localhost:5173/chat`。
2. 上传一份 PDF / DOCX / TXT 简历。
3. 发送"帮我匹配适合的后端岗位"。
4. 确认右侧 Agent 过程出现 plan / think / tool_call / response。
5. 点击岗位匹配、简历优化或模拟面试按钮，确认跳转后信息自动带入。
6. 打开记忆管理页面，确认待确认更新和档案编辑可用。
7. 打开工具管理页面，确认工具启用/禁用和知识库管理可用。
8. 返回 Chat 页面，确认最近一次对话中的卡片和按钮仍保留。
9. 如已配置讯飞语音，尝试语音输入。

## 运行日志

FastAPI 日志默认写入：

```text
agent-service/logs/
```

日志包含请求链路、request id、Agent 执行阶段、工具调用、异常修复与 LLM fallback 信息。

## 相关文档

- [项目接口与架构文档](docs/project-docs.md)
- [外部岗位 API 使用说明](docs/external-jobs-api.md)
- [联网搜索与网页抓取配置](docs/web-search-service.md)
- [RAG 知识库配置](docs/rag-service.md)
- [外部岗位字段约定](docs/conventions-external-jobs-profile-hints.md)
- [Agent 执行日志说明](docs/agent-execution-log.md)
- [上下文工程优化建议](docs/iter3-context-engineering-recommendations.md)
- [跨对话记忆优化建议](docs/iter3-cross-conversation-memory-recommendations.md)
- [迭代三代码自评](docs/iter3-code-review.md)
- [上下文评估报告](eval/iter3_context_eval_report.md)
- [历史归档](docs/archive/)
