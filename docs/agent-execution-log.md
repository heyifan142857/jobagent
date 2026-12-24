# Agent Execution Log 说明文档

## 1. 概述

`agent-execution.jsonl` 是 JobAgent 求职助手 Agent 的**结构化执行日志**，以 **JSON Lines（JSONL）** 格式记录启用执行日志的请求所产生的阶段事件。该日志主要用于：

- **运行期审计**：追踪 Agent 每一步的决策与执行过程
- **问题排查**：定位工具调用失败、计划异常、回复偏差等问题
- **能力评估**：统计任务成功率、计划调整频率、工具使用分布
- **关联排查**：使用任务标识对照服务端日志和请求。前端执行过程来自聊天响应及 NDJSON 事件，不读取本地 JSONL。

## 2. 文件基本信息

| 项目 | 值 |
|------|-----|
| **文件路径** | `agent-service/logs/agent-execution.jsonl` |
| **格式** | JSON Lines（每行一条独立 JSON） |
| **编码** | UTF-8 |
| **开关** | `AGENT_EXECUTION_LOG_ENABLED`，默认开启 |
| **目录** | `JOBAGENT_AGENT_LOG_DIR`，修改后同时影响 SQLite 数据库的位置 |
| **生成模块** | `agent-service/app/agent/execution_logger.py` |

## 3. 单条日志结构

每一行都是一个标准 JSON 对象，包含以下顶层字段：

```json
{
  "timestamp": "2026-04-25T13:46:13.233704+00:00",
  "task_id": "976e41f0-0f72-4b0b-86ab-c9de98d86839",
  "stage": "task_start",
  "data": {"message":"帮我匹配岗位"}
}
```

| 字段 | 类型 | 说明 |
|------|------|------|
| `timestamp` | string (ISO8601) | UTC 时间戳，精确到微秒 |
| `task_id` | string (UUID) | 一次用户请求的唯一标识，同一次对话轮次内所有 stage 共享 |
| `stage` | string | 当前所处的生命周期阶段，见下方第 4 节 |
| `data` | object | 阶段相关的业务数据，结构随 `stage` 变化 |

## 4. 生命周期阶段（stage）详解

下表和样例描述日志器支持的事件。不同对话路径只会写入其中一部分，前端的 `agent.intent_plan`、`agent.stage.*` 等事件另见[对话编排](multi-agent-architecture.md)。日志可能包含消息、工具参数及回复片段。清空长期记忆不会删除日志，分享前请脱敏。

一个完整的 Agent 任务通常经历以下阶段（可能缺少部分阶段，也可能循环出现）：

```
task_start
  └── plan
        └── think
              └── tool_call
                    └── tool_result
                          └── observation
        └── [plan_adjustment]   (可选：当计划需要动态调整时)
        └── ... (循环执行剩余步骤)
  └── task_end
```

### 4.1 `task_start`
记录用户原始输入与当前上下文摘要。

```json
{
  "message": "我想当Java后端工程师，为我规划",
  "context_summary": "已提供简历文本（约 1071 字）"
}
```

### 4.2 `plan`
Agent 根据用户意图制定的初始执行计划。

```json
{
  "steps": ["match_jobs", "generate_resume", "start_interview"]
}
```

- `steps`：工具名列表，顺序即为执行顺序。
- 若用户意图不明确（如打招呼），`steps` 可能为空数组 `[]`。

### 4.3 `think`
调用 `log_think` 时写入的决策字段。字段随调用方变化，记录时过滤 `arguments`。

```json
{
  "reasoning": "检测到用户意图：岗位匹配，调用 match_jobs 工具。",
  "action": "tool_call",
  "tool": "match_jobs"
}
```

| 子字段 | 说明 |
|--------|------|
| `reasoning` | 调用方提供的决策说明（可选） |
| `action` | 决策动作：`tool_call`（调用工具）或 `reply`（直接回复用户） |
| `tool` | 当 `action=tool_call` 时，指示具体工具名 |

> **注意**：`think` 阶段**不会**记录工具参数（`arguments`），以避免冗余和敏感信息泄露；参数在 `tool_call` 阶段单独记录。

### 4.4 `tool_call`
记录实际调用的工具名称与传入参数。

```json
{
  "tool": "match_jobs",
  "arguments": {
    "resume_text": "牢⼤ - 后端⼯程师 - Java...(1071 chars)",
    "limit": 5
  }
}
```

**隐私脱敏策略**：
- 字符串类型的参数若长度超过 **500 字符**，会被截断为前 500 字符 + `...(N chars)` 后缀。
- 因此简历全文不会完整落入日志，仅保留前 500 字摘要。

