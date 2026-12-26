import hashlib
import re
from typing import Any

from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeModification,
    ResumeReviewDecision,
    ResumeReviewItem,
    ResumeVariant,
    StructuredResume,
)
from .fact_checker import _normalize_text_for_match
from .rendering import _final_review
from .rewriter import _sanitize_text


def _bullet_body(line: str) -> str:
    return re.sub(r"^\s*[-*]\s*", "", line.strip()).strip()


def _replace_bullet_body(line: str, replacement: str) -> str:
    match = re.match(r"^(\s*[-*]\s*)", line)
    prefix = match.group(1) if match else ""
    return f"{prefix}{replacement}" if prefix else replacement


def _edit_line(markdown: str, index: int, original: str, updated: str) -> str:
    """Apply a suggestion only where its source can be located unambiguously."""
    if not original.strip() or not updated.strip() or len(updated.splitlines()) != 1:
        return markdown
    lines = markdown.splitlines()
    if not (0 <= index < len(lines) and original in lines[index]):
        if markdown.count(original) != 1:
            return markdown
        index = next((i for i, line in enumerate(lines) if original in line), -1)
    if index < 0 or lines[index].count(original) != 1:
        return markdown
    lines[index] = lines[index].replace(original, updated, 1)
    return "\n".join(lines)


def _replace_review_text(
    lines: list[str],
    item: ResumeReviewItem,
    replacement: str,
    candidates: list[str],
) -> bool:
    """Replace a review item's text in rendered markdown lines.

    Draft markdown may have gone through a polish pass, so exact string
    containment is not reliable enough. Fall back to normalized bullet-body
    comparison while preserving list indentation.
    """
    cleaned_replacement = _sanitize_text(replacement)
    cleaned_candidates = [_sanitize_text(candidate) for candidate in candidates if _sanitize_text(candidate)]
    for i, line in enumerate(lines):
        for candidate in cleaned_candidates:
            if candidate in line:
                lines[i] = line.replace(candidate, cleaned_replacement)
                return True

    normalized_candidates = {_normalize_text_for_match(candidate) for candidate in cleaned_candidates}
    for i, line in enumerate(lines):
        body = _bullet_body(line)
        normalized_body = _normalize_text_for_match(body)
        if normalized_body in normalized_candidates:
            lines[i] = _replace_bullet_body(line, cleaned_replacement)
            return True

    if 0 <= item.index < len(lines):
        body = _bullet_body(lines[item.index])
        normalized_body = _normalize_text_for_match(body)
        if normalized_body in normalized_candidates:
            lines[item.index] = _replace_bullet_body(lines[item.index], cleaned_replacement)
            return True
    return False


