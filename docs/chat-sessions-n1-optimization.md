# P1 优化实验：会话列表接口消除 N+1 查询

## 1. 背景与代码位置

评审指出的 `backend_api.py` L1750 会话列表 N+1 问题，在当前代码中已随分层重构迁移到：

- 路由：`agent-service/app/api/routes/chat_sessions.py` → `GET /api/chat/sessions`
- 实现：`agent-service/app/services/conversation_service.py` 中的 `list_chat_sessions`（`backend_api.py` 现在仅保留兼容导出）

## 2. 根因：实际比「21 次查询」严重得多

旧实现 `list_chat_sessions` 先执行 `store.list_conversations(...)` 拿到最多 `limit` 条会话，随后在循环中对每条会话执行：

1. `store.get_conversation(session["id"])`：单独开一个数据库事务查询 `context_json`（其中每条非 `_connect` 直连的事务还会先执行一次 `select set_config('app.user_id', ...)` 设置 RLS 上下文）。
2. `_session_user_profile(context, session["id"])` → `_memory_owner(session_id)`：
   - `_memory_owner` 调用了完整的 `store.load_memory_snapshot(session_id)`，而 `load_memory_snapshot` 内部又会依次执行 `get_conversation`、`_select_resume_asset_for_memory`、`read_user_profile`、`read_portrait`、`get_memory_config` 等多个仓储查询，**每个仓储方法各自开启独立事务并执行一次 `set_config`**。
   - 拿到 owner 后还要再执行一次 `store.read_user_profile(...)`。
3. `context.get("portrait") or store.read_portrait(session_id=...)`：当 context 未缓存 `portrait` 时再单独开事务查一次 `user_portrait`。

实测（严格 RLS 开启、真实登录用户、返回 20 条会话）：**单次请求执行 382 条 SQL（其中 191 条业务 SELECT、191 条 `set_config`），并提交 191 个独立数据库事务**。也就是说，它不仅是 N+1，而是 N×9 级别的多重嵌套查询与事务膨胀。

## 3. 优化方案

### 3.1 单条批量 SQL 替代逐条查询（仓储层）
在 `ConversationsRepository` 新增 `list_conversations_with_details(limit, include_archived, user_id)`（`agent-service/app/repositories/conversations.py`）：

- 在**同一个 `_tx` 事务**内只执行 **1 条 SQL**：
  - 保留原 `list_conversations` 的 `where` 过滤（按用户、是否含归档）与排序（`pinned_at is not null desc, pinned_at desc, updated_at desc, id desc`）以及 `limit`（保持「先取 limit 再过滤空对话」的原有语义）。
  - 额外选出 `context_json` 供服务层解析 `context`。
  - 使用 `LEFT JOIN LATERAL` 一次性带出每条会话最新的一条 `user_portrait`（`up.session_id = s.id and up.user_id = s.user_id order by up.updated_at desc, up.id desc limit 1`），与原先 `read_portrait` 的筛选和排序完全一致。
- 方法内部把行组装为 `{"session", "context", "storedPortrait"}` 结构，不会把内部字段泄漏到接口 JSON 中。
- 原有 `list_conversations`、`get_conversation`、`read_portrait` 方法保持不变，不影响其他调用方。

### 3.2 服务层零循环查库（`list_chat_sessions`）
- 一次调用拿到批量结果，在内存中完成「跳过无 `conversation_messages`/`history` 的空会话」过滤。
- **用户画像按属主去重缓存**：维护请求内的 `profile_cache: dict[owner_id, profile]`。
  - 登录状态下，所有会话的属主都是当前认证账号 UUID（与 `load_memory_snapshot` 中 `resolved_user_id` 的登录分支一致），因此整次请求只查 **1 次** `user_profile`。
  - 本地 `default-user` 或多人物匿名场景下，按纯内存公式（`resolve_profile_user_id`）解析 `profile_user_id` 并按其去重缓存，最多每个不同人物查 1 次，且 `_tx` 与 RLS `app.user_id` 始终匹配。
  - `memory_sharing_enabled=False` 的会话沿用纯内存默认画像，不查库。
