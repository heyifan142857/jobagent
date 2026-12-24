# JobAgent 对话编排

聊天入口为 `POST /api/chat` 和 `POST /api/chat/stream`。以下文件路径相对 `agent-service/app/`。独立页面直接调用匹配、简历、面试或全流程 API，见[项目文档](project-docs.md)。

## 一轮对话

1. `workflows/chat.py` 通过 `services/context_factory.py` 加载会话、画像和当前简历，应用用户偏好并按需检索历史。
2. 已确认的工具请求走 `run_confirmed_tool`。面试接续和直接响应可提前返回。普通对话交给 `MultiAgentOrchestrator`。
3. `agent/intent_planner.py` 生成意图计划。`agent/multi_agent/execution_plan.py` 将任务转换为阶段，按依赖关系排序。没有工具需求时可以直接生成回复。
4. `agent/multi_agent/orchestrator.py` 依次执行阶段，收集结果、来源、动作和警告。缺少可用前置结果的阶段会被跳过，其他独立阶段仍可执行。
5. `agent/response_composer.py` 参与组织回复。会话保存使用版本校验，旧请求不能覆盖已更新的对话。画像写入有单独的确认和事务逻辑。

## 阶段、负责人和工具

| 任务类型 | 阶段负责人 | 行为 |
| --- | --- | --- |
| `memory_context` | `memory` | 准备画像、会话和文件上下文。研究或工作流任务没有显式读取阶段时会自动补入。 |
| `research` | `research` | 根据计划约束检索岗位、JD、知识库、面试题、网页等。 |
| `job_match` | `workflow` | 调用 `match_jobs`。 |
| `resume_optimize` | `workflow` | 调用 `generate_resume`。 |
| `interview_start` | `workflow` | 准备 `start_interview`，聊天入口要求确认。 |
| `profile_update` | `memory` | 只允许 `propose_profile_update`，结果进入待确认列表。 |
| `match_recall` | `orchestrator` | 回顾本会话已有的匹配结果。 |
| `direct_reply` | `answer` | 组织直接回答。 |

阶段的 `owner` 与专员标识是两个维度。`match`、`resume`、`chat`、`orchestrator` 用于专员展示和工具范围选择，见 `agent/tool_scopes.py`。下一步建议不代表对应工具已经执行。

### 示例

“先匹配岗位，再按第一条结果优化简历”可以拆成上下文读取、岗位匹配、简历优化。若简历任务明确依赖匹配结果，匹配失败时应检查后续阶段的 `dependency_unavailable`。单独调用全流程 API 的顺序由 `workflows/workflow.py` 定义。

## 排查执行过程

- `agent.intent_plan` 展示意图计划。`agent.orchestrator.plan` 列出阶段 ID、依赖、负责人和目标。
- `agent.stage.*` 展示阶段结果。部分路径还会出现 `agent.router`、`agent.specialist.*`、`agent.tool.*` 和 `agent.answer`。具体事件随任务变化。
- 前端通过 NDJSON 接收 `trace`、`delta`、`result` 或 `error`。聊天消息的执行过程由 `AgentTraceBlock` 展示。服务端 JSONL 的用途见[执行日志说明](agent-execution-log.md)。
- 画像与跨会话检索见[记忆模块开发指南](development-guide-member-a-memory-agent.md)。排查调度可在 `agent-service/` 执行 `python -m pytest -q tests/test_multi_agent.py tests/test_services_layer.py`。
