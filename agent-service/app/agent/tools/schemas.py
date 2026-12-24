from __future__ import annotations


MATCH_TOOL_SCHEMA = {
    "type": "object",
    "description": (
        "Profile/resume-based job matching and ranking. Use this when the user asks to recommend, "
        "match, rank, or score jobs for them based on their profile/resume/preferences. Do not use "
        "as a pure job search/retrieval tool for explicit company/city/role conditions unless the "
        "user also asks for fit or ranking."
    ),
    "properties": {
        "candidate": {"type": "object", "description": "Candidate profile. Optional when session_id has enough context."},
        "resume_text": {"type": "string", "description": "Optional resume text. Omit to use the session active/latest draft."},
        "target_role": {"type": "string", "description": "Optional role to narrow matching when the user gives one; leave empty for open-ended profile/resume matching."},
        "preferred_city": {"type": "string", "description": "Optional city to narrow matching when explicitly requested."},
        "use_external_jobs": {"type": "boolean", "description": "Whether matching may include external job sources after profile/resume fit scoring.", "default": True},
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "limit": {"type": "integer", "description": "Max returned jobs (server enforces a minimum).", "default": 15},
    },
}

RESUME_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "candidate": {"type": "object", "description": "Candidate profile. Optional when session_id has enough context."},
        "resume_text": {"type": "string", "description": "Resume text. Prefer session context instead of passing this manually."},
        "target_job_id": {"type": "string", "description": "Target job id."},
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "job_snapshot": {"type": "object", "description": "Optional JobSnapshot dict (summaryOrJD, jobRef) from match/JD fetch."},
        "phase": {"type": "string", "description": "Workflow phase: 'draft' to generate review items, 'finalize' to apply decisions and build final resume.", "enum": ["draft", "finalize"], "default": "draft"},
        "reviewSessionId": {"type": "string", "description": "Review session id from draft response. Required for finalize phase."},
        "modification_request": {"type": "string", "description": "User current revision instruction when editing an existing resume, e.g. simplify a project or emphasize Redis."},
        "supplement_text": {"type": "string", "description": "New factual project/experience details explicitly provided by the user in chat."},
    },
}

INTERVIEW_TOOL_SCHEMA = {
    "type": "object",
    "description": (
        "Launch a mock interview. Fill arguments from the user's request and session context. "
        "Use explicit user-confirmed settings when present; otherwise infer a recommended interview type, "
        "round count, focus areas, target company, and target role from context without inventing missing facts."
    ),
    "properties": {
        "candidate": {"type": "object", "description": "Candidate profile. Optional when session_id has enough context."},
        "target_job_id": {"type": "string", "description": "Target job id."},
        "resume_text": {"type": "string", "description": "Resume text. Prefer session context instead of passing this manually."},
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "rounds": {"type": "integer", "description": "Interview direction count / main rounds. Prefer 5-10 unless user specifies otherwise.", "default": 7},
        "interviewType": {
            "type": "string",
            "enum": ["simple", "project_deep_dive", "technical_basic", "behavioral", "system_design", "custom"],
            "description": "Recommended interview type. Use technical_basic for fundamentals, project_deep_dive for project depth, behavioral for behavior, system_design for architecture, simple for general practice, custom only for explicit custom rules.",
        },
        "focusInstructions": {"type": "array", "items": {"type": "string"}, "description": "Concrete focus areas, weak points, topics, target company context, or JD-specific concerns."},
        "customInstructions": {"type": "string", "description": "Optional interviewer style or special constraints explicitly requested by the user."},
        "useInterviewMemory": {"type": "boolean", "description": "Whether this interview should use long-term memory/profile context when the user confirms it.", "default": True},
        "recommendationReason": {"type": "string", "description": "Short reason for the recommended interview type."},
        "targetCompany": {"type": "string", "description": "Optional target company name mentioned by the user."},
        "targetRole": {"type": "string", "description": "Optional target role mentioned by the user."},
    },
}

