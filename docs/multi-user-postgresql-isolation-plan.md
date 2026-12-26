# 多用户数据隔离与 Docker PostgreSQL 迁移方案

> 状态：已实施完成（最终落地架构与操作细节见 [multi-user-postgresql.md](./multi-user-postgresql.md)）
> 前置基线：`c6e415b`（Agent 事实约束、意图鲁棒性与多轮评测，已提交）
> 目标：让 JobAgent 具备多账号数据隔离能力，并将持久化存储从 SQLite 迁移到 Docker 中的 PostgreSQL（含 pgvector）。

## 1. 现状与风险核实（代码证据）

本次逐一核对了实际代码，确认的问题比“接口没加过滤”更深一层：

1. **存储层是纯 SQLite，无连接池与并发行级控制**
   - `agent-service/app/backend_store.py:31` 硬编码 `<log_dir>/../jobagent-python.db`，直接 `sqlite3.connect`。
   - `chat_transaction`（`backend_store.py:49`）依赖进程内 `threading.RLock` + `BEGIN IMMEDIATE` 全局写锁；多进程或多容器实例无法串行化，全局锁也会拖慢并发请求。
   - `main.py:75` 专门捕获 `sqlite3.OperationalError` 并提示“停止重复的 FastAPI/测试进程”，说明 SQLite 锁冲突已经实际发生。

2. **核心业务表根本没有归属用户字段**
   - 已有 `user_id` 的表：`user_profile`、`memory_note`、`user_profile_event`、`pending_profile_update`、`tool_call_log`、`agent_tool_config`、`user_memory_config`、`rag_collection_config`、`memory_history_boundary`（且 `user_id` 默认值大量是 `'default-user'`）。
   - **没有 `user_id` 的表**：`conversation_session`、`resume_asset`、`interview_session`、`interview_turn`、`match_report`、`candidate_profile`、`user_portrait`、`rag_import_task`。
   - 因此 `list_conversations`、`delete_all_conversations`、`delete_all_resumes` 等是全局读写删（`backend_api.py:1750`、`1997`、`1432`）。

3. **“记忆用户”是用简历姓名推算的，不是登录身份**
   - `profile_identity.py:106 resolve_profile_user_id()` 从上下文或**简历姓名**推导 `user_profile.user_id`（`profile_user_id_for_name(name)`）。
   - 后果：两个同名“张三”的用户会共享画像和记忆；同一个人换份简历写英文名，记忆又串到另一条记录。
   - `backend_store.py:1351` 在 `resolved_user_id` 与入参 `user_id` 不一致时，读取配置仍用默认 `"default-user"`。

4. **传一个 `sessionId` 就能读写别人的记忆审核项（IDOR）**
   - `backend_api.py:1077 _memory_owner(sessionId)` 通过查这个会话的 `snapshot["userId"]` 决定操作谁的数据。
   - `/api/memory/pending/*` 接口接受任意调用方传入的 `sessionId` 查询参数，攻击者遍历 `sessionId` 即可读取、接受或拒绝他人的画像更新。

5. **会话与资源按自增 ID 直接存取，无归属校验**
   - 会话、简历、面试的 `get/patch/archive/restore/delete`、`continue-resume`、`bind resume`、`reply/early-exit/stream` 均只按路径里的整数 ID 操作。
   - `upload_status`（`app/api/routes/resumes.py:21`）只按内存字典 `task_id` 查任务，拿到任务号即可看到上传简历内容。

6. **RAG 向量库全局共享，且配置粒度有误导性**
   - `app/rag/store.py` 使用单一 Chroma `PersistentClient` 和全局 collection 名（默认 `creference`）。
   - `rag_collection_config` 按 `(user_id, collection_name)` 存开关，但**所有用户开关指向同一份底层文档**，私人简历导入 RAG 后其他用户也能检索到。
   - `/api/rag/collections/{collection_name}` 的 PATCH/DELETE 允许普通调用方关闭或删除公共知识库。

7. **路由存在两套入口，限流按 IP**
   - 主入口：`app/api/router.py` 聚合 `prefix="/api"` 的子路由（`chat_sessions.py`、`resumes.py`、`interviews.py`、`jobs.py`、`workflows.py`、`runtime.py`），采用 `router.get(...)(handlers.fn)` 注册。
   - 遗留入口：`main.py:145-213` 直接挂了 `/agent/match`、`/agent/resume`、`/agent/chat` 等 13 个非 `/api` 前缀接口，绕过 `/api` 路由层。若做全局 `/api` 鉴权而漏掉这里，会留下未鉴权调用 LLM 的后门。
   - `rate_limit.py` 的 slowapi `key_func=get_remote_address`，未按用户限流；后端流式响应是 `fetch` 读取的 `application/x-ndjson`（不是 `EventSource`），可以正常携带 Cookie 或 Authorization 头。

8. **周边脚本与测试强耦合 SQLite**
   - `scripts/clear_memory_db.py`、`inspect_memory_state.py`、`clear_user_data.sh` 直接用 `sqlite3` 操作 DB 文件。
   - `agent-service/tests/` 有 78 个测试文件直接实例化 `BackendStore()`（靠临时 `JOBAGENT_AGENT_LOG_DIR` 隔离 SQLite 文件），个别测试断言 `sqlite3.IntegrityError`。
   - 仓库存在两处 SQLite 文件路径（根目录 `jobagent-python.db` 与 `agent-service/jobagent-python.db`），迁移脚本需同时支持指定路径。

## 2. 总体设计决策

