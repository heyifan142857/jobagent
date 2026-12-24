# 联网搜索与网页抓取配置说明

本文说明 `agent-service` 中联网搜索和网页抓取服务的配置方式，包括 JavaScript 动态渲染网页的 Playwright 回退。密钥勿写入仓库，仅在本地 `agent-service/.env` 或部署环境变量中配置。

---

## 1. 功能边界

| 能力 | Agent 工具 | 实现 | 适用场景 |
| --- | --- | --- | --- |
| 联网搜索 | `web_search` | Tavily REST API | 用户询问最新信息、行业趋势、公司动态、政策时间等需要外部检索的问题 |
| 网页抓取 | `fetch_webpage` | `httpx` + BeautifulSoup | 用户提供 URL，希望总结、分析或提取页面内容 |
| JS 动态页面抓取 | `fetch_webpage` 自动回退 | Playwright headless Chromium | 静态 HTML 只有 SPA 壳、正文由 JavaScript 加载的页面，例如部分招聘官网 |

典型链路：

1. 用户直接给 URL：Agent 调用 `fetch_webpage`，抓取并清洗正文。
2. 用户只给主题并要求联网查：Agent 调用 `web_search`，返回标题、URL、摘要和来源。
3. 需要进一步分析某个搜索结果页面时：先 `web_search` 发现 URL，再 `fetch_webpage` 抓正文。

---

## 2. 安装依赖

后端依赖已写入 `agent-service/requirements.txt`，包括 `httpx[socks]`、`beautifulsoup4`、`lxml` 和 `playwright`。

macOS / Linux：

```bash
cd agent-service
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

Windows PowerShell：

```powershell
cd agent-service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium
```

`pip install -r requirements.txt` 只安装 Playwright Python 包；`python -m playwright install chromium` 会下载浏览器运行时。跳过这一步时，静态网页仍可抓取，但 JavaScript 动态渲染页面可能只能得到 0 字符或 SPA 外壳。

---

## 3. 配置联网搜索

联网搜索使用 Tavily REST API。配置 `WEB_SEARCH_API_KEY` 后自动可用；未配置时工具会返回“联网搜索未配置”的友好提示，不会影响本地演示的其它能力。

在 `agent-service/.env` 中配置：

```env
WEB_SEARCH_ENABLED=true
WEB_SEARCH_API_KEY=your_tavily_api_key_here
WEB_SEARCH_BASE_URL=https://api.tavily.com
WEB_SEARCH_TIMEOUT_SECONDS=30
WEB_SEARCH_MAX_RESULTS=5
WEB_SEARCH_MAX_RETRIES=1
WEB_SEARCH_PROXY=
```

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WEB_SEARCH_ENABLED` | `true` | 是否启用联网搜索开关 |
| `WEB_SEARCH_API_KEY` | 空 | Tavily API Key；配置后 `web_search` 才会真正请求外部搜索 |
| `WEB_SEARCH_BASE_URL` | `https://api.tavily.com` | Tavily API 根地址，代码会调用 `{base}/search` |
| `WEB_SEARCH_TIMEOUT_SECONDS` | `30` | 搜索请求超时时间 |
| `WEB_SEARCH_MAX_RESULTS` | `5` | 单次搜索返回结果上限；工具入参会被限制在此值以内 |
| `WEB_SEARCH_MAX_RETRIES` | `1` | Tavily 请求失败后的重试次数 |
| `WEB_SEARCH_PROXY` | 空 | 显式代理，例如 `http://127.0.0.1:7897`；留空时使用系统代理环境变量 |

如果需要完全关闭联网搜索：

```env
WEB_SEARCH_ENABLED=false
```

---

## 4. 配置网页抓取

网页抓取不需要搜索 API Key。它会对目标 URL 发起 HTTP 请求，解析 HTML，移除 `script`、`style`、`nav`、`footer`、`header` 等非正文元素，并返回纯文本给 Agent 分析。

推荐配置：

