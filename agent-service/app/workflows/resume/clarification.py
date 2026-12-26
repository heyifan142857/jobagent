import hashlib
import re

from ...domain_tools.resume import ProjectEntry, _split_tech_tokens
from ...models import (
    JobDescriptionAnalysis,
    ResumeClarification,
    ResumeGapAnalysis,
    ResumeModification,
    ResumeUserInputRequest,
    StructuredResume,
)
from ...tools import ResumeOutline
from .fact_checker import _extract_claims, _verify_claim
from .parser import _unique
from .scoring import _QUESTION_COPY


def _make_input_request(
    field: str,
    question: str,
    hint: str,
    placeholder: str,
    *,
    project_key: str,
    project_name: str = "",
    project_index: int | None = None,
    anchor_text: str = "",
    legacy_id: str | None = None,
    request_type: str = "project_detail",
) -> ResumeUserInputRequest:
    return ResumeUserInputRequest(
        id=f"clarify-{hashlib.sha256(f'{project_key}:{field}:{question}'.encode('utf-8')).hexdigest()[:10]}",
        type=request_type,
        message=question,
        question=question,
        fields=[field] if field else [],
        hint=hint,
        placeholder=placeholder,
        anchorText=anchor_text or project_name or None,
        projectName=project_name or None,
        projectIndex=project_index,
        projectKey=project_key,
        relatedItemId=legacy_id,
    )


def _project_answers(
    project: ProjectEntry,
    field: str,
    jd: JobDescriptionAnalysis,
    source: list[str],
) -> tuple[list[str], list[str]]:
    """Only offer verbatim evidence. Prompts guide typing and are never answers."""
    passages = _unique([p.strip() for p in [*project.bullets, project.description] if p.strip()])
    # Do not turn planned or explicitly unused technologies into factual choices.
    passages = [
        line
        for line in passages
        if line in source
        and not re.search(
            r"待补充|例如|计划|预计|待确认|TODO|[?？]|尚未|未使用|未采用|未完成|没有|不涉及|未上线",
            line,
            re.I,
        )
    ]
    body = " ".join([*project.tech_stack, *passages])
    skills = _unique([*jd.required_skills, *jd.bonus_skills])

    def relevance(text: str) -> int:
        return sum(_verify_claim({"type": "technology", "value": skill}, text) for skill in skills)

    if field == "techStack":
        technologies = [c["value"] for c in _extract_claims(body) if c["type"] == "technology"]
        candidates = _unique([*project.tech_stack, *technologies])
    else:
        pattern = (
            r"完成|验证|通过|发布|验收|投入|实现|解决|支持|修复|节省|减少|加速|缩短"
            if field == "results"
            else r"开发|设计|编写|维护|实现|重构|排查|搭建|测试|调试|部署|优化|负责|协助"
        )
        candidates = [p for p in passages if re.search(pattern, p)]
    options = [text for text in candidates if 0 < len(text) <= 90 and any(text in line for line in source)]
    options.sort(key=relevance, reverse=True)

    prompts = []
    if field == "results":
        topics = [
            (r"Redis|缓存", "缓存命中率或接口耗时"),
            (r"MySQL|SQL|索引|数据库", "查询耗时或慢查询数量"),
            (r"React|Vue|前端|页面", "首屏加载时间或交互体验"),
            (r"Kafka|消息队列|RabbitMQ", "消息吞吐量或积压情况"),
            (r"检索|RAG|向量库", "检索准确率或召回效果"),
            (r"测试|缺陷", "测试范围或缺陷修复情况"),
        ]
        for pattern, topic in topics:
            if re.search(pattern, body, re.I):
                prompts.append(f"补充{topic}")
        if not prompts:
            prompts = [f"补充「{project.name or '该项目'}」的验收或使用情况"]
    return options[:3], prompts[:2]


