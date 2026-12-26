import hashlib
import re

from ...llm import NarrativeEngine
from ...models import (
    JobDescriptionAnalysis,
    ResumeEnrichment,
    ResumeToneCheck,
    ResumeToneCorrection,
    ResumeVagueCheck,
    StructuredResume,
)
from .parser import _extract_json_object, _json_list
from .reviewer import ENRICH_SYSTEM_PROMPT, TONE_CORRECT_SYSTEM_PROMPT


def _enrich_vague_content(
    engine: NarrativeEngine,
    vague_checks: list[ResumeVagueCheck],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    markdown: str,
) -> list[ResumeEnrichment]:
    """Enrich vague content with LLM-generated specific details.

    Discard suggestions that declare invented details.

    Leaves the original intact if the model is unavailable.
    """
    if not vague_checks:
        return []

    enrichments: list[ResumeEnrichment] = []

    # Build batch human message
    batch_lines = []
    for i, vc in enumerate(vague_checks):
        batch_lines.append(
            f"{i}. 所属板块：{vc.section}"
            f"\n   原句：{vc.sentence}"
            f"\n   模糊类型：{vc.vagueness_type}"
            f"\n   具体化方向提示：{vc.suggestion_hint}"
        )

    rendered = engine.render(
        system_message=ENRICH_SYSTEM_PROMPT
        + (
            "\n\n输入是多条需要具体化的模糊表述。请为每条输出优化后的版本。\n"
            '请严格输出 JSON 对象：{"items":[{"index":0,"enriched":"...","fabricatedDetails":[],"reason":""},...]}\n'
            "不要输出解释，只输出 JSON。"
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD 关键词：{', '.join(jd.keywords[:12])}\n"
            f"候选技能：{', '.join(structured.skills[:12])}\n\n"
            "待丰富化的模糊条目：\n" + "\n".join(batch_lines)
        ),
        fallback=lambda: '{"items":[]}',
    )
    payload = _extract_json_object(rendered)
    if not payload or "items" not in payload:
        return enrichments
    raw_list = payload["items"]
    if not isinstance(raw_list, list):
        return enrichments

    # Process each item from the batch response
    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        if idx is None or not isinstance(idx, int):
            continue
        if idx < 0 or idx >= len(vague_checks):
            continue
        vc = vague_checks[idx]

        enriched_text = str(entry.get("enriched", vc.sentence)).strip()
        fabricated = _json_list(entry.get("fabricatedDetails", []))
        reason = str(entry.get("reason", "请核对改写后的表述。"))

        # Skip if enrichment didn't change anything meaningful
        if fabricated or enriched_text == vc.sentence or len(enriched_text) < 4:
            continue

        enrichment_id = f"enrich_{hashlib.sha256(enriched_text.encode('utf-8')).hexdigest()[:12]}"
        enrichments.append(
            ResumeEnrichment(
                original=vc.sentence,
                enriched=enriched_text,
                fabricatedDetails=fabricated,
                reason=reason,
                section=vc.section,
                lineIndex=vc.line_index,
                enrichment_id=enrichment_id,
            )
        )

    return enrichments


def _correct_tone_issues(
    engine: NarrativeEngine,
    tone_checks: list[ResumeToneCheck],
    structured: StructuredResume,
    jd: JobDescriptionAnalysis,
    markdown: str,
) -> list[ResumeToneCorrection]:
    """Keep the source untouched if tone correction is unavailable.

    Batches all tone checks into a single LLM call.

    Each correction pairs the original problematic sentence with a
    professional, objective alternative.
    """
    if not tone_checks:
        return []

    corrections: list[ResumeToneCorrection] = []

    # Build batch human message
    batch_lines = []
    for i, tc in enumerate(tone_checks):
        batch_lines.append(
            f"{i}. 所属板块：{tc.section}"
            f"\n   原句：{tc.sentence}"
            f"\n   语气问题类型：{tc.tone_type}"
            f"\n   修正方向：{tc.suggestion_hint}"
        )

    rendered = engine.render(
        system_message=TONE_CORRECT_SYSTEM_PROMPT
        + (
            "\n\n输入是多条需要修正语气的问题表述。请为每条输出修正后的版本。\n"
            '请严格输出 JSON 对象：{"items":[{"index":0,"corrected":"...","reason":""},...]}\n'
            "不要输出解释，只输出 JSON。"
        ),
        human_message=(
            f"目标岗位：{structured.headline}\n"
            f"JD 关键词：{', '.join(jd.keywords[:10])}\n"
            f"候选技能：{', '.join(structured.skills[:10])}\n\n"
            "待修正的语气问题：\n" + "\n".join(batch_lines)
        ),
        fallback=lambda: '{"items":[]}',
    )
    payload = _extract_json_object(rendered)
    if not payload or "items" not in payload:
        return corrections
    raw_list = payload["items"]
    if not isinstance(raw_list, list):
        return corrections

    for entry in raw_list:
        if not isinstance(entry, dict):
            continue
        idx = entry.get("index")
        if idx is None or not isinstance(idx, int):
            continue
        if idx < 0 or idx >= len(tone_checks):
            continue
        tc = tone_checks[idx]

        corrected_text = str(entry.get("corrected", tc.sentence)).strip()
        reason = str(entry.get("reason", "AI 已将语气修正为更专业的表述。"))

        if corrected_text == tc.sentence or len(corrected_text) < 4:
            continue

        correction_id = f"tone_{hashlib.sha256(corrected_text.encode('utf-8')).hexdigest()[:12]}"
        corrections.append(
            ResumeToneCorrection(
                original=tc.sentence,
                corrected=corrected_text,
                toneType=tc.tone_type,
                reason=reason,
                section=tc.section,
                lineIndex=tc.line_index,
                correctionId=correction_id,
            )
        )

    return corrections


_METRIC_PATTERN = re.compile(
    r"\d+(?:\.\d+)?(?:\s*%|\s*ms|\s*s|\s*秒|\s*QPS|\s*万|\s*个|\s*台|\s*次)?",
    re.IGNORECASE,
)
