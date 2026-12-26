<div align="center">
  <img src="./assets/JobAgent.png" alt="JobAgent" width="360" />
  <h1>JobAgent</h1>
</div>

JobAgent 是一个面向计算机相关专业学生的求职 Agent 应用，覆盖岗位匹配、简历优化、模拟面试和智能对话。当前架构为 React 前端 + Python/FastAPI 一体化后端，通过意图计划、阶段调度与专员工具处理复杂求职流程。

## 文档入口

- 当前架构与接口：[docs/project-docs.md](docs/project-docs.md)
- 外部岗位 API 配置：[docs/external-jobs-api.md](docs/external-jobs-api.md)
- 联网搜索与网页抓取配置：[docs/web-search-service.md](docs/web-search-service.md)
- RAG 知识库配置：[docs/rag-service.md](docs/rag-service.md)
- 外部岗位字段约定：[docs/conventions-external-jobs-profile-hints.md](docs/conventions-external-jobs-profile-hints.md)
- [记忆管理、画像归属与清空范围](docs/memory-agent-implementation-guide.md)
- [多 Agent 编排与执行阶段](docs/multi-agent-architecture.md)
- [Agent 自动化评测与实验复现](docs/agent-evaluation.md)（离线回归、真实模型、独立裁判、实验对比、多轮生成诊断）
  - [基线问题修复与优化前后对照](docs/agent-optimization-after-baseline.md)（P0/P1 根因修复、220 条真实模型对照、多轮诊断）
  - [第二轮事实真实性修复与独立留出集评测](docs/agent-fact-grounding-and-holdout.md)（去样本过拟合、事实核验管线、150 条留出集 Pass³ 与 CI）
  - [第三轮泛化修复、第二批盲测留出集与真实 BGE-M3 评测](docs/agent-round3-holdout-v2.md)（全新 150 条盲测 Pass³ 71.3%、220 达 214/220、BGE-M3 阈值检索）
- [前端开发与测试](frontend/README.md)

## 功能概览

- **智能对话**：通过自然语言提出需求，在消息中展开查看执行阶段、工具调用及结果。
- **多 Agent 编排**：按任务依赖组织记忆读取、资料检索和业务工作流。聊天中启动面试需要确认。
- **岗位匹配**：基于目标岗位、技能、简历和本地/外部岗位数据生成匹配结果，含岗位族过滤和规则打分。
- **[简历优化](docs/resume-optimization-workflow.md)** 支持 PDF、DOCX 和 Markdown 上传。智能对话和全屏共创共用事实追问，支持确认原句、自填和跳过。终稿可查看修改对照、检查提示和投递建议，也可导出 DOCX、配置中文 PDF，或带上当前稿进入模拟面试。
- **模拟面试**：全屏沉浸面试间自动计时、答完立即进入下一题，评分在后台静默进行；结束后生成能力雷达图、得分与用时分布、薄弱点建议和逐题回顾报告。支持面试专页与智能对话内直接练习。
- **会话上下文**：结合近期消息、工作记忆、会话摘要和长期画像。可单独控制跨会话读取、自动写入和历史检索。
- **记忆管理**：开启沉淀即自动写入长期画像，按会话查看与批量修正画像、查看更新历史，管理可到期的独立记忆；此前遗留的待确认建议可一键全部写入。清空后，旧会话和旧面试不再进入该画像的跨会话检索，原始记录和文件保留。
- **工具管理**：按类别启用/禁用工具，管理 RAG 知识库（上传文件、URL 导入、重建），实时跟踪导入进度。
- **语音输入**：支持讯飞语音听写流式输入（需配置讯飞 API Key）。

## 当前技术栈

| 层级 | 技术 |
| --- | --- |
| Frontend | React 19, Vite, TypeScript, Tailwind CSS, Radix UI, Vitest |
| Backend / Agent | Python 3.10, FastAPI, Pydantic 2, LangChain/LangGraph, PostgreSQL 16 (Docker + Alembic + RLS), JWT, ChromaDB |
| LLM | OpenAI-compatible Chat API |
| Embeddings | SiliconFlow (BAAI/bge-m3) |
| Speech | 讯飞语音听写（流式版） |
| Local data | `data/jobs.json`, `data/interview_templates.json` |

