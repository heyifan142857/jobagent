"""Request-scoped diagnostics for persisted chat turns."""

from time import perf_counter

from ..config import get_settings
from ..logging_config import request_id_var
from ..models import ChatResponse, TraceStep
from .execution_logger import AgentExecutionLogger


def elapsed_ms(start: float) -> int:
    return round((perf_counter() - start) * 1000)


class ChatExecution:
    """Track one stream, including time waiting for the session lock and saving."""

    def __init__(self):
        settings = get_settings()
        self.log = AgentExecutionLogger(
            task_id=request_id_var.get(), log_dir=settings.log_dir,
            enabled=settings.agent_execution_log_enabled,
        )
        self.started = perf_counter()
        self.phase = "session_lock"
        self.status = None
        self.completed = False
        self.stage_count = 0
        self.active_stage = None
        self.failure = None
        self.tool_failed = False
        self.lock_wait_ms = 0
        self.log.log_diagnostic("task_start", {})

    def acquired(self):
        self.lock_wait_ms = elapsed_ms(self.started)
        self.phase = "load"

    def observe(self, step: TraceStep):
        meta = step.metadata
        meta["requestId"] = self.log.task_id
        if step.step.startswith("agent.tool.") and meta.get("toolStatus") == "failed":
            self.tool_failed = True
        if step.step == "agent.orchestrator.plan":
            self.log.log_plan([s["taskKind"] for s in meta.get("stages", []) if isinstance(s, dict) and "taskKind" in s])
        if not step.step.startswith("agent.stage.") or "stageStatus" not in meta:
            return
        # Never serialize full trace metadata (queries, documents, tool arguments).
        fields = {k: meta[k] for k in (
            "taskId", "taskKind", "owner", "stageStatus", "durationMs", "toolCount", "failureCode",
        ) if k in meta}
        if meta["stageStatus"] == "running":
            self.active_stage = fields
            self.log.log_diagnostic("stage_start", fields)
            return
        self.stage_count += 1
        self.active_stage = None
        self.log.log_diagnostic("stage_end", fields)
        if meta["stageStatus"] in {"failed", "waiting_confirmation"}:
            self.failure = fields.get("failureCode")
            self.status = meta["stageStatus"]

    def complete(self, response: ChatResponse):
        for step in response.trace:
            step.metadata["requestId"] = self.log.task_id
        self.completed = True
        if self.status is None:
            if self.tool_failed and not self.stage_count:
                self.status = "failed"
                self.failure = "tool_error"
            else:
                self.status = "warning" if response.warnings or self.tool_failed else "success"

    def finish(self, error: Exception | None):
        if error is not None:
            self.status = "failed"
            self.failure = type(error).__name__
        elif not self.completed:
            self.status = "cancelled"
        data = {
            "status": self.status, "phase": self.phase, "durationMs": elapsed_ms(self.started),
            "lockWaitMs": self.lock_wait_ms, "total_steps": self.stage_count,
        }
        if self.failure:
            data["failureCode"] = self.failure
        if self.active_stage:
            data["activeStage"] = self.active_stage.get("taskId")
        self.log.log_diagnostic("task_end", data)
