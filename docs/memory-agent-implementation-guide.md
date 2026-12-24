# JobAgent 记忆与画像系统实现说明

本文档说明当前项目中已实现的“长期记忆、用户画像与上下文注入”能力，包含实现内容、数据表结构、接口说明，以及本地启动与部署方式。

## 1. 功能概览

本次实现的核心目标是让 Agent 不再只依赖单次会话上下文，而是能够：

- 读取并维护用户长期画像
- 在新会话中恢复历史画像与偏好
- 根据简历、对话、面试与岗位匹配结果更新画像
- 记录每一次画像写入的审计事件
- 将长期画像注入到 Agent 的规划、决策与回复上下文中

当前实现主要集中在 `agent-service`，前端无需感知底层存储结构即可正常使用。

## 2. 已实现内容

### 2.1 长期用户画像存储

后端新增了用户级长期画像存储，不再只依赖会话级 portrait。

支持的数据包括：

- 基础信息：姓名、学历、经验水平
- 职业目标：目标岗位、意向城市、意向行业
- 技能列表
- 优势与短板
- 面试薄弱点
- 简历问题
- 记忆摘要
- 来源映射与更新时间

### 2.2 画像读写工具

Agent 工具层新增了以下长期记忆能力：

- `read_user_profile`：读取长期画像
- `propose_profile_update`：提出画像更新建议，不直接落库
- `commit_profile_update`：提交画像更新并写入审计记录

同时保留了原有的会话级画像能力：

- `read_portrait`
- `update_portrait`

### 2.3 上下文注入

当前 Agent 上下文会把长期画像注入到：

- `AgentContext.context_summary()`
- `ContextComposer` 的 prompt 组合块
- `chat` 工作流的会话恢复逻辑

这样可以让 Agent 在计划、决策和回答时更容易利用长期画像。

### 2.4 审计记录

每次画像提交都会记录审计事件，便于追踪：

- 谁在什么会话里发起了更新
- 更新了哪个字段
- 更新前后的值是什么
- 为什么更新
- 基于哪些证据
- 置信度如何

### 2.5 测试覆盖

新增测试已覆盖：

- 长期画像读取与提交
- 画像审计事件写入
- `AgentContext` 中长期画像摘要展示
- 聊天上下文加载长期画像
- 跨会话恢复同一画像

## 3. 数据表说明

当前长期记忆相关的数据表主要在 `agent-service/app/backend_store.py` 中初始化。

### 3.1 `user_profile`

用户长期画像主表。

字段说明：

| 字段名 | 类型 | 说明 |
| --- | --- | --- |
| `id` | integer | 主键 |
| `user_id` | text | 用户唯一标识，当前默认 `default-user` |
| `profile_json` | text | 画像 JSON 内容 |
| `created_at` | text | 创建时间 |
| `updated_at` | text | 更新时间 |

画像 JSON 示例结构：

```json
{
  "userId": "default-user",
  "basicInfo": {
    "name": "同学",
    "education": [],
    "experienceLevel": ""
  },
  "careerGoals": {
    "targetRoles": [],
    "preferredCities": [],
    "preferredIndustries": []
  },
  "skills": [],
  "strengths": [],
  "weaknesses": [],
  "interviewWeakPoints": [],
  "resumeIssues": [],
  "memorySummary": "",
  "sourceMap": {},
  "updatedAt": null
}
```

### 3.2 `user_profile_event`

用户长期画像审计表。

字段说明：

| 字段名 | 类型 | 说明 |
| --- | --- | --- |
| `id` | integer | 主键 |
| `event_id` | text | 审计事件唯一标识 |
| `user_id` | text | 用户唯一标识 |
| `session_id` | integer | 触发更新的会话 ID |
| `tool_call_id` | text | 触发更新的工具调用 ID |
| `operation` | text | 操作类型，如 add/update/remove/merge/confirm |
| `path` | text | 更新路径，如 `careerGoals.targetRoles` |
| `old_value_json` | text | 更新前值 |
| `new_value_json` | text | 更新后值 |
| `reason` | text | 更新原因 |
| `evidence_json` | text | 证据列表 |
| `confidence` | real | 置信度 |
| `created_at` | text | 创建时间 |