def _optimization_plan(
    structured: StructuredResume,
    outline: ResumeOutline,
    jd: JobDescriptionAnalysis,
    gap: ResumeGapAnalysis,
    missing: ResumeUserInputRequest | None,
) -> tuple[list[str], list[ResumeUserInputRequest]]:
    actions: list[str] = []
    if gap.matched:
        actions.append(f"突出与岗位最相关的经历：{'、'.join(gap.matched[:4])}")
    if gap.weak_expressions or any(re.search(r"参与|协助|配合", p) for p in structured.projects):
        actions.append("把空泛的「参与 / 负责」改成具体模块与个人贡献")
    actions.append("补充你确认的技术细节与项目成果，未确认的数据不写入")
    if gap.missing:
        actions.append(f"JD 中的{'、'.join(gap.missing[:3])}暂无简历依据，不会硬凑关键词")
    else:
        actions.append("最后统一检查事实依据、语言表达与 ATS 可读性")

    if missing:
        key = "new:main-project"
        questions: list[ResumeUserInputRequest] = []
        for field in ("projectName", "responsibilities", "techStack", "results"):
            copy = _QUESTION_COPY[field]
            questions.append(
                _make_input_request(
                    field,
                    copy["question"],
                    copy["hint"],
                    copy["placeholder"],
                    project_key=key,
                    request_type="missing_project",
                )
            )
        return actions, questions

    ranked: list[tuple[float, int, ProjectEntry, list[str], str]] = []
    for index, project in enumerate(outline.projects):
        raw_name = (project.name or "").strip()
        if re.search(r"^(?:项目经历|项目)$|无性能数据|只在本地|我负责|仅本地", raw_name):
            name = ""
        else:
            name = raw_name
        related = [s for s in structured.projects if name and name in s]
        body = " ".join([project.description, *project.tech_stack, *project.bullets, *related]).strip()
        if not name and not body:
            continue
        weak_bullet = next((b for b in project.bullets if re.search(r"参与|协助|配合|做过", b)), "")
        anchor = weak_bullet or (project.bullets[0] if project.bullets else name)
        has_concrete_duty = bool(
            re.search(
                r"(?:负责|开发|实现|设计|搭建|完成|编写|部署|测试|优化|维护)[^，。；、\s]{2,}",
                body,
            )
        )
        fields: list[str] = []
        if not re.search(
            r"[%％]|毫秒|ms\b|QPS|上线|交付|节省|降低|提升|缩短|用户|覆盖|落地",
            body,
            re.I,
        ):
            fields.append("results")
        if not project.bullets or (not has_concrete_duty and (weak_bullet or len(body) < 50)):
            fields.append("responsibilities")
        skills = [s for s in jd.required_skills if _verify_claim({"type": "technology", "value": s}, body)]
        if not skills and jd.required_skills:
            fields.append("techStack")
        if fields:
            score = len(skills) * 10 + len(fields) * 2 - index * 0.01
            ranked.append((-score, index, project, fields, anchor))

    ranked.sort(key=lambda item: item[0])
    questions = []
    per_project: dict[int, int] = {}
    for _, index, project, fields, anchor in ranked:
        name = project.name or "这段项目经历"
        for field in fields:
            if len(questions) >= 4 or per_project.get(index, 0) >= 2:
                continue
            copy = dict(_QUESTION_COPY[field])
            if field == "results" and "Redis" in " ".join(project.bullets):
                copy["question"] = f"在「{name}」里，Redis 具体用在了什么场景？性能或稳定性有什么变化？"
                copy["placeholder"] = "填写真实的缓存场景和效果，没有测量数据也可以描述验证方法。"
            elif field == "results" and re.search(r"无性能数据|无数据|没有数据|本地运行|未上线", body):
                copy["question"] = (
                    f"「{name}」完成了哪些具体功能或交付结果？（没有性能数据也可以写功能演示或验收情况）"
                )
            elif field == "results":
                copy["question"] = f"「{name}」最后交付了什么结果？有没有前后对比？"
            elif field == "responsibilities":
                copy["question"] = f"在「{name}」中，你具体承担了哪些工作？"
            elif field == "techStack":
                copy["question"] = f"「{name}」实际用到了哪些核心技术？各自负责什么？"
            structured_index = (
                structured.projects.index(project.name)
                if project.name and structured.projects.count(project.name) == 1
                else index
            )
            question = _make_input_request(
                field,
                copy["question"],
                copy["hint"],
                copy["placeholder"],
                project_key=f"outline:{index}",
                project_name=name,
                project_index=index,
                anchor_text=anchor,
                legacy_id=str(structured_index),
            )
            question.answer_options, question.follow_up_prompts = _project_answers(
                project,
                field,
                jd,
                structured.projects,
            )
            questions.append(question)
            per_project[index] = per_project.get(index, 0) + 1
            if len(questions) >= 4:
                break
        if len(questions) >= 4:
            break

    if not questions:
        questions.append(
            _make_input_request(
                "",
                "简历事实和结构已经比较完整，按这份优化计划直接开始？",
                "接下来只做表达优化、事实核验和排版检查，不会改动你的真实经历。",
                "",
                project_key="confirm:plan",
                request_type="plan",
            )
        )
    return actions, questions


