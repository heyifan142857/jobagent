# 成员 A 开发文档：Agent 记忆、画像与上下文

本文面向负责“Agent 记忆系统”的成员。目标是把当前系统从“会话内上下文可用”继续升级为“跨会话长期记忆可维护、可审计、可被 Agent 主动使用”。

## 1. 当前已经实现的相关工作

项目当前已经完成了从 Spring Boot 中转架构到 Python/FastAPI 一体化后端的迁移。前端仍使用 React/Vite，后端主要由 `agent-service` 提供 `/api/*` 兼容接口和 `/agent/*` Agent 工作流接口。

与本任务最相关的已实现内容如下：

- FastAPI 已成为默认后端入口，核心文件是 `agent-service/app/main.py` 和 `agent-service/app/backend_api.py`。
- SQLite 持久化层位于 `agent-service/app/backend_store.py`，已经支持候选人、简历资产、面试会话、匹配报告、对话 session、用户画像和 artifact 的基础存储。
- Agent 核心位于 `agent-service/app/agent/core.py`，已经包含计划、决策、工具调用、继续判断、异常修复和最终回复逻辑。
- Agent 上下文位于 `agent-service/app/agent/context.py`，已经从简单 history 扩展为结构化上下文，包含对话消息、工具调用、观察、artifact、active artifact、画像、摘要等内容。
- 上下文聚合器位于 `agent-service/app/agent/context_composer.py`，已经支持按 plan / decision / response / continue / repair 阶段组合不同窗口的上下文。
- Chat 请求已经弱化前端上下文管理，前端主要发送 `message` 和 `sessionId`，后端根据 session 恢复 AgentContext。
- 已经实现基础画像工具，如读取画像和更新画像，但当前画像能力仍偏“会话辅助状态”，还没有形成严格的用户级长期画像体系。
- 已经实现 `list_artifacts` 和 `read_artifact`，上传简历会作为当前会话 artifact 保存，Agent 可以按需读取文件内容。
- Agent 执行过程已经有 trace 和 execution log，可展示 plan、think、tool_call、observation、repair、task_end 等阶段。

## 2. 当前主要问题

当前记忆系统还不够完整，主要问题是：

- 用户画像不应该按会话孤立保存，而应该是用户级长期画像。
- 画像更新目前更接近“追加信息”，缺少更新、覆盖、删除、合并、冲突处理能力。
- Agent 修改画像缺少可审计记录，后续难以判断某个画像字段从何而来。
- 画像字段缺少来源、置信度、更新时间、证据 artifact 等元信息。
- 上下文聚合器虽然已经按阶段裁剪，但还需要更明确地区分短期会话、长期画像、历史工具结果和文件资产。
- Trace 中对画像读取、画像更新建议、画像写入结果的展示还不够明确。

## 3. 开发目标

成员 A 的目标是建设“长期记忆与画像系统”：

- 让 Agent 在任意新会话中都能读取用户长期画像。
- 让 Agent 能根据简历、面试表现、岗位匹配结果和用户明确反馈维护画像。
- 让画像更新可追踪、可解释、可回滚或至少可审计。
- 让上下文聚合器能够稳定地把长期画像注入到 Agent 计划和决策阶段。
- 让前端或 trace 能看到 Agent 何时读取画像、何时建议更新画像、实际写入了什么。

## 4. 阶段任务建议

### 阶段一：用户级长期画像模型

先把画像从“会话状态”提升为“用户长期记忆”。

