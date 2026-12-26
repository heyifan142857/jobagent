import uuid
from collections.abc import Iterator

from ...llm import NarrativeEngine
from ...models import (
    ResumeEnrichment,
    ResumeModification,
    ResumeRequest,
    ResumeResponse,
    ResumeReviewItem,
    ResumeToneCorrection,
    ResumeUserInputRequest,
    ResumeVariant,
    StructuredResume,
    TraceStep,
)
from ...target_role_normalize import (
    normalize_resume_title,
    normalize_role_terms,
    normalize_target_role,
)
from ...tools import PARSE_RESUME_TOOL, build_resume_outline
from ...workflow_tool_audit import invoke_tool_logged
from ..resume_quality import review_source
from .clarification import (
    _apply_clarifications,
    _check_missing_projects,
    _optimization_plan,
    build_clarification_edit_instructions,
    is_creative_clarification,
    request_allows_creative,
)
from .corrections import _correct_tone_issues, _enrich_vague_content
from .delivery import _fact_review_item_id, _iter_auto_delivery_events
from .fact_checker import (
    _audit_facts,
    _extract_claims,
    _fact_check_optimized,
    _verify_claim,
)
from .finalize import _iter_final_report
from .gap_analysis import _gap_analysis_with_llm, _job_description_analysis_with_llm
from .jobs import (
    _auto_external_job_snapshot,
    _effective_job_context_for_resume,
    _target_job_context,
)
from .parser import _completed_step, _running_step, _unique
from .patterns import logger
from .quality import _merge_user_supplements, _supplement_project_lines
from .rendering import (
    _build_base_resume,
    _build_optimized_resume_with_sections,
    _build_targeted_resume,
    _merge_fragment_project_names,
)
from .review_edits import _edit_line
from .reviewer import (
    _apply_typo_fixes,
    _detect_tone_issues,
    _detect_typos,
    _detect_vague_content,
)
from .scoring import _score_breakdown
from .state import _store_draft_state