SEARCH_TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Search query."},
        "preferred_skills": {"type": "array", "items": {"type": "string"}, "description": "Preferred skills."},
        "candidate": {"type": "object", "description": "Candidate profile. Optional."},
        "resume_text": {"type": "string", "description": "Resume text. Prefer session context."},
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "limit": {"type": "integer", "description": "Max returned jobs (server enforces a minimum).", "default": 15},
        "preferred_city": {"type": "string", "description": "Preferred city for job search (e.g. 北京, 南京)."},
    },
}

GET_JOB_DETAIL_SCHEMA = {
    "type": "object",
    "properties": {
        "job_id": {"type": "string", "description": "Local jobs.json id (legacy)."},
        "provider": {"type": "string", "description": "Source provider, e.g. local or mock-external."},
        "provider_job_id": {"type": "string", "description": "Provider-internal job id."},
        "canonical_job_id": {"type": "string", "description": "Stable canonical id (sha256:...)."},
    },
    "description": "Provide job_id (local), OR canonical_job_id, OR provider + provider_job_id.",
}

FETCH_JOB_JD_SCHEMA = GET_JOB_DETAIL_SCHEMA

ZIZAI_APPLY_SCHEMA = {
    "type": "object",
    "properties": {
        "work_pin": {"type": "string", "description": "自在招聘职位唯一码 workPin（来自 search_external_jobs / get-job-list）。"},
    },
    "required": ["work_pin"],
}

SEARCH_EXTERNAL_JOBS_SCHEMA = {
    "type": "object",
    "description": (
        "Condition-based external job retrieval. Use this when the user asks to find/list/search "
        "openings with explicit role, company, city, industry, stack, salary, or other search "
        "conditions. It retrieves jobs; it does not score personal fit unless paired with match_jobs."
    ),
    "properties": {
        "query": {"type": "string", "description": "Concrete job search query from explicit target conditions or resolved context; do not pass the whole compound request."},
        "preferred_skills": {"type": "array", "items": {"type": "string"}, "description": "Explicit skill filters for job retrieval."},
        "candidate": {"type": "object", "description": "Candidate profile. Usually unnecessary for pure retrieval."},
        "resume_text": {"type": "string", "description": "Resume text. Usually unnecessary for pure retrieval."},
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "limit": {"type": "integer", "description": "Max returned jobs (server enforces a minimum).", "default": 15},
        "preferred_city": {"type": "string", "description": "Preferred city for job search (e.g. 北京, 南京)."},
    },
}

SEARCH_INTERVIEW_EXPERIENCES_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Keywords: company, stack, or interview topic."},
        "company": {"type": "string", "description": "Optional company name filter."},
        "role": {"type": "string", "description": "Optional role keyword filter."},
        "candidate": {"type": "object"},
        "resume_text": {"type": "string"},
        "session_id": {"type": "integer"},
        "limit": {"type": "integer", "default": 8},
    },
}

SEARCH_INTERVIEW_QUESTIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Keywords for question search."},
        "topic": {"type": "string", "description": "Optional topic filter, e.g. Spring, RAG."},
        "candidate": {"type": "object"},
        "resume_text": {"type": "string"},
        "session_id": {"type": "integer"},
        "limit": {"type": "integer", "default": 10},
    },
}

SEARCH_INTERVIEW_KNOWLEDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Interview-specific knowledge query. Include role, interview type, stage, and topic.",
        },
        "stage": {
            "type": "string",
            "enum": ["plan", "question", "evaluation", "review"],
            "description": "Interview stage where the knowledge will be used.",
        },
        "interviewType": {
            "type": "string",
            "description": "Interview type, e.g. technical_basic, project_deep_dive, behavioral, system_design.",
        },
        "targetRole": {"type": "string", "description": "Target role for the interview."},
        "targetCompany": {"type": "string", "description": "Optional target company."},
        "focus": {"type": "array", "items": {"type": "string"}, "description": "Optional focus areas or weak points."},
        "collection": {
            "type": "string",
            "description": "Optional knowledge collection name. Omit or empty to search all enabled interview knowledge databases.",
        },
        "top_k": {"type": "integer", "description": "Max returned chunks.", "default": 3},
    },
    "required": ["query"],
}

