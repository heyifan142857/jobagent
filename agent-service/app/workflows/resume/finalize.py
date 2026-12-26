from collections.abc import Iterator

from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeEnrichment,
    ResumeGapAnalysis,
    ResumeModification,
    ResumeRequest,
    ResumeResponse,
    ResumeReviewItem,
    ResumeToneCheck,
    ResumeToneCorrection,
    ResumeVagueCheck,
    ResumeVariant,
    StructuredResume,
    TraceStep,
)
from .ats import _ats_keywords_with_llm
from .fact_checker import _audit_facts, _fact_check_optimized
from .parser import _completed_step, _parse_suggestions, _running_step, _unique
from .patterns import logger
from .quality import (
    _default_suggestions,
    _expression_references,
    _quality_checks_with_llm,
    _supplement_project_lines,
)
from .rendering import _final_review
from .review_edits import _apply_review_decisions, _fact_review_item_id
from .reviewer import _apply_typo_fixes, _detect_typos
from .rewriter import _sanitize_text
from .state import _load_draft_state, _store_draft_state


def _iter_final_report(
    engine: NarrativeEngine,
    initial_warnings: list[str],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
    modifications: list[ResumeModification],
    optimized_resume: ResumeVariant,
):
    """Run the same delivery checks for automatic and reviewed resumes."""
    # ── 10. resume.ats ──
    yield "trace", _running_step("resume.ats", "正在强化 ATS 关键词并检查缺失词。")
    ats_keywords = _ats_keywords_with_llm(engine, jd, gap, structured)
    ats_step = _completed_step("resume.ats", f"ATS 检查完成，建议关注 {len(ats_keywords)} 个关键词。")
    yield "trace", ats_step

    # ── 11. resume.finalize ──
    yield "trace", _running_step("resume.finalize", "正在生成进一步建议与最终校验。")
    fallback_suggestions = _default_suggestions(jd, gap, modifications, structured)
    generated_suggestions = engine.render(
        system_message="你是一名中文求职简历顾问。请输出简洁、可执行的建议，每行一条，不要写标题，不要虚构经历。",
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"匹配技能：{', '.join(gap.matched) or '未提供'}\n"
            f"缺失技能：{', '.join(gap.missing) or '无'}\n"
            f"弱表达：{'; '.join(gap.weak_expressions[:3]) or '无'}\n"
            f"ATS关键词：{', '.join(ats_keywords[:8]) or '未提供'}\n"
            f"参考表达：{'; '.join(_expression_references(structured.headline, structured)) or '无'}\n"
            "请给出 3 到 4 条进一步优化建议。"
        ),
        fallback=lambda: "\n".join(fallback_suggestions),
    )
    all_warnings = _unique([*initial_warnings, *engine.warnings()])
    generate_warnings = [warning for warning in all_warnings if warning not in initial_warnings]
    suggestions = _parse_suggestions(generated_suggestions, fallback_suggestions)
    _, review_checks = _final_review(optimized_resume.markdown)
    quality_checks = _quality_checks_with_llm(engine, gap, modifications, review_checks, optimized_resume)
    finalize_step = _completed_step("resume.finalize", "完成最终输出与真实性/结构校验。", generate_warnings)
    finalize_step.metadata = {
        "resumeSnapshot": {
            "phase": "finalized",
            "title": optimized_resume.title,
            "markdown": optimized_resume.markdown,
            "modificationCount": len(modifications),
        }
    }
    yield "trace", finalize_step

    return ats_keywords, quality_checks, suggestions, ats_step, finalize_step