### 4.5 `tool_result`
记录工具执行的返回摘要与成功状态。

```json
{
  "tool": "match_jobs",
  "summary": "找到 5 个推荐岗位",
  "success": true
}
```

- `summary`：工具返回的简要描述（非完整结果体）。
- `success`：`true` / `false`，用于快速判断该步是否成功。

### 4.6 `observation`
Agent 对工具结果的观察与总结，作为下一步决策的输入。

```json
{
  "text": "找到 5 个推荐岗位"
}
```

### 4.7 `plan_adjustment`
当执行过程中遇到异常（如工具失败、结果为空、上下文变化）时，Agent 动态调整计划。

```json
{
  "reason": "岗位匹配结果为空，推测用户技能与目标岗位差距较大，先放宽条件搜索",
  "old_plan": ["generate_resume"],
  "new_plan": ["search_jobs", "generate_resume"]
}
```

- `reason`：调整原因（自然语言）。
- `old_plan` / `new_plan`：调整前后的剩余计划步骤。

### 4.8 `task_end`
任务结束标记，聚合了本次任务的所有阶段明细，并给出最终回复预览。

```json
{
  "response_preview": "好的，我已经按照你的需求完成了以下三步操作：...",
  "total_steps": 3,
  "entries": [
    {"stage": "task_start", "timestamp": "...", "data": {}},
    {"stage": "plan", "timestamp": "...", "data": {}}
  ]
}
```

- `response_preview`：最终发给用户的回复前 300 字符。
- `total_steps`：实际执行的工具调用步数（不含直接回复）。
- `entries`：本次任务所有阶段的完整数组，方便单条记录即可还原全链路。

## 5. 任务聚合接口

日志记录器 `AgentExecutionLogger` 提供了 `to_task_dict()` 方法，可将内存中的 buffer 聚合为如下结构（适用于评估系统直接消费）：

```json
{
  "task_id": "...",
  "user_message": "...",
  "context_summary": "...",
  "plan": ["match_jobs", "generate_resume"],
  "total_steps": 2,
  "response_preview": "...",
  "execution": []
}
```

`to_task_dict()` 是 Python 方法。写出 `task_end` 时，`data.entries` 包含此前缓存的阶段明细。中断或异常的任务可能没有结束事件。

## 6. 读取与分析示例

### 6.1 使用 Python（推荐）

```python
import json
from pathlib import Path

log_path = Path("agent-service/logs/agent-execution.jsonl")

# 读取所有任务结束节点
for line in log_path.read_text(encoding="utf-8").splitlines():
    entry = json.loads(line)
    if entry["stage"] == "task_end":
        print(f"Task: {entry['task_id']}")
        print(f"  Steps: {entry['data']['total_steps']}")
        print(f"  Preview: {entry['data']['response_preview'][:80]}...")
```

### 6.2 使用 jq（命令行）

```bash
# 统计每个 stage 的出现次数
jq -r '.stage' agent-service/logs/agent-execution.jsonl | sort | uniq -c

# 提取所有失败的任务
jq 'select(.stage=="tool_result" and .data.success==false)' agent-service/logs/agent-execution.jsonl

# 按 task_id 聚合（利用 task_end 中的 entries）
jq 'select(.stage=="task_end") | {task_id, total_steps: .data.total_steps}' agent-service/logs/agent-execution.jsonl
```

### 6.3 使用 PowerShell（Windows）

```powershell
# 统计 task_end 数量
Get-Content agent-execution.jsonl -Encoding UTF8 |
  ForEach-Object { ($_ | ConvertFrom-Json).stage } |
  Where-Object { $_ -eq "task_end" } |
  Measure-Object

# 提取最近 3 个任务的 response_preview
Get-Content agent-execution.jsonl -Encoding UTF8 |
  ForEach-Object { $_ | ConvertFrom-Json } |
  Where-Object { $_.stage -eq "task_end" } |
  Select-Object -Last 3 |
  ForEach-Object { $_.data.response_preview }
```

> **注意**：当日志中出现未转义的中文引号或截断 JSON 时，`ConvertFrom-Json` 可能报错，建议优先使用 Python 解析。

## 7. 使用 `split_agent_logs.py` 拆分任务（推荐）

项目根目录提供了 `split_agent_logs.py` 脚本，可按 `task_id` 自动拆分 JSONL 日志，每个任务生成一个独立目录和聚合 JSON 文件。

### 7.1 基本用法