| 主题 | 决策 | 理由 |
| --- | --- | --- |
| 数据库部署 | Docker Compose 运行 `pgvector/pgvector:pg16`，宿主端口映射 **`15432:5432`** | 不动本机 5432 的原生 PG；自带 pgvector；换机/演示可一条命令复现 |
| 数据持久化 | Docker 命名卷 `jobagent_pgdata` + 初始化 SQL 目录（挂载加 `:Z` 适配 SELinux） | 容器重建数据不丢，初始化脚本自动启用扩展和角色 |
| 数据访问层 | **SQLAlchemy 2.0 Core**（命名参数 + Engine 连接池）+ **psycopg v3**（`psycopg[binary]`） | 保留 `BackendStore` 对外方法签名与 dict 序列化逻辑，避免 2400 行 Store 和 2100 行 handlers 全面重写为 ORM |
| 数据库迁移工具 | **Alembic**（替代 `_ensure_column` 启动时补列） | 可版本化、可回滚，支持 CI 建库与后续加列 |
| 数据库角色分离 | `jobagent_owner`（DDL/Alembic 专用）与 `jobagent_app`（运行期 DML，`NOSUPERUSER NOBYPASSRLS`） | 运行账号无法改表结构、无法绕过 RLS，安全边界清晰 |
| 用户主键 | `users.id UUID`，所有用户表统一 `user_id uuid NOT NULL REFERENCES users(id)` | 消除 `'default-user'` 字符串与姓名 hash；索引与外键类型一致 |
| 隔离实现 | **应用层强制 `user_id` 过滤（主防线）+ PostgreSQL RLS `FORCE ROW LEVEL SECURITY`（兜底防线）** | 即使某处 SQL 漏写 `WHERE user_id`，RLS 也会让跨用户查询返回空集 |
| 鉴权方式 | **JWT Access Token（HttpOnly Cookie 为主）+ 同时支持 `Authorization: Bearer`** | Cookie `HttpOnly; SameSite=Lax` 防 XSS 偷 token；Bearer 方便 curl/评测脚本调用 |
| 密码与注销 | `bcrypt`（已在 `.venv`，补进 `requirements.txt` 锁定版本）；`users.token_version` 写入 JWT `tv` claim | 注销/改密时 `token_version + 1` 即可让旧 JWT 全部失效，无需额外黑名单表 |
| 身份统一 | 画像、记忆、配置、跨会话检索全部改用登录账号 `users.id`；简历姓名仅作展示信息 | 根治同名串记忆和换名断记忆；`resolve_profile_user_id` 不再决定存储归属 |

## 3. Docker / PostgreSQL 详细配置

### 3.1 新增文件

- `docker-compose.yml`（仓库根目录）
  - 服务名 `postgres`，镜像 `pgvector/pgvector:pg16`，`container_name: jobagent-postgres`。
  - 端口：`"15432:5432"`。
  - 环境变量：`POSTGRES_DB=jobagent`、`POSTGRES_USER=jobagent_owner`、`POSTGRES_PASSWORD=${POSTGRES_OWNER_PASSWORD}`。
  - 卷：`jobagent_pgdata:/var/lib/postgresql/data` 与 `./docker/postgres/init:/docker-entrypoint-initdb.d:Z`（只读 `:ro,Z`）。
  - `healthcheck`：`pg_isready -U jobagent_owner -d jobagent`（`interval: 5s, timeout: 3s, retries: 10`）。
  - 数据卷声明 `volumes: jobagent_pgdata:`。
- `docker/postgres/init/01-roles-and-extensions.sql`
  - `CREATE EXTENSION IF NOT EXISTS vector;`（如需大小写不敏感用户名，同时 `CREATE EXTENSION IF NOT EXISTS citext;`）。
  - 创建运行角色 `jobagent_app`（密码取环境变量，或提供 `scripts/init_pg_roles.sh` 幂等执行，避免密码硬编码在 SQL 仓库文件中——推荐初始化脚本用 `psql` 变量传入）。
  - 授予 `jobagent_app` 对 `public` schema 的 `USAGE` 以及业务表的 `SELECT/INSERT/UPDATE/DELETE`、序列 `USAGE`；不给 DDL 权限。
- `.env.example` 与 `agent-service/.env.example`
  - `DATABASE_URL=postgresql+psycopg://jobagent_app:<app_password>@localhost:15432/jobagent`
  - `DATABASE_MIGRATION_URL=postgresql+psycopg://jobagent_owner:<owner_password>@localhost:15432/jobagent`（仅 Alembic 使用）
  - `AUTH_JWT_SECRET=<random-32+-bytes>`（缺省开发随机生成并打印告警，生产缺失时拒绝启动）、`AUTH_ACCESS_TOKEN_TTL_MINUTES=120`、`AUTH_COOKIE_SECURE=false`。
  - 注册策略为开放注册（演示项目，不引入邀请码/公网开关）。
  - `LLM_DAILY_CALL_QUOTA=300`、`LLM_DAILY_TOKEN_QUOTA=1500000`（按账号，可在用户表覆盖）。
  - `ENABLE_LEGACY_AGENT_ROUTES=true`（开启时 `/agent/*` 同样强制 JWT 鉴权）。
- Docker 权限：当前账号 `azote` 不在 `docker` 组。方案实施时优先请用户执行一次 `sudo usermod -aG docker azote` 并重新登录，或使用 `sudo docker compose ...` 启动；CI 环境原生有 Docker 权限。

### 3.2 应用连接与事务管理

