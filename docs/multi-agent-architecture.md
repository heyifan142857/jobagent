# JobAgent Multi-Agent 架构

## 总览

迭代三采用 **Router + Specialist** 多 Agent 模式，对话主路径由 `MultiAgentOrchestrator` 调度。

```text
用户消息
  └─ workflows/chat.py（会话锁、面试短路、确认工具）
        └─ MultiAgentOrchestrator
              ├─ 意图门禁 intent_gate
              ├─ match_recall 快路径
              ├─ agent.router 路由决策
              └─ 专员 AgentCore（工具子集 + run_tail）
                    ├─ match   → 岗位匹配专员
                    ├─ resume  → 简历优化专员
                    ├─ chat    → 对话助理
                    └─ orchestrator → 全流程编排专员

面试进行中 / 用户确认开面试
  └─ InterviewAgent（独立专员，不经 Orchestrator）
```

## 专员与工具范围

| 专员 ID | 职责 | 工具子集 |
| --- | --- | --- |
| `match` | 岗位检索、匹配打分 | `match_jobs`, `search_*`, `get_job_detail`, 档案读取 |
| `resume` | 简历优化生成 | `generate_resume`, JD/档案读取 |
| `chat` | 对话、联网、面试入口确认 | 全工具 − `match_jobs` − `generate_resume` |
| `orchestrator` | 一键全流程 | 全部聊天工具 |

定义见 `app/agent/tool_scopes.py`。

## 路由规则

`app/agent/multi_agent/router.py`：

- `job_match` / `job_search` / `career_planning` → **match**
- `resume_optimize` → **resume**
- `full_workflow` → **orchestrator**
- `chat` / `web_search` / `interview_start` 等 → **chat**

路由结果写入 trace：`agent.router`、`agent.specialist.{id}`。

## 专员接力（Handoff）

`app/agent/multi_agent/handoff.py` 在专员完成本阶段后建议下一步：

| 完成专员 | 建议动作 |
| --- | --- |
| `match`（有匹配结果） | `handoff_resume`、`handoff_interview` |
| `resume` | `handoff_interview` |

- `ChatResponse.activeSpecialist` 标记当前负责专员
- 工作记忆 `working_memory.activeSpecialist` 跨轮保留
- 前端气泡显示专员徽章，handoff 按钮一键发送接力话术

### 全流程 Pipeline

`full_workflow` 意图时，编排专员串行执行：

```text
match_jobs → agent.handoff → generate_resume → agent.handoff → start_interview
```

trace 中出现 `agent.handoff` 与 `agent.specialist.{id}`（含 `pipelineStage` 元数据）。

## 与单 Agent 的关系

- `AgentCore.run()` 仍保留，用于测试与 `run_confirmed_tool`
- `run_tail()` 抽取计划→执行→回答，供专员复用
- 准确性优先的工作流（`match_jobs`）仍在专员内流式执行，不走额外 LLM 规划

## 前端可视化

`TraceTimeline` 已增加：

- `agent.router` — 路由到专员
- `agent.specialist.match` / `.resume` / `.chat` / `.orchestrator`
- `agent.handoff` — 专员接力
- 助手气泡 `activeSpecialist` 徽章 + `handoff_*` 快捷按钮

## 测试

```bash
cd agent-service
python -m pytest tests/test_multi_agent.py -v
```