## 仓库结构

```text
frontend/        React + Vite 前端
agent-service/   FastAPI 后端、Agent runtime、Multi-Agent 编排、PostgreSQL + ChromaDB 持久化
data/            本地岗位数据与面试模板
docs/            项目架构、接口与模块开发说明
scripts/         辅助脚本
assets/          项目静态资源
```

## 架构说明

```text
React frontend
  → Vite proxy /api → FastAPI
      → api/routes/ 与 backend_api.py（业务接口）
      → workflows/chat.py（会话恢复与聊天调度）
          → MultiAgentOrchestrator（意图计划与依赖排序）
          → 记忆、检索、匹配、简历、面试与回复阶段
      → backend_store.py（PostgreSQL 持久化，用户级隔离 + RLS）
      → ChromaDB（RAG 向量检索）
```

FastAPI 同时提供：

- `/api/auth/*`：注册、登录、退出与当前用户信息；除登录注册外，所有业务接口都要求 JWT（HttpOnly Cookie 或 `Authorization: Bearer`）。
- `/api/*`：前端业务接口，全部按登录账号做行级数据隔离。
- `/agent/*`：Agent 工作流直连接口，同样需要 JWT 登录，可用 `ENABLE_LEGACY_AGENT_ROUTES=false` 关闭。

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
| `VITE_API_BASE_URL` | 后端 API 地址，生产构建默认同源，跨域部署时填写后端地址（不含 `/api`） |
| `VITE_XF_APPID` | 讯飞语音听写 AppID（可选，不配置则无语音输入） |
| `VITE_XF_API_KEY` | 讯飞语音听写 API Key |
| `VITE_XF_API_SECRET` | 讯飞语音听写 API Secret |

前端开发模式下 Vite 自动将 `/api` 请求代理到 `http://127.0.0.1:8000`。可在 `frontend/.env` 中设置 `VITE_PROXY_TARGET` 修改目标，见 [Vite 配置](frontend/vite.config.ts)。以 `VITE_` 开头的配置会暴露给浏览器，请勿放入服务端密钥。

## 本地启动

### 1. 启动 FastAPI 后端

Windows PowerShell：

```powershell
# 先在仓库根目录执行 docker compose up -d postgres
cd agent-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium
python -m alembic -c alembic.ini upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

macOS / Linux：

```bash
# 仓库根目录先启动 Docker PostgreSQL（pgvector/pgvector:pg16，宿主端口 15432）
docker compose up -d postgres

cd agent-service
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
python -m alembic -c alembic.ini upgrade head
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

数据库在 Docker 容器中运行于宿主 `15432` 端口（不占用本机原生 PG 的 `5432`），初始化 SQL 会自动启用 `pgvector`、`citext` 扩展并创建运行角色 `jobagent_app`（`NOBYPASSRLS`）。启动后打开前端会跳转到 `/login`，注册第一个账号即可使用；各账号的会话、简历、面试、画像记忆、工具开关和私有知识库相互隔离。数据库与认证配置见 `agent-service/.env.example` 和 [多用户与 PostgreSQL 隔离说明](docs/multi-user-postgresql.md)。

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

