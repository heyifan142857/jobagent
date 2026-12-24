# 约定：外部岗位、岗位快照与画像更新线索（成员 B 与 A 对齐）

本文在 `docs/project-docs.md` 第 8 节与 `development-guide-member-b-tools-workflows.md` 基础上，把**可执行**的字段、算法与流程写死，避免实现时各写各的。若与代码冲突，以**代码仓库中最新实现**为准，并回写本文。

---

## 1. 范围

| 主题 | 负责侧 | 说明 |
|------|--------|------|
| 用户长期画像读写、`propose_profile_update` / `commit_profile_update`、`user_profile_event` | 成员 A 为主 | 成员 B **不**直接改画像表结构 |
| 岗位 provider、`canonicalJobId`、岗位快照、JD/面经工具、`match_report` 扩展 | 成员 B 为主 | 须遵守本文与 `BackendStore` 现有契约 |

---

## 2. 岗位引用 `JobRef`

任意一条「可被匹配、可展示详情」的岗位，对外逻辑标识使用下列结构（JSON 对象）。

### 2.1 字段

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `provider` | string | 是 | 数据源名。本地静态文件：`"local"`；mock 外部：`"mock-external"`；真实对接时用小写连字符，如 `"lagou"`。 |
| `providerJobId` | string | 是 | 该 provider 内部 ID。对 `local` 即 `data/jobs.json` 的 `job_id`。 |
| `canonicalJobId` | string | 否（推荐始终填充） | 跨来源稳定引用，**算法见第 3 节**。若暂时无法计算，可填 `""`，但持久化快照仍须有 title/company/url。 |
| `url` | string | 否 | 原始详情页；无则 `""`。 |
| `title` | string | 是 | 岗位标题。 |
| `company` | string | 是 | 公司名；无则 `"未知"`。 |
| `fetchedAt` | string | 否 | ISO8601 UTC，如 `2026-05-07T08:00:00Z`。 |

### 2.2 与旧接口兼容

- HTTP/API 若仍只传 `job_id`：默认等价于  
  `{"provider":"local","providerJobId": "<job_id>"}`，并应补算 `canonicalJobId`（见 `job_identity.compute_canonical_job_id`）。
- 前端路由不必改；后端在接到裸 `job_id` 时自行包装为 `JobRef`。

---

## 3. `canonicalJobId` 算法（唯一实现）

由 `agent-service/app/job_identity.py` 中的 **`compute_canonical_job_id`** 实现，规定如下：

1. 规范化：  
   `p = provider.strip().lower()`  
   `u = (url or "").strip()`  
   `t = title.strip()`  
   `c = company.strip()`  
2. 拼接（顺序固定，中间用 ASCII 单元分隔符 `\x1e`）：  
   `payload = p + "\x1e" + u + "\x1e" + t + "\x1e" + c`  
3. 哈希：`sha256` 十六进制小写，前缀 `sha256:`：  
   `canonicalJobId = "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()`

**禁止**在业务代码里再实现另一套 hash 规则；若需变更算法，新增前缀如 `sha256-v2:` 并保留旧 ID 的读取兼容。

---

## 4. 岗位快照 `JobSnapshot`

匹配报告、复盘、Agent 推理若依赖「当时看到的 JD」，必须保存快照，不能只存 `job_id`。

### 4.1 最小字段（必填）

| 字段 | 说明 |
|------|------|
| `jobRef` | 完整 `JobRef` 对象（含 `canonicalJobId` 时优先） |
| `title` | 与 `jobRef.title` 一致或可冗余 |
| `company` | 同上 |
| `summaryOrJD` | JD 全文或摘要（纯文本）；长度由工作流控制 |
| `skills` | string 数组，可从 JD 解析或沿用本地标签 |
| `source` | 与 `provider` 同义或更细的来源说明 |
| `fetchedAt` | 抓取时间 |

### 4.2 存储位置（当前与迁移）

- **现状**：`match_report` 表仅有 `job_posting_id`、`trace_json` 等，**没有专用快照列**。
- **推荐迁移**：增加 `job_snapshot_json text`（或等价），存 `JobSnapshot` 的 JSON 字符串。
- **过渡期**：允许把 `JobSnapshot` 放在 **`trace_json` 数组最后一项**或固定 key `"jobSnapshot"` 下，但须在改造迁移后统一到列存储。

成员 B 在实现「保存匹配」时，应同时写入 **`jobRef` + 快照**，避免外链失效后无法解释历史记录。

---

## 5. `profileUpdateHints`（成员 B 工具返回值）

### 5.1 用途