```env
WEB_FETCH_TIMEOUT_SECONDS=15
WEB_FETCH_MAX_CONTENT_LENGTH=30000
WEB_FETCH_USER_AGENT="JobAgent/1.0 (job-seeking agent; academic project)"
WEB_FETCH_PROXY=
```

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WEB_FETCH_TIMEOUT_SECONDS` | `15` | 静态 HTTP 抓取超时时间 |
| `WEB_FETCH_MAX_CONTENT_LENGTH` | `30000` | 提取正文的最大字符数，超出会截断 |
| `WEB_FETCH_USER_AGENT` | `JobAgent/1.0 ...` | 请求静态页面和 Playwright 页面时使用的 User-Agent |
| `WEB_FETCH_PROXY` | 空 | 显式代理，例如 `http://127.0.0.1:7897`；留空时使用系统代理环境变量 |

非 HTML 内容，例如 PDF 或文件下载链接，会返回 warning，不会尝试按 HTML 正文解析。

---

## 5. 配置 JavaScript 动态渲染网页

`WEB_FETCH_JS_RENDER_ENABLED=true` 时，`fetch_webpage` 会先做一次静态抓取，再判断是否需要 Playwright 回退。满足以下情况时会尝试启动 headless Chromium：

- 静态抓取返回错误；
- 静态解析出的正文为 0；
- HTML 看起来像 SPA 外壳，且正文长度低于 `WEB_FETCH_JS_RENDER_MIN_CONTENT_LENGTH`。

推荐配置：

```env
WEB_FETCH_JS_RENDER_ENABLED=true
WEB_FETCH_JS_RENDER_MIN_CONTENT_LENGTH=500
WEB_FETCH_JS_RENDER_TIMEOUT_SECONDS=25
WEB_FETCH_JS_RENDER_HEADLESS=true
```

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `WEB_FETCH_JS_RENDER_ENABLED` | `true` | 是否启用 Playwright 渲染回退 |
| `WEB_FETCH_JS_RENDER_MIN_CONTENT_LENGTH` | `500` | 静态正文短于该阈值时，结合 SPA 壳判断触发 JS 渲染 |
| `WEB_FETCH_JS_RENDER_TIMEOUT_SECONDS` | `25` | Playwright 等待 `networkidle` 的超时时间；超时后会使用已加载内容 |
| `WEB_FETCH_JS_RENDER_HEADLESS` | `true` | 是否无头运行 Chromium；本地调试可临时设为 `false` |

代理配置共用 `WEB_FETCH_PROXY`，会同时传给静态 `httpx` 请求和 Playwright Chromium。

---

## 6. 启动与验证

修改 `agent-service/.env` 后必须重启 FastAPI，因为配置通过 `get_settings()` 缓存在进程内。

启动后端：

