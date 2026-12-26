from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class ExecutionLogEntry:
    timestamp: str
    task_id: str
    stage: str
    data: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "task_id": self.task_id,
            "stage": self.stage,
            "data": self.data,
        }


class AgentExecutionLogger:
    """结构化 Agent 执行日志记录器。

    每个用户请求对应一个 task_id，记录完整的生命周期：
    task_start → plan → think → tool_call → tool_result → observation →
    plan_adjustment → task_end

    日志以 JSON Lines 格式写入，方便后续做 Agent 能力评估与审计。
    """

    def __init__(
        self,
        task_id: str | None = None,
        log_dir: str | None = None,
        enabled: bool = True,
    ) -> None:
        tid = task_id or str(uuid.uuid4())
        # 如果外部传入的是占位符，也替换为真正的 uuid
        self.task_id = tid if tid != "no-request" else str(uuid.uuid4())
        self.enabled = enabled
        self._buffer: list[ExecutionLogEntry] = []
        self._log_dir = Path(log_dir) if log_dir else None

    def _now(self) -> str:
        return datetime.now(timezone.utc).isoformat()

    def _write(self, stage: str, data: dict[str, Any]) -> None:
        if not self.enabled:
            return
        entry = ExecutionLogEntry(
            timestamp=self._now(),
            task_id=self.task_id,
            stage=stage,
            data=data,
        )
        self._buffer.append(entry)
        # Keep raw values in the per-request buffer only. Persist diagnostics by allowlist.
        allowed = {"tool", "status", "phase", "activeStage", "failureCode", "stageStatus",
                   "durationMs", "lockWaitMs", "total_steps", "success", "stageId", "sessionId"}
        from ..logging_config import redact_sensitive

        data = {
            key: redact_sensitive(value) if isinstance(value, str) else value
            for key, value in data.items()
            if key in allowed and isinstance(value, (str, int, float, bool))
        }
        entry = ExecutionLogEntry(entry.timestamp, redact_sensitive(self.task_id), stage, data)
        # 同时输出到标准日志，便于开发期查看
        logger.debug(
            "agent.execution task_id=%s stage=%s data=%s",
            entry.task_id,
            stage,
            json.dumps(data, ensure_ascii=False, default=str),
        )
        self._flush_one(entry)

    def _flush_one(self, entry: ExecutionLogEntry) -> None:
        if self._log_dir is None:
            return
        try:
            self._log_dir.mkdir(parents=True, exist_ok=True)
            log_file = self._log_dir / "agent-execution.jsonl"
            with log_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry.to_dict(), ensure_ascii=False, default=str) + "\n")
        except Exception as exc:
            # 日志写入失败不得影响主流程
            logger.warning("agent.execution.flush_failed message=%s", exc)

    def log_diagnostic(self, stage: str, data: dict[str, Any]) -> None:
        """Write structured lifecycle fields without duplicating the entire event buffer."""
        self._write(stage, data)

    def log_task_start(
        self,
        user_message: str,
        context_summary: str,
        *,
        working_memory_summary: str = "",
        working_memory: dict[str, Any] | None = None,
    ) -> None:
        self._write("task_start", {
            "message": user_message,
            "context_summary": context_summary,
            "working_memory_summary": working_memory_summary,
            "working_memory": working_memory or {},
        })

    def log_plan(self, plan_steps: list[str]) -> None:
        self._write("plan", {"steps": plan_steps})

    def log_think(self, decision: dict[str, Any]) -> None:
        safe_decision = {
            k: v for k, v in decision.items()
            if k not in ("arguments",)
        }
        self._write("think", safe_decision)

    def log_tool_call(self, tool_name: str, arguments: dict[str, Any]) -> None:
        # 避免在日志中记录超大文本（如简历全文）
        safe_args = {}
        for k, v in arguments.items():
            if isinstance(v, str) and len(v) > 500:
                safe_args[k] = v[:500] + f"...({len(v)} chars)"
            else:
                safe_args[k] = v
        self._write("tool_call", {"tool": tool_name, "arguments": safe_args})

    def log_tool_result(
        self,
        tool_name: str,
        result_summary: str,
        success: bool,
    ) -> None:
        self._write("tool_result", {
            "tool": tool_name,
            "summary": result_summary,
            "success": success,
        })

    def log_observation(self, observation: str) -> None:
        self._write("observation", {"text": observation})

    def log_profile_trace(self, stage: str, summary: str, data: dict[str, Any] | None = None) -> None:
        payload = {"summary": summary}
        if data:
            payload.update(data)
        self._write(stage, payload)

    def log_plan_adjustment(
        self,
        reason: str,
        old_plan: list[str],
        new_plan: list[str],
    ) -> None:
        self._write("plan_adjustment", {
            "reason": reason,
            "old_plan": old_plan,
            "new_plan": new_plan,
        })

    def log_task_end(
        self,
        response_text: str,
        total_steps: int,
    ) -> None:
        # 先写明细汇总（同一 task_id 下的所有阶段），再写 task_end 标记
        entries_summary = [
            {
                "stage": entry.stage,
                "timestamp": entry.timestamp,
                "data": entry.data,
            }
            for entry in self._buffer
        ]
        self._write("task_end", {
            "response_preview": response_text[:300],
            "total_steps": total_steps,
            "entries": entries_summary,
        })

    def get_buffer(self) -> list[ExecutionLogEntry]:
        return list(self._buffer)

    def to_task_dict(self) -> dict[str, Any]:
        """将整个任务聚合成一个多级字典，方便评估系统直接读取。"""
        task_start = next((e for e in self._buffer if e.stage == "task_start"), None)
        plan = next((e for e in self._buffer if e.stage == "plan"), None)
        task_end = next((e for e in self._buffer if e.stage == "task_end"), None)
        return {
            "task_id": self.task_id,
            "user_message": task_start.data.get("message", "") if task_start else "",
            "context_summary": task_start.data.get("context_summary", "") if task_start else "",
            "plan": plan.data.get("steps", []) if plan else [],
            "total_steps": task_end.data.get("total_steps", 0) if task_end else 0,
            "response_preview": task_end.data.get("response_preview", "") if task_end else "",
            "execution": [
                {
                    "stage": entry.stage,
                    "timestamp": entry.timestamp,
                    "data": entry.data,
                }
                for entry in self._buffer
            ],
        }