- 在 `config.py` 增加 `database_url`、`database_migration_url` 及上述 Auth/Quota 配置项；生产模式下若 `DATABASE_URL` 为空或仍指向 sqlite 则启动报错（彻底杜绝误写本地 SQLite 造成“看起来隔离了”）。
- 新建 `app/db.py`：
  - `create_engine(settings.database_url, pool_size=10, max_overflow=20, pool_pre_ping=True)`。
  - 统一 `session_scope(user_id: UUID | None)` context manager：开启 SQLAlchemy `Connection` 事务，若提供 `user_id`，立即执行 `SET LOCAL app.user_id = :uid`（参数化或 `set_config('app.user_id', :uid, true)`，防 SQL 注入），提交/回滚后自动归还连接池。
- 连接池下 RLS 必须依赖 `SET LOCAL`（事务级），绝不能用会话级 `SET`，避免连接归还后串号。

## 4. 表结构改造清单

所有归属字段统一为 `user_id uuid NOT NULL REFERENCES users(id)`，并在所有接口显式传递（**删除 Python 方法签名里的 `user_id: str = "default-user"` 默认值**，漏传直接 `TypeError`，把隐患暴露在开发期而不是上线后）。

| 表 | 改造内容 | 关键索引 / 约束 |
| --- | --- | --- |
| `users`（新增） | `id uuid PK`、`username text UNIQUE`（存小写）、`email text UNIQUE NULL`、`password_hash text NOT NULL`、`display_name text`、`role text NOT NULL DEFAULT 'user'`（`user`/`admin`）、`token_version int NOT NULL DEFAULT 1`、`is_active bool NOT NULL DEFAULT true`、`daily_llm_call_quota int NULL`、`daily_token_quota bigint NULL`、`created_at/updated_at timestamptz` | `UNIQUE(lower(username))` 或存规范化小写；`CHECK (role IN ('user','admin'))` |
| `conversation_session` | 新增 `user_id`、`deleted_at`（保留 `archived_at` 归档语义）；`id` 改 `GENERATED BY DEFAULT AS IDENTITY` 保持整数 API 契约 | `(user_id, archived_at, pinned_at, updated_at DESC)` |
| `resume_asset` | 新增 `user_id`；`candidate_profile_id`/`session_id` 建 FK | `(user_id, deleted_at, archived_at)`；每用户默认简历唯一部分索引 `WHERE is_default AND deleted_at IS NULL` |
| `interview_session` | 新增 `user_id`；`conversation_session_id`、`resume_asset_id` FK | `(user_id, updated_at DESC)` |
| `interview_turn` | 新增 `user_id` 冗余列（写入时校验等于所属 `interview_session.user_id`），FK `session_id ON DELETE CASCADE` | `(user_id, session_id, turn_index)` |
| `match_report` | 新增 `user_id`；保留 `job_snapshot_json` | `(user_id, created_at DESC)` |
| `candidate_profile` | 新增 `user_id UNIQUE`（每账号一份主档案，历史多份按最新迁移） | `(user_id)` |
| `user_portrait` | 新增 `user_id`；作用域 `(user_id, candidate_profile_id, session_id)` | `(user_id, session_id)` |
| `rag_import_task` | 新增 `user_id` | `(user_id, created_at DESC)` |
| `user_profile` | `user_id` 类型改 `uuid` 并 FK `users(id)`，仍保持 UNIQUE（一个账号一行） | `UNIQUE(user_id)` |
| 其余已有 `user_id` 的 9 张表 | `user_id` 统一转 `uuid` + FK；去除 `'default-user'` 默认值 | 复合主键/索引首列均为 `user_id` |
| `user_llm_usage`（新增） | `(user_id uuid FK, usage_date date, llm_calls int, prompt_tokens bigint, completion_tokens bigint)` | `PRIMARY KEY (user_id, usage_date)` |

RLS 策略（对用户表逐表启用，以 `conversation_session` 为例）：

```sql
ALTER TABLE conversation_session ENABLE ROW LEVEL SECURITY;
ALTER TABLE conversation_session FORCE ROW LEVEL SECURITY;
CREATE POLICY conversation_session_owner ON conversation_session
  USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
  WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid);
```

- `job_posting` / `data/jobs.json` 公共岗位库仍是全局只读共享，不加 `user_id`。
- Alembic 迁移脚本放在 `agent-service/alembic/`（`env.py` 读取 `DATABASE_MIGRATION_URL`），首个 revision 直接创建完整 PG 类型（`JSONB` 替代 `TEXT` JSON、`TIMESTAMPTZ`、`BOOLEAN` 替代 0/1 整数）与外键，不再沿用 SQLite 的 `TEXT` 日期和 `INTEGER` 布尔。
- 启用 RLS 前确认后台线程（RAG 导入、异步上传处理）都显式传入 `user_id` 并走带 `user_id` 的 `session_scope`，不依赖请求 contextvar 隐式穿透线程。

## 5. 鉴权与会话设计

### 5.1 后端接口

新建 `app/api/routes/auth.py`，挂载在 `/api/auth`：

- `POST /api/auth/register`：用户名（3–32 位规范化小写）+ 密码（最少 8 字符，检查 bcrypt 72 字节上限）+ 可选昵称；开放注册。返回用户摘要并种下 Cookie。
- `POST /api/auth/login`：校验 bcrypt，签发 JWT（HS256，claims：`sub`=user UUID、`tv`=token_version、`exp`、`iat`），写 `HttpOnly; SameSite=Lax; Path=/` Cookie（生产 HTTPS 开 `Secure`）。
- `POST /api/auth/logout`：清 Cookie（对携带有效 JWT 的请求可同步 `token_version + 1`，或提供 `POST /api/auth/logout-all` 强制吊销所有设备）。默认普通 logout 清 Cookie 即可；`logout-all` 递增 `token_version`。
- `POST /api/auth/password`（改密）：校验旧密码，`token_version + 1` 并签发新 Cookie。
- `GET /api/auth/me`：返回 `{id, username, displayName, role}`。
- 鉴权依赖 `app/auth/deps.py`：
  - `get_current_user(request, db) -> CurrentUser`：优先读 `Authorization: Bearer`，其次读 HttpOnly Cookie；校验签名、过期、`tv == user.token_version` 与 `is_active`；失败抛 401（带统一错误结构）。
  - `require_admin`：保护 RAG 公共库写删、工具全局配置等管理操作。
  - CSRF 防护：对非 GET/HEAD/OPTIONS 且走 Cookie 鉴权的请求，校验 `Origin`/`Referer` 属于配置的允许来源（本地 Vite 开发源 + 生产同源）。由于流式接口也是 `fetch` 发起，可统一附带自定义头 `X-Requested-With: XMLHttpRequest` 作为简单 CSRF 防护条件。
