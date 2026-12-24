from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ...models import Reflection, TraceStep


@dataclass(frozen=True)
class InterviewToolDecision:
    """One autonomous tool-use decision made by InterviewAgent."""

    name: str
    reason: str
    tool: Any
    arguments: dict[str, Any]
    source: str


@dataclass(frozen=True)
class InterviewStepDecision:
    """Agent decision about the next interview control-flow step."""

    action: str
    reason: str
    target_rounds: int
    answered_rounds: int
    coverage: float | None = None
    current_competency_id: str | None = None
    finish_reason: str | None = None


@dataclass(frozen=True)
class InterviewAgentDecision:
    """Structured LLM decision for one interview agent phase."""

    action: str
    reason: str
    tool_calls: list[InterviewToolDecision]


@dataclass(frozen=True)
class InterviewQuestionGeneration:
    """Generated next question and model warnings for the workflow response."""

    question: str
    warnings: list[str]
    tool_calls: list[str] = field(default_factory=list)
    tool_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class InterviewAnswerEvaluation:
    """Score and concise oral feedback for one candidate answer."""

    score: int
    feedback: str
    warnings: list[str]
    covered: bool | None = None
    missing_points: list[str] | None = None
    evidence_summary: str | None = None
    next_probe: str | None = None


@dataclass(frozen=True)
class InterviewFinalReflection:
    """Final reflection payload generated when an interview ends."""

    reflection: Reflection
    trace_step: TraceStep


@dataclass(frozen=True)
class InterviewResumeAnalysis:
    """Structured resume analysis used to ground interview planning."""

    structured_resume: dict[str, Any]


@dataclass(frozen=True)
class InterviewBankSearch:
    """Interview bank retrieval results for start planning."""

    exp_items: list[dict[str, Any]]
    q_items: list[dict[str, Any]]
    bank_questions: list[str]
    follow_digest: str
    experience_digest: str
    warnings: list[str]
    knowledge_items: list[dict[str, Any]] | None = None
    knowledge_digest: str = ""
    knowledge_warnings: list[str] | None = None
    knowledge_metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class InterviewOpeningPlan:
    """Opening plan and first question for a new interview."""

    plan_summary: str
    opening_question: str
    questions: list[str]
    warnings: list[str]


@dataclass(frozen=True)
class InterviewAgentStep:
    """Typed result of ``InterviewAgent.decide_step()``."""

    phase: str
    next_action: str
    tool_decisions: list[InterviewToolDecision]
    step_decision: InterviewStepDecision | None
    state: Any

