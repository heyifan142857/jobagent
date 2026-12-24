# 记忆管理与用户画像

从聊天页选择一个会话，再打开 **记忆管理**（`/memory`）。先核对页头的姓名和会话编号。多个会话可以共用同一份长期画像。没有选中会话时，页面管理默认画像。

## 页面使用

| 需要做什么 | 操作和结果 |
| --- | --- |
| 修改长期求职目标、教育经历、技能等 | 在「用户画像」中编辑并点「保存全部」。列表支持换行或英文逗号分隔。整批保存成功才会生效。 |
| 只想本轮试试另一个岗位 | 在聊天中说明本次任务的目标。会话目标可以覆盖长期目标；符合质量规则的稳定事实会在开启自动写入时直接保存。 |
| 记住一条近期安排 | 在「独立记忆」填写内容，可选本地到期时间。留空表示长期保留。每条最多 300 个字符，可编辑或单独忘记。 |
| 查看自动写入记录 | 在「更新历史」查看来源、旧值和新值；如需修正，回到「用户画像」直接编辑保存。 |
| 管理面试反馈 | 面试复盘在开启沉淀时会自动更新薄弱点与摘要；可在「用户画像」查看、编辑或调整薄弱点状态。 |
| 只清除摘要 | 在「用户画像」点击「清除摘要」。原始记录和画像更新历史仍保留。 |
| 重置整份画像 | 点击「一键清空记忆」，核对确认框中的画像后确认。操作不可撤销。 |

### 长期画像什么时候自动更新？

`profile_write`（聊天侧栏的「自动写入」开关）开启时，系统直接写入长期画像，不再先进入待确认队列：

- 简历上传：自动同步有变化的姓名、教育经历、目标岗位、技能与摘要。目标岗位保留已有项并把本次岗位放在前面，技能取并集。响应中 `appliedProfileUpdates` 记录本次实际写入项，`pendingUpdates` 恒为空数组。
- 对话画像建议：工具 `propose_profile_update` 先经过置信度（≥0.6）、非空、任务指令过滤与路径白名单检查，再在同一事务中判断“值是否变化”和“证据是否已写入”，无变化不重复写；写入时记录 `user_profile_event` 审计历史。会话级 `profile_write_enabled=false` 会覆盖全局开启，本次只保留在当前会话。
- 面试复盘：在开关开启且证据未写过时，自动更新薄弱点与摘要；同一面试会话重复同步不会重复产生事件。
- 关闭 `profile_write` 时，以上路径都不会写长期画像。预览接口只提取内容。

版本升级前已经生成的 `pending_profile_update` 不会自动丢弃：记忆页只在存在这类历史项时显示一张迁移卡，可点「一键全部写入」（`POST /memory/pending/accept-all`）或逐条处理。

上传另一人的简历可能切换画像归属。系统按识别出的姓名生成 `person:<URL 编码姓名>`，无法区分时使用 `default-user`。同名、别名和识别错误都可能影响归属。手动修改姓名字段不会重命名画像主键。这个机制用于本地资料分组，不能用作账号鉴权。

### 清空和遗忘的范围

- 忘记一条独立记忆后，后续请求不再从独立记忆读取它。过期记录在读取时被过滤，后续修改该画像的独立记忆时清理过期行。聊天原文中出现过的同一信息仍可能被引用。
- 清空会删除当前画像的长期字段、独立记忆、所有状态的建议及画像更新事件，移除关联会话的画像缓存，并记录当时的会话和面试 ID 边界。清空前创建的会话和面试不再进入该画像的跨会话检索，即使后来重新打开或改名。新建记录仍可检索。
- 简历文件、聊天记录、面试原文、运行日志、偏好设置及其他画像保留。重新打开旧会话时，本会话的原文和简历仍可用于回答。想从空白对话开始，请另开会话。
- 「更新历史」记录画像字段的写入。独立记忆的编辑、到期和忘记不会在这里生成画像事件。

## 三类开关

| 范围 | 字段 | 作用 |
| --- | --- | --- |
| 默认配置 | `shared_memory`、`profile_write` | 通过 `GET /api/memory/config` 读取，`PATCH /api/memory/config` 修改，响应示例为 `{"config":{"shared_memory":true,"profile_write":true}}`。 |
| 会话 | `memorySharingEnabled`、`profileWriteEnabled` | 通过 `PATCH /api/chat/sessions/{session_id}` 设置。前者影响读取与跨会话共享，后者控制是否自动写入长期画像（会话关闭优先于全局开启）。已有会话可保留自己的设置。 |
| 聊天请求 | `crossSessionRetrievalEnabled` | 设为 false 时跳过历史检索和独立记忆加载。未传时沿用会话偏好。长期画像的读取还受共享开关控制。 |