成员 B 负责的 workflow/工具**不得**直接调用 `commit_profile_update` 写入用户画像（除非团队单独约定）。改为在工具返回体中带 **`profileUpdateHints`**，由 Agent 结合 `read_user_profile` / `propose_profile_update` 决策。

### 5.2 单条 hint 结构

```json
{
  "type": "skill_gap | target_role | interview_weakness | resume_issue | preference | memory_summary | other",
  "path": "可选，JSON Pointer 风格点号路径，见下表",
  "value": "任意，与 path / operation 配合",
  "reason": "人类可读原因",
  "evidence": ["可选证据：artifact id、job id、URL、tool_call_id 等"],
  "confidence": 0.0,
  "suggestedOperation": "add | update | merge | remove | confirm"
}
```

### 5.3 `path` 与 `user_profile` 对齐（沿用 `BackendStore._default_user_profile`）

| type | 建议 path | 说明 |
|------|-----------|------|
| `skill_gap` / 技能相关 | `skills` | `value` 为 string 或 string 列表，由 Agent 做 merge |
| `target_role` | `careerGoals.targetRoles` | 列表项 |
| `interview_weakness` | `interviewWeakPoints` | 列表 |
| `resume_issue` | `resumeIssues` | 列表 |
| `preference` | `careerGoals.preferredCities` 或 `preferredIndustries` | 列表 |
| `memory_summary` | `memorySummary` | 字符串 |

若 `path` 省略，Agent 应根据 `type` 推断；**推断规则应写在 Agent 提示词或工具 description 中**，避免静默丢线索。

### 5.4 映射到现有画像工具

- 每条 hint 理想流程：`read_user_profile` → `propose_profile_update(operation=suggestedOperation, path=..., new_value=..., reason=..., evidence=..., tool_call_id=当前工具调用 id)` → 用户确认或策略自动 `commit_profile_update`。
- `evidence` 应尽量包含 **`tool_call_id`**（由 `AgentContext` 最近一次工具调用生成），以便写入 `user_profile_event`。

---

## 6. 工具调用持久化（目标形态）

与 `development-guide-member-b-tools-workflows.md` 阶段二一致，持久化表建议字段：

| 字段 | 说明 |
|------|------|
| `id` | 自增或 UUID |
| `session_id` | 对话会话 |
| `user_id` | 默认 `default-user` |
| `tool_name` | 注册名 |
| `arguments_json` | 参数 JSON |
| `result_json` | 原始返回 |
| `success` | bool |
| `error` | 文本，失败时 |
| `duration_ms` | 整数 |
| `created_at` | ISO8601 |

**现状**：工具调用主要存在于 `AgentContext.tool_calls` 与 trace；**未保证**全部落 SQLite。成员 B 实现持久化时，应挂在 ToolRegistry 执行前后或统一装饰器，避免每个工具手写。

---

## 7. 外部工具错误封装（推荐）

工具返回统一增加（可与业务数据并列）：

```json
{
  "success": true
}
```

失败时：

```json
{
  "success": false,
  "error": "timeout | empty | invalid_args | upstream_error | network",
  "recoverable": true,
  "suggestedRepair": "短句，给 Agent repair 用"
}
```

业务数据放在并列字段（如 `jobs`），避免只用 `success` 吞掉详情。

---

## 8. 待实现功能清单（由成员 B / 协作完成）

以下项**本文已约定但未在仓库中全部完成**，实现时按优先级勾选。

1. **`job_identity.compute_canonical_job_id`**：已在代码模块提供；各 workflow / `get_job_detail` 应改为调用。
2. **`match_report` 表**：增加 `job_snapshot_json`（或等价），`save_match_report` 写入 `JobSnapshot`。
3. **JD 工具**：`search_external_jobs`、`fetch_job_jd`（可先 mock）返回含 `JobRef` 的列表/详情。
4. **面经工具**：`search_interview_experiences`、`search_interview_questions`（可先 mock）。
5. **`get_job_detail` / `data_store`**：支持 `provider` + `providerJobId` 或 `canonicalJobId` 解析，local 走 `jobs.json`。
6. **工具调用表**：新建表 + 在工具执行链路上写入。
7. **工作流**：`matching.py` / `resume.py` / `interview.py` 串联新工具 + 降级 + `profileUpdateHints`。
8. **Agent 提示词**：说明如何将 `profileUpdateHints` 转为 `propose_profile_update`（可与成员 A 共改 `prompts.py`）。

---

## 9. 修订记录

| 日期 | 说明 |
|------|------|
| 2026-05-07 | 初版：JobRef、canonical 算法、JobSnapshot、profileUpdateHints、持久化与待办清单 |