- `portrait` 优先使用 `context.get("portrait")`，否则使用批量查询一并带出的 `storedPortrait`；为空时基于 `user_profile` 组装 fallback portrait，字段与原逻辑逐字一致。

优化后，无论 N=1、20 还是 50，单次请求固定只需 **4 条 SQL 语句、2 个数据库事务**（2 次业务 `SELECT` + 2 次 `set_config`）。

## 4. 实验设置

基准脚本：`scripts/benchmark_chat_sessions.py`（可复现）。

- **隔离环境**：每次运行在本地 PostgreSQL（`127.0.0.1:15432`）自动创建一次性数据库 `jobagent_demo_<uuid>`，执行 Alembic 迁移（`0001_initial_schema` + `0002_strict_rls`，严格 RLS 生效），结束后自动 `DROP DATABASE ... WITH (FORCE)` 清理，不接触开发库 `jobagent` 或测试库 `jobagent_test`。禁用 `LLM_API_KEY`，不调用任何模型。
- **数据规模**：固定随机种子 `random.Random(42)` 写入 145 条会话（含置顶 3 条；每页前 20/50 条均有真实对话内容，第 21–25 等位置穿插空对话会话以覆盖过滤逻辑；约半数会话 context 内带缓存 `portrait`、其余依赖 `user_portrait` 表或 fallback；每条 `context_json` 含 20 条约 100–200 字的中英文混合消息）。1 个真实注册用户签发真实 JWT。
- **HTTP 测量方式**：脚本内部启动真实 `uvicorn` 服务（`127.0.0.1:18091`），客户端用 `httpx.Client` 带 `Authorization: Bearer <token>` 顺序请求。每个 `limit` 先预热 **10** 次，再正式采样 **150** 次。
- **指标采集**：通过 SQLAlchemy `before_cursor_execute` 与 `begin`/`commit` 事件统计每次请求产生的 SQL 语句数（区分业务 SELECT、`set_config`、总 SQL）与提交事务数；统计 HTTP 延迟 mean / P50 / P95 / min / max。
- **正确性一致性校验**：对比前后两轮采样返回的会话列表，剔除墙钟时间戳字段（`createdAt` / `updatedAt` / `pinnedAt`）后计算规范化 JSON 的 SHA-256。

## 5. 实验结果

### 5.1 查询与事务次数

| 指标（单次请求平均） | 优化前 `limit=20` | 优化后 `limit=20` | 优化前 `limit=50` | 优化后 `limit=50` |
| --- | ---: | ---: | ---: | ---: |
| 返回会话数 | 20 | 20 | 50 | 50 |
| 业务 `SELECT` 数（不含 `set_config`） | 191 | 2 | 476 | 2 |
| 总 SQL 语句数（含 `set_config`） | 382（min/max 382） | 4（min/max 4） | 952（min/max 952） | 4（min/max 4） |
| 提交的事务数 | 191 | 2 | 476 | 2 |

- `limit=20`：业务 SELECT 次数下降 **98.95%**（191 → 2），总 SQL 数下降 **98.95%**（382 → 4）。
- `limit=50`：业务 SELECT 次数下降 **99.58%**（476 → 2），总 SQL 数下降 **99.58%**（952 → 4），且不再随 N 增长。

### 5.2 接口延迟（毫秒，150 次有效采样）

| 指标 | 优化前 `limit=20` | 优化后 `limit=20` | 变化 |
| --- | ---: | ---: | --- |
| 平均延迟 (mean) | 358.369 ms | 18.466 ms | ↓ 94.85%（约 19.4 倍） |
| P50 | 338.794 ms | 17.688 ms | ↓ 94.78% |
| **P95** | **574.608 ms** | **20.285 ms** | **↓ 96.47%（约 28.3 倍）** |
| 最小 / 最大延迟 | 196.785 / 647.346 ms | 13.541 / 117.612 ms | — |

| 指标 | 优化前 `limit=50` | 优化后 `limit=50` | 变化 |
| --- | ---: | ---: | --- |
| 平均延迟 (mean) | 860.184 ms | 23.201 ms | ↓ 97.30%（约 37.1 倍） |
| P50 | 830.243 ms | 22.506 ms | ↓ 97.29% |
| **P95** | **1232.910 ms** | **25.589 ms** | **↓ 97.92%（约 48.2 倍）** |
| 最小 / 最大延迟 | 474.539 / 1389.730 ms | 19.219 / 108.402 ms | — |