- 全局限流：
  - `/api/auth/login`：按 IP + 用户名 `5/minute`（防爆破）。
  - `/api/auth/register`：按 IP `10/hour`。
  - 普通业务接口：slowapi `key_func` 改为优先取 JWT `sub`（未认证回退 IP）。

### 5.2 路由保护范围（避免漏口）

1. 在 `app/api/router.py` 顶层 `APIRouter(prefix="/api", dependencies=[Depends(get_current_user)])` 统一施加鉴权，`auth.router` 单独挂载不带该依赖（其中 `/me`、`/password` 内部自行声明依赖）。
2. `main.py` 的 `/agent/*` 13 个接口：受 `ENABLE_LEGACY_AGENT_ROUTES` 开关控制，默认开启但同样加 `Depends(get_current_user)`；公网演示建议关闭。
3. `/health` 健康检查保持公开，返回内容只含存活状态，不泄露模型配置细节（如需详情需 admin）。
4. 后台运行上下文：新建轻量 contextvar `current_account_id_var`（类似现有 `request_id_var`），由 `get_current_user` 设置，供 `llm.py` 统计配额和埋点读取；Store 层读写一律使用**显式参数 `user_id`**，不靠 contextvar 传库操作身份。

### 5.3 前端改造

- `frontend/src/lib/api.ts`：
  - 所有 `fetch` 统一封装（含现有上传、下载、NDJSON 流式请求）带 `credentials: 'include'` 与 `X-Requested-With: XMLHttpRequest`。
  - 收到 401（除 `/auth/login` 外）触发全局未登录回调，跳转登录页并保留当前路径 `redirect` 参数。
- 新增 `AuthContext` 与路由守卫：
  - 应用启动先调 `/api/auth/me` 恢复登录态，loading 期间显示占位骨架，避免闪现空数据。
  - 新增 `LoginPage`（登录 / 注册切换）与顶部/设置页用户菜单（显示用户名、退出登录）。
  - 不把 token 写进 `localStorage`；切换账号或退出后清空 `chatContext`、简历缓存、查询缓存等前端内存状态，防止同浏览器 A 退出后 B 看到 A 的缓存页面。

## 6. 逐资源隔离改造要点

### 6.1 会话（`chat_sessions.py` / `backend_store.py`）

- `BackendStore` 所有会话方法加必填 `user_id`：
  - `create_conversation(context, *, user_id, ...)`：写入 `user_id`，`context` 内不再存可被前端伪造来切换归属的 `profile_user_id`。
  - `get_conversation(session_id, *, user_id)`、`update_conversation(..., user_id=...)`、`archive_conversation`、`delete_conversation`、`list_conversations` 全部带 `WHERE user_id = :uid`。
  - `delete_all_conversations(*, user_id)`：只删该用户的会话，并在同一事务内级联清理该用户关联的 `interview_turn`（`session_id` 属于该会话）、孤儿 `tool_call_log` 等，不触碰其他用户。
  - 不存在或不属于当前用户时统一返回 404（不返回 403，避免泄露 ID 是否存在）。
- `chat_transaction` 并发改造：
  - 去掉全局 `self._write_lock` 与 `BEGIN IMMEDIATE`，改用单条原子条件更新：
    `UPDATE conversation_session SET chat_revision = chat_revision + 1, ... WHERE id = :sid AND user_id = :uid AND chat_revision = :rev`。
  - `rowcount != 1` 时区分：会话不存在/不属于该用户 → 404 语义；存在但 revision 不匹配 → 抛 `ConversationConflict`（409）。
  - `claim_confirmation` 在同一事务内 `SELECT ... FOR UPDATE` 锁定该行后核对 `pending_tool_confirmation.token`，防并发重放消费确认令牌。
- `backend_api.py` 的 `list_chat_sessions`（当前逐条循环再查一次 `get_conversation`，N+1 查询）顺手改为一次批量查询本用户会话列表，降低 PG 往返开销。

### 6.2 简历、画像、记忆

- 简历 `/resumes` 全部路由、`export`、`rewrite_review_item`、会话内 `continue-resume` 和 `bind_chat_session_resume`：
  - 读取或绑定 `asset_id` 时必须同时满足 `asset.user_id == current_user.id`（防止把别人的简历 ID 绑进自己会话再间接读取）。
  - `set_default` 在事务内先清除该用户其它默认标记再设置，配合部分唯一索引。
  - `delete_all_resumes` 只删 `user_id = current_user.id`。
- 记忆接口去 `sessionId` 越权：
  - 删除 `_memory_owner(sessionId)` 的归属推导作用，统一以 `current_user.id` 作为 `user_id`。
  - `sessionId` 若传入仅用于定位“这个会话相关的上下文”，先校验 `session.user_id == current_user.id`，不符返回 404。
