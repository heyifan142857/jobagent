"""Compatibility imports for existing callers."""

from ...domain_tools.resume import ProjectEntry
from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeClarification,
    ResumeModification,
    ResumeRequest,
    ResumeResponse,
    ResumeVariant,
    StructuredResume,
)
from ...tools import ResumeOutline, build_resume_outline, search_external_jobs
from .ats import (
    _ats_keywords,
    _ats_keywords_with_llm,
)
from .clarification import (
    _apply_clarifications,
    _check_missing_projects,
    _make_input_request,
    _optimization_plan,
    _project_answers,
)
from .corrections import (
    _METRIC_PATTERN,
    _correct_tone_issues,
    _enrich_vague_content,
)
from .delivery import (
    _fact_review_item_id,
    _iter_auto_delivery_events,
    _prune_empty_label_bullets,
)
from .draft import (
    _iter_draft_events,
)
from .fact_checker import (
    _CONTRADICT_TECH_ALTERNATIVES,
    _audit_facts,
    _claim_contradicts_corpus,
    _extract_claims,
    _fact_check_optimized,
    _fact_check_risk_level,
    _has_related_claim_context,
    _lookup_original_text,
    _normalize_text_for_match,
    _partial_qualitative_match,
    _verify_claim,
)
from .finalize import (
    _iter_final_report,
    _iter_finalize_events,
)
from .gap_analysis import (
    _contains_skill,
    _gap_analysis,
    _gap_analysis_with_llm,
    _job_description_analysis,
    _job_description_analysis_with_llm,
)
from .jobs import (
    _auto_external_job_snapshot,
    _effective_job_context_for_resume,
    _job_snapshot_from_external_job,
    _select_external_job_for_resume,
    _target_job_context,
)
from .orchestrator import (
    iter_resume_events,
    run_resume,
)
from .parser import (
    _clean_item,
    _completed_step,
    _extract_json_object,
    _json_int,
    _json_list,
    _parse_suggestions,
    _project_highlights,
    _running_step,
    _unique,
)
from .patterns import (
    METRIC_PATTERN,
    SUMMARY_PROJECT_SIGNALS,
    SUMMARY_SECTION_SIGNALS,
    SUMMARY_SELF_TRAITS,
    TONE_ARROGANT_COMPARISON,
    TONE_DEFENSIVE,
    TONE_ENTITLED,
    TONE_INFORMAL_FILLER,
    TONE_SELF_AGGRANDIZEMENT,
    TONE_UNPROFESSIONAL_JUDGMENT,
    VAGUE_CLICHE_PATTERNS,
    VAGUE_GENERIC_PROJECT,
    VAGUE_MISSING_SPECIFICS,
    VAGUE_NO_METRIC_PATTERNS,
    VAGUE_SKILL_PATTERNS,
    VAGUE_VERB_PATTERNS,
    WEAK_PATTERNS,
)
from .quality import (
    _default_suggestions,
    _expression_references,
    _merge_user_supplements,
    _quality_checks,
    _quality_checks_with_llm,
    _supplement_project_lines,
)
from .rendering import (
    _allowed_bold_line,
    _build_base_resume,
    _build_optimized_resume,
    _build_optimized_resume_with_sections,
    _build_targeted_resume,
    _child_engine,
    _final_review,
    _merge_fragment_project_names,
    _polish_markdown_with_llm,
    _render_base_education,
    _render_base_internships,
    _render_base_projects,
    _render_base_skills,
    _render_targeted_internships,
    _render_targeted_projects,
    _render_targeted_skills,
    _resume_header,
    _skill_line,
)
from .review_edits import (
    _apply_review_decisions,
    _bullet_body,
    _edit_line,
    _replace_bullet_body,
    _replace_review_text,
    _rewrite_bullet_with_supplement,
)
from .reviewer import (
    ENRICH_SYSTEM_PROMPT,
    QUALITATIVE_CLAIM_GROUPS,
    TONE_CONFIDENCE_MAP,
    TONE_CORRECT_SYSTEM_PROMPT,
    TONE_DETECT_SYSTEM_PROMPT,
    TONE_PATTERN_GROUPS,
    TONE_SUGGESTION_MAP,
    VAGUE_DETECT_SYSTEM_PROMPT,
    _apply_typo_fixes,
    _detect_tone_heuristic,
    _detect_tone_issues,
    _detect_typos,
    _detect_vague_content,
    _detect_vague_heuristic,
    _infer_section_from_line,
    _tone_checks_from_dicts,
)
from .rewriter import (
    _append_modification,
    _batch_project_descriptions,
    _batch_rewrite_bullets,
    _batch_skill_descriptions,
    _has_metric,
    _looks_like_personal_profile,
    _looks_like_project_description,
    _modification_reason,
    _render_education_section,
    _render_opt_internships,
    _render_opt_projects,
    _render_skills_section,
    _render_summary,
    _sanitize_text,
    _verify_bullet_rewrites,
)
from .scoring import (
    _QUESTION_COPY,
    _score_breakdown,
)
from .state import (
    _DRAFT_SESSION_TTL_SECONDS,
    _draft_sessions,
    _evict_expired_drafts,
    _load_draft_state,
    _store_draft_state,
)
