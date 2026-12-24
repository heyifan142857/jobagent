"""Validate task references before any stage can cause side effects."""

from dataclasses import dataclass, field, replace
from typing import Any, Literal

from ..intent_planner import IntentPlan

StageOwner = Literal["memory", "research", "workflow", "orchestrator", "answer"]


@dataclass
class ExecutionStage:
    owner: StageOwner
    goal: str
    task_kind: str
    allowed_tools: list[str] = field(default_factory=list)
    workflow_tool: str | None = None
    requires_confirmation: bool = False
    research_tools: list[str] = field(default_factory=list)
    tool_constraint_source: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    task_id: str = ""
    depends_on: tuple[str, ...] = ()


_TASK_TO_STAGE: dict[str, ExecutionStage] = {
    "memory_context": ExecutionStage(
        owner="memory",
        goal="读取上下文和画像信息",
        task_kind="memory_context",
        allowed_tools=["read_portrait", "read_user_profile", "list_artifacts", "read_artifact"],
    ),
    "research": ExecutionStage(
        owner="research",
        goal="检索岗位、JD、知识和面试题",
        task_kind="research",
        allowed_tools=[
            "search_jobs", "search_external_jobs", "get_job_detail", "fetch_job_jd",
            "search_knowledge", "search_interview_knowledge",
            "search_interview_questions", "search_interview_experiences",
            "web_search", "fetch_webpage",
        ],
    ),
    "job_match": ExecutionStage(
        owner="workflow",
        goal="执行岗位匹配",
        task_kind="job_match",
        workflow_tool="match_jobs",
    ),
    "resume_optimize": ExecutionStage(
        owner="workflow",
        goal="优化简历",
        task_kind="resume_optimize",
        workflow_tool="generate_resume",
    ),
    "interview_start": ExecutionStage(
        owner="workflow",
        goal="准备模拟面试配置",
        task_kind="interview_start",
        workflow_tool="start_interview",
        requires_confirmation=True,
    ),
    "profile_update": ExecutionStage(
        owner="memory",
        goal="建议画像更新",
        task_kind="profile_update",
        allowed_tools=["propose_profile_update"],
    ),
    "match_recall": ExecutionStage(
        owner="orchestrator",
        goal="回顾本会话已有匹配结果",
        task_kind="match_recall",
    ),
    "direct_reply": ExecutionStage(
        owner="answer",
        goal="直接回答用户",
        task_kind="direct_reply",
    ),
}


class InvalidPlan(ValueError):
    pass


def build_execution_plan(intent_plan: IntentPlan) -> list[ExecutionStage]:
    pending: dict[str, ExecutionStage] = {}
    seen = set()
    for index, task in enumerate(intent_plan.tasks, 1):
        template = _TASK_TO_STAGE.get(task.kind)
        if template is None:
            continue
        task_id = task.task_id or f"task-{index}"
        if task_id == "__memory__" or task_id in pending:
            raise InvalidPlan("任务编号重复")
        if task.kind in seen and task.kind != "research":
            if task.task_id or task.depends_on:
                raise InvalidPlan("同一工作流重复执行")
            continue
        seen.add(task.kind)
        pending[task_id] = replace(
            template, task_id=task_id, depends_on=tuple(task.depends_on),
            goal=task.goal.strip() or template.goal, inputs=dict(task.inputs),
            research_tools=list(task.research_tools), tool_constraint_source=task.tool_constraint_source,
            requires_confirmation=task.requires_confirmation or template.requires_confirmation,
        )

    stages = []
    memory = next((s for s in pending.values() if s.task_kind == "memory_context"), None)
    if memory:
        if memory.depends_on:
            raise InvalidPlan("读取上下文不能依赖后续步骤")
        stages.append(pending.pop(memory.task_id))
    elif any(s.owner in {"workflow", "research"} for s in pending.values()):
        stages.append(replace(_TASK_TO_STAGE["memory_context"], task_id="__memory__"))

    # Stable topological order preserves the user's order among independent steps.
    ready = {memory.task_id} if memory else set()
    while pending:
        stage = next((s for s in pending.values() if ready.issuperset(s.depends_on)), None)
        if not stage:
            raise InvalidPlan("任务依赖缺失或存在循环")
        stages.append(pending.pop(stage.task_id))
        if stage.owner != "answer":
            ready.add(stage.task_id)
    return stages