- 画像与跨会话记忆：
  - `user_profile.user_id`、`memory_note.user_id`、`user_profile_event.user_id`、`pending_profile_update.user_id` 一律写 `str(current_user.id)`（UUID 字符串）。
  - `ContextFactory`（`app/services/context_factory.py`）与 `profile_service.py` 从当前会话所属账号取 `user_id`；`resolve_profile_user_id` 不再回退到姓名 hash（保留函数兼容显示字段或标记废弃），同名账号间记忆完全隔离。
  - `memory_history_boundary` 记录的是 `(user_id -> conversation_id, interview_id)` 水位线，天然按账号隔离，迁移为 `user_id uuid` 即可。

### 6.3 面试与工具配置

- `interviews.py` 所有 `/interviews/{session_id}*`（含流式 reply、early-exit、abandon）入口先通过 `get_interview(session_id, user_id=current_user.id)` 校验归属再执行；面试运行中写回状态（`interview_sync.py`、`update_chat_context`）也携带 `user_id` 条件。
- `runtime.py`：
  - `/tools/agent`、`/memory/config`：按 `(user_id, ...)` 隔离，去掉默认 `'default-user'`。
  - `/rag/collections` 开关：按用户隔离私有开关；公共 collection 的启用状态若涉及全局配置则只允许 admin 改，普通用户只能控制自己的检索开关（不修改共享 collection 元数据或内容）。

### 6.4 RAG 知识库访问权限

区分两类 collection：

1. **公共知识库**（如 `creference` 及内置岗位/面经库）：
   - 所有登录用户可读；`rag_collection_config` 仅记录用户个人是否启用检索该库。
   - 导入、删除、重建、`reset_collection` 仅 `role == 'admin'` 可调；非 admin 调 `DELETE /rag/collections/creference` 返回 403/404。
2. **用户私有知识库**（用户上传简历、个人资料导入 RAG）：
   - Chroma collection 内部命名强制带归属前缀：`u_<user_uuid_hex32>__<safe_name>`，对外 API 仍展示友好名称 `<safe_name>`；映射只在服务端生成，绝不直接拿用户传入字符串当物理 collection 名。
   - `list_collections` 对普通用户只返回：`公共库白名单` + 前缀等于 `u_<当前用户hex>__` 的私有库；`rag_import_task` 与 `rag_collection_config` 同步用友好名称 + `user_id` 关联。
   - `rag/imports.py` 的后台任务把 `user_id` 显式存进任务记录并一路传给 Store 与向量库命名逻辑，禁止后台任务读到别的用户刚设置的开关。
   - Chroma 持久化目录 `RAG_CHROMA_DIR` 通过 Docker volume 持久化（部署时挂载），并提供清空某用户全部私有 collection 的级联方法（注销账号/清除个人数据时调用）。

### 6.5 上传任务归属

- `upload_tasks.py` 每条任务记录增加 `owner_id`；创建任务时写入 `current_user.id`，`upload_status(upload_task_id, current_user)` 校验 `row["owner_id"] == current_user.id`，不符返回 404。
- 同时记录任务过期时间（如 1 小时 TTL），清理过期内存任务，避免内存无限增长。

## 7. 模型调用配额与限流

1. 配额计量点：`app/llm.py` 统一封装 LLM 调用前后逻辑（需覆盖普通调用与流式调用最终 usage 回收；若个别 provider 流式不返回 usage，则按 tiktoken/字符估算兜底并在文档说明）。
2. 预检与扣减（利用 PG 原子 upsert，无需分布式锁）：
   - 调用前：按 `current_account_id_var`（后台任务为显式 `user_id`）查当日 `user_llm_usage`，与 `user.daily_llm_call_quota`（空则用全局默认）比较，超额直接抛业务异常并映射为 HTTP 429 `{"detail": "今日模型调用额度已用完..."}`，前端正常弹出提示，**不再触发模型请求**。
   - 调用后：`INSERT INTO user_llm_usage ... ON CONFLICT (user_id, usage_date) DO UPDATE SET llm_calls = user_llm_usage.llm_calls + 1, prompt_tokens = ...` 原子累加实际 token。
   - `role == 'admin'` 或用户配额字段设为 `-1` 可豁免（用于评测/管理员压测）。
3. 评测与配额的关系：评测脚本以专用评测账号运行，将其 `daily_llm_call_quota` 设为 `-1`（或调高），避免 220 条真实模型评测触发默认 300 次/日上限；普通演示账号受默认配额保护，防止面试官或路人刷爆 DeepSeek API 余额。同时保留现有 IP 级 `20~30/minute` 限流作为速率兜底。

## 8. 日志脱敏与错误响应收敛

1. 日志脱敏过滤器（`logging_config.py` 注册到 root handler）：
   - 手机号：`1[3-9]\d{9}` → `138****1234` 形式。
   - 邮箱：保留首字符和域名 `z***@example.com`。
   - 身份证/长证件号：18 位数字 X 掩码。
   - JWT / Authorization / Cookie：`eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+` → `[REDACTED_JWT]`，以及 `Authorization: ...` 整段掩码。
   - JSON 字段 `"password": "..."`、`"password_hash": "..."` → `"password": "***"`。
   - 对上传简历正文、原始 `original_content` 日志（若有 debug 打印全文）只记长度与 `asset_id`/`request_id`，不记全文。
2. 异常响应去内部细节：
   - 移除 `main.py` 针对 `sqlite3.OperationalError` 暴露文件路径的 handler，改为 SQLAlchemy 异常处理：
     - `IntegrityError`（唯一约束冲突）→ 409（用户名已存在等友好文案）；
     - 序列化/死锁类 `OperationalError` → 409 或 503（可安全重试文案），日志记内部原因；
     - 未捕获异常 → 500 仅返回 `{"detail": "服务暂时不可用，请稍后重试", "requestId": ...}`，堆栈与 SQL 只进服务端日志。
   - `http_stream.py` 的 `error_event(str(exc))` 同样做白名单/脱敏处理：业务已知异常给可读文案，未知异常返回通用文案 + `requestId`，避免把 SQL、内部路径或提示词片段推给前端。