def _iter_finalize_events(
    request: ResumeRequest,
) -> Iterator[tuple[str, TraceStep | ResumeResponse]]:
    """Finalize phase: apply review decisions and build the final optimized resume."""
    engine = NarrativeEngine()
    initial_warnings = engine.warnings()
    logger.info(
        "workflow.resume.finalize sessionId=%s decisions=%s supplements=%s",
        request.review_session_id,
        len(request.review_decisions),
        len(request.user_supplements),
    )

    # ── Load draft state ──
    draft_state = _load_draft_state(request.review_session_id or "")
    if draft_state is None:
        yield (
            "result",
            ResumeResponse(
                status="needs_review",
                structuredResume=StructuredResume(
                    headline="",
                    summary="",
                    skills=[],
                    education=[],
                    projects=[],
                    experience=[],
                    internships=[],
                ),
                baseResume=ResumeVariant(title="错误", markdown=""),
                targetedResume=ResumeVariant(title="错误", markdown=""),
                optimizedResume=None,
                jobDescription=JobDescriptionAnalysis(
                    requiredSkills=[], bonusSkills=[], keywords=[], responsibilities=[]
                ),
                gapAnalysis=ResumeGapAnalysis(matched=[], missing=[], weakExpressions=[], score=0),
                modifications=[],
                atsKeywords=[],
                qualityChecks=[],
                suggestions=["草稿会话已过期，请重新生成草稿。"],
                trace=[],
                warnings=["draft session expired or not found"],
                reviewItems=[],
                factChecks=[],
                typoChecks=[],
                vagueChecks=[],
                enrichments=[],
                scoreBreakdown=None,
                needsUserInput=[],
                reviewSessionId=None,
                reviewPhase="draft",
            ),
        )
        return

    structured = StructuredResume.model_validate(draft_state["structured"])
    jd = JobDescriptionAnalysis.model_validate(draft_state["jd"])
    gap = ResumeGapAnalysis.model_validate(draft_state["gap"])
    base_resume = ResumeVariant.model_validate(draft_state["base_resume"])
    targeted_resume = ResumeVariant.model_validate(draft_state["targeted_resume"])
    review_items_for_trace = [
        ResumeReviewItem.model_validate(ri) if isinstance(ri, dict) else ri
        for ri in draft_state.get("review_items", [])
    ]
    # Extract vague_checks and enrichments from draft state for pass-through
    stored_vague_checks: list[ResumeVagueCheck] = [
        ResumeVagueCheck.model_validate(vc) if isinstance(vc, dict) else vc
        for vc in draft_state.get("vague_checks", [])
    ]
    stored_enrichments: list[ResumeEnrichment] = [
        ResumeEnrichment.model_validate(en) if isinstance(en, dict) else en
        for en in draft_state.get("enrichments", [])
    ]
    stored_tone_checks: list[ResumeToneCheck] = [
        ResumeToneCheck.model_validate(tc) if isinstance(tc, dict) else tc
        for tc in draft_state.get("tone_checks", [])
    ]
    stored_tone_corrections: list[ResumeToneCorrection] = [
        ResumeToneCorrection.model_validate(tc) if isinstance(tc, dict) else tc
        for tc in draft_state.get("tone_corrections", [])
    ]

    yield "trace", _completed_step("resume.parse", "从草稿会话恢复已解析简历。")

    # ── 6. resume.rewrite (apply decisions) ──
    yield (
        "trace",
        _running_step("resume.rewrite", "正在应用审阅决策并重新组装优化版简历。"),
    )
    optimized_resume, modifications, updated_review_items, raw_sections = _apply_review_decisions(
        engine,
        draft_state,
        request.review_decisions,
        request.user_supplements,
    )
    rewrite_step = _completed_step(
        "resume.rewrite",
        f"审阅决策已应用，共处理 {len(request.review_decisions)} 条决策。",
    )
    rewrite_step.metadata = {
        "resumeSnapshot": {
            "phase": "rewritten",
            "markdown": optimized_resume.markdown,
            "title": optimized_resume.title,
            "modificationCount": len(modifications),
        },
    }
    yield "trace", rewrite_step

    # ── 7. resume.fact_check ──
    yield (
        "trace",
        _running_step("resume.fact_check", "正在校验最终版简历的事实真实性。"),
    )
    req_state = draft_state.get("request", {})
    original_resume_text = req_state.get("resume_text") or request.resume_text or ""
    # Collect supplementText from draft review_items so the fact checker
    # recognises evidence the user already submitted via the rewrite API.
    # Without this, rewritten claims may be flagged as unverifiable even
    # though the user provided supporting details in a prior review round.
    draft_supplement_texts: list[str] = []
    for ri in review_items_for_trace:
        st = (ri.supplement_text or "").strip()
        if st:
            draft_supplement_texts.append(st)
    # Also collect supplementText from the current finalize request's
    # review_decisions so claims rewritten with user-supplemented evidence
    # in this round are not flagged as unverifiable.
    finalize_supplement_texts: list[str] = []
    for d in request.review_decisions:
        if d.decision == "supplement" and (d.supplement_text or "").strip():
            finalize_supplement_texts.append(d.supplement_text.strip())
    source = draft_state.get("source_evidence") or original_resume_text or structured.model_dump_json()
    confirmations = [
        *draft_state.get("confirmations", []),
        *(
            {"answer": text}
            for text in [
                *draft_supplement_texts,
                *finalize_supplement_texts,
                *_supplement_project_lines(request.user_supplements),
            ]
        ),
    ]
    original_corpus = "\n".join([source, *(c["answer"] for c in confirmations)])
    # Build opt→orig mapping from modifications for fact-check display
    opt_to_orig: dict[str, str] = {}
    for m in modifications:
        if m.optimized not in opt_to_orig:
            opt_to_orig[m.optimized] = m.original
    fact_checks, _filtered_lines = _fact_check_optimized(
        optimized_resume.markdown,
        original_corpus,
        opt_to_orig=opt_to_orig,
    )
    _audit_facts(
        engine,
        optimized_resume.markdown,
        source,
        confirmations,
        fact_checks,
        initial_warnings,
    )
    # ── Dedup new fact_check items against already-processed decisions ──
    resolved_fact_ids: set[str] = {
        str(item) for item in draft_state.get("resolved_fact_review_ids", []) if str(item).strip()
    }
    processed_ids: set[str] = {d.item_id for d in request.review_decisions} | resolved_fact_ids
    # Build set of normalized rejected sentences to avoid re-surfacing.
    # Use both the previously persisted item state and decisions applied in
    # this finalize call, because the draft state may not yet include the
    # current turn's decisions.
    rejected_norm_sentences: set[str] = set()
    for ri in review_items_for_trace:
        if ri.decision == "reject" and ri.original_sentence:
            rejected_norm_sentences.add(_sanitize_text(ri.original_sentence))
            rejected_norm_sentences.add(_sanitize_text(ri.suggested_sentence))
    for ri in updated_review_items:
        if ri.decision == "reject":
            rejected_norm_sentences.add(_sanitize_text(ri.original_sentence))
            rejected_norm_sentences.add(_sanitize_text(ri.suggested_sentence))

    # Block claims without evidence, skipping already-processed IDs and
    # sentences that were already rejected
    creative_final = bool(request.allow_creative or draft_state.get("request", {}).get("allow_creative"))
    blocked_fact_ids = {
        _fact_review_item_id(fc.optimized_sentence)
        for fc in fact_checks
        if not creative_final and not fc.passed
        and _fact_review_item_id(fc.optimized_sentence) not in processed_ids
        and _sanitize_text(fc.optimized_sentence) not in rejected_norm_sentences
    }
    remaining_review = [ri for ri in updated_review_items if ri.id not in blocked_fact_ids]
    if blocked_fact_ids:
        for fc in fact_checks:
            fc_id = _fact_review_item_id(fc.optimized_sentence)
            if (
                not fc.passed
                and fc_id not in processed_ids
                and _sanitize_text(fc.optimized_sentence) not in rejected_norm_sentences
                and fc_id not in {ri.id for ri in remaining_review}
            ):
                remaining_review.append(
                    ResumeReviewItem(
                        id=fc_id,
                        section="fact_check",
                        originalSentence=fc.original_sentence,
                        suggestedSentence=fc.optimized_sentence,
                        originalText=fc.original_text,
                        addedClaims=fc.unverified_snippets,
                        reviewType="fact_check",
                        reason=fc.message,
                        status="needs_evidence",
                        evidence=fc.evidence_snippets,
                        riskLevel=fc.risk_level,
                        index=fc.bullet_index,
                        currentIndex=len(remaining_review),
                        totalCount=len(remaining_review) + 1,
                    )
                )
    fact_step = _completed_step(
        "resume.fact_check",
        f"事实校验完成：发现 {len(fact_checks)} 处校验项。",
        [f"{fc.message}" for fc in fact_checks if not fc.passed] or None,
    )
    yield "trace", fact_step

    # ── 8. resume.typo_check ──
    yield "trace", _running_step("resume.typo_check", "正在检查字形与重复标点。")
    typo_checks = _detect_typos(optimized_resume.markdown)
    if typo_checks:
        corrected = _apply_typo_fixes(optimized_resume.markdown, typo_checks)
        optimized_resume = ResumeVariant(title=optimized_resume.title, markdown=corrected)
    typo_step = _completed_step(
        "resume.typo_check",
        f"格式检查完成：发现 {len(typo_checks)} 处问题，已自动修复 {sum(1 for c in typo_checks if c.auto_fixed)} 处。",
    )
    typo_step.metadata = {
        "resumeSnapshot": {
            "phase": "finalized",
            "markdown": optimized_resume.markdown,
            "title": optimized_resume.title,
            "typoFixCount": sum(1 for c in typo_checks if c.auto_fixed),
        },
    }
    yield "trace", typo_step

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
        modifications,
        optimized_resume,
    )
    all_warnings = _unique([*initial_warnings, *engine.warnings()])

    unresolved_review = [ri for ri in remaining_review if ri.status in ("needs_evidence", "pending_review")]

    # ── Annotate current unresolved review queue ──
    total = len(unresolved_review)
    for i, item in enumerate(unresolved_review):
        item.current_index = i
        item.total_count = total

    # ── Determine final status ──
    has_unresolved = bool(unresolved_review)
    for decision in request.review_decisions:
        if decision.item_id.startswith("fact_") and decision.decision in {
            "accept",
            "reject",
        }:
            resolved_fact_ids.add(decision.item_id)
    if has_unresolved:
        final_status = "needs_review"
        # Write back to draft session so rewrite endpoint and subsequent finalize
        # calls can find the new fact_check items
        if request.review_session_id:
            # Update draft state with new review items and markdown
            current_draft = _load_draft_state(request.review_session_id)
            if current_draft:
                current_draft["review_items"] = [ri.model_dump(by_alias=True) for ri in unresolved_review]
                current_draft["resolved_fact_review_ids"] = sorted(resolved_fact_ids)
                current_draft["review_preview_markdown"] = optimized_resume.markdown
                current_draft["raw_sections"] = optimized_resume.markdown.splitlines()
                _store_draft_state(request.review_session_id, current_draft)
    else:
        final_status = "completed"
        if request.review_session_id:
            current_draft = _load_draft_state(request.review_session_id)
            if current_draft:
                current_draft["review_items"] = []
                current_draft["resolved_fact_review_ids"] = sorted(resolved_fact_ids)
                current_draft["review_preview_markdown"] = optimized_resume.markdown
                current_draft["raw_sections"] = optimized_resume.markdown.splitlines()
                _store_draft_state(request.review_session_id, current_draft)

    trace = [
        TraceStep(step="resume.parse", status="completed", summary="从草稿恢复。"),
        rewrite_step,
        fact_step,
        typo_step,
        ats_step,
        finalize_step,
    ]
    yield (
        "result",
        ResumeResponse(
            status=final_status,
            structuredResume=structured,
            baseResume=base_resume,
            targetedResume=targeted_resume,
            optimizedResume=optimized_resume if final_status == "completed" else None,
            reviewPreviewResume=optimized_resume if final_status != "completed" else None,
            jobDescription=jd,
            gapAnalysis=gap,
            modifications=modifications,
            atsKeywords=ats_keywords,
            qualityChecks=quality_checks,
            suggestions=suggestions,
            trace=trace,
            warnings=all_warnings,
            reviewItems=unresolved_review if final_status != "completed" else updated_review_items,
            factChecks=fact_checks,
            typoChecks=typo_checks,
            vagueChecks=stored_vague_checks,
            enrichments=stored_enrichments,
            toneChecks=stored_tone_checks,
            toneCorrections=stored_tone_corrections,
            scoreBreakdown=None,
            needsUserInput=[],
            reviewSessionId=request.review_session_id,
            reviewPhase="supplementary" if final_status == "needs_review" else "draft",
        ),
    )
    logger.info(
        "workflow.resume.finalize.end status=%s modifications=%s suggestions=%s reviewItems=%s factChecks=%s",
        final_status,
        len(modifications),
        len(suggestions),
        len(remaining_review),
        len(fact_checks),
    )