```bash
# 默认拆分：读取 agent-service/logs/agent-execution.jsonl
# 输出到 agent-service/logs/tasks/<task_id>/task.json
python split_agent_logs.py

# 仅打印汇总统计，不写文件
python split_agent_logs.py --summary-only

# 指定自定义路径
python split_agent_logs.py -i /path/to/custom.jsonl -o /path/to/output
```

### 7.2 输出结构

```
agent-service/logs/tasks/
├── 976e41f0-.../
│   └── task.json      # 包含完整 execution 数组 + statistics + plan_adjustments
├── 6d9a829d-.../
│   └── task.json
└── ...
```

### 7.3 生成的 task.json 字段

与 `AgentExecutionLogger.to_task_dict()` 兼容，并扩展了以下字段：

| 字段 | 说明 |
|------|------|
| `statistics.tool_calls_count` | 工具调用次数 |
| `statistics.tool_success_count` | 成功次数 |
| `statistics.tool_failure_count` | 失败次数 |
| `statistics.plan_adjustment_count` | 计划调整次数 |
| `statistics.duration_seconds` | 任务总耗时（秒） |
| `plan_adjustments` | 每次计划调整的详情数组 |

### 7.4 脚本读取示例

```python
import json
from pathlib import Path

# 读取单个任务的聚合文件
task_path = Path("agent-service/logs/tasks/976e41f0-.../task.json")
task = json.loads(task_path.read_text(encoding="utf-8"))

print(f"用户消息: {task['user_message']}")
print(f"执行计划: {task['plan']}")
print(f"工具调用: {task['statistics']['tool_calls_count']} 次")
print(f"计划调整: {task['statistics']['plan_adjustment_count']} 次")
```

## 8. 隐私与数据安全

| 措施 | 说明 |
|------|------|
| **参数截断** | `tool_call.arguments` 中长度 >500 的字符串会被截断 |
| **Think 脱参** | `think` 阶段不记录 `arguments`，避免重复存储 |
| **敏感信息** | 首层字符串截断不能保证脱敏。用户消息、简历片段或嵌套参数可能包含联系方式，导出前需检查 |
| **本地存储** | 日志默认仅存于服务端本地磁盘，不上传第三方 |

## 9. 日志维护建议

| 场景 | 建议 |
|------|------|
| **日常开发** | 按实际磁盘占用和数据保留需求清理，拆分文件也会占用存储空间 |
| **生产部署** | 建议按日期轮转（如 `agent-execution-20260425.jsonl`），配合 `logrotate` 或定时脚本 |
| **长期归档** | 可压缩旧日志为 `.jsonl.gz`，保留 90 天后删除 |
| **评估分析** | 定期抽取 `task_end` 节点做离线评估，生成 Agent 成功率报表 |

## 10. 附录：典型任务示例

以下为历史样例，阶段和耗时不代表当前所有请求。

| # | stage | 耗时（相对） | 关键信息 |
|---|-------|-------------|---------|
| 1 | `task_start` | +0ms | 用户消息："一键开始" |
| 2 | `plan` | +1ms | steps: `[match_jobs, generate_resume, start_interview]` |
| 3 | `think` | +2ms | 决策：调用 `match_jobs` |
| 4 | `tool_call` | +2ms | 参数：resume_text(截断), limit: 5 |
| 5 | `tool_result` | +10s | 找到 1 个推荐岗位，success: true |
| 6 | `observation` | +10s | 文本："找到 1 个推荐岗位" |
| 7 | `think` | +12s | 决策：调用 `generate_resume` |
| 8 | `tool_call` | +12s | 参数：candidate, target_job_id: "job-001" |
| 9 | `tool_result` | +15s | 生成了优化后的完整简历，success: true |
| 10 | `observation` | +15s | 文本："生成了优化后的完整简历" |
| 11 | `think` | +17s | 决策：调用 `start_interview` |
| 12 | `tool_call` | +17s | 参数：resume_text(截断), rounds: 3 |
| 13 | `tool_result` | +20s | 面试已开始，已生成首个问题，success: true |
| 14 | `observation` | +20s | 文本："面试已开始，已生成首个问题" |
| 15 | `plan_adjustment` | +21s | 原因："用户未提供简历，面试缺乏针对性，建议先生成简历" |
| 16 | `think` | +21ms | 决策：reply（日常对话引导） |
| 17 | `task_end` | +22ms | total_steps: 3，聚合全部 entries |

---

**文档维护**：当 `execution_logger.py` 的 stage 定义、字段结构或脱敏策略发生变更时，请同步更新本文档。