服务端 `AGENT_CONTEXT_CROSS_SESSION_ENABLED` 控制历史检索。关闭共享不会清除数据，也不会移除本会话上传的文件。手动管理画像与助手自动写入共享同一套事务与审计事件，区别只在来源标记。

## HTTP 接口

下表路径相对于 `/api/memory`。除默认配置外，管理已有会话时每次都传查询参数 `?sessionId=42`，使用聊天会话编号。面试编号只用于证据筛选。省略会话编号会访问默认画像。先读 `profile.userId`，再将原值作为批量编辑、独立记忆及清空请求的 `expectedUserId`。不要根据页面上的姓名拼接 ID。

| 方法与路径 | 请求或响应 |
| --- | --- |
| GET `/profile` | 返回 `profile`、`notes` 和默认 `config`。 |
| PATCH `/profile` | 页面使用批量 `changes`，返回 `profile` 和 `events`。兼容单字段 `path/operation/value`，返回 `profile` 和 `event`。 |
| GET `/pending` | 仅返回升级前遗留或手动测试构造的待处理 `items`；新自动写入流程不再新增。可用 `sourceType`、`evidence` 筛选。 |
| POST `/pending/accept-all` | 在当前画像范围内批量接受历史遗留建议，返回 `{acceptedCount, conflictIds}`。 |
| GET `/pending/{update_id}` | 返回单条 `item`，可查询已处理状态。 |
| POST `/pending/{update_id}/accept` 或 `/pending/{update_id}/reject` | 在当前画像范围内确认或拒绝，返回 `item`。 |
| GET `/events` | 返回画像更新历史 `items`，默认 `limit=50`。 |
| POST `/notes` | 创建、编辑或忘记独立记忆，返回当前有效的 `notes`。 |
| POST `/clear` | 需要 `expectedUserId` 和布尔值 `confirm: true`，成功返回 `{"cleared":true}`。 |

### 批量保存示例

假设读到的画像 ID 为 `person:Lin`，原技能只有 Java，原意向城市为空。向 `PATCH /api/memory/profile?sessionId=42` 发送：

```json
{
  "expectedUserId": "person:Lin",
  "changes": [
    {"path": "skills", "expectedValue": ["Java"], "value": ["Java", "SQL"]},
    {"path": "careerGoals.preferredCities", "expectedValue": [], "value": ["上海"]}
  ]
}
```

`expectedValue` 取自编辑前读取的原始字段，保留数组和对象类型。字段缺失、格式不匹配或重复时返回 400。画像归属变化、原值过时或重复确认会返回 409。整批冲突时页面保留草稿，刷新前先保留想继续使用的内容。会话不存在或建议不属于当前画像时可能返回 404，不能自动重试到默认画像。

### 独立记忆示例

向 `POST /api/memory/notes?sessionId=42` 发送以下请求创建一条记忆。编辑时附上返回的 `id`。到期时间为 Unix 时间戳，单位为秒，必须晚于当前时间。

```json
{"expectedUserId":"person:Lin","content":"练习面试时先让我回答，再给提示。","expiresAt":null}
```

忘记单条记忆时只需传 `expectedUserId`、该条 `id` 和 `forget: true`。这不会清空其他条目。

## 持久化和排查

SQLite 文件在配置的日志目录的父目录下，文件名为 `jobagent-python.db`。默认是 `agent-service/jobagent-python.db`。指定 `JOBAGENT_AGENT_LOG_DIR` 会同时影响数据库位置。若启动后资料意外为空，先核对日志目录、会话编号和画像 ID。

| 存储位置 | 内容 |
| --- | --- |
| `conversation_session.context_json`、`user_portrait` | 当前会话状态及用于展示的会话画像 |
| `user_profile` | 已确认的长期画像，按 `user_id` 读取 |
| `pending_profile_update`、`user_profile_event` | 历史遗留建议状态及字段写入历史 |
| `memory_note` | 可独立编辑和过期的记忆 |
| `memory_history_boundary` | 每份画像清空时的会话和面试编号边界 |
| `user_memory_config` | 共享与写入配置 |

代码入口、测试命令及扩展约定见[记忆模块开发指南](development-guide-member-a-memory-agent.md)。启动步骤见[项目 README](../README.md)。
