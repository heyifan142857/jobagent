# 成员 B 开发文档：外部工具、检索与工作流改造

本文面向负责“工具系统和业务工作流”的成员。目标是增强 Agent 与外部世界交互的能力，让岗位匹配、简历优化和模拟面试不再只依赖固定本地流程，而是能根据 JD、面经、历史工具结果和用户画像动态执行。

**硬性约定**（`JobRef`、`canonicalJobId`、`JobSnapshot`、`profileUpdateHints`、持久化字段）见 [conventions-external-jobs-profile-hints.md](./conventions-external-jobs-profile-hints.md)；实现时须与该文档及 `app/job_identity.py` 保持一致。

## 1. 当前已经实现的相关工作

项目当前已经迁移为 React 前端 + Python/FastAPI 一体化后端。FastAPI 同时提供面向前端的 `/api/*` 接口和面向 Agent 的 `/agent/*` 接口。

与本任务最相关的已实现内容如下：

- 岗位、简历、面试、全流程和对话工作流位于 `agent-service/app/workflows/`。
- 工具注册由 `agent-service/app/agent/registry.py` 管理，编排器按任务阶段和启用配置选择可用工具。
- 工具适配器位于 `agent-service/app/agent/tools/`，当前已经把岗位匹配、简历生成、面试启动等 workflow 包装为 Agent 可调用工具。
- 本地岗位数据由 `agent-service/app/data_store.py` 读取，数据文件位于 `data/jobs.json`。
- 面试模板位于 `data/interview_templates.json`。
- Chat 流程已经支持流式 trace，工具调用结果会进入 AgentContext。
- 工具返回值已经改为保存原始结果，而不是只保存“已完成”这类摘要。
- 文件 artifact 已经实现，上传简历后可以通过 `list_artifacts` 和 `read_artifact` 被 Agent 读取。
- Agent 已经有 LLM 优先的计划、决策、继续判断和错误修复逻辑。

## 2. 当前实现

- [外部岗位检索](external-jobs-api.md)、JD 获取、面经与面试题检索已有工具实现。真实数据源、模拟数据和本地岗位需分开核对。
- [岗位引用与快照](conventions-external-jobs-profile-hints.md) 已接入匹配结果。`match_report.job_snapshot_json` 保存快照，`tool_call_log` 保存工具调用记录。
- [对话编排](multi-agent-architecture.md) 支持研究、匹配、简历和面试阶段。开启 `profile_write` 时，通过质量门与去重的画像线索会直接自动写入长期画像并记录审计；关闭时只保留在当前会话。

## 3. 如何使用下方设计材料

第 4 节保留早期分阶段设计和示例，供扩展工具时参考。其中的“新增”“建议”和字段草案描述当时的设计目标。实际接口以 `app/api/routes/`、工具目录 `app/agent/tools/catalog.py` 和 `app/models.py` 为准。

## 4. 阶段任务建议

### 阶段一：外部检索工具

优先实现两个最能体现项目要求的工具：

#### 0. 先明确岗位标识策略

在接入网络岗位检索前，需要先弱化对本地 `job_id` 的依赖。

当前 `data/jobs.json` 中的岗位 ID 只应视为本地 provider 的内部 ID，例如：

```json
{
  "provider": "local",
  "providerJobId": "job-001"
}
```

未来网络检索岗位应使用更通用的标识结构：

```json
{
  "canonicalJobId": "hash(provider + url + title + company)",
  "provider": "external-provider-name",
  "providerJobId": "原始数据源岗位 ID",
  "url": "https://example.com/jobs/123",
  "title": "Java 后端开发工程师",
  "company": "示例公司"
}
```

建议原则：

- workflow 内部不要硬编码 `job-001`、`job-002` 这类 ID。
- 前端跳转和详情查看可以继续传 `job_id`，但后端应能识别它来自哪个 provider。
- 匹配报告应保存岗位快照，而不是只保存岗位 ID。网络岗位可能下线或内容变化，报告需要可复现。
- `get_job_detail` 后续应升级为支持 `provider + providerJobId` 或 `canonicalJobId`。
- 本地岗位数据保留为 fallback provider，而不是核心数据源。