注：两次运行中 P95 改善幅度远大于最小延迟改善幅度，原因除消除网络往返外，还包括消除了数百次短事务的提交开销、SQL 解析开销和重复 JSON 反序列化。最大延迟中的偶发毛刺（117ms / 108ms）与数据库/宿主机调度波动有关，已远低于优化前 P50。

### 5.3 响应一致性验证

剔除随运行时间变化的 `createdAt` / `updatedAt` / `pinnedAt` 三个时间戳字段后，前后两轮返回的 20 条会话列表逐字段完全一致：

- 优化前稳定内容 SHA-256：`249b9b22f186dfa44ba93ad25537da84120c08e71804cebe8a96c66b4144dd68`
- 优化后稳定内容 SHA-256：`249b9b22f186dfa44ba93ad25537da84120c08e71804cebe8a96c66b4144dd68`

原始采样结果与响应样例保存在：
- `eval/runs/chat_sessions_bench_before.json`
- `eval/runs/chat_sessions_bench_after.json`

## 6. 自动化回归验证

新增 `agent-service/tests/test_session_list_batch.py`：

1. 功能与契约测试：覆盖普通对话、空对话过滤、归档/含归档开关、置顶排序、`memory_sharing_enabled=False`、`user_portrait` 表画像与 fallback 画像、返回字段集合严格等于原公开字段集合。
2. 查询数与隔离测试（真实 JWT 登录）：监听 SQL 事件，断言 `limit=10` 与 `limit=20` 时单次请求 SELECT 数 `<= 4`、总 SQL 数 `<= 8`（防 N+1 回潮），同时验证账号 B 只能看到自己的会话。

已执行相关测试集（覆盖 `chat/sessions`、`list_conversations`、隔离与契约）：

```bash
cd agent-service
.venv/bin/python -m pytest \
  tests/test_abandon_chat_interview.py \
  tests/test_agent_service.py \
  tests/test_api_contracts.py \
  tests/test_auth_and_isolation.py \
  tests/test_memory_profile.py \
  tests/test_session_list_batch.py -q
# 结果：139 passed
```

## 7. 复现方式

```bash
# 1) 在应用优化前版本的代码上先写入基准脚本（脚本不依赖新仓储方法），运行：
agent-service/.venv/bin/python scripts/benchmark_chat_sessions.py --label before --requests 150 --warmup 10

# 2) 应用优化后的代码，再运行相同参数：
agent-service/.venv/bin/python scripts/benchmark_chat_sessions.py --label after --requests 150 --warmup 10

# 3) 对比两份结果 JSON 中的 measurements 与 response_sha256_limit20（稳定内容哈希，排除时间戳）。
```

脚本每次运行结束会自动删除临时数据库并关闭自身启动的临时 HTTP 端口。

## 8. 一并修复：跨会话历史检索的同类 N+1

评审跟进项中提到的 `agent-service/app/agent/cross_session_retrieval.py`（`load_history_chunks`）也已一并修复：

- 原实现对 `list_conversations` 后的每个会话循环调用 `get_conversation`，并且后续遍历面试会话时又按 `conversationSessionId` 循环调用 `get_conversation`，同样产生大量独立事务与 `set_config`。
- 已在 `ConversationsRepository` 新增 `get_conversations_by_ids(session_ids, user_id=None)`（一条 `where id in (...)` 的批量查询，复用 `_conversation_row_to_dict` 保证返回结构与 `get_conversation` 完全一致），并抽取公共行转换函数供单条/批量查询共用。
- `load_history_chunks` 先收集对话与面试关联会话所需的 ID 集合，一次批量查询得到 `conv_map`，两个循环都在内存字典中查表，过滤规则（`visible`、`_conversation_chunk_text`）保持不变。
- 新增回归测试 `test_cross_session_history_chunks_use_batch_conversation_lookup`：断言加载 10 条历史会话时查询 `conversation_session` 的 `SELECT` 次数不超过 3 次（不随会话数线性增长）。
