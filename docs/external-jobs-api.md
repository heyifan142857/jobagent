# 外部岗位 API 使用说明

本文说明 **agent-service** 中 `search_external_jobs`、`fetch_job_jd`、`apply_zizai_job` 等工具背后的数据源与环境变量配置。**密钥勿写入仓库**，仅在部署环境或本地 `.env` 中配置。

---

## 1. 官方站点（自在招聘）

| 用途 | 地址 |
| --- | --- |
| **自在招聘官网（产品与职位浏览）** | [https://zizai.work](https://zizai.work) |
| **申请 API Key（用户中心）** | [https://zizai.work/user/apikey](https://zizai.work/user/apikey) |

自在招聘提供与开源 MCP **`@zizaiwork/mcp`** 一致的 HTTP 契约：列表接口为 **`POST {base}/work/list`**，请求头 **`zai-api-key`**；投递为 **`POST /work/apply`**。本仓库实现见 `agent-service/app/zizai_jobs.py`。

---

## 2. `search_external_jobs` 的优先级（数据源）

工具实现在 `agent-service/app/tools.py` 的 `search_external_jobs`，逻辑顺序如下：

1. **自在招聘 API（优先）**  
   条件：`ZIZAI_JOBS_ENABLED=true`（默认）且已配置 **`ZAI_API_KEY`**。  
   调用失败或无结果时，会记录 warning，并 **回退** 到本地 mock 数据。

2. **通用外部 HTTP 岗位检索（可选）**  
   条件：未走自在（例如关闭了自在或未配置 Key）、且 **`EXTERNAL_JOBS_HTTP_ENABLED=true`** 且配置了 **`EXTERNAL_JOBS_SEARCH_URL`**。  
   无结果或失败时同样可回退 mock。

3. **本地 Mock**  
   文件：`data/external_jobs_mock.json`。在未配置有效自在 Key、或未启用 HTTP 外部检索时使用。

匹配工作流 `workflows/matching.py` 在外部检索步骤中会调用上述链路；Agent 工具名仍为 **`search_external_jobs`**。

---

## 3. 环境变量一览

配置模板见 **`agent-service/.env.example`**，以下为与外部岗位 **直接相关** 的变量摘要。

### 3.1 自在招聘（推荐对接真实外部时使用）

| 变量 | 说明 |
| --- | --- |
| `ZAI_API_KEY` | 在 [官网 API Key 页面](https://zizai.work/user/apikey) 申请 |
| `ZIZAI_JOBS_ENABLED` | 默认 `true`；若只想用 mock，设为 `false` |
| `ZIZAI_API_BASE_URL` | 默认 `https://zizai.work/api/v3`（不含末尾 `/work/list`） |
| `ZIZAI_PUBLIC_ORIGIN` | 默认 `https://zizai.work`，用于拼接职位详情/投递相关外链 |
| `ZIZAI_WORK_LIST_PATH` | 默认 `/work/list` |
| `ZIZAI_WORK_APPLY_PATH` | 默认 `/work/apply` |
| `ZIZAI_API_KEY_HEADER` | 默认 `zai-api-key`，与官方 MCP 一致 |
| `ZIZAI_RECRUIT_TYPE` | `1` 社招，`2` 校招，`3` 实习 |
| `ZIZAI_PROVIDER_SLUG` | 写入 `JobRef.provider`，默认 `zizaiwork`，勿随意改除非同步约定文档 |
| `ZIZAI_TRUST_ENV` | 默认 `false`，不读取系统 `HTTP_PROXY` / `HTTPS_PROXY`；本机开代理后连不上自在 API 时保持 false。确需让自在 API 走系统代理时设为 `true` |
| `ZIZAI_SEARCH_FALLBACK_ENABLED` | 关键词无命中时是否自动尝试缩短词、轮换招聘类型等 |

### 3.2 通用 HTTP 外部岗位（可选第二路径）

| 变量 | 说明 |
| --- | --- |
| `EXTERNAL_JOBS_HTTP_ENABLED` | 设为 `true` 启用 |
| `EXTERNAL_JOBS_SEARCH_URL` | 搜索接口 URL |
| `EXTERNAL_JOBS_DETAIL_URL_TEMPLATE` | 详情/JD 拉取模板（与 provider 归一化一致时才走 HTTP） |
| `EXTERNAL_JOBS_API_KEY` | 若接口需要鉴权 |
| `EXTERNAL_JOBS_SEARCH_QUERY_PARAM` / `LIMIT_PARAM` / `SKILLS_PARAM` | 与对端 API 约定对齐 |

### 3.3 匹配列表条数下限（Agent）

| 变量 | 说明 |
| --- | --- |
| `AGENT_JOBS_LIST_MIN_LIMIT` | `match_jobs` / `search_jobs` / `search_external_jobs` 传入的 `limit` 低于该值时会被抬升，避免结果过少 |

---

## 4. 相关 Agent 工具与文档

| 工具 | 作用 |
| --- | --- |
| `search_external_jobs` | 外部（含自在）岗位检索，返回带 `JobRef` 的岗位列表 |
| `get_job_detail` | 按本地 id / `canonical_job_id` / provider 组合读一条岗位 |
| `fetch_job_jd` | 拉取完整 JD，生成 `JobSnapshot`（`summaryOrJD`） |
| `apply_zizai_job` | 向自在招聘投递（需 `ZAI_API_KEY`，参数为职位 `workPin` 等） |

**JobRef、快照、canonical ID** 的字段约定见 [conventions-external-jobs-profile-hints.md](./conventions-external-jobs-profile-hints.md)。

---

## 5. 验证步骤建议

1. 在 `agent-service/.env` 配置 `ZAI_API_KEY`，保持 `ZIZAI_JOBS_ENABLED=true`。  
2. 重启 **agent-service**，观察日志中 `tool.search_external_jobs provider=zizai.work`。  
3. 在智能对话或岗位匹配流程中触发 **`search_external_jobs` 或 `match_jobs`**，确认返回岗位带来源与链接；无 Key 时应仍能从 `external_jobs_mock.json` 得到演示数据。  
4. 勿将 `.env` 提交到 Git；生产环境用密钥管理注入上述变量。

---

## 6. 故障排查：换了电脑 / 硬编码了却不走自在 API

1. **`.env` 路径（最常见）**  
   配置类固定读取 **`agent-service` 目录下的 `.env`**（与 `app/config.py` 同级目录），**不依赖**你从哪个文件夹执行 `uvicorn`。若此前只在「当前目录」找 `.env`，在另一台机器上从仓库根目录启动时就会漏读，表现为 `ZAI_API_KEY` 为空、始终走 mock。请确认密钥写在 **`agent-service/.env`**，变量名为 **`ZAI_API_KEY`**（与 `config.py` 中 `alias="ZAI_API_KEY"` 一致）。

2. **不要在业务代码里「硬编码 Key」替代环境变量**  
   自在开关逻辑只认 **`get_settings().zai_api_key`**（来自环境变量 / `.env`）。若只在某处 Python 文件里写死字符串而未接到 `Settings`，服务**不会**用到那段硬编码。

3. **配置被缓存**  
   `get_settings()` 使用进程内缓存，**改 `.env` 后必须重启** agent-service 才会重新加载。

4. **系统环境变量覆盖**  
   若本机设置了空的 `ZAI_API_KEY=`，可能覆盖 `.env` 中的值；不需要时在系统环境变量里**删除**该项，或显式设为正确密钥。

5. **显式关闭自在**  
   `ZIZAI_JOBS_ENABLED=false` 时即使配置了 Key 也会跳过自在 API（用于强制 mock 或走 `EXTERNAL_JOBS_HTTP`）。