API Key 可在 [自在招聘用户中心](https://zizai.work/user/apikey) 申请。未配置该密钥时仍可使用通用 HTTP 检索。两种外部来源均未启用时可使用 `data/external_jobs_mock.json`。

### 3. 启动前端

```bash
cd frontend
npm ci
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
| 简历优化 | `/resume` | 语义校对、事实澄清、实时预览、修改对照、投递建议、导出、对话续改和模拟面试 |
| 模拟面试 | `/interview` | 全屏计时作答与图表复盘报告，支持从 Chat 带入上下文或打开聊天内面试报告 |
| 记忆管理 | `/memory` | 用户画像、独立记忆、更新历史（含历史建议一键写入）、一键清空 |
| 设置 | `/settings` | 设置页，集中管理工具与知识库等配置 |
| 工具管理 | `/tools` | 重定向到 `/settings?tab=tools`（启用/禁用工具、管理 RAG 知识库） |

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
| 简历生成 | `POST /api/resumes/generate`、`POST /api/resumes/generate/stream`、`POST /api/chat/sessions/{session_id}/continue-resume`（绑定当前优化稿并回到对话续改） |
| 简历导出 | `POST /api/resumes/export` |
| 面试开始 | `POST /api/interviews/start`、`POST /api/interviews/start/stream` |
| 面试回答 | `POST /api/interviews/{id}/reply`、`POST /api/interviews/{id}/reply/stream` |
| 面试历史与管理 | `GET /api/interviews`、`GET/PATCH /api/interviews/{id}`、`POST /api/interviews/{id}/archive`、`POST /api/interviews/{id}/restore` |
| 提前结束面试 | `POST /api/interviews/{id}/early-exit` |
| 对话内面试解绑 | `POST /api/chat/sessions/{session_id}/abandon-interview` |
| 画像与默认配置 | `GET/PATCH /api/memory/profile`、`GET/PATCH /api/memory/config` |
| 历史建议与更新历史 | `GET /api/memory/pending`、`POST /api/memory/pending/accept-all`、`POST /api/memory/pending/{update_id}/accept`、`POST /api/memory/pending/{update_id}/reject`、`GET /api/memory/events` |
| 独立记忆与清空 | `POST /api/memory/notes`、`POST /api/memory/clear` |
| 知识库管理 | `GET /api/rag/collections`、`PATCH/DELETE /api/rag/collections/{collection_name}`、`GET/POST /api/rag/imports`、`GET /api/rag/imports/{task_id}` |
| 工具管理 | `GET /api/tools/agent`、`PATCH /api/tools/agent/{tool_name}` |

记忆接口统一以当前登录账号身份读写。可选携带 `?sessionId=...` 指定本账号下的某个会话上下文，若会话不属于当前账号会返回 404。详见[多用户与 PostgreSQL 隔离说明](docs/multi-user-postgresql.md)。

流式接口返回 `application/x-ndjson`。

## 测试与验证

### 后端

```bash
# 业务与多用户隔离单元测试（自动连接并初始化 15432 上的 jobagent_test 库，离线不调用 LLM）
cd agent-service
pytest -q tests

# 评测平台离线回归（需在安装了 requirements-eval.lock 的评测环境中运行，自动初始化 jobagent_eval 库）
python -m jobagent_eval validate
pytest -q eval_tests
python -m jobagent_eval run --id memory-001 --id retrieval-001 --strict
```

真实模型评测与多轮生成模拟诊断见 [docs/agent-evaluation.md](docs/agent-evaluation.md)。

### 留出集复现（已纳入 Git）

`eval/public/`、`eval/holdout/`、`eval/holdout-v2/` 的用例、`extra_checks.json` 与冻结哈希 `manifest.json` 均已入库（`eval/runs/` 运行产物继续忽略），克隆仓库后可直接复现。注意留出集 `manifest.json` 中保留原始 `candidate` / AI 审核标记，未冒充人工终审。

```bash
# 独立留出集 v1（150 条，默认重复 3 次统计 Pass^3，自动校验冻结 SHA-256）
python scripts/run_holdout_eval.py   --cases eval/holdout/cases.jsonl   --extra eval/holdout/extra_checks.json   --repeats 3 --out eval/runs/holdout-v1-repro

# 第二批独立留出集 v2
python scripts/run_holdout_eval.py   --cases eval/holdout-v2/cases.jsonl   --extra eval/holdout-v2/extra_checks.json   --repeats 3 --out eval/runs/holdout-v2-repro
```


### 前端

```bash
cd frontend
npm run typecheck
npm test
npm run build
```

### 手动验证

1. 打开 `http://localhost:5173/chat`。
2. 上传一份 PDF / DOCX / MD 简历。
3. 发送"帮我匹配适合的后端岗位"。
4. 展开助手消息的执行过程，核对匹配阶段和工具结果。
5. 点击岗位匹配、简历优化或模拟面试按钮，确认跳转后信息自动带入。
6. 打开记忆管理页面，确认自动写入后的画像与更新历史展示正确。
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
- [记忆模块开发与回归验证](docs/development-guide-member-a-memory-agent.md)
- [岗位匹配工作流](docs/job-matching-workflow.md)
- [简历优化工作流](docs/resume-optimization-workflow.md)