## 9. `BackendStore` SQLite → PostgreSQL 迁移策略

### 9.1 SQL 方言改造点（系统性清单）

- 占位符：`?` 全部改为 SQLAlchemy `text()` 的 `:name` 命名参数（用机械转换 + 全量测试核对，杜绝手工遗漏；`jsonb` 参数用 `CAST(:p AS jsonb)` 或绑定 `bindparam(..., type_=JSONB)`）。
- 返回值：`sqlite3.Row` 改为 SQLAlchemy `Mapping` / `row._mapping`；`row["col"]` 访问方式基本兼容，集中检查 `.keys()` 用法。
- 主键自增：`integer primary key autoincrement` → `GENERATED BY DEFAULT AS IDENTITY`；`cursor.lastrowid` → `INSERT ... RETURNING id`（PostgreSQL 下 `lastrowid` 不可用，**所有插入返回 ID 的地方必须改 `RETURNING`**）。
- 时间：`datetime('now')` / `current_timestamp` 字符串 → `TIMESTAMPTZ` 与 `now()`；读出层在 `_row_to_dict` 序列化处统一 `.isoformat()`，保持前端拿到的字符串格式不变。
- 布尔：`is_default`、`success`、`enabled` 等 0/1 整数 → Python `bool` / PG `BOOLEAN`；SQL 中 `= 1` 改 `= true`，或 Store 内部出入参边界做 bool↔原契约转换（推荐内部统一用 bool，返回 dict 维持前端原有类型契约）。
- UPSERT：`on conflict(...) do update` PG 原生支持（去掉 SQLite 特有写法差异）；`insert or ignore` → `ON CONFLICT DO NOTHING`。
- JSON：列类型 `JSONB`，`json.dumps`/`loads` 改由 SQLAlchemy `JSONB` TypeDecorator 自动编解码（消除手写 `json.loads(row["context_json"])` 漏判 None 的风险）。
- 事务嵌套：`with self._connect() as db` 在 sqlite3 里是“提交事务但连接保持打开”的语义，在 SQLAlchemy `Connection` context manager 中语义不同——统一封装 `_tx(user_id)` contextmanager 明确 `begin()` / `commit()` / `rollback()`，避免“看起来 with 了其实没提交”的经典迁移 bug。
- 启动 schema 初始化：删除 `__init__` 里的 `_init_schema()` 与 `_ensure_column` 自动建表（改由 `alembic upgrade head` 显式执行；本地开发可在启动脚本 `scripts/start_dev.sh` 中先跑迁移再起 uvicorn）。

### 9.2 存量 SQLite 数据迁移（可选，不自动执行）

- 新增 `scripts/migrate_sqlite_to_pg.py`：
  - 参数 `--sqlite <path>`、`--owner-username <已存在账号>`、`--apply`（默认 dry-run 只打印各表行数与目标用户）。
  - 把旧库中无法区分归属的业务数据（`default-user` 的会话、简历、面试、画像）全部归属到指定的单一主账号下；其它明确有 `profile_user_id` 的数据也默认归入指定账号（避免导入后凭空出现多个无人可登录的孤儿账号）。
  - 支持分别指定根目录 `jobagent-python.db` 或 `agent-service/jobagent-python.db`。
- 公网新部署默认空库起步，不迁移任何本地历史数据。

## 10. 测试与 CI 适配（78 个测试文件不能全红）

### 10.1 测试数据库策略

- `BackendStore.__init__(self, *, database_url: str | None = None, schema: str | None = None)` 支持注入连接串与 PG schema（通过 SQLAlchemy `connect_args={"options": f"-csearch_path={schema}"}` 或执行前 `SET search_path`）。
- 修改 `agent-service/tests/conftest.py`：
  - 新增 session 级 fixture 校验测试 PG 可用（默认连接 `localhost:15432/jobagent_test`，或复用 `jobagent` 容器内的独立 `jobagent_test` 库），并用 `alembic upgrade head` 建一次完整结构。
  - 每个测试用例创建独立 schema：`CREATE SCHEMA test_<uuid>` → 在该 schema 内 `alembic upgrade head`（或用 `search_path` 执行 metadata DDL）→ 测试结束后 `DROP SCHEMA ... CASCADE`。这样保留现有 `BackendStore()` 调用风格、天然支持 pytest 并发，且不用为每个用例重建整个库导致过慢。
  - 提供标准 fixture：`user_a` / `user_b`（通过接口注册或 Store 直建并生成 JWT/会话 Cookie），以及不带鉴权的 `anon_client`。
  - 原本 monkeypatch `JOBAGENT_AGENT_LOG_DIR` 隔离数据的测试，改为从 fixture 拿 `store` 与测试 schema；直接断言 `sqlite3.IntegrityError` 的用例改断言 `sqlalchemy.exc.IntegrityError`（API 层断言 409）。
- 新增 `docker/postgres` 测试库初始化（CI service 的 `POSTGRES_DB=jobagent_test`），本地一键测试命令：`scripts/test_pg.sh`（检查/拉起容器 → 等 healthcheck → `pytest`）。

### 10.2 必须新增的隔离与安全测试

