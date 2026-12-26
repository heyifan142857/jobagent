import hashlib
import re

from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeEnrichment,
    ResumeFactCheck,
    ResumeGapAnalysis,
    ResumeModification,
    ResumeResponse,
    ResumeScoreBreakdown,
    ResumeToneCheck,
    ResumeToneCorrection,
    ResumeTypoCheck,
    ResumeVagueCheck,
    ResumeVariant,
    StructuredResume,
    TraceStep,
)
from .fact_checker import _fact_check_optimized, _normalize_text_for_match
from .finalize import _iter_final_report
from .parser import _completed_step
from .rendering import _final_review
from .review_edits import _bullet_body, _fact_review_item_id, _replace_bullet_body
from .reviewer import _apply_typo_fixes
from .rewriter import _sanitize_text


def _prune_empty_label_bullets(markdown: str) -> str:
    lines = markdown.splitlines()
    keep = [True] * len(lines)
    label_re = re.compile(r"^\s*[-*+]\s+\*\*[^*]+\*\*[：:]?\s*$")
    for i, line in enumerate(lines):
        if not label_re.match(line):
            continue
        indent = len(line) - len(line.lstrip())
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        has_child = False
        if j < len(lines):
            nxt = lines[j]
            nxt_indent = len(nxt) - len(nxt.lstrip())
            if nxt_indent > indent and re.match(r"^\s*[-*+]\s+", nxt):
                has_child = True
        if not has_child:
            keep[i] = False
    # Collapse 3+ blank lines after removals
    out: list[str] = []
    for line, k in zip(lines, keep):
        if k:
            out.append(line)
    text = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _iter_auto_delivery_events(
    *,
    engine: NarrativeEngine,
    initial_warnings: list[str],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
    score_breakdown: ResumeScoreBreakdown,
    base_resume: ResumeVariant,
    targeted_resume: ResumeVariant,
    optimized_resume: ResumeVariant,
    modifications: list[ResumeModification],
    fact_checks: list[ResumeFactCheck],
    original_corpus: str,
    opt_to_orig: dict[str, str],
    user_evidence_corpus: str,
    typo_checks: list[ResumeTypoCheck],
    vague_checks: list[ResumeVagueCheck],
    enrichments: list[ResumeEnrichment],
    tone_checks: list[ResumeToneCheck],
    tone_corrections: list[ResumeToneCorrection],
    trace: list[TraceStep],
    plan: list[str],
    review_session_id: str,
    allow_creative: bool = False,
    protected_evidence: list[str] | None = None,
):
    lines = optimized_resume.markdown.splitlines()
    drop_indices: set[int] = set()
    keep_indices: set[int] = set()
    reverted_count = 0
    evidence_norms = [
        re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "", item or "") for item in (protected_evidence or [])
    ]
    evidence_norms = [item for item in evidence_norms if item]

    def from_user_evidence(snippets: list[str]) -> bool:
        norms = [re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "", sn or "") for sn in snippets]
        norms = [sn for sn in norms if sn]
        if not norms or not evidence_norms:
            return False
        return any(any(sn in ev or (len(sn) >= 3 and ev in sn) for ev in evidence_norms) for sn in norms)

    for fc in fact_checks:
        if fc.passed or not (0 <= fc.bullet_index < len(lines)):
            continue
        if allow_creative or from_user_evidence(fc.unverified_snippets):
            keep_indices.add(fc.bullet_index)
            continue
        original = _bullet_body(fc.original_text).strip()
        if len(original) >= 2 and original in original_corpus:
            lines[fc.bullet_index] = _replace_bullet_body(lines[fc.bullet_index], original)
            reverted_count += 1
        else:
            drop_indices.add(fc.bullet_index)

    # Removing a project heading alone would attach its bullets to the preceding project.
    for i in list(drop_indices):
        match = re.match(r"^(#{1,6})\s", lines[i])
        if not match:
            continue
        level = len(match[1])
        if level == 1:
            lines[i] = f"# {optimized_resume.title}"
            drop_indices.discard(i)
            continue
        for j in range(i + 1, len(lines)):
            if re.match(rf"^#{{1,{level}}}\s", lines[j]):
                break
            drop_indices.add(j)
    candidate_markdown = "\n".join(line for idx, line in enumerate(lines) if idx not in drop_indices)
    remaining_checks, clean_lines = _fact_check_optimized(
        candidate_markdown,
        original_corpus,
        user_evidence_corpus=user_evidence_corpus,
        keep_unverified_indices=keep_indices,
    )
    # A blocked claim may have been the section's only content.
    delivered = []
    has_body = False
    for line in reversed(clean_lines):
        if re.match(r"^##\s", line):
            if not has_body:
                continue
            has_body = False
        elif line.strip():
            has_body = True
        delivered.append(line)
    cleaned_markdown = _apply_typo_fixes("\n".join(reversed(delivered)), typo_checks)
    cleaned_markdown = _prune_empty_label_bullets(cleaned_markdown)
    cleaned_markdown, _ = _final_review(cleaned_markdown)
    final_resume = ResumeVariant(title=optimized_resume.title, markdown=cleaned_markdown)

    norm_final = _normalize_text_for_match(cleaned_markdown)
    kept_modifications = [
        m
        for m in modifications
        if (m.optimized and _normalize_text_for_match(m.optimized) in norm_final)
        or m.reason == "根据你补充确认的真实经历写入"
    ]
    if reverted_count:
        yield (
            "trace",
            _completed_step(
                "resume.fact_guard",
                f"已将 {reverted_count} 处无充分依据的改写恢复原句。",
            ),
        )

    (
        ats_keywords,
        quality_checks,
        suggestions,
        ats_step,
        finalize_step,
    ) = yield from _iter_final_report(
        engine,
        initial_warnings,
        structured,
        jd,
        gap,
        kept_modifications,
        final_resume,
    )
    note = (
        "本次按你的授权由 AI 创作补写了部分细节，投递前请核对并调整成真实数字与经历。"
        if allow_creative
        else (
            f"已拦截或恢复原句 {reverted_count + len(remaining_checks) + len(drop_indices)} 处证据不足表达。"
            if (reverted_count or remaining_checks or drop_indices)
            else "本轮检查未发现需要拦截的表述，投递前请核对实际经历。"
        )
    )
    quality_checks = [note, *quality_checks][:6]
    all_trace = [*trace, ats_step, finalize_step]
    yield (
        "result",
        ResumeResponse(
            status="completed",
            structuredResume=structured,
            baseResume=base_resume,
            targetedResume=targeted_resume,
            optimizedResume=final_resume,
            jobDescription=jd,
            gapAnalysis=gap,
            modifications=kept_modifications,
            atsKeywords=ats_keywords,
            qualityChecks=quality_checks,
            suggestions=suggestions,
            trace=all_trace,
            warnings=list(dict.fromkeys([*engine.warnings(), *initial_warnings])),
            reviewItems=[],
            factChecks=fact_checks,
            typoChecks=typo_checks,
            vagueChecks=vague_checks,
            enrichments=enrichments,
            toneChecks=tone_checks,
            toneCorrections=tone_corrections,
            scoreBreakdown=score_breakdown,
            needsUserInput=[],
            reviewSessionId=review_session_id,
            reviewPhase="draft",
            optimizationPlan=plan,
        ),
    )