def _apply_review_decisions(
    engine: NarrativeEngine,
    draft_state: dict,
    review_decisions: list[ResumeReviewDecision],
    user_supplements: list[dict[str, Any]],
) -> tuple[ResumeVariant, list[ResumeModification], list[ResumeReviewItem], list[str]]:
    """Rebuild optimized resume sections by applying user review decisions.

    Returns (optimized_resume, modifications, updated_review_items, raw_sections).

    Decision semantics:
      - Regular items: accept → keep suggestedSentence; reject → revert to originalSentence.
      - fact_check items: accept → keep claim; reject → delete the sentence from markdown;
        supplement → rewrite with user evidence.
    """
    structured = (
        draft_state["structured"]
        if isinstance(draft_state["structured"], StructuredResume)
        else StructuredResume.model_validate(draft_state["structured"])
    )
    jd = (
        draft_state["jd"]
        if isinstance(draft_state["jd"], JobDescriptionAnalysis)
        else JobDescriptionAnalysis.model_validate(draft_state["jd"])
    )
    title: str = draft_state["title"]
    sections: list[str] = list(draft_state["raw_sections"])
    modifications: list[ResumeModification] = [
        ResumeModification(**m) if isinstance(m, dict) else m for m in draft_state.get("modifications", [])
    ]
    review_items: list[ResumeReviewItem] = [
        ResumeReviewItem(**ri) if isinstance(ri, dict) else ri for ri in draft_state.get("review_items", [])
    ]

    # Build quick decision lookup by item_id
    decision_map: dict[str, ResumeReviewDecision] = {}
    for d in review_decisions:
        decision_map[d.item_id] = d

    # ── Phase 1: Apply regular (non-fact_check) decisions to raw_sections ──
    for item in review_items:
        if item.id.startswith("fact_"):
            continue  # handled in Phase 2 at the markdown level
        decision = decision_map.get(item.id)
        if decision is None:
            continue

        item.decision = decision.decision
        if decision.supplement_text:
            item.supplement_text = decision.supplement_text

        if decision.decision == "accept":
            item.status = "accepted"
            _replace_review_text(
                sections,
                item,
                item.suggested_sentence,
                [item.original_sentence, item.suggested_sentence],
            )

        elif decision.decision == "reject":
            item.status = "rejected"
            _replace_review_text(
                sections,
                item,
                item.original_sentence,
                [item.suggested_sentence, item.original_sentence],
            )

        elif decision.decision == "supplement":
            item.status = "needs_evidence"
            supplement_text = decision.supplement_text or ""
            rewritten = _rewrite_bullet_with_supplement(
                engine,
                item.original_sentence,
                item.section,
                supplement_text,
                structured,
                jd,
            )
            _replace_review_text(
                sections,
                item,
                rewritten,
                [item.suggested_sentence, item.original_sentence],
            )
            item.suggested_sentence = rewritten

    # ── Rebuild markdown from updated sections (NO LLM polish — deterministic only) ──
    draft_markdown = "\n".join(sections).strip()

    # ── Phase 2: Apply fact_check decisions at the markdown level ──
    for item in review_items:
        if not item.id.startswith("fact_"):
            continue
        decision = decision_map.get(item.id)
        if decision is None:
            continue

        item.decision = decision.decision
        if decision.supplement_text:
            item.supplement_text = decision.supplement_text

        target_sentence = _sanitize_text(item.suggested_sentence)
        if not target_sentence:
            continue

        if decision.decision == "reject":
            # Delete the problematic sentence from the markdown
            item.status = "rejected"
            lines = draft_markdown.splitlines()
            kept: list[str] = []
            for line in lines:
                stripped = line.strip()
                # Strip bullet prefix for comparison
                bullet_body = re.sub(r"^\s*[-*]\s*", "", stripped).strip()
                if _sanitize_text(bullet_body) == target_sentence:
                    continue  # remove this line
                kept.append(line)
            draft_markdown = "\n".join(kept)

        elif decision.decision == "accept":
            item.status = "accepted"
            # Keep the claim as-is — nothing to change

        elif decision.decision == "supplement":
            item.status = "needs_evidence"
            supplement_text = decision.supplement_text or ""
            rewritten = _rewrite_bullet_with_supplement(
                engine,
                item.original_sentence,
                item.section,
                supplement_text,
                structured,
                jd,
            )
            # Replace in markdown: try exact match first, then per-line
            if item.suggested_sentence in draft_markdown:
                draft_markdown = draft_markdown.replace(item.suggested_sentence, rewritten)
            else:
                lines = draft_markdown.splitlines()
                for i, line in enumerate(lines):
                    bullet_body = re.sub(r"^\s*[-*]\s*", "", line.strip()).strip()
                    if _sanitize_text(bullet_body) == target_sentence:
                        lines[i] = line.replace(
                            item.suggested_sentence if item.suggested_sentence in line else bullet_body,
                            rewritten,
                        )
                draft_markdown = "\n".join(lines)
            item.suggested_sentence = rewritten

    # ── Final deterministic review only (no LLM polish) ──
    reviewed, _ = _final_review(draft_markdown)
    return (
        ResumeVariant(title=title, markdown=reviewed),
        modifications,
        review_items,
        sections,
    )


def _rewrite_bullet_with_supplement(
    engine: NarrativeEngine,
    original: str,
    section: str,
    supplement_text: str,
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
) -> str:
    """Re-rewrite a bullet with user-supplied evidence/context."""
    s = section.strip().lower()
    if "project" in s:
        prefix = "项目经验"
    elif "intern" in s:
        prefix = "实习经验"
    else:
        prefix = "工作经历"

    rendered = engine.render(
        system_message=(
            "你是中文技术简历优化 Agent。用户提供了补充信息，请根据补充内容重写这条简历要点。"
            '使用"动作动词 + 技术/职责 + 结果"的表达。不要编造用户未提供的数字或事实。'
            "只输出一条优化后中文句子，不要输出标题或解释。"
        ),
        human_message=(
            f"岗位方向：{structured.headline}\n"
            f"JD关键词：{', '.join(jd.keywords[:10])}\n"
            f"所属板块：{prefix}\n"
            f"原始句子：{original}\n"
            f"用户补充说明：{supplement_text}\n"
            "请输出优化后的句子。"
        ),
        fallback=lambda: original,
    )
    rewritten = _sanitize_text(rendered)
    return rewritten if len(rewritten) >= 4 else original


def _fact_review_item_id(sentence: str) -> str:
    """Stable fact-review id derived from sentence content, not markdown line number."""
    normalized = _sanitize_text(sentence)
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return f"fact_{digest}"