CREATIVE_INTENT_RE = re.compile(
    r"(帮我编|你帮我编|编一下|编一个|编些|合理虚构|允许编造|虚构.{0,6}指标|自由发挥|合理创作|"
    r"让\s*AI\s*帮我写|让模型.{0,4}写|你来帮我写|允许.{0,4}创作|不用管原文)",
    re.I,
)

_FIELD_COPY = {
    "projectName": "项目名称",
    "responsibilities": "个人职责",
    "techStack": "核心技术",
    "results": "项目成果",
}


def is_creative_answer_text(text: str) -> bool:
    return bool(CREATIVE_INTENT_RE.search(text or ""))


def is_creative_clarification(item) -> bool:
    return bool(getattr(item, "creative", False) or is_creative_answer_text(getattr(item, "answer", "")))


def request_allows_creative(request) -> bool:
    return bool(
        getattr(request, "allow_creative", False)
        or any(is_creative_clarification(c) for c in getattr(request, "clarifications", []))
    )


def merge_bullet_with_answer(old_bullet: str, answer: str) -> str:
    old_raw = (old_bullet or "").strip()
    old_clean = old_raw.rstrip("。；;，, ")
    answer_clean = (answer or "").strip().strip("，,；;。 ")
    answer_clean = re.sub(r"^(?:并且|同时|以及)", "", answer_clean).strip()
    suffix = "。" if old_raw.endswith("。") else ""
    if not old_clean:
        return f"{answer_clean}{suffix}" if answer_clean and not answer_clean.endswith("。") else answer_clean
    if not answer_clean or answer_clean in old_clean:
        return old_bullet
    if old_clean in answer_clean:
        return f"{answer_clean.rstrip('。')}{suffix}"
    if re.match(r"^(?:不是|更正|改为|应该是|其实是)", answer_clean):
        return f"{answer_clean.rstrip('。')}{suffix}"
    return f"{old_clean}，{answer_clean}{suffix}"


def build_clarification_edit_instructions(request) -> str:
    parts: list[str] = []
    if (request.edit_instructions or "").strip():
        parts.append(request.edit_instructions.strip())
    for c in getattr(request, "clarifications", []):
        label = _FIELD_COPY.get(c.field, c.field or "经历细节")
        project = (c.project_name or "").strip()
        target = f"项目「{project}」" if project else "对应经历"
        anchor = (c.original_text or "").strip()
        if is_creative_clarification(c):
            hint = (c.answer or "").strip()
            hint_part = f"用户给的方向提示：「{hint}」。" if hint and not is_creative_answer_text(hint) else ""
            parts.append(
                f"用户明确授权 AI 在{target}的「{label}」上结合原文进行合理创作补写（用户已知悉内容由模型创作并会自行核对调整数字）。"
                f"{hint_part}请结合该项目原有上下文，直接产出专业、具体、可信的成品句子；"
                "允许创作合理的实现细节与量化指标，不要使用“待补充”占位符，不要在正文出现“AI”“示例”字样。"
            )
        elif (c.answer or "").strip():
            anchor_part = f"对应原文「{anchor}」" if anchor else target
            parts.append(
                f"针对{anchor_part}的「{label}」用户补充了信息：「{c.answer.strip()}」。"
                "请把用户补充与原文有效事实自然融合成通顺、具体的条目，保留原文核心事实与用户补充，不要遗漏用户补充。"
            )
    if getattr(request, "allow_creative", False) and not any(
        is_creative_clarification(c) for c in getattr(request, "clarifications", [])
    ):
        parts.append(
            "用户已开启「允许 AI 合理创作」：可以在项目职责、实现细节与量化指标上结合原文合理创作补写（姓名、学校、公司等身份事实保持原文），"
            "直接输出专业成品句子，不要使用占位符。"
        )
    return "\n".join(parts)