### 3.3 `user_portrait`

会话级画像兼容表。

字段说明：

| 字段名 | 类型 | 说明 |
| --- | --- | --- |
| `id` | integer | 主键 |
| `candidate_profile_id` | integer | 候选人 ID |
| `session_id` | integer | 会话 ID |
| `summary` | text | 画像摘要 |
| `skills_json` | text | 技能列表 |
| `strengths_json` | text | 优势列表 |
| `weak_points_json` | text | 薄弱点列表 |
| `target_roles_json` | text | 目标岗位列表 |
| `updated_at` | text | 更新时间 |

### 3.4 现有会话与业务数据表

系统还保留以下表：

- `conversation_session`
- `resume_asset`
- `match_report`
- `interview_session`
- `interview_turn`
- `candidate_profile`

其中：

- `conversation_session` 存储对话上下文
- `resume_asset` 存储上传的简历或其他文件资产
- `match_report` 存储岗位匹配结果
- `interview_session` 与 `interview_turn` 存储面试流程与轮次
- `candidate_profile` 存储历史候选人快照

## 4. 接口说明

### 4.1 Agent 工具接口

以下接口由 Agent 工具注册后可在工作流中调用。

#### `read_user_profile`

读取长期画像。

请求参数：

```json
{
  "user_id": "default-user"
}
```

返回示例：

```json
{
  "userId": "default-user",
  "basicInfo": { "name": "同学", "education": [], "experienceLevel": "" },
  "careerGoals": { "targetRoles": [], "preferredCities": [], "preferredIndustries": [] },
  "skills": [],
  "strengths": [],
  "weaknesses": [],
  "interviewWeakPoints": [],
  "resumeIssues": [],
  "memorySummary": "",
  "sourceMap": {},
  "updatedAt": "2026-01-01T00:00:00Z"
}
```

#### `propose_profile_update`

提出画像更新建议，不直接写库。

请求参数：

```json
{
  "user_id": "default-user",
  "session_id": 12,
  "tool_call_id": "tool-123",
  "operation": "update",
  "path": "careerGoals.targetRoles",
  "old_value": [],
  "new_value": ["Java后端工程师"],
  "reason": "用户明确表达求职方向",
  "evidence": ["artifact:resume-1"],
  "confidence": 0.9
}
```

返回示例：

```json
{
  "eventId": "profile_evt_xxx",
  "userId": "default-user",
  "sessionId": 12,
  "toolCallId": "tool-123",
  "operation": "update",
  "path": "careerGoals.targetRoles",
  "oldValue": [],
  "newValue": ["Java后端工程师"],
  "reason": "用户明确表达求职方向",
  "evidence": ["artifact:resume-1"],
  "confidence": 0.9
}
```

#### `commit_profile_update`

提交画像更新并落库，同时写入审计事件。

请求参数与 `propose_profile_update` 一致。

返回示例：

```json
{
  "profile": {
    "userId": "default-user",
    "careerGoals": {
      "targetRoles": ["Java后端工程师"]
    }
  },
  "event": {
    "eventId": "profile_evt_xxx",
    "operation": "update"
  }
}
```

#### `read_memory_bundle`

统一读取当前会话相关记忆快照，返回：

- `conversation`
- `userProfile`
- `latestResumeAsset`
- `portrait`
- `candidate`
- `candidateId`
- `userId`

适合在会话恢复、岗位匹配、简历优化、面试准备时直接读取。

请求示例：

```json
{
  "session_id": 85,
  "candidate_id": 1,
  "user_id": "default-user"
}
```

### 4.3 画像 trace 接口

#### `profile_memory_trace`

这是内部统一 trace 构造方法，用于生成画像相关 trace 事件，当前用于：

- `profile_read`
- `profile_update_proposed`
- `profile_update_committed`

返回结构示例：

```json
{
  "step": "profile_update_committed",
  "status": "completed",
  "summary": "简历上传已同步更新长期画像并记录审计事件",
  "toolCalls": [],
  "warnings": [],
  "payload": {
    "sessionId": 85,
    "candidateId": 1
  }
}
```