1. **跨用户横向越权矩阵（参数化覆盖所有资源路由）**
   - A 创建会话/简历/面试/记忆项/私有 RAG 集合/上传任务后：
     - B 调 `GET /chat/sessions` 不含 A 的会话；B 按 A 的 ID `GET/PATCH/archive/restore/delete/bind/continue-resume` 全部 404 且 A 的数据不变。
     - B 调 `DELETE /chat/sessions`（删全部）、`DELETE /resumes` 后，A 的会话与简历完好。
     - B 调 `/interviews/{A_id}/reply`、`/interviews/{A_id}/reply/stream`、`early-exit` 均 404。
     - B 带 `?sessionId=<A的会话ID>` 调 `/memory/pending`、`/memory/events` 等，返回 404 或只见 B 的数据。
     - B 访问 `GET /resumes/upload-status/{A的taskId}` 返回 404。
2. **未登录与伪造 token**：无 Cookie/Header 访问 `/api/chat/sessions`、`/api/resumes`、`/agent/chat`（开启 legacy 时）→ 401；篡改 JWT 签名或 `tv` 与 DB 不符 → 401。
3. **RLS 兜底验证**：以 `jobagent_app` 角色连接，不设置 `app.user_id` 直接 `SELECT count(*) FROM conversation_session` → `0`；设置成 B 的 UUID 执行不带 `WHERE` 的 SQL → 只能查到 B 的行（验证即便漏写应用层过滤也不泄露）。
4. **RLS 写保护**：以 B 身份执行 `INSERT ... user_id = A的UUID` → 数据库报 `row-level security` 拒绝。
5. **并发与事务**：两个线程同时以相同 `chat_revision` 写同一会话，一个成功一个 `ConversationConflict`；A、B 两用户并发写各自会话互不阻塞（无全局锁）。
6. **同名不同账号记忆隔离**：A、B 上传同名“张三”简历，各自写 `memory_note` 与 `user_profile`，`ContextFactory` 读回的内容互不包含对方事实。
7. **配额与限流**：mock LLM 计数，普通用户配额设为 2 次，第 3 次返回 429 且 mock 调用次数仍为 2；admin / 配额 `-1` 用户不受默认限制。
8. **RAG 权限**：普通用户删除/重置公共 `creference` → 403/404；A 私有 collection 不出现在 B 的 `GET /rag/collections`，B 检索指定私有 collection 名也拿不到 A 的 chunk。
9. **日志脱敏**：用含手机号、邮箱、JWT、密码的字符串触发 logger，断言 handler 输出已掩码且不含原文。

### 10.3 评测体系与文档同步

- `agent-service/jobagent_eval/transport.py` 与 `scripts/run_holdout_eval.py`、`scripts/eval_multiturn_generation.py`：
  - 支持 `EVAL_AUTH_TOKEN` / 登录获取 Cookie 访问 `/api/*`；启动时确保专用评测用户存在，并在评测结束只清理**该评测用户自己**创建的会话（不再调用全局无差别清理逻辑）。
- `scripts/clear_memory_db.py`、`inspect_memory_state.py`：改为通过 `psycopg`/SQLAlchemy 连接 `DATABASE_URL` 执行 SQL（指定 `--user-id` 清理单用户或 admin 明确确认全清）。
- `scripts/clear_user_data.sh`、`smoke_test.sh`：适配 PG（`docker compose exec postgres psql ...` 或 `psql $DATABASE_URL`）与登录 Cookie。
- `.github/workflows/evaluation.yml`（及测试 workflow）：为 Python 测试 job 加 `services: postgres`（`pgvector/pgvector:pg16`，映射 5432，健康检查 `pg_isready`），跑 Alembic 迁移后执行 `pytest` 与 `ruff check`。
- 前端测试：补 `AuthContext`、登录守卫、`api.ts` 401 跳转与 credentials 的 Vitest 用例；调整现有因新增 `/auth/me` 请求而失败的测试 mock；跑通 `npm test`（或 `vitest run`）与 `npm run build`。
- 文档更新：
  - `README.md`：快速启动改为 `docker compose up -d postgres` + `alembic upgrade head` + 启动后端前端，新增默认账号/注册说明与环境变量表。
  - `docs/project-docs.md`：更新存储架构（PostgreSQL + RLS + Alembic）、认证流程与多用户隔离说明。
  - 新增 `docs/auth-and-data-isolation.md`（或合并到本方案最终实施记录）：架构图、角色权限表、RLS 策略说明、运行与排错说明见 `docs/multi-user-postgresql.md`。

## 11. 分阶段实施顺序与每阶段验收

> 每个阶段完成后跑该阶段测试并独立 commit，便于回滚和做对照记录。不在中途把半成品部署到公网。

1. **Phase 0 — 基础设施与 DB 连接层**
   - `docker-compose.yml`、初始化 SQL/脚本、`.env.example`、`requirements.txt`（加 `sqlalchemy`、`psycopg[binary]`、`alembic`、`PyJWT`、`bcrypt` 固定版本）。
   - 启动 Docker PG（端口 15432），确认 `pg_isready`、`vector` 扩展和两个 DB 角色可用。
   - `app/db.py` Engine 与 `session_scope` + contextvar；Alembic 初始化与首版完整 schema migration（含 `users`、全部 `user_id` 列、JSONB/时间/布尔类型转换、索引、FK）。
   - 验收：`alembic upgrade head` 与 `downgrade base` 在空库跑通；`psql` 以 `jobagent_app` 登录确认无建表权限。
2. **Phase 1 — `BackendStore` 迁移 PG（暂不强制开鉴权，先用内部测试 user_id 打通）**
   - Store SQL 全面参数化/方言改造、`RETURNING`、事务 contextmanager、`chat_transaction` 原子乐观锁替换全局锁。
   - `conftest.py` PG schema-per-test fixture，修复全部受影响的 78 个测试文件的 fixture 与异常类型断言。
   - `main.py` 异常处理改为 SQLAlchemy 异常体系。
   - 验收：后端 `pytest` 全绿、`ruff check` / `format --check` 通过；Docker PG 日志无异常锁冲突。