#### 1. JD 检索工具

建议工具名：

- `search_external_jobs`
- `fetch_job_jd`

如果暂时无法接入真实招聘网站 API，可以先实现以下替代方案：

- 扩展本地 JSON 数据，使其模拟外部 JD。
- 从公开静态数据文件中检索。
- 预留 provider 抽象，后续替换为真实 API。

返回结构建议：

```json
{
  "jobs": [
    {
      "id": "external-job-1",
      "title": "Java 后端开发工程师",
      "company": "示例公司",
      "city": "北京",
      "salary": "15k-25k",
      "responsibilities": [],
      "requirements": [],
      "skills": ["Java", "Spring Boot", "MySQL"],
      "source": "mock-external",
      "url": "",
      "fetchedAt": "2026-04-28T00:00:00Z"
    }
  ]
}
```

#### 2. 面经 / 面试题检索工具

建议工具名：

- `search_interview_experiences`
- `search_interview_questions`

返回结构建议：

```json
{
  "items": [
    {
      "company": "示例公司",
      "role": "Java 后端开发",
      "topic": "Spring 事务",
      "question": "请解释 Spring 事务传播机制",
      "difficulty": "medium",
      "source": "mock-interview-bank",
      "tags": ["Java", "Spring"],
      "fetchedAt": "2026-04-28T00:00:00Z"
    }
  ]
}
```

注意：如果使用网络数据，需要处理超时、失败、空结果和来源记录。若暂时不用真实网络，也要把工具设计成未来可替换 provider。

### 阶段二：工具调用持久化

统一执行器 `ToolExecutor` 通过 `BackendStore.append_tool_call` 写入 `tool_call_log`。

建议字段：

```text
id
session_id
user_id
tool_name
arguments_json
result_json
success
error
duration_ms
created_at
```

价值：

- 前端可以展示更完整的 Agent 内部状态。
- 后续可以做历史检索，例如“上次为我匹配过哪些岗位”。
- 可以分析工具质量和失败原因。
- 可以作为用户画像更新的证据来源。

### 阶段三：改造岗位匹配工作流

当前岗位匹配主要基于本地岗位数据。建议改造为：

```text
用户目标 / 用户画像 / 简历 artifact
  -> search_external_jobs 或 search_jobs
  -> fetch_job_jd
  -> score_job_fit
  -> explain_job_gap
  -> save_match_report
```

短期可以仍保留 `match_jobs` 大工具，但内部逻辑应能使用新 JD 工具结果。

需要注意：

- 不要要求 LLM 每次传完整简历文本，应优先使用 artifact。
- 如果没有外部结果，应降级使用本地 `jobs.json`。
- 匹配结果中必须保存岗位快照，包括 title、company、JD、skills、source、url 和 fetchedAt，不能只保存本地 job_id。
- 对外部岗位详情的读取不要假设 ID 稳定，应优先通过 provider、url 或 canonicalJobId 定位。
- 返回结果中可以提供画像更新线索，例如技能缺口。

### 阶段四：改造简历优化工作流

简历优化应从“根据目标岗位名优化”升级为“根据具体 JD 优化”。

建议流程：

```text
读取最新简历 artifact
  -> 获取目标 JD
  -> 分析简历和 JD 的差距
  -> 重写或增强简历重点段落
  -> 生成简历版本
  -> 支持 PDF 导出
```

可以逐步拆出这些工具：

- `analyze_resume_against_jd`
- `rewrite_resume_section`
- `generate_resume_version`
- `export_resume_pdf`

短期可以先在 `generate_resume` 内部接入 JD 检索结果。

### 阶段五：改造面试工作流

面试流程应结合：

- 用户长期画像
- 最新简历 artifact
- 目标 JD
- 面经或高频题
- 历史面试薄弱点

建议流程：