def _iter_draft_events(
    request: ResumeRequest,
) -> Iterator[tuple[str, TraceStep | ResumeResponse]]:
    """Draft phase: generate base + targeted resumes and review items, but no final optimized resume."""
    candidate = request.candidate.model_copy(
        update={
            "target_role": normalize_target_role(request.candidate.target_role),
            "name": normalize_resume_title(request.candidate.name),
        }
    )
    request = request.model_copy(update={"candidate": candidate})
    engine = NarrativeEngine()
    initial_warnings = engine.warnings()
    parse_warnings = list(initial_warnings)
    review_session_id = request.review_session_id or uuid.uuid4().hex[:12]
    logger.info(
        "workflow.resume.draft targetRole=%s targetJobId=%s hasStructured=%s resumeChars=%s mode=%s sessionId=%s",
        request.candidate.target_role,
        request.target_job_id,
        request.structured_resume is not None,
        len(request.resume_text or ""),
        engine.mode,
        review_session_id,
    )

    # ── Phases 1-5: parse → jd_parse → gap_analysis → base_render → targeted_render ──

    # 1. resume.parse
    yield (
        "trace",
        _running_step(
            "resume.parse",
            "正在解析简历结构，拆分教育、项目、实习、技能。",
            [PARSE_RESUME_TOOL.name],
        ),
    )
    parse_source: str = "tool"
    _parse_args = {
        "resume_text": request.resume_text,
        "candidate": request.candidate.model_dump(by_alias=True),
    }
    if request.structured_resume and request.structured_resume_edited:
        raw_structured = request.structured_resume.model_dump()
        parse_source = "user_edit"
    elif request.structured_resume and request.resume_asset_id is not None:
        raw_structured = request.structured_resume.model_dump()
        parse_source = "asset"
    elif request.resume_text:
        raw_structured = invoke_tool_logged(
            PARSE_RESUME_TOOL,
            _parse_args,
            source="workflow.resume",
            session_id=request.conversation_session_id,
        )
        parse_source = "tool"
    elif request.structured_resume:
        raw_structured = request.structured_resume.model_dump()
        parse_source = "user_edit"
    else:
        raw_structured = invoke_tool_logged(
            PARSE_RESUME_TOOL,
            _parse_args,
            source="workflow.resume",
            session_id=request.conversation_session_id,
        )
        parse_source = "tool"
    structured = _merge_user_supplements(
        StructuredResume.model_validate(raw_structured), request.user_supplements
    )
    structured = structured.model_copy(
        update={
            "headline": normalize_resume_title(structured.headline),
            "summary": normalize_role_terms(structured.summary),
        }
    )
    if request.plan_mode != "off":
        structured = structured.model_copy(
            update={
                "projects": [
                    line for line in structured.projects if line != "补充与你目标岗位最相关的项目成果。"
                ],
            }
        )
    # Preserve evidence separately from generated summaries and proposed edits.
    source = (request.resume_text or "").strip() or structured.model_dump_json()
    confirmations = [c.model_dump(by_alias=True) for c in request.clarifications if c.answer.strip()]
    confirmations.extend({"answer": line} for line in _supplement_project_lines(request.user_supplements))
    parse_step = _completed_step(
        "resume.parse",
        "完成简历解析，抽取教育、技能、项目、实习经历等结构化数据。",
        parse_warnings,
    )
    parse_step.tool_calls = [PARSE_RESUME_TOOL.name]
    parse_step.metadata = {
        "parseSource": parse_source,
        "reviewSessionId": review_session_id,
        "resumeSnapshot": {
            "phase": "parsed",
            "title": structured.headline or request.candidate.target_role or "简历",
            "structuredSummary": {
                "headline": structured.headline,
                **{
                    name: len(value)
                    for name, value in structured.model_dump().items()
                    if isinstance(value, list)
                },
            },
        },
    }
    yield "trace", parse_step
    yield (
        "trace",
        _running_step("resume.semantic_review", "正在检查措辞、职责归属和原文中的事实冲突。"),
    )
    review = review_source(
        engine,
        structured,
        source,
        request.clarifications,
        interactive=request.plan_mode in {"preview", "chat"},
    )
    structured = review.resume
    initial_warnings.extend(review.warnings)
    semantic_step = _completed_step(
        "resume.semantic_review",
        f"更新 {len(review.changes)} 条表述，整理 {len(review.questions)} 个事实问题。",
        review.warnings,
    )
    yield "trace", semantic_step
    outline = build_resume_outline(
        request.resume_text,
        request.candidate,
        None if parse_source == "tool" and not review.changes else structured,
    )
    outline = _merge_fragment_project_names(outline, request.resume_text or "")
    if any(change.section == "headline" for change in review.changes):
        outline.title = normalize_resume_title(structured.headline)
    clarification_modifications: list[ResumeModification] = []
    if request.clarifications:
        structured, outline, evidence_lines, clarification_modifications = _apply_clarifications(
            structured,
            outline,
            request.clarifications,
        )
        if evidence_lines:
            request = request.model_copy(
                update={
                    "resume_text": "\n".join(
                        filter(
                            None,
                            [request.resume_text, "用户确认补充：", *evidence_lines],
                        )
                    ),
                    "structured_resume": structured,
                    "structured_resume_edited": True,
                }
            )
    # 2. resume.jd_parse
    yield (
        "trace",
        _running_step(
            "resume.jd_parse",
            "正在解析目标岗位 JD（含 JobSnapshot 全文），识别硬性技能、加分项与关键词。",
        ),
    )
    auto_job_snapshot, external_jd_warnings = _auto_external_job_snapshot(structured, request)
    if auto_job_snapshot:
        ref = auto_job_snapshot.get("jobRef") or {}
        external_step = _completed_step(
            "resume.external_jd",
            "已自动检索外部岗位 JD："
            f"{auto_job_snapshot.get('title') or request.candidate.target_role}"
            f"{(' · ' + str(auto_job_snapshot.get('company'))) if auto_job_snapshot.get('company') else ''}。",
            external_jd_warnings or None,
        )
        external_step.metadata = {
            "source": auto_job_snapshot.get("source"),
            "provider": ref.get("provider") if isinstance(ref, dict) else None,
            "url": ref.get("url") if isinstance(ref, dict) else None,
            "canonicalJobId": ref.get("canonicalJobId") if isinstance(ref, dict) else None,
        }
        yield "trace", external_step
    else:
        external_step = None
    job_context = _target_job_context(request.target_job_id)
    effective_job = _effective_job_context_for_resume(
        job_context,
        request.job_snapshot or auto_job_snapshot,
        request.candidate.target_role,
    )
    jd = _job_description_analysis_with_llm(engine, effective_job, request.candidate.target_role)
    jd_step = _completed_step("resume.jd_parse", "完成 JD 解析，得到硬性技能、加分项、ATS 关键词和岗位职责。")
    yield "trace", jd_step

    # 3. resume.gap_analysis
    yield (
        "trace",
        _running_step("resume.gap_analysis", "正在进行简历与 JD 的匹配分析。"),
    )
    gap = _gap_analysis_with_llm(engine, structured, jd, request.resume_text)
    score_breakdown = _score_breakdown(gap, structured, jd, request.resume_text)
    gap_step = _completed_step(
        "resume.gap_analysis",
        f"匹配分析完成：匹配度 {gap.score}%，已匹配 {len(gap.matched)} 项，缺失 {len(gap.missing)} 项。",
    )
    yield "trace", gap_step

    # 4. resume.base_render
    yield (
        "trace",
        _running_step("resume.base_render", "正在生成基础版简历（仅做格式清洗）。"),
    )
    base_resume = _build_base_resume(outline, structured, request)
    base_render_step = _completed_step(
        "resume.base_render", "基础版简历完成，仅做结构清洗和 Markdown 标准化。"
    )
    base_render_step.metadata = {
        "resumeSnapshot": {
            "phase": "base",
            "markdown": base_resume.markdown,
            "title": base_resume.title,
        },
    }
    yield "trace", base_render_step

    # resume.user_input_gate
    yield (
        "trace",
        _running_step("resume.user_input_gate", "正在检查是否需要用户补充信息。"),
    )
    missing_project_req = _check_missing_projects(structured, jd)
    needs_user_input: list[ResumeUserInputRequest] = []
    plan: list[str] = []
    if request.plan_mode in {"preview", "chat"}:
        plan, questions = _optimization_plan(structured, outline, jd, gap, missing_project_req)
        if review.questions:
            plan.insert(0, "先核实原文中的疑点，跳过的问题不视为已确认")
            anchors = {q.anchor_text for q in review.questions}
            merged_questions = [
                *review.questions,
                *(q for q in questions if q.request_type != "plan" and q.anchor_text not in anchors),
            ]
            seen_questions: set[str] = set()
            deduped_questions: list[ResumeUserInputRequest] = []
            for item in merged_questions:
                key = (item.question or item.message or "").strip()
                if not key or key in seen_questions:
                    continue
                seen_questions.add(key)
                deduped_questions.append(item)
            questions = deduped_questions[:3]
        needs_user_input = [
            q for q in questions if request.plan_mode == "preview" or q.request_type != "plan"
        ]
    elif missing_project_req and request.plan_mode != "continue":
        needs_user_input.append(missing_project_req)
    input_gate_step = _completed_step(
        "resume.user_input_gate",
        f"已整理 {len(needs_user_input)} 个关键问题。" if needs_user_input else "证据信息已就绪，开始改写。",
    )
    yield "trace", input_gate_step

    initial_trace = [
        parse_step,
        semantic_step,
        *([external_step] if external_step else []),
        jd_step,
        gap_step,
        base_render_step,
        input_gate_step,
    ]
    if needs_user_input:
        yield (
            "result",
            ResumeResponse(
                status="needs_input",
                structuredResume=structured,
                baseResume=base_resume,
                targetedResume=ResumeVariant(title="定制版", markdown=""),
                jobDescription=jd,
                gapAnalysis=gap,
                scoreBreakdown=score_breakdown,
                needsUserInput=needs_user_input,
                suggestions=plan,
                optimizationPlan=plan,
                chatContext={
                    "targetRole": request.candidate.target_role,
                    "targetJobId": request.target_job_id,
                    "jobSnapshot": request.job_snapshot,
                    "editInstructions": request.edit_instructions,
                }
                if request.plan_mode == "chat"
                else None,
                trace=initial_trace,
                warnings=[*review.warnings, *external_jd_warnings, *engine.warnings()],
                modifications=review.changes,
            ),
        )
        return

    # 5. resume.targeted_render
    yield (
        "trace",
        _running_step("resume.targeted_render", "正在生成定制版简历（基于 JD 调整排序）。"),
    )
    targeted_resume = _build_targeted_resume(engine, outline, structured, jd, gap, request)
    targeted_render_step = _completed_step(
        "resume.targeted_render", "定制版简历完成，已根据 JD 关键词调整技能排序。"
    )
    targeted_render_step.metadata = {
        "resumeSnapshot": {
            "phase": "targeted",
            "markdown": targeted_resume.markdown,
            "title": targeted_resume.title,
        },
    }
    yield "trace", targeted_render_step

    # 6. resume.rewrite — build optimized resume with sections capture for finalize
    yield (
        "trace",
        _running_step("resume.rewrite", "正在使用动作动词、技术栈和结果表达重写简历内容。"),
    )
    creative_allowed = request_allows_creative(request)
    combined_instructions = build_clarification_edit_instructions(request)
    effective_request = request.model_copy(
        update={
            "edit_instructions": combined_instructions or None,
            "allow_creative": creative_allowed,
        }
    )
    optimized_resume, modifications, review_items, _ = _build_optimized_resume_with_sections(
        engine,
        effective_request,
        structured,
        outline,
        jd,
    )
    modifications.extend(review.changes)
    modifications.extend(clarification_modifications)
    rewrite_step = _completed_step("resume.rewrite", f"完成内容优化，生成 {len(modifications)} 条修改说明。")
    rewrite_step.metadata = {
        "resumeSnapshot": {
            "phase": "rewritten",
            "markdown": optimized_resume.markdown,
            "title": optimized_resume.title,
            "modificationCount": len(modifications),
        },
    }
    yield "trace", rewrite_step

    # 6.5. resume.vague_detect — detect vague / fluffy content
    yield (
        "trace",
        _running_step("resume.vague_detect", "正在检测简历中的模糊/空泛表述。"),
    )
    vague_checks = _detect_vague_content(engine, optimized_resume.markdown, structured)
    vague_step = _completed_step(
        "resume.vague_detect",
        f"模糊表述检测完成：发现 {len(vague_checks)} 处需要具体化的内容。",
    )
    vague_step.metadata = {"vagueCount": len(vague_checks)}
    yield "trace", vague_step

    # 6.6. resume.enrich — enrich vague content with plausible specifics
    yield "trace", _running_step("resume.enrich", "正在根据原句生成改写建议。")
    enrichments: list[ResumeEnrichment] = []
    if vague_checks and request.plan_mode != "continue":
        enrichments = _enrich_vague_content(engine, vague_checks, structured, jd, optimized_resume.markdown)
        for enrichment in enrichments:
            if request.auto_review and not enrichment.fabricated_details:
                ecands = _extract_claims(enrichment.enriched)
                pool = f"{enrichment.original}\n{source}"
                if not all(
                    _verify_claim(c, pool)
                    for c in ecands
                    if c["type"] in ("metric", "technology", "improvement")
                ):
                    continue
                optimized_resume.markdown = _edit_line(
                    optimized_resume.markdown,
                    enrichment.line_index,
                    enrichment.original,
                    enrichment.enriched,
                )
            else:
                review_items.append(
                    ResumeReviewItem(
                        id=enrichment.enrichment_id,
                        section=enrichment.section,
                        originalSentence=enrichment.original,
                        suggestedSentence=enrichment.enriched,
                        reason=enrichment.reason,
                        status="pending_review",
                        evidence=enrichment.fabricated_details,
                        riskLevel="low",
                        reviewType="enrichment",
                        index=enrichment.line_index,
                    )
                )
    enrich_step = _completed_step(
        "resume.enrich",
        f"丰富化完成：已为 {len(enrichments)} 处模糊表述生成具体化建议。",
    )
    enrich_step.metadata = {"enrichmentCount": len(enrichments)}
    yield "trace", enrich_step

    # 6.7. resume.tone_check — detect and auto-correct arrogant/boastful/unprofessional tone
    # Every applied suggestion goes through the same final evidence check.
    yield (
        "trace",
        _running_step("resume.tone_check", "正在检测并修正简历中的自大/自夸/不专业语气。"),
    )
    tone_checks = _detect_tone_issues(engine, optimized_resume.markdown, structured)
    tone_corrections: list[ResumeToneCorrection] = []
    if tone_checks:
        tone_corrections = _correct_tone_issues(
            engine,
            tone_checks,
            structured,
            jd,
            optimized_resume.markdown,
        )
        applied = []
        for correction in tone_corrections:
            updated = _edit_line(
                optimized_resume.markdown,
                correction.line_index,
                correction.original,
                correction.corrected,
            )
            if updated == optimized_resume.markdown:
                continue
            optimized_resume.markdown = updated
            applied.append(correction)
            modifications.append(
                ResumeModification(
                    original=correction.original,
                    optimized=correction.corrected,
                    reason=correction.reason,
                )
            )
        tone_corrections = applied
    tone_step = _completed_step(
        "resume.tone_check",
        f"语气检测完成：修正 {len(tone_corrections)} 处不当表述。",
    )
    tone_step.metadata = {
        "toneCheckCount": len(tone_checks),
        "toneCorrectionCount": len(tone_corrections),
    }
    yield "trace", tone_step

    # 7. resume.fact_check
    yield "trace", _running_step("resume.fact_check", "正在校验优化内容的事实真实性。")
    original_corpus = "\n".join([source, *(c["answer"] for c in confirmations)])
    # Build mapping from optimized text back to original text for better
    # fact-check display — shows users what their original text actually said.
    opt_to_orig: dict[str, str] = {}
    for m in modifications:
        if m.optimized not in opt_to_orig:
            opt_to_orig[m.optimized] = m.original
    # Also include enrichment mappings so AI-suggested enrichments
    # also show their original vague text as context.
    for enrichment in enrichments:
        if enrichment.enriched not in opt_to_orig:
            opt_to_orig[enrichment.enriched] = enrichment.original
    user_evidence_corpus = "\n".join(c["answer"] for c in confirmations)
    fact_checks, _filtered_lines = _fact_check_optimized(
        optimized_resume.markdown,
        original_corpus,
        opt_to_orig=opt_to_orig,
        user_evidence_corpus=user_evidence_corpus,
    )
    _audit_facts(
        engine,
        optimized_resume.markdown,
        source,
        confirmations,
        fact_checks,
        initial_warnings,
    )
    if fact_checks and not request.auto_review:
        for fc in fact_checks:
            if not fc.passed:
                fact_id = _fact_review_item_id(fc.optimized_sentence)
                review_items.append(
                    ResumeReviewItem(
                        id=fact_id,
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
                    )
                )
    blocked_count = len([fc for fc in fact_checks if not fc.passed])
    fact_step = _completed_step(
        "resume.fact_check",
        f"事实校验完成：发现 {len(fact_checks)} 处校验项，{blocked_count} 项无原文证据。",
        [f"{fc.message}" for fc in fact_checks if not fc.passed] or None,
    )
    yield "trace", fact_step

    # 8. resume.typo_check
    yield "trace", _running_step("resume.typo_check", "正在检查字形与重复标点。")
    typo_checks = _detect_typos(optimized_resume.markdown)
    typo_step = _completed_step(
        "resume.typo_check",
        f"格式检查完成：发现 {len(typo_checks)} 处问题，已自动修复 {sum(1 for c in typo_checks if c.auto_fixed)} 处。",
    )
    yield "trace", typo_step

    if request.auto_review:
        yield from _iter_auto_delivery_events(
            engine=engine,
            initial_warnings=[*initial_warnings, *external_jd_warnings],
            structured=structured,
            jd=jd,
            gap=gap,
            score_breakdown=score_breakdown,
            base_resume=base_resume,
            targeted_resume=targeted_resume,
            optimized_resume=optimized_resume,
            modifications=modifications,
            fact_checks=fact_checks,
            original_corpus=original_corpus,
            opt_to_orig=opt_to_orig,
            user_evidence_corpus=user_evidence_corpus,
            typo_checks=typo_checks,
            vague_checks=vague_checks,
            enrichments=enrichments,
            tone_checks=tone_checks,
            tone_corrections=tone_corrections,
            trace=[
                *initial_trace,
                targeted_render_step,
                rewrite_step,
                vague_step,
                enrich_step,
                tone_step,
                fact_step,
                typo_step,
            ],
            plan=plan,
            review_session_id=review_session_id,
            allow_creative=creative_allowed,
            protected_evidence=[
                c.answer.strip()
                for c in request.clarifications
                if c.answer.strip() and not is_creative_clarification(c)
            ],
        )
        return

    # ── Annotate review items with pagination ──
    total = len(review_items)
    for i, item in enumerate(review_items):
        item.current_index = i
        item.total_count = total

    # ── Store draft state for finalize phase ──
    _store_draft_state(
        review_session_id,
        {
            "source_evidence": source,
            "confirmations": confirmations,
            "structured": structured.model_dump(by_alias=True),
            "jd": jd.model_dump(by_alias=True),
            "gap": gap.model_dump(by_alias=True),
            "outline": {
                "title": outline.title,
                "gender": outline.gender,
                "birth_date": outline.birth_date,
                "homepage": outline.homepage,
                "education": outline.education,
                "internships": [
                    {"title": e.title, "date_range": e.date_range, "bullets": e.bullets}
                    for e in outline.internships
                ],
                "projects": [{"name": p.name, "description": p.description} for p in outline.projects],
                "skills": [{"name": s.name, "description": s.description} for s in outline.skills],
            },
            "base_resume": base_resume.model_dump(by_alias=True),
            "targeted_resume": targeted_resume.model_dump(by_alias=True),
            "modifications": [m.model_dump(by_alias=True) for m in modifications],
            "review_items": [ri.model_dump(by_alias=True) for ri in review_items],
            "vague_checks": [vc.model_dump(by_alias=True) for vc in vague_checks],
            "enrichments": [en.model_dump(by_alias=True) for en in enrichments],
            "tone_checks": [tc.model_dump(by_alias=True) for tc in tone_checks],
            "tone_corrections": [tc.model_dump(by_alias=True) for tc in tone_corrections],
            "resolved_fact_review_ids": [],
            "raw_sections": optimized_resume.markdown.splitlines(),
            "review_preview_markdown": optimized_resume.markdown,
            "title": optimized_resume.title,
            "request": {
                "candidate": request.candidate.model_dump(by_alias=True),
                "target_job_id": request.target_job_id,
                "resume_text": request.resume_text,
                "job_snapshot": request.job_snapshot,
                "conversation_session_id": request.conversation_session_id,
                "resume_asset_id": request.resume_asset_id,
                "structured_resume_edited": request.structured_resume_edited,
                "allow_creative": creative_allowed,
            },
        },
    )

    status = "needs_review" if review_items else "completed"
    trace = [
        *initial_trace,
        targeted_render_step,
        rewrite_step,
        vague_step,
        enrich_step,
        tone_step,
        fact_step,
        typo_step,
    ]
    ats_keywords, quality_checks, suggestions = [], [], []
    if not review_items:
        if typo_checks:
            optimized_resume = optimized_resume.model_copy(
                update={
                    "markdown": _apply_typo_fixes(optimized_resume.markdown, typo_checks),
                }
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
            modifications,
            optimized_resume,
        )
        trace.extend([ats_step, finalize_step])

    all_warnings = _unique([*initial_warnings, *external_jd_warnings, *engine.warnings()])
    yield (
        "result",
        ResumeResponse(
            status=status,
            structuredResume=structured,
            baseResume=base_resume,
            targetedResume=targeted_resume,
            optimizedResume=optimized_resume if status == "completed" else None,
            reviewPreviewResume=optimized_resume if status != "completed" else None,
            jobDescription=jd,
            gapAnalysis=gap,
            modifications=modifications,
            atsKeywords=ats_keywords,
            qualityChecks=quality_checks,
            suggestions=suggestions,
            trace=trace,
            warnings=all_warnings,
            reviewItems=review_items,
            factChecks=fact_checks,
            typoChecks=typo_checks,
            vagueChecks=vague_checks,
            enrichments=enrichments,
            toneChecks=tone_checks,
            toneCorrections=tone_corrections,
            scoreBreakdown=score_breakdown,
            needsUserInput=needs_user_input,
            reviewSessionId=review_session_id,
            reviewPhase="draft",
            optimizationPlan=plan,
        ),
    )
    logger.info(
        "workflow.resume.draft.end status=%s score=%s modifications=%s reviewItems=%s factChecks=%s sessionId=%s",
        status,
        gap.score,
        len(modifications),
        len(review_items),
        len(fact_checks),
        review_session_id,
    )