def _apply_clarifications(
    structured: StructuredResume,
    outline: ResumeOutline,
    clarifications: list[ResumeClarification],
) -> tuple[StructuredResume, ResumeOutline, list[str], list[ResumeModification]]:
    valid = [
        c
        for c in clarifications
        if c.answer.strip() and c.field in {"projectName", "techStack", "responsibilities", "results"}
    ]
    if not valid:
        return structured, outline, [], []

    groups: dict[str, list[ResumeClarification]] = {}
    for item in valid:
        key = item.project_key or (
            f"outline:{item.project_index}" if item.project_index is not None else f"q:{item.question_id}"
        )
        groups.setdefault(key, []).append(item)

    created: dict[str, ProjectEntry] = {}
    evidence_lines: list[str] = []
    extra_modifications: list[ResumeModification] = []
    extra_skills: list[str] = []
    label_prefix = re.compile(
        r"^(?:个人职责|主要职责|项目职责|职责|项目成果|成果|结果|技术栈|使用技术)\s*[:：]\s*"
    )

    for key, items in groups.items():
        first = items[0]
        entry: ProjectEntry | None = None
        if key.startswith("new:"):
            entry = created.get(key)
            if entry is None:
                entry = ProjectEntry(name="补充项目")
                outline.projects.append(entry)
                created[key] = entry
        else:
            if first.project_index is not None and 0 <= first.project_index < len(outline.projects):
                indexed = outline.projects[first.project_index]
                if not first.project_name or indexed.name == first.project_name:
                    entry = indexed
            if entry is None and first.project_name:
                matches = [p for p in outline.projects if p.name == first.project_name]
                if len(matches) == 1:
                    entry = matches[0]
            if (
                entry is None
                and not first.project_name
                and first.project_index is None
                and len(outline.projects) == 1
            ):
                entry = outline.projects[0]
            if entry is None:
                raise ValueError("无法定位补充内容对应的项目，请重新生成优化计划。")

        for item in items:
            if is_creative_clarification(item):
                continue
            answer = label_prefix.sub("", item.answer.strip()).strip()
            if not answer:
                continue
            if item.field == "projectName":
                entry.name = answer[:80]
            elif item.field == "techStack" and entry is not None:
                tokens = [
                    t
                    for t in _split_tech_tokens(answer)
                    if len(t) <= 32 and (re.search(r"[A-Za-z+#]", t) or len(t) <= 8)
                ]
                if not tokens:
                    tokens = [answer[:40]]
                entry.tech_stack = _unique([*entry.tech_stack, *tokens])
                extra_skills.extend(tokens)
            elif item.field in {"responsibilities", "results"} and entry is not None:
                if answer in entry.bullets:
                    # A selected source sentence indicates emphasis, not a new achievement.
                    entry.bullets.remove(answer)
                    entry.bullets.insert(0, answer)
                    continue
                if answer == entry.description:
                    continue
                anchor = (item.original_text or "").strip()
                target_idx = -1
                if anchor:
                    for idx, bullet in enumerate(entry.bullets):
                        b = bullet.strip()
                        if b == anchor or anchor in b:
                            target_idx = idx
                            break
                if target_idx >= 0:
                    original_bullet = entry.bullets[target_idx]
                    merged = merge_bullet_with_answer(original_bullet, answer)
                    entry.bullets[target_idx] = merged
                elif entry.bullets:
                    original_bullet = entry.bullets[-1]
                    merged = merge_bullet_with_answer(original_bullet, answer)
                    entry.bullets[-1] = merged
                else:
                    original_bullet = item.original_text or entry.name
                    merged = answer
                    entry.bullets.append(merged)
                if merged != original_bullet or original_bullet not in entry.bullets:
                    evidence_lines.append(f"{entry.name}（{item.field}）：{merged}")
                    extra_modifications.append(
                        ResumeModification(
                            original=original_bullet or item.original_text or entry.name,
                            optimized=merged,
                            reason="根据你补充确认的真实经历写入",
                            evidence=[answer, merged],
                        )
                    )

    project_lines: list[str] = []
    for entry in outline.projects:
        if entry.name:
            project_lines.append(entry.name)
        if entry.tech_stack:
            project_lines.append(" ".join(entry.tech_stack))
        if entry.description:
            project_lines.extend(["项目描述", entry.description])
        if entry.bullets:
            project_lines.extend(["工作内容", *entry.bullets])

    updated_skills = list(structured.skills)
    for skill in extra_skills:
        if skill not in updated_skills:
            updated_skills.append(skill)
    updated_structured = structured.model_copy(
        update={
            "projects": project_lines,
            "skills": updated_skills,
        }
    )
    return updated_structured, outline, evidence_lines, extra_modifications


def _check_missing_projects(
    structured: StructuredResume, jd: JobDescriptionAnalysis
) -> ResumeUserInputRequest | None:
    """Check if candidate needs to provide project info."""
    has_projects = any(
        item.strip() and item != "补充与你目标岗位最相关的项目成果。" for item in structured.projects
    )
    has_experience = bool(structured.experience or structured.internships)
    needs_project = bool(jd.required_skills) and not has_projects and not has_experience
    if needs_project:
        return ResumeUserInputRequest(
            type="missing_project",
            message="目标岗位要求相关项目或实习经历，但简历中缺少项目信息。请补充项目经历，以便生成更有针对性的简历。",
            fields=["projectName", "techStack", "responsibilities", "results"],
        )
    return None
