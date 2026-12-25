from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from .execution_logger import AgentExecutionLogger
from . import working_memory as wm_helpers
from . import session_memory as session_helpers
from . import tool_result_refs as tool_ref_helpers


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class PlanStep:
    tool_name: str
    status: Literal["pending", "running", "completed", "skipped", "failed"] = "pending"
    result_summary: str = ""
    reason: str = ""


@dataclass
class AgentContext:
    # Compatibility fields used by existing API surfaces.
    history: list[dict] = field(default_factory=list)
    candidate: dict | None = None
    resume_text: str | None = None
    active_resume_asset_id: int | None = None
    target_job_id: str | None = None
    # 对话内多轮模拟面试：绑定 backend interview_session.id，进行中时用户下一条消息走 reply 工作流
    active_interview_session_id: int | None = None
    interview_plan_type: str | None = None
    interview_state: dict | None = None
    # 各场面试中实际使用过的「开场第一问」文本，用于下一场换题
    interview_opening_question_history: list[str] = field(default_factory=list)
    completed_workflows: list[str] = field(default_factory=list)
    tool_results: dict[str, Any] = field(default_factory=dict)
    plan: list[PlanStep] = field(default_factory=list)
    current_iteration: int = 0
    session_id: int | None = None
    chat_revision: int | None = field(default=None, init=False, repr=False)
    portrait: dict | None = None
    user_profile: dict | None = None
    profile_user_id: str | None = None
    # Loaded per request only. Never copy expiring notes into serialized sessions.
    memory_notes: list[str] = field(default_factory=list, init=False, repr=False)
    profile_summary: str = ""
    memory_sharing_enabled: bool = True
    profile_write_enabled: bool = True
    logger: AgentExecutionLogger | None = None
    pending_tool_confirmation: dict | None = None

    # Agent-owned structured context.
    conversation_messages: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    observations: list[dict] = field(default_factory=list)
    artifacts: list[dict] = field(default_factory=list)
    active_artifacts: dict[str, str] = field(default_factory=dict)
    memory_summary: str = ""
    # Layer 2 — current session task state (resume/job/interview anchors).
    working_memory: dict[str, Any] = field(default_factory=dict)
    # Layer 3 — compressed session memory for long dialogues.
    session_summary: str = ""
    summary_updated_at: str = ""
    summary_message_count: int = 0
    # Layer P2 — transient cross-session retrieval hits (not persisted).
    retrieved_history_chunks: list[dict[str, Any]] = field(default_factory=list)

    def refresh_working_memory(self) -> dict[str, Any]:
        return wm_helpers.refresh_working_memory(self)

    def working_memory_summary(self) -> str:
        return wm_helpers.working_memory_summary(self)

    def set_active_job_from_match(self, match: dict[str, Any]) -> None:
        wm_helpers.apply_active_job_from_match(self, match)

    def set_session_target_role(self, role: str) -> None:
        wm_helpers.set_session_target_role(self, role)

    def dialogue_message_count(self) -> int:
        return session_helpers.dialogue_message_count(self)

    def maybe_update_session_summary(self, *, use_llm: bool = True) -> bool:
        from ..config import get_settings

        settings = get_settings()
        return session_helpers.maybe_update_session_summary(
            self,
            compress_every_turns=settings.agent_context_compress_every_turns,
            json_threshold_chars=settings.agent_context_json_compress_threshold,
            session_summary_chars=settings.agent_context_session_summary_chars,
            recent_turns=settings.agent_context_recent_turns,
            use_llm=use_llm,
        )

    def add_user_message(self, content: str) -> None:
        self._add_dialogue("user", content)

    # Turn-local ownership flag, deliberately excluded from persisted context.
    defer_assistant_messages: bool = field(default=False, init=False, repr=False)
    aggregate_workflow_results: bool = field(default=False, init=False, repr=False)

    def add_assistant_message(self, content: str) -> None:
        if self.defer_assistant_messages:
            return
        self._add_dialogue("assistant", content)

    def _add_dialogue(self, role: Literal["user", "assistant"], content: str) -> None:
        message = {"role": role, "content": content, "timestamp": _now()}
        self.conversation_messages.append(message)
        self.history.append({"role": role, "content": content})

    def add_tool_result(self, tool_name: str, result: Any) -> None:
        self.tool_results[tool_name] = result
        if tool_name == "generate_resume" and isinstance(result, dict) and result.get("status") == "completed":
            optimized = result.get("optimizedResume") or {}
            markdown = optimized.get("markdown") if isinstance(optimized, dict) else None
            if isinstance(markdown, str) and markdown.strip():
                self.resume_text = markdown
                active_artifact = self.get_active_artifact("resume")
                if active_artifact is not None:
                    active_artifact["content"] = markdown
                self.working_memory["latestOptimizedResumeMarkdown"] = markdown

    def add_tool_call(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        result: Any,
        *,
        success: bool,
        summary: str = "",
    ) -> str:
        self.add_tool_result(tool_name, result)
        call_id = f"tool_{uuid4().hex[:12]}"
        refs = tool_ref_helpers.build_tool_call_refs(tool_name, result, call_id=call_id)
        self.tool_calls.append(
            {
                "id": call_id,
                "tool": tool_name,
                "arguments": self._safe_arguments(arguments),
                "success": success,
                "summary": summary,
                "result": result,
                "artifactRef": refs.get("artifactRef"),
                "rawResultRef": refs.get("rawResultRef"),
                "timestamp": _now(),
            }
        )
        return call_id

    def add_observation(self, text: str, *, tool_call_id: str | None = None, data: dict | None = None) -> None:
        self.observations.append(
            {
                "id": f"obs_{uuid4().hex[:12]}",
                "toolCallId": tool_call_id,
                "text": text,
                "data": data or {},
                "timestamp": _now(),
            }
        )

    def add_artifact(
        self,
        *,
        kind: str,
        title: str | None = None,
        file_name: str | None = None,
        content: str | None = None,
        structured: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        artifact_id: str | None = None,
        active: bool = True,
    ) -> dict:
        artifact = {
            "id": artifact_id or f"{kind}_{uuid4().hex[:12]}",
            "kind": kind,
            "title": title or file_name or kind,
            "fileName": file_name,
            "content": content or "",
            "structured": structured or {},
            "metadata": metadata or {},
            "createdAt": _now(),
            "updatedAt": _now(),
            "charCount": len(content or ""),
        }
        self.artifacts.append(artifact)
        if active:
            self.active_artifacts[kind] = artifact["id"]
            if kind == "resume" and content:
                self.resume_text = content
                raw_asset_id = artifact["metadata"].get("resumeAssetId") or artifact["metadata"].get("assetId")
                try:
                    self.active_resume_asset_id = int(raw_asset_id) if raw_asset_id is not None else self.active_resume_asset_id
                except (TypeError, ValueError):
                    pass
        return artifact

    def list_artifacts(self, kind: str | None = None, include_content: bool = False) -> list[dict]:
        items = []
        for artifact in self.artifacts:
            if kind and artifact.get("kind") != kind:
                continue
            item = dict(artifact)
            if not include_content:
                item.pop("content", None)
                item.pop("structured", None)
            item["active"] = self.active_artifacts.get(str(artifact.get("kind"))) == artifact.get("id")
            items.append(item)
        return items

    def get_artifact(self, artifact_id: str) -> dict | None:
        for artifact in self.artifacts:
            if artifact.get("id") == artifact_id:
                return artifact
        return None

    def get_active_artifact(self, kind: str) -> dict | None:
        artifact_id = self.active_artifacts.get(kind)
        if artifact_id:
            return self.get_artifact(artifact_id)
        for artifact in reversed(self.artifacts):
            if artifact.get("kind") == kind:
                return artifact
        return None

    def active_resume_text(self) -> str | None:
        artifact = self.get_active_artifact("resume")
        if artifact and artifact.get("content"):
            return str(artifact["content"])
        return self.resume_text

    def get_tool_result(self, tool_name: str) -> Any | None:
        return self.tool_results.get(tool_name)

    def mark_workflow_completed(self, workflow: str) -> None:
        if workflow not in self.completed_workflows:
            self.completed_workflows.append(workflow)

    def update_plan(self, steps: list[str]) -> None:
        self.plan = [PlanStep(tool_name=s) for s in steps]

    def mark_step_status(
        self,
        tool_name: str,
        status: Literal["pending", "running", "completed", "skipped", "failed"],
        reason: str = "",
    ) -> None:
        for step in self.plan:
            if step.tool_name == tool_name:
                step.status = status
                step.reason = reason
                break

    def get_pending_steps(self) -> list[PlanStep]:
        return [s for s in self.plan if s.status == "pending"]

    def get_remaining_plan_names(self) -> list[str]:
        return [s.tool_name for s in self.plan if s.status == "pending"]

    def adjust_plan(self, new_plan_names: list[str]) -> None:
        completed = [s for s in self.plan if s.status in ("completed", "skipped")]
        self.plan = completed + [PlanStep(tool_name=n) for n in new_plan_names]

    def context_summary(self) -> str:
        parts: list[str] = []
        wm_text = self.working_memory_summary()
        if wm_text and wm_text != "No active working memory yet.":
            parts.append(f"Working memory: {wm_text}")
        if self.memory_summary:
            parts.append(f"Memory: {self.memory_summary[:500]}")
        if self.user_profile:
            parts.append("User profile: " + self._profile_summary_block())
        if self.candidate:
            name = self.candidate.get("name", "同学")
            role = self.candidate.get("targetRole", "")
            skills = self.candidate.get("skills", [])
            parts.append(f"Candidate: {name}; target role: {role or 'not specified'}")
            if skills:
                parts.append(f"Skills: {', '.join(map(str, skills[:8]))}")
        if self.portrait:
            portrait_bits = []
            if self.portrait.get("summary"):
                portrait_bits.append(str(self.portrait["summary"])[:240])
            if self.portrait.get("targetRoles"):
                portrait_bits.append("target roles: " + ", ".join(self.portrait["targetRoles"][:5]))
            if self.portrait.get("skills"):
                portrait_bits.append("portrait skills: " + ", ".join(self.portrait["skills"][:8]))
            if portrait_bits:
                parts.append("Portrait: " + " | ".join(portrait_bits))
        if self.profile_summary:
            parts.append(f"Profile summary: {self.profile_summary[:500]}")
        resume = self.get_active_artifact("resume")
        if resume:
            parts.append(
                f"Active resume artifact: {resume.get('id')} ({resume.get('fileName') or resume.get('title')}, "
                f"{resume.get('charCount', 0)} chars). Use read_artifact if exact content is needed."
            )
        elif self.resume_text:
            parts.append(f"Resume text available ({len(self.resume_text)} chars)")
        if self.target_job_id:
            parts.append(f"Target job id: {self.target_job_id}")
        if self.active_interview_session_id:
            parts.append(
                f"Active mock interview session id: {self.active_interview_session_id} "
                "(user should type answers here until they say 退出面试/结束面试)"
            )
        if self.plan:
            plan_str = " -> ".join(
                f"[{s.tool_name}]" if s.status == "completed" else f"{s.tool_name}:{s.status}"
                for s in self.plan
            )
            parts.append(f"Plan: {plan_str}")
        if self.completed_workflows:
            parts.append(f"Completed workflows: {', '.join(self.completed_workflows)}")
        recent_tools = self.tool_calls[-3:]
        if recent_tools:
            parts.append(
                "Recent tool calls: "
                + " | ".join(f"{c.get('tool')} ({'ok' if c.get('success') else 'failed'}): {c.get('summary', '')}" for c in recent_tools)
            )
        return "\n".join(parts) if parts else "No persisted context yet. This is the beginning of the session."

    def _profile_summary_block(self) -> str:
        profile = self.user_profile or {}
        summary_parts: list[str] = []
        basic_info = profile.get("basicInfo") or {}
        career_goals = profile.get("careerGoals") or {}
        if basic_info.get("name"):
            summary_parts.append(f"name={basic_info['name']}")
        if career_goals.get("targetRoles"):
            summary_parts.append("target roles: " + ", ".join(map(str, career_goals.get("targetRoles", [])[:5])))
        if career_goals.get("preferredCities"):
            summary_parts.append("cities: " + ", ".join(map(str, career_goals.get("preferredCities", [])[:5])))
        if profile.get("skills"):
            summary_parts.append("skills: " + ", ".join(map(str, profile.get("skills", [])[:8])))
        if profile.get("strengths"):
            summary_parts.append("strengths: " + ", ".join(map(str, profile.get("strengths", [])[:5])))
        if profile.get("weaknesses"):
            summary_parts.append("weaknesses: " + ", ".join(map(str, profile.get("weaknesses", [])[:5])))
        if profile.get("interviewWeakPoints"):
            summary_parts.append("interview weak points: " + ", ".join(map(str, profile.get("interviewWeakPoints", [])[:5])))
        if profile.get("resumeIssues"):
            summary_parts.append("resume issues: " + ", ".join(map(str, profile.get("resumeIssues", [])[:5])))
        if profile.get("memorySummary"):
            summary_parts.append(str(profile.get("memorySummary"))[:240])
        return " | ".join(summary_parts) if summary_parts else "available"

    def recent_history(self, limit: int = 8) -> list[dict]:
        source = self.conversation_messages or self.history
        filtered = [
            {"role": item.get("role"), "content": item.get("content", "")}
            for item in source
            if item.get("role") in {"user", "assistant"}
            and item.get("content")
            and not str(item.get("content")).startswith("[Observation]")
        ]
        return filtered[-limit:] if len(filtered) > limit else filtered

    def to_messages(self, limit: int = 10) -> list[dict]:
        return self.recent_history(limit)

    def to_dict(self) -> dict:
        self.refresh_working_memory()
        return {
            "schema_version": 2,
            "history": self.history,
            "conversation_messages": self.conversation_messages,
            "tool_calls": self.tool_calls,
            "observations": self.observations,
            "artifacts": self.artifacts,
            "active_artifacts": self.active_artifacts,
            "memory_summary": self.memory_summary,
            "working_memory": self.working_memory,
            "session_summary": self.session_summary,
            "summary_updated_at": self.summary_updated_at,
            "summary_message_count": self.summary_message_count,
            "candidate": self.candidate,
            "resume_text": self.resume_text,
            "active_resume_asset_id": self.active_resume_asset_id,
            "target_job_id": self.target_job_id,
            "active_interview_session_id": self.active_interview_session_id,
            "interview_plan_type": self.interview_plan_type,
            "interview_state": self.interview_state,
            "interview_opening_question_history": self.interview_opening_question_history,
            "completed_workflows": self.completed_workflows,
            "tool_results": self.tool_results,
            "plan": [step.__dict__ for step in self.plan],
            "current_iteration": self.current_iteration,
            "session_id": self.session_id,
            "portrait": self.portrait,
            "user_profile": self.user_profile,
            "profile_user_id": self.profile_user_id,
            "profile_summary": self.profile_summary,
            "memory_sharing_enabled": self.memory_sharing_enabled,
            "profile_write_enabled": self.profile_write_enabled,
            "pending_tool_confirmation": self.pending_tool_confirmation,
        }

    @classmethod
    def from_dict(cls, payload: dict) -> "AgentContext":
        opening_hist = payload.get("interview_opening_question_history")
        context = cls(
            history=payload.get("history") or [],
            conversation_messages=payload.get("conversation_messages") or [],
            tool_calls=payload.get("tool_calls") or [],
            observations=payload.get("observations") or [],
            artifacts=payload.get("artifacts") or [],
            active_artifacts=payload.get("active_artifacts") or {},
            memory_summary=payload.get("memory_summary") or "",
            working_memory=payload.get("working_memory") or {},
            session_summary=payload.get("session_summary") or "",
            summary_updated_at=payload.get("summary_updated_at") or "",
            summary_message_count=int(payload.get("summary_message_count") or 0),
            candidate=payload.get("candidate"),
            resume_text=payload.get("resume_text"),
            active_resume_asset_id=payload.get("active_resume_asset_id"),
            target_job_id=payload.get("target_job_id"),
            active_interview_session_id=payload.get("active_interview_session_id"),
            interview_plan_type=payload.get("interview_plan_type"),
            interview_state=payload.get("interview_state") if isinstance(payload.get("interview_state"), dict) else None,
            interview_opening_question_history=list(opening_hist) if isinstance(opening_hist, list) else [],
            completed_workflows=payload.get("completed_workflows") or [],
            tool_results=payload.get("tool_results") or {},
            current_iteration=payload.get("current_iteration") or 0,
            session_id=payload.get("session_id"),
            portrait=payload.get("portrait"),
            user_profile=payload.get("user_profile"),
            profile_user_id=payload.get("profile_user_id") or payload.get("profileUserId"),
            profile_summary=payload.get("profile_summary") or "",
            memory_sharing_enabled=bool(payload.get("memory_sharing_enabled", True)),
            profile_write_enabled=bool(payload.get("profile_write_enabled", True)),
            pending_tool_confirmation=payload.get("pending_tool_confirmation"),
        )
        context.plan = [PlanStep(**item) for item in payload.get("plan", []) if isinstance(item, dict)]
        context._migrate_legacy_context()
        context.refresh_working_memory()
        return context

    def _migrate_legacy_context(self) -> None:
        if not self.conversation_messages and self.history:
            for item in self.history:
                role = item.get("role")
                content = item.get("content")
                if role in {"user", "assistant"} and content and not str(content).startswith("[Observation]"):
                    self.conversation_messages.append({"role": role, "content": content, "timestamp": item.get("timestamp") or _now()})
                elif role == "assistant" and str(content).startswith("[Observation]"):
                    self.add_observation(str(content).removeprefix("[Observation]").strip())
        if self.resume_text and not self.get_active_artifact("resume"):
            self.add_artifact(
                kind="resume",
                title="Imported resume text",
                content=self.resume_text,
                metadata={"source": "legacy_context"},
                active=True,
            )
        if self.active_resume_asset_id is None:
            artifact = self.get_active_artifact("resume")
            metadata = artifact.get("metadata") if isinstance(artifact, dict) else None
            if isinstance(metadata, dict):
                raw_asset_id = metadata.get("resumeAssetId") or metadata.get("assetId")
                try:
                    self.active_resume_asset_id = int(raw_asset_id) if raw_asset_id is not None else None
                except (TypeError, ValueError):
                    self.active_resume_asset_id = None

    def _safe_arguments(self, arguments: dict[str, Any]) -> dict[str, Any]:
        safe = dict(arguments)
        if "resume_text" in safe:
            safe["resume_text"] = f"<resume text omitted; {len(str(arguments.get('resume_text') or ''))} chars>"
        return safe
