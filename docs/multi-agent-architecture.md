# JobAgent 对话编排

聊天入口为 `POST /api/chat` 和 `POST /api/chat/stream`。以下文件路径相对 `agent-service/app/`。独立页面直接调用匹配、简历、面试或全流程 API，见[项目文档](project-docs.md)。

## 一轮对话的调用路径

```mermaid
flowchart TD
    API["聊天 API"] --> Chat["workflows/chat.py<br/>加载会话、画像、简历和相关历史"]
    Chat --> Route{"请求类型"}
    Route -->|确认已有操作| Confirm["run_confirmed_tool<br/>校验并领取确认令牌"]
    Route -->|面试桥接可处理| Interview["启动或接续面试"]
    Route -->|普通消息| Agent["MultiAgentOrchestrator.run"]
    Agent --> Plan["plan_intent → build_execution_plan<br/>识别意图并按依赖排序"]
    Plan -->|直接回复| Compose["ResponseComposer"]
    Plan -->|逐阶段调度| Owner{"当前阶段由谁执行"}
    Owner --> Memory["MemorySpecialist<br/>读取上下文或提出画像更新"]
    Owner --> Research["ResearchSpecialist<br/>检索岗位、知识库或网页"]
    Owner --> Workflow["WorkflowExecutor<br/>岗位匹配、简历优化或面试准备"]
    Owner --> Recall["编排器回顾本会话匹配记录"]
    Memory --> Collect["收集 StageResult<br/>检查依赖和停止条件"]
    Research --> Collect
    Workflow --> Collect
    Recall --> Collect
    Collect -->|还有可执行阶段| Owner
    Collect -->|需要汇总| Compose
    Collect -->|已有完整答复| Save["按版本保存会话"]
    Compose --> Save
    Confirm --> Save
    Interview --> Save
    Save --> Result["返回最终 result"]
```

例如，用户问“刚才推荐了哪些岗位”时，编排器读取本会话的匹配报告。没有报告就提示先匹配。用户说“重新匹配”时才进入新的匹配流程。流式请求在执行期间可以发出 `trace` 和 `delta`，最终 `result` 在保存成功后发出。

## 自研模块与框架的分工

```mermaid
flowchart LR
    A["自研编排器和业务工作流"] --> M["NarrativeEngine"]
    M -->|已配置模型| L["langchain-openai · ChatOpenAI"]
    M -->|未配置模型| F["启发式回退"]
    M --> C["langchain-core · 消息类型"]
    T["ToolSpec"] --> R["自研 ToolRegistry<br/>供聊天执行器使用"]
    T -->|工作流工具适配| S["langchain-core · StructuredTool"]
    I["面试结束或提前退出"] --> G["LangGraph · StateGraph"]
    G --> Review["START → review → END"]
```

聊天阶段的执行顺序由 [execution_plan.py](../agent-service/app/agent/multi_agent/execution_plan.py) 和 [orchestrator.py](../agent-service/app/agent/multi_agent/orchestrator.py) 控制。[面试反思图](../agent-service/app/workflows/interview/reflection.py) 只负责面试复盘。模型和工具适配分别见 [llm.py](../agent-service/app/llm.py) 和 [tool_spec.py](../agent-service/app/agent/tool_spec.py)。

## 关键实现

1. `workflows/chat.py` 通过 `services/context_factory.py` 加载会话、画像和当前简历，应用用户偏好并按需检索历史。
2. 已确认的工具请求走 `run_confirmed_tool`。面试接续和直接响应可提前返回。普通对话交给 `MultiAgentOrchestrator`。
3. `agent/intent_planner.py` 生成意图计划。LLM 计划解析（`_parse_llm_response`）时会清洗指向未知/被过滤任务、自引用或 `direct_reply` 任务的悬空依赖，避免整轮因依赖解析失败而拒绝执行。`agent/multi_agent/execution_plan.py` 将任务转换为阶段，按依赖关系排序，并对显式构造计划中的缺失依赖、自依赖、重复任务编号和循环依赖硬拒绝（抛出 `InvalidPlan`）。没有工具需求时可以直接生成回复。规则明确识别为岗位匹配（`job_match`）而 LLM 仅返回直接回复时，会回退采用规则查岗计划。
4. `agent/multi_agent/orchestrator.py` 依次执行阶段，收集结果、来源、动作和警告。缺少可用前置结果的阶段会被跳过，其他独立阶段仍可执行。会话目标更新（`_apply_session_target_from_plan`）会在岗位回顾（`match_recall`）时跳过，并对 LLM `session_update.targetRole` 先做清洗与合理性校验；工作流参数中的 `target_role` 也会先清洗再写回工作记忆。
5. `agent/response_composer.py` 参与组织回复（直接回复时可通过 `ContextComposer` 读取注入的活动简历正文）。会话保存使用版本校验，旧请求不能覆盖已更新的对话。画像写入有单独的确认和事务逻辑。

## 阶段、负责人和工具

| 任务类型 | 阶段负责人 | 行为 |
| --- | --- | --- |
| `memory_context` | `memory` | 准备画像、会话和文件上下文。研究或工作流任务没有显式读取阶段时会自动补入。 |
| `research` | `research` | 根据计划约束检索岗位、JD、知识库、面试题、网页等。 |
| `job_match` | `workflow` | 调用 `match_jobs`。 |
| `resume_optimize` | `workflow` | 调用 `generate_resume`。 |
| `interview_start` | `workflow` | 准备 `start_interview`，聊天入口要求确认。 |
| `profile_update` | `memory` | 只允许 `propose_profile_update`；经质量门与去重后自动写入长期画像并记录事件（关闭开关时跳过）。 |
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