```text
读取画像和简历
  -> 检索 JD
  -> 检索面经/题库
  -> 生成面试计划
  -> 提问
  -> 评分和追问
  -> 生成复盘
  -> 输出画像更新线索
```

短期可以先让 `start_interview` 在生成问题前调用或使用 `search_interview_questions` 的结果。

### 阶段六：工具错误处理与降级

外部工具必须处理不稳定情况：

- API 超时
- 空结果
- 参数不足
- JSON 格式异常
- 网络不可用
- 数据源限流

建议工具返回统一结构：

```json
{
  "success": false,
  "error": "timeout",
  "recoverable": true,
  "suggestedRepair": "换用更宽泛的关键词重新搜索"
}
```

调用方 可以基于这些字段决定是否换关键词、换工具或向用户询问。

## 5. 建议重点文件

- `agent-service/app/agent/tools/`
- `agent-service/app/agent/tools/__init__.py`
- `agent-service/app/tools.py`
- `agent-service/app/data_store.py`
- `agent-service/app/workflows/matching.py`
- `agent-service/app/workflows/resume.py`
- `agent-service/app/workflows/interview/`
- `agent-service/app/backend_store.py`
- `agent-service/app/backend_api.py`
- `agent-service/tests/`

## 6. 和成员 A 的配合方式

成员 A 会负责长期画像、上下文聚合和画像更新审计。两边需要保持以下边界。

### 6.1 B 不直接维护画像

B 的工具可以产生画像更新线索，但不建议直接写用户画像。

例如岗位匹配工具可以返回（`score >= 60` 的匹配项才会产出 `skill_gap` 线索，`value` 为单个归一化技能名）：

```json
{
  "profileUpdateHints": [
    {
      "type": "skill_gap",
      "path": "skills",
      "value": "mysql",
      "reason": "岗位匹配结果中的技能缺口",
      "evidence": ["job:sha256:..."],
      "confidence": 0.65,
      "suggestedOperation": "merge"
    }
  ]
}
```

画像工具根据稳定线索与质量门校验生成画像更新；开启 `profile_write`（自动写入）时直接写入长期画像并记录审计，关闭时不写入。

### 6.2 A 提供画像读取契约

B 的工作流需要读取用户画像中的：

- 目标岗位
- 技能
- 项目经历摘要
- 面试薄弱点
- 简历问题
- 偏好城市和行业

这些字段结构需要由 A 提供稳定契约，B 不应依赖数据库内部实现。

### 6.3 统一 artifact 使用方式

简历、JD、面试报告、匹配报告都应尽量作为 artifact 或可持久化资产引用。

工具之间优先传：

- `artifact_id`
- `job_id`
- `report_id`
- `session_id`

避免反复传完整大文本。

### 6.4 工具调用记录作为共同基础

B 负责工具调用持久化时，要考虑 A 的画像审计需要。画像更新事件最好可以引用：

- `tool_call_id`
- `artifact_id`
- `match_report_id`
- `interview_session_id`

这样长期画像的每个变化都有证据来源。

### 6.5 Trace 格式共同维护

工具 trace 至少应包含：

- 工具名
- 参数摘要
- 是否成功
- 返回摘要
- 错误信息
- 是否触发 repair

前端状态可视化由两边共同受益，不要各自定义不兼容格式。

## 7. 验收标准

可以用以下场景验收：

1. 用户说“帮我找 Java 后端岗位”，Agent 能调用 JD 检索工具，并返回带 JD 信息的岗位结果。
2. 用户要求优化简历，Agent 能读取最新简历 artifact，并结合具体 JD 生成优化建议。
3. 用户开始模拟面试，Agent 能检索相关面经或高频题，并基于这些内容生成问题。
4. 外部工具失败时，Agent 能换关键词、降级到本地数据，或明确说明失败原因。
5. 每次工具调用都能在数据库或 AgentContext 中查到参数、结果、成功状态和耗时。
6. 工具结果能产生画像更新线索，但不直接绕过画像系统写长期画像。