SEARCH_KNOWLEDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Knowledge-base search query. Use the user's technical question directly."},
        "collection": {
            "type": "string",
            "description": "Optional knowledge collection name. Omit or pass empty to search all enabled knowledge databases.",
        },
        "top_k": {"type": "integer", "description": "Max returned chunks across searched collections.", "default": 5},
    },
    "required": ["query"],
}

READ_PORTRAIT_SCHEMA = {
    "type": "object",
    "properties": {
        "candidate_id": {"type": "integer", "description": "Candidate profile id."},
        "session_id": {"type": "integer", "description": "Conversation session id."},
    },
}

WEB_SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "description": "Web search query. Be specific and include relevant keywords."},
        "max_results": {"type": "integer", "description": "Max results (1-10).", "default": 5},
        "search_depth": {"type": "string", "enum": ["basic", "advanced"], "description": "basic=faster, advanced=more thorough."},
        "include_domains": {"type": "array", "items": {"type": "string"}, "description": "Optional domain whitelist."},
        "topic": {"type": "string", "enum": ["general", "news"], "description": "general or news."},
    },
    "required": ["query"],
}

WEB_FETCH_SCHEMA = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "description": "要抓取的网页 URL。用户已提供 URL 时应直接使用；如果没有 URL，可先通过 web_search 发现相关页面。"},
    },
    "required": ["url"],
}

GET_CURRENT_DATE_SCHEMA = {
    "type": "object",
    "properties": {
        "format": {
            "type": "string",
            "enum": ["iso", "readable", "timestamp"],
            "default": "readable",
            "description": "Output format: iso (2026-06-05), readable (2026年6月5日), timestamp (Unix seconds).",
        },
    },
}

READ_USER_PROFILE_SCHEMA = {
    "type": "object",
    "properties": {
        "user_id": {"type": "string", "description": "Persistent user id.", "default": "default-user"},
    },
}

PROPOSE_PROFILE_UPDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "user_id": {"type": "string", "default": "default-user"},
        "session_id": {"type": "integer"},
        "tool_call_id": {"type": "string"},
        "operation": {"type": "string", "enum": ["add", "update", "remove", "merge", "confirm"]},
        "path": {
            "type": "string",
            "description": (
                "Profile field path (dot-separated). Allowed: "
                "skills, strengths, weaknesses, interviewWeakPoints, interviewWeakPointItems, "
                "resumeIssues, memorySummary, memorySummaryStructured, updatedAt, "
                "basicInfo.name, basicInfo.email, basicInfo.phone, basicInfo.education, "
                "careerGoals.targetRoles, careerGoals.targetCompanies, "
                "careerGoals.preferredCities, careerGoals.preferredIndustries. "
                "Pass only stable user facts for propose_profile_update; when profile write is enabled it saves immediately. "
                "user facts. New values for target roles, companies, cities, industries, skills, "
                "strengths, weaknesses, resume issues, and education should be arrays; name and "
                "memorySummary should be strings."
            ),
        },
        "old_value": {},
        "new_value": {},
        "reason": {"type": "string"},
        "evidence": {"type": "array", "items": {"type": "string"}},
        "confidence": {"type": "number"},
    },
    "required": ["operation", "path"],
}

COMMIT_PROFILE_UPDATE_SCHEMA = PROPOSE_PROFILE_UPDATE_SCHEMA

UPDATE_PORTRAIT_SCHEMA = {
    "type": "object",
    "properties": {
        "candidate_id": {"type": "integer", "description": "Candidate profile id."},
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "summary": {"type": "string", "description": "Short user portrait summary."},
        "skills": {"type": "array", "items": {"type": "string"}},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "weak_points": {"type": "array", "items": {"type": "string"}},
        "target_roles": {"type": "array", "items": {"type": "string"}},
    },
}

LIST_ARTIFACTS_SCHEMA = {
    "type": "object",
    "properties": {
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "kind": {"type": "string", "description": "Optional artifact kind, for example resume."},
    },
    "required": ["session_id"],
}

READ_ARTIFACT_SCHEMA = {
    "type": "object",
    "properties": {
        "session_id": {"type": "integer", "description": "Conversation session id."},
        "artifact_id": {"type": "string", "description": "Artifact id returned by list_artifacts."},
    },
    "required": ["session_id", "artifact_id"],
}