3. **Phase 2 — 注册登录与 JWT 鉴权闭环（后端 + 前端）**
   - `users` CRUD、bcrypt、`auth.py` 5 个接口、`get_current_user`、token_version 吊销、Origin/自定义头 CSRF 校验、登录限流。
   - `/api` 全局鉴权依赖、`/agent/*` 开关与鉴权。
   - 前端 `AuthContext`、登录/注册页、路由守卫、`api.ts` 401/credentials 统一处理、用户菜单与退出清理缓存。
   - 验收：未登录访问业务接口 401；注册→登录→刷新页面保持登录→退出后旧 token 失效全流程通过；前端 vitest 通过。
4. **Phase 3 — 业务行级隔离、RLS 兜底与 RAG/上传隔离**
   - Store 全方法强制显式 `user_id`（删除所有 `default-user` 默认值）；handlers 全部从 `current_user.id` 取值；消灭 `_memory_owner(sessionId)` 越权与简历姓名身份推导。
   - 开启并核对所有用户表的 RLS policy；RAG 公共/私有命名空间隔离；上传任务 `owner_id`；后台任务显式携带 `user_id`。
   - 验收：第 10.2 节越权矩阵、RLS、同名记忆隔离、RAG 权限测试全部通过；现有跨会话记忆功能测试（同账号跨会话共享仍正常）不回归。
5. **Phase 4 — 模型配额、用户级限流、日志脱敏与周边工具**
   - `user_llm_usage` 计量与预检、`llm.py` 接入、429 前端提示；slowapi 按用户 key。
   - 日志过滤器、流式/全局错误脱敏；迁移/清理/检查脚本与评测 transport 鉴权适配。
   - 验收：配额 429 与脱敏单测通过；`jobagent_eval` 能以评测账号跑通小样本 smoke。
6. **Phase 5 — 全量回归、CI、真实双账号 E2E 与文档收尾**
   - GitHub Actions 加 PG service；后端全量 pytest（连 Docker PG）、评测器测试、Ruff、前端测试与生产构建全绿。
   - 本地起真实后端/前端，用两个账号在浏览器或脚本做端到端交叉访问验证（会话、简历上传/生成、面试、记忆审核、RAG、设置开关），验证 220 条离线回归在鉴权模式下可正常执行。
   - 更新 `README.md` 与 `docs/multi-user-postgresql.md`；提交最终 commit。

## 12. 最终实施结果（与计划细节的差异说明）

实际代码已按本方案落地，以下为实现时确定的具体细节：

1. **Docker PostgreSQL**：`pgvector/pgvector:pg16` 容器 `jobagent-postgres` 映射宿主 `15432`（不触碰本机原生 5432 PG），命名卷持久化；`docker/postgres/init/01-init.sh` + `docker/postgres/app_grants.sql` 创建 `vector`、`citext` 扩展与 `jobagent_app`（`NOSUPERUSER NOBYPASSRLS`）角色和默认表/序列授权。
2. **账号与归属字段类型**：`users.id` 为 UUID；各业务表的 `user_id` 统一为 `TEXT NOT NULL`（兼容登录账号 UUID 字符串以及本地/测试画像子键），API 边界一律写入当前登录账号 `str(current_user.id)`。
3. **双保险隔离**：Store 所有用户相关方法默认读取显式 `user_id` 或请求上下文 `request_user_id_var` 过滤 SQL；事务内设置事务级 `SET LOCAL app.user_id`。RLS 策略同时识别 `app.bypass_rls`（仅供 Store 内部不带请求身份的画像子键嵌套读写使用，外层按 `WHERE user_id = ?` 约束）。未设置任何 GUC 直连 `jobagent_app` 查询受 RLS 表返回 0 行。
4. **身份统一**：已登录账号的画像与记忆统一以账号 UUID 为 `user_id`（`load_memory_snapshot` 仅在非 `default-user` 账号模式下启用此行为），简历姓名不再决定跨账号记忆归属；会话 context 中持久化 `account_user_id`，后台线程也能找回所属账号。线程池统一使用 `ContextThreadPoolExecutor` 复制 `contextvars`。
5. **认证**：`bcrypt`（cost 12）+ `PyJWT` HS256，HttpOnly Cookie 为主、`Authorization: Bearer` 同时支持；`users.token_version` 用于改密和 `logout-all` 吊销；开放注册，无邀请码逻辑。`SameSite=Lax` Cookie 配合 Cookie 来源 Origin 校验防 CSRF。
6. **配额**：默认每账号每日 1000 次模型调用、5,000,000 Token 上限（可在 `.env` 或 `users.daily_*_quota` 列覆盖，`-1` 或管理员角色豁免），超出返回 HTTP 429 且不发起 LLM 请求；`user_llm_usage` 按天记录实际用量。
7. **测试与自举**：`app/db_migrate.py` 提供幂等建库/授权/Alembic 迁移；`tests/conftest.py` 自动在 `jobagent_test` 库建表并用 `UNLOGGED` + 事务 `DELETE` 快速隔离每个用例，默认注入默认测试用户依赖覆盖，新隔离测试通过清除覆盖走真实 JWT。`eval_tests` 在 `jobagent_eval` 库运行，每次 trial 使用独立随机账号 UUID 并在结束清理该账号全部行。
8. **周边脚本**：`clear_memory_db.py`、`inspect_memory_state.py` 已改为 PG 版本；新增 `migrate_sqlite_to_pg.py` 可将历史 SQLite 数据显式导入到指定账号下（默认 dry-run）。
