from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..config import get_settings
from .context import AgentContext
from .registry import ToolRegistry


class AgentContextAdapter(Protocol):
    def resolve_tool_arguments(self, tool_name: str, args: dict, context: Any) -> dict:
        ...

    def default_tool_arguments(
        self,
        tool_name: str,
        context: Any,
        *,
        message: str | None = None,
        registry: ToolRegistry | None = None,
        infer_query: Any | None = None,
        extract_url: Any | None = None,
    ) -> dict:
        ...


class ChatContextAdapter:
    """Resolve tool arguments from the chat AgentContext.

    This owns the context-to-tool-parameter policy for Chat Agent. The orchestrator
    remains responsible for deciding which tool to call.
    """

    def resolve_tool_arguments(self, tool_name: str, args: dict, context: AgentContext) -> dict:
        resolved = dict(args)
        candidate = self.candidate(context)
        # 防守：LLM 可能把 candidate 传成字符串而非对象，清掉后由上下文补全。
        if "candidate" in resolved and not isinstance(resolved["candidate"], dict):
            resolved.pop("candidate", None)
        if candidate and "candidate" not in resolved:
            resolved["candidate"] = candidate
        resume_text = context.active_resume_text()
        if resume_text and "resume_text" not in resolved:
            resolved["resume_text"] = resume_text
        if context.target_job_id and "target_job_id" not in resolved:
            resolved["target_job_id"] = context.target_job_id
        if "session_id" in resolved:
            del resolved["session_id"]
        if context.session_id is not None:
            resolved["session_id"] = context.session_id
        if tool_name in {"search_external_jobs", "search_jobs"} and resolved.get("query"):
            query = str(resolved["query"]).strip()
            if len(query) <= 24:
                from .session_target_role import clean_target_role_text, is_plausible_target_role

                clean_q = clean_target_role_text(query)
                if clean_q and is_plausible_target_role(clean_q):
                    resolved["query"] = clean_q
        self._apply_list_limit(tool_name, resolved)
        return resolved

    def default_tool_arguments(
        self,
        tool_name: str,
        context: AgentContext,
        *,
        message: str | None = None,
        registry: ToolRegistry | None = None,
        infer_query: Any | None = None,
        extract_url: Any | None = None,
    ) -> dict:
        args: dict = {}
        candidate = self.candidate(context)
        if candidate:
            args["candidate"] = candidate
        resume_text = context.active_resume_text()
        if resume_text:
            args["resume_text"] = resume_text
        if context.target_job_id:
            args["target_job_id"] = context.target_job_id
        if context.session_id is not None:
            args["session_id"] = context.session_id

        if registry is None or not registry.has(tool_name):
            return args

        tool = registry.get(tool_name)
        required = tool.parameters.get("required", [])
        props = tool.parameters.get("properties", {})
        for prop_name in required:
            if prop_name in args:
                continue
            if prop_name == "target_role" and context.candidate:
                args["target_role"] = context.candidate.get("targetRole", "")
            elif prop_name == "url" and extract_url:
                args["url"] = extract_url(message or "")
            elif prop_name == "query" and infer_query:
                args["query"] = infer_query(tool_name, context, message or "")
            elif prop_name == "message" and context.history:
                last_user = [m for m in context.history if m["role"] == "user"]
                if last_user:
                    args["message"] = last_user[-1]["content"]

        for prop_name, prop_schema in props.items():
            if prop_name not in args and "default" in prop_schema:
                args[prop_name] = prop_schema["default"]
        return args

    def candidate(self, context: AgentContext) -> dict | None:
        wm = context.working_memory or {}
        session_role = str(wm.get("targetRole") or "").strip()
        session_override = bool(wm.get("sessionTargetRoleOverride"))

        candidate = context.candidate or self.candidate_from_portrait(context)
        if candidate and context.user_profile:
            profile_candidate = self.candidate_from_profile(context)
            candidate = self.merge_candidates(profile_candidate, candidate) if profile_candidate else candidate

        if candidate and session_role and session_override:
            candidate = dict(candidate)
            candidate["targetRole"] = session_role
        elif candidate and session_role:
            profile_roles = (context.user_profile or {}).get("careerGoals", {}).get("targetRoles") or []
            profile_role = str(profile_roles[0] if profile_roles else "").strip()
            if profile_role and session_role != profile_role:
                candidate = dict(candidate)
                candidate["targetRole"] = session_role

        if candidate:
            context.candidate = candidate
        return candidate

    def candidate_from_profile(self, context: AgentContext) -> dict | None:
        profile = context.user_profile or {}
        if not profile:
            return None
        basic = profile.get("basicInfo") or {}
        goals = profile.get("careerGoals") or {}
        skills = profile.get("skills") or []
        summary = profile.get("memorySummary") or ""
        target_roles = goals.get("targetRoles") or []
        preferred_cities = goals.get("preferredCities") or []
        return {
            "name": basic.get("name") or "同学",
            "targetRole": target_roles[0] if target_roles else "",
            "summary": summary,
            "skills": skills,
            "projects": [],
            "preferredCity": preferred_cities[0] if preferred_cities else None,
            "experienceLevel": basic.get("experienceLevel") or None,
        }

    def merge_candidates(self, primary: dict | None, secondary: dict | None) -> dict | None:
        if not primary and not secondary:
            return None
        merged = dict(primary or {})
        secondary = secondary or {}
        if not merged.get("name"):
            merged["name"] = secondary.get("name") or "同学"
        if not merged.get("targetRole"):
            merged["targetRole"] = secondary.get("targetRole") or ""
        merged["summary"] = merged.get("summary") or secondary.get("summary") or ""
        sec_skills = [s for s in (secondary.get("skills") or []) if str(s).strip()]
        if sec_skills:
            merged["skills"] = list(dict.fromkeys(sec_skills))
        else:
            merged["skills"] = list(dict.fromkeys([*(merged.get("skills") or []), *sec_skills]))
        sec_projects = [p for p in (secondary.get("projects") or []) if str(p).strip()]
        if sec_projects:
            merged["projects"] = list(dict.fromkeys(sec_projects))
        else:
            merged["projects"] = list(dict.fromkeys([*(merged.get("projects") or []), *sec_projects]))
        if not merged.get("preferredCity"):
            merged["preferredCity"] = secondary.get("preferredCity") or secondary.get("preferred_city")
        if not merged.get("experienceLevel"):
            merged["experienceLevel"] = secondary.get("experienceLevel") or secondary.get("experience_level")
        return merged

    def candidate_from_portrait(self, context: AgentContext) -> dict | None:
        portrait = context.portrait
        if not isinstance(portrait, dict):
            portrait = {}
        profile = context.user_profile or {}
        if not portrait and not profile:
            return None
        skills = list(portrait.get("skills") or []) or list(profile.get("skills") or [])
        target_roles = portrait.get("targetRoles") or portrait.get("target_roles") or []
        if not target_roles:
            target_roles = (profile.get("careerGoals") or {}).get("targetRoles") or []
        summary = portrait.get("summary") or profile.get("memorySummary") or ""
        name = (profile.get("basicInfo") or {}).get("name") or "同学"
        if not skills and not target_roles and not summary:
            return None
        candidate = {
            "name": name,
            "targetRole": target_roles[0] if target_roles else "",
            "summary": summary,
            "skills": skills,
            "projects": [],
        }
        preferred_city = portrait.get("preferredCity") or portrait.get("preferred_city") or None
        if not preferred_city:
            preferred_cities = (profile.get("careerGoals") or {}).get("preferredCities") or []
            preferred_city = preferred_cities[0] if preferred_cities else None
        if preferred_city:
            candidate["preferredCity"] = preferred_city
        exp = (profile.get("basicInfo") or {}).get("experienceLevel")
        if exp:
            candidate["experienceLevel"] = exp
        context.candidate = candidate
        return candidate

    def infer_search_query(self, context: AgentContext, message: str | None = None) -> str:
        from .tools import _infer_job_query

        return _infer_job_query(
            context.candidate,
            context.active_resume_text(),
            None,
            message=message,
            working_memory=context.working_memory,
        )

    def _apply_list_limit(self, tool_name: str, resolved: dict) -> None:
        settings = get_settings()
        min_list = max(1, int(getattr(settings, "agent_jobs_list_min_limit", 15)))
        if tool_name in ("match_jobs", "search_jobs", "search_external_jobs"):
            lim = resolved.get("limit")
            try:
                lim_i = int(lim) if lim is not None else 0
            except (TypeError, ValueError):
                lim_i = 0
            resolved["limit"] = max(min_list, lim_i) if lim_i else min_list