建议设计：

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
  "skills": [
    {
      "name": "Java",
      "level": "熟悉",
      "confidence": 0.8,
      "evidence": ["artifact:resume-1"],
      "updatedAt": "2026-04-28T00:00:00Z"
    }
  ],
  "strengths": [],
  "weaknesses": [],
  "interviewWeakPoints": [],
  "resumeIssues": [],
  "memorySummary": ""
}
```

实现建议：

- 在 `backend_store.py` 中明确用户级画像表或画像 JSON 存储结构。
- 即使当前系统只有单用户，也保留 `user_id` 或等价字段，避免后续重构。
- 区分 `conversation_id/session_id` 和 `user_id`。
- 为画像字段增加 `source`、`evidence`、`confidence`、`updated_at`。

### 阶段二：画像读写工具升级

建议把现有画像工具升级为更清晰的三步工具：

- `read_user_profile`：读取完整或摘要画像。
- `propose_profile_update`：让 Agent 提出画像更新计划，但不立即写库。
- `commit_profile_update`：提交经过校验的画像更新。

画像更新不建议只做 append，至少支持：

- `add`：新增技能、目标、弱点。
- `update`：更新旧字段，例如技能熟练度从“了解”变为“熟悉”。
- `remove`：删除明显过期或错误的信息。
- `merge`：合并重复技能或目标岗位。
- `confirm`：用户明确确认某个字段。

建议更新格式：

```json
{
  "operation": "update",
  "path": "skills.Java.level",
  "oldValue": "了解",
  "newValue": "熟悉",
  "reason": "用户上传的新简历包含两个 Java 后端项目",
  "evidence": ["artifact:resume-3"],
  "confidence": 0.85
}
```

### 阶段三：画像更新审计

新增画像事件记录，避免长期画像被 Agent 静默污染。

建议记录：

- event id
- user id
- session id
- tool call id
- operation
- path
- old value
- new value
- reason
- evidence
- created at

这个事件日志后续也可以进入 Agent 上下文，让 Agent 回答“为什么你认为我适合后端岗位”时有依据。

### 阶段四：上下文聚合器优化

在 `context_composer.py` 中明确不同阶段使用哪些记忆：

- plan：用户长期画像摘要、当前会话目标、活跃 artifact 列表。
- decision：最近对话、可用工具、近期工具结果、必要画像字段。
- response：最近对话、最终工具结果、可解释画像信息。
- repair：失败工具、错误信息、相关上下文。
- continue：计划、已完成步骤、最近观察。

注意不要把完整画像和全部历史工具结果无脑塞进 prompt。长期画像应该可摘要，也应该可以通过工具读取详情。

### 阶段五：Trace 和前端展示

建议增加或规范这些 trace stage：

- `profile_read`
- `profile_update_proposed`
- `profile_update_committed`
- `profile_update_skipped`

前端不一定第一阶段就做复杂 UI，但 trace 中至少应该能看到 Agent 使用了哪些长期记忆，以及是否更新了画像。

## 5. 建议重点文件

- `agent-service/app/backend_store.py`
- `agent-service/app/backend_api.py`
- `agent-service/app/agent/context.py`
- `agent-service/app/agent/context_composer.py`
- `agent-service/app/agent/core.py`
- `agent-service/app/agent/prompts.py`
- `agent-service/app/agent/tools/__init__.py`
- `agent-service/tests/`

## 6. 和成员 B 的配合方式

成员 B 会负责外部工具、JD 检索、面经检索和工作流改造。两边需要提前约定这些接口：

### 6.1 用户画像读取接口

B 的岗位匹配、简历优化、面试工具需要读取：

- 当前目标岗位
- 技能列表
- 项目经历摘要
- 面试薄弱点
- 简历常见问题

A 需要提供稳定的画像读取结构，B 不应该直接读取数据库内部字段。

### 6.2 工具结果如何反哺画像

B 的工具会产生重要结果，例如：

- 岗位匹配暴露技能缺口。
- 简历优化发现表达问题。
- 面试评分发现薄弱点。
- JD 检索发现目标岗位高频要求。

B 不应该直接随意改画像。建议 B 的工具返回中包含 `profileUpdateHints` 或类似字段，由 A 的画像工具统一决定是否写入。

### 6.3 Artifact 引用方式

两边统一使用 `artifact_id` 或 artifact metadata，不要在工具之间反复传完整简历文本。

### 6.4 Trace 事件格式

建议 A 和 B 共同维护统一 trace 结构，避免前端难以展示。

统一字段建议：

```json
{
  "stage": "tool_call",
  "data": {
    "tool": "search_interview_experiences",
    "arguments": {},
    "success": true,
    "summary": ""
  }
}
```

## 7. 验收标准

可以用以下场景验收：

1. 用户上传一份简历，Agent 提取技能并写入长期画像。
2. 新建会话后，用户问“我适合什么岗位”，Agent 能读取上次画像回答。
3. 用户说“我现在主要想转 Java 后端，不考虑前端”，画像中的目标岗位能更新而不是简单追加。
4. 面试结束后，Agent 能把薄弱点写入画像，并记录证据。
5. Trace 中能看到画像读取和画像更新过程。
6. 测试覆盖画像读取、更新、冲突处理、跨会话恢复。