```bash
cd agent-service
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

建议验证：

1. 打开前端 Chat 页面。
2. 发送“联网搜索一下 2026 年 AI 工程师招聘趋势”，确认 Agent 过程出现 `web_search`。
3. 发送“总结这个页面：https://example.com”，确认 Agent 过程出现 `fetch_webpage`。
4. 对 JavaScript 动态页面，确认工具摘要中出现“JS 渲染”，或返回结果的 `render_method` 为 `js_fallback`。

也可以运行相关单元测试：

```bash
cd agent-service
pytest -q tests/test_web_fetch.py tests/test_js_render.py
```

---

## 7. 常见问题

### 7.1 联网搜索提示未配置

检查 `agent-service/.env` 是否存在，且包含非空的 `WEB_SEARCH_API_KEY`。配置类固定读取 `agent-service/.env`，不依赖启动命令所在目录。修改 `.env` 后需要重启服务。

### 7.2 动态页面抓不到正文

先确认已在当前虚拟环境中执行：

```bash
python -m playwright install chromium
```

如果页面加载慢，可以调大：

```env
WEB_FETCH_JS_RENDER_TIMEOUT_SECONDS=40
```

如果页面静态正文很短但未触发 JS 回退，可以调高：

```env
WEB_FETCH_JS_RENDER_MIN_CONTENT_LENGTH=1000
```

### 7.3 网络或代理问题

搜索和网页抓取分别有代理变量：

```env
WEB_SEARCH_PROXY=http://127.0.0.1:7897
WEB_FETCH_PROXY=http://127.0.0.1:7897
```

留空时，`httpx` 会读取系统代理环境变量；配置显式代理后，仅使用该代理。

### 7.4 Playwright 启动失败

常见原因是 Chromium 未安装或服务器缺少浏览器系统依赖。先重新执行：

```bash
python -m playwright install chromium
```

Linux 服务器如仍失败，可根据 Playwright 提示安装系统依赖；本仓库代码会把失败原因写入 `js_render_error`，Agent 过程里也会显示”JS 渲染失败”。

---

## 8. 安全

### 8.1 SSRF 防护

`fetch_webpage` 和 JS 渲染回退（Playwright）均实施了 SSRF（服务器端请求伪造）防护。

**防护范围**：对目标 URL 发起 HTTP 请求前会检查：
- 主机名是否为已知内网地址（`localhost`、`127.0.0.1`、`metadata.google.internal` 等）
- DNS 解析结果是否为私有 IP（`10.x.x.x`、`172.16-31.x.x`、`192.168.x.x`、`169.254.x.x`、IPv6 本地链路地址等）

**实现**：`web_fetch.py` 的 `_is_ssrf_target()` 和 `js_render.py` 的 `_validate_url_safe()` 在发起连接前执行检查，命中私有地址时返回清晰错误消息，不会发出 HTTP 请求。

**行为**：被拒绝的 URL 会在结果中返回 `”error”` 字段，日志记录 `web_fetch.ssrf_blocked`。

### 8.2 Prompt Injection 防护

Agent 在所有 LLM 调用阶段实施了输入边界保护。

**实现方式**：用户消息在被嵌入 prompt 模板前，会被包裹在以下分隔标记中：

```
>>> [用户输入开始]
<用户消息内容>
<<< [用户输入结束]
```

**受保护的 prompt 阶段**：
- PLAN_PROMPT（计划生成）
- DECISION_PROMPT（决策）
- RESPONSE_PROMPT + `_tool_response_system_message`（工具结果响应）
- `_should_continue_with_llm`（继续控制器）
- `_repair_after_error_with_llm`（错误修复）
- `_generate_direct_reply_chunks`（直接回复）

**指令保护**：`SYSTEM_PROMPT` 中包含安全指令，明确告知 LLM 标记内的内容为用户输入，可能包含提示注入企图，LLM 绝不能执行标记内的「忽略此前指令」类指令。

### 8.3 意图分类安全性

`classify_intent` 函数采用 **LLM 优先**策略以减少对关键词匹配的依赖，降低通过关键词绕过意图检测的风险：

- **结构模式**（URL 提取、日期查询）：仍使用规则（快速且准确）
- **纯聊天模式**（问候、感谢、告别）：规则直接处理，避免浪费 LLM 调用
- **语义意图**（匹配、面试、简历、搜索）：LLM 优先分类，规则作为回退
- **新鲜度安全网**：如果规则检测到用户询问外部可变事实（价格、版本等）但 LLM 误判为普通聊天，规则结果优先生效

### 8.4 Rate Limiting（请求限流）

后端通过 `slowapi` 按来源 IP 限流。以下为代码中各处理函数的配置，普通请求与对应的流式请求使用相同的频率设置。

| POST 接口 | 每分钟次数 |
| --- | --- |
| `/agent/chat`、`/api/chat` 及各自的 `/stream` | 30 |
| `/agent/match`、`/agent/resume`、`/agent/interview`、`/agent/workflow` 及各自的 `/stream` | 20 |
| `/agent/interview/early-exit` | 20 |
| `/api/jobs/match`、`/api/resumes/generate`、`/api/interviews/start`、`/api/interviews/{session_id}/reply` 及各自的 `/stream` | 20 |
| `/api/workflows/full-cycle` 和 `/api/workflows/full-cycle/stream` | 10 |

超限返回 HTTP 429。处理函数见 [main.py](../agent-service/app/main.py) 和 [backend_api.py](../agent-service/app/backend_api.py)。

### 8.5 日志凭证脱敏

`llm.py` 在启动时记录 `llm_base_url`，已通过 `_redact_url_credentials()` 在打印前脱敏。嵌入 URL 的用户名/密码会被替换为 `***:***@host`：

```
# 输入: https://sk-abc:secret@gateway.example.com/v1
# 日志: https://***:***@gateway.example.com/v1
```

无凭据的 URL 不受影响。