@dataclass
class InterviewContext:
    candidate: dict | None = None
    resume_text: str | None = None
    target_job_id: str | None = None
    session_id: int | None = None
    topic: str | None = None
    asked_questions: list[str] = field(default_factory=list)


class InterviewContextAdapter:
    def resolve_tool_arguments(self, tool_name: str, args: dict, context: InterviewContext) -> dict:
        resolved = dict(args)
        if context.candidate and "candidate" not in resolved:
            resolved["candidate"] = context.candidate
        if context.resume_text and "resume_text" not in resolved:
            resolved["resume_text"] = context.resume_text
        if context.target_job_id and "target_job_id" not in resolved:
            resolved["target_job_id"] = context.target_job_id
        if context.session_id is not None:
            resolved["session_id"] = context.session_id
        if tool_name in {"search_interview_questions", "search_interview_experiences"}:
            resolved.setdefault("limit", 10)
            if context.topic and "query" not in resolved:
                role = (context.candidate or {}).get("targetRole") or ""
                resolved["query"] = " ".join(part for part in [role, context.topic] if part).strip() or context.topic
        return resolved

    def default_tool_arguments(
        self,
        tool_name: str,
        context: InterviewContext,
        *,
        message: str | None = None,
        registry: ToolRegistry | None = None,
        infer_query: Any | None = None,
        extract_url: Any | None = None,
    ) -> dict:
        return self.resolve_tool_arguments(tool_name, {}, context)