### 4.2 会话接口

聊天工作流会自动恢复长期画像。

#### `POST /agent/chat`

请求字段：

- `message`
- `history`
- `candidate`
- `resumeText`
- `targetJobId`
- `sessionId`

行为：

- 如果 `sessionId` 存在，则恢复已有会话上下文
- 自动读取长期用户画像
- 自动注入到 Agent 上下文

#### `POST /agent/chat/stream`

流式返回聊天过程中的 trace 与最终结果。

### 4.3 其他现有业务接口

当前项目还保留如下核心接口：

- `POST /agent/match`
- `POST /agent/match/stream`
- `POST /agent/resume`
- `POST /agent/interview`
- `POST /agent/workflow`
- `POST /agent/workflow/stream`

这些接口会共享同一套上下文与长期画像基础设施。

## 5. 代码落点

本次实现主要分布在以下文件：

- `agent-service/app/backend_store.py`
- `agent-service/app/agent/context.py`
- `agent-service/app/agent/context_composer.py`
- `agent-service/app/agent/tools/__init__.py`
- `agent-service/app/workflows/chat.py`
- `agent-service/tests/test_memory_profile.py`

## 6. 如何启动与部署

### 6.1 本地开发环境

推荐使用 Python 3.11。

创建虚拟环境并安装依赖：

```bash
py -3.11 -m venv .venv311
cd agent-service
.\.venv311\Scripts\python -m pip install --upgrade pip setuptools wheel
.\.venv311\Scripts\python -m pip install -r requirements.txt
```

### 6.2 启动后端服务
查询数据库脚本
cd G:\jobagent-master1\jobagent-master
.\agent-service\.venv311\Scripts\python scripts\inspect_memory_state.py
清理数据库
cd G:\jobagent-master1\jobagent-master
.\agent-service\.venv311\Scripts\python scripts\clear_memory_db.py --yes
在 `agent-service` 目录下启动 FastAPI：
.\.venv311\Scripts\python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```bash

```

启动后：

- 后端接口默认监听 `http://localhost:8000`
- OpenAPI 文档通常可在 `/docs` 查看

### 6.3 启动前端

进入前端目录：

```bash
cd frontend
npm install
npm run dev
```

前端默认会连接后端的 API 地址，具体以项目配置为准。

### 6.4 数据与日志

运行后会生成或使用以下内容：

- SQLite 数据库文件：`agent-service/logs/..../jobagent-python.db` 附近路径
- 运行日志目录：由 `JOBAGENT_AGENT_LOG_DIR` 配置控制
- 上传文件、会话内容与画像数据都会落到本地持久化层

### 6.5 环境变量

常用环境变量如下：

- `LLM_BASE_URL`
- `LLM_API_KEY`
- `LLM_MODEL`
- `JOBAGENT_DATA_DIR`
- `JOBAGENT_AGENT_LOG_DIR`
- `JOBAGENT_LOG_LEVEL`
- `AGENT_MAX_PLAN_STEPS`
- `AGENT_MAX_ITERATIONS`
- `AGENT_CONTEXT_*`

如果未配置 LLM，系统会自动走降级逻辑，仍可完成部分功能与测试。

## 7. 验证方式

可以使用以下方式验证记忆系统是否正常：

1. 上传简历并发起对话
2. 让 Agent 读取或更新长期画像
3. 新开一个会话，询问“我适合什么岗位”
4. 检查 trace 中是否出现画像读取、建议更新、提交更新等流程
5. 查看 `user_profile_event` 中是否有审计记录

## 8. 测试结果

当前已验证通过：

- `tests/test_memory_profile.py`
- `tests/test_agent_service.py`
- `tests/test_agent_core_plan.py`

在 Python 3.11 虚拟环境中执行结果为：

- `22 passed`

## 9. 后续可扩展方向

后续可以继续增强的方向包括：

- 引入更细粒度的 profile 字段版本管理
- 支持 profile rollback
- 在 trace 中展示 profile_read / profile_update_proposed / profile_update_committed 事件
- 在前端增加画像查看与审计展示面板
- 将 `user_id` 从默认单用户升级为真实登录用户体系
