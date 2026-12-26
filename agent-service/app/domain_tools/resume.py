import json
import logging
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from ..data_store import get_data_store
from ..llm import NarrativeEngine
from ..models import CandidateProfile, StructuredResume
from ..target_role_normalize import normalize_resume_title, normalize_role_terms

logger = logging.getLogger(__name__)

SECTION_HEADINGS = {
    "education": {"教育背景", "教育经历", "教育"},
    "internships": {"实习经验", "实习经历", "实习", "工作经历", "工作经验", "实践经历", "工作/实习经历", "实习/工作经历"},
    "projects": {"项目", "项目经历", "项目经验"},
    "skills": {"技能", "专业技能", "技能清单", "技术栈", "技能亮点"},
}
_YEAR = r"(?:19|20)\d{2}"
_YEAR_MONTH = rf"{_YEAR}[./-](?:0?[1-9]|1[0-2])(?!\d)"
DATE_RANGE_PATTERN = re.compile(
    rf"{_YEAR}\s*[-~至]\s*(?:{_YEAR}|至今)(?!\d)|{_YEAR_MONTH}(?:\s*[-~至]\s*(?:{_YEAR_MONTH}|至今))?"
)
DESCRIPTION_LABELS = {"项目描述", "项目介绍", "项目简介", "项目概述"}
WORK_LABELS = {"工作内容", "职责描述", "主要工作", "项目职责", "职责"}
PLACEHOLDER_PROJECT = "补充与你目标岗位最相关的项目成果。"
PROJECT_HEADING_MARKER = "__PROJECT_HEADING__ "
PROJECT_BULLET_MARKER = "__PROJECT_BULLET__ "

# Personality trait keywords that should NOT appear in the skills section.
# These are personal attributes suitable for the profile summary, not technical skills.
_TRAIT_WORDS: set[str] = {
    "快", "抗造", "诚实", "便宜", "踏实", "勤奋", "努力", "靠谱",
    "负责", "耐心", "认真", "乐观", "好学", "动手", "抗压", "守信",
}

@dataclass
class EducationEntry:
    title: str = ""
    date_range: str = ""
    details: list[str] = field(default_factory=list)


@dataclass
class TimelineEntry:
    title: str = ""
    date_range: str = ""
    bullets: list[str] = field(default_factory=list)


@dataclass
class ProjectEntry:
    name: str = ""
    tech_stack: list[str] = field(default_factory=list)
    description: str = ""
    bullets: list[str] = field(default_factory=list)


@dataclass
class SkillEntry:
    name: str = ""
    description: str = ""


@dataclass
class ResumeOutline:
    title: str = ""
    gender: str = ""
    birth_date: str = ""
    homepage: str = ""
    summary: str = ""
    education: list[EducationEntry] = field(default_factory=list)
    internships: list[TimelineEntry] = field(default_factory=list)
    projects: list[ProjectEntry] = field(default_factory=list)
    skills: list[SkillEntry] = field(default_factory=list)
    traits: list[SkillEntry] = field(default_factory=list)


def _normalize_text(text: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", text or "")
    normalized = normalized.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")
    return normalized


def _clean_resume_line(line: str) -> str:
    normalized = _normalize_text(line)
    normalized = re.sub(r"^\s*#+\s*", "", normalized)
    normalized = re.sub(r"^\s*(?:[-•◦]\s*|\*\s+|\d+[.)、]\s+)", "", normalized)
    normalized = normalized.strip()
    normalized = re.sub(r"^`(.+)`$", r"\1", normalized)
    normalized = re.sub(r"\*\*([^*]+)\*\*", r"\1", normalized)
    normalized = re.sub(r"__([^_]+)__", r"\1", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


def _section_name(line: str) -> str | None:
    normalized = _clean_resume_line(line).strip("：:")
    normalized = normalized.replace("／", "/")
    for section, headings in SECTION_HEADINGS.items():
        if normalized in headings:
            return section
    return None


def _markdown_heading(raw_line: str) -> tuple[int, str] | None:
    match = re.match(r"^\s*(#{1,6})\s+(.+?)\s*$", _normalize_text(raw_line))
    if not match:
        return None
    return len(match.group(1)), _clean_resume_line(match.group(2))


def _is_markdown_bullet(raw_line: str) -> bool:
    return bool(re.match(r"^\s*(?:[-*•◦]\s+|\d+[.)、]\s+)", _normalize_text(raw_line)))


def _extract_section_lines(text: str, section_name: str, limit: int = 12) -> list[str]:
    _, sections = _split_resume_sections(text)
    return _unique_values(sections.get(section_name, []))[:limit]


def _unique_values(items: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = _clean_resume_line(item)
        if not cleaned:
            continue
        lowered = cleaned.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        result.append(cleaned)
    return result


def _split_resume_sections(text: str) -> tuple[list[str], dict[str, list[str]]]:
    header_lines: list[str] = []
    sections = {name: [] for name in SECTION_HEADINGS}
    active_section: str | None = None
    seen_known_section = False
    for raw_line in _normalize_text(text).splitlines():
        cleaned = _clean_resume_line(raw_line)
        if not cleaned:
            continue
        md_heading = _markdown_heading(raw_line)
        if md_heading:
            level, title = md_heading
            heading = _section_name(title)
            if heading:
                active_section = heading
                seen_known_section = True
                continue
            if active_section == "projects" and level >= 3:
                sections["projects"].append(f"{PROJECT_HEADING_MARKER}{title}")
                continue
            if level <= 2 or seen_known_section:
                if not seen_known_section and not header_lines:
                    header_lines.append(title)
                active_section = None if not seen_known_section else "__ignore__"
                continue

        heading = _section_name(cleaned)
        if heading:
            active_section = heading
            seen_known_section = True
            continue
        if active_section is None:
            header_lines.append(cleaned)
        elif active_section in sections:
            if active_section == "projects" and _is_markdown_bullet(raw_line):
                sections[active_section].append(f"{PROJECT_BULLET_MARKER}{cleaned}")
                continue
            sections[active_section].append(cleaned)
    return header_lines, sections


def _looks_like_date_range(line: str) -> bool:
    return bool(DATE_RANGE_PATTERN.search(_clean_resume_line(line)))


def _extract_date_range(line: str) -> str:
    match = DATE_RANGE_PATTERN.search(_clean_resume_line(line))
    return match.group(0).strip() if match else ""


def _looks_like_school_line(line: str) -> bool:
    cleaned = _clean_resume_line(line)
    if _looks_like_date_range(cleaned):
        return False
    return any(marker in cleaned for marker in ("大学", "学院", "学校", "本科", "硕士", "博士", "专业"))


def _looks_like_timeline_title(line: str) -> bool:
    cleaned = _clean_resume_line(line)
    if _looks_like_date_range(cleaned):
        return False
    if len(cleaned) > 80 or cleaned.endswith(("。", "；", ";", "：", ":")):
        return False
    title_markers = ("公司", "科技", "集团", "工作室", "实验室", "工程师", "开发", "实习", "部门", "平台")
    return " - " in cleaned or any(marker in cleaned for marker in title_markers)


def _looks_like_skill_line(line: str) -> bool:
    cleaned = _clean_resume_line(line)
    if "：" in cleaned:
        return True
    if ":" in cleaned and len(cleaned.split(":", maxsplit=1)[0]) <= 16:
        return True
    return False


def _looks_like_tech_stack_candidate(line: str) -> bool:
    cleaned = _clean_resume_line(line)
    if not cleaned or any(label in cleaned for label in [*DESCRIPTION_LABELS, *WORK_LABELS]):
        return False
    if _looks_like_date_range(cleaned) or "http" in cleaned.lower():
        return False
    if re.search(r"[\u4e00-\u9fff]{4,}", cleaned):
        return False
    tokens = [token for token in re.split(r"[\s,，/、]+", cleaned) if token]
    if len(tokens) < 2 or len(tokens) > 12:
        return False
    alpha_tokens = sum(1 for token in tokens if re.search(r"[A-Za-z]", token))
    return alpha_tokens >= 2


def _looks_like_project_title(line: str) -> bool:
    cleaned = _clean_resume_line(line)
    if not cleaned or _looks_like_date_range(cleaned):
        return False
    if cleaned.strip("：:") in DESCRIPTION_LABELS or cleaned.strip("：:") in WORK_LABELS:
        return False
    if _looks_like_tech_stack_candidate(cleaned) or _looks_like_timeline_title(cleaned):
        return False
    if len(cleaned) > 40 or any(token in cleaned for token in ("。", "；", ";", "：", ":")):
        return False
    return True


def _extract_personal_fields(header_lines: list[str], candidate_profile: CandidateProfile) -> dict[str, str]:
    fields = {
        "title": "",
        "gender": "",
        "birth_date": "",
        "homepage": "",
    }
    for index, line in enumerate(header_lines):
        cleaned = _clean_resume_line(line)
        if not cleaned:
            continue
        if index == 0:
            title = normalize_resume_title(cleaned)
            if " - " in title:
                fields["title"] = title
                continue
        if cleaned.startswith("性别"):
            fields["gender"] = cleaned.split("：", maxsplit=1)[-1].split(":", maxsplit=1)[-1].strip()
            continue
        if cleaned.startswith("出生年月") or cleaned.startswith("出生日期"):
            fields["birth_date"] = cleaned.split("：", maxsplit=1)[-1].split(":", maxsplit=1)[-1].strip()
            continue
        if cleaned.startswith("个人主页"):
            fields["homepage"] = cleaned.split("：", maxsplit=1)[-1].split(":", maxsplit=1)[-1].strip()
            continue
    if not fields["title"]:
        fields["title"] = f"{candidate_profile.name} - {candidate_profile.target_role}"
    fields["title"] = normalize_resume_title(fields["title"])
    return fields


def _extract_summary(header_lines: list[str], candidate_profile: CandidateProfile) -> str:
    # Profile builders may pass the entire upload as a fallback summary.
    summary = candidate_profile.summary or ""
    if summary and not summary.lstrip().startswith("# ") and len(summary) <= 400:
        return normalize_role_terms(_clean_resume_line(summary))
    ignored_prefixes = ("性别", "出生年月", "出生日期", "个人主页", "手机", "电话", "微信", "QQ", "GitHub", "生日", "邮箱")
    content_lines = [
        _clean_resume_line(line)
        for line in header_lines[1:]
        if _clean_resume_line(line) and not _clean_resume_line(line).startswith(ignored_prefixes)
    ]
    return " ".join(content_lines[:2]).strip()


def _parse_education_entries(lines: list[str]) -> list[EducationEntry]:
    entries: list[EducationEntry] = []
    current: EducationEntry | None = None
    for line in lines:
        cleaned = _clean_resume_line(line)
        embedded_date = _extract_date_range(cleaned)
        if embedded_date and any(marker in cleaned for marker in ("大学", "学院", "学校", "本科", "硕士", "博士", "专业")):
            if current and (current.title or current.details):
                entries.append(current)
            title = _clean_resume_line(cleaned.replace(embedded_date, ""))
            current = EducationEntry(title=title, date_range=embedded_date)
            continue
        if _looks_like_school_line(cleaned):
            if current and (current.title or current.details):
                entries.append(current)
            current = EducationEntry(title=cleaned)
            continue
        if _looks_like_date_range(cleaned):
            if current is None:
                current = EducationEntry()
            current.date_range = cleaned
            continue
        if current is None:
            current = EducationEntry()
        current.details.append(cleaned)
    if current and (current.title or current.details):
        entries.append(current)
    return entries


def _parse_timeline_entries(lines: list[str]) -> list[TimelineEntry]:
    entries: list[TimelineEntry] = []
    current: TimelineEntry | None = None
    for line in lines:
        cleaned = _clean_resume_line(line)
        if _looks_like_timeline_title(cleaned):
            if current and (current.title or current.bullets):
                entries.append(current)
            current = TimelineEntry(title=cleaned)
            continue
        if _looks_like_date_range(cleaned):
            if not re.fullmatch(r"(?:19|20)\d{2}[./-]\d{1,2}\s*(?:[-~至]\s*(?:(?:19|20)\d{2}[./-]\d{1,2}|至今))?", cleaned):
                if current is None:
                    current = TimelineEntry()
                current.bullets.append(cleaned)
                continue
            if current is None:
                current = TimelineEntry()
            current.date_range = cleaned
            continue
        if current is None:
            current = TimelineEntry()
        current.bullets.append(cleaned)
    if current and (current.title or current.bullets):
        entries.append(current)
    return entries


_VERSIONED_TECH_PATTERNS: tuple[tuple[str, str], ...] = (
    ("React", r"react\s*18(?:\.\d+)?"),
    ("React", r"react\s*17(?:\.\d+)?"),
    ("React", r"react\s*16(?:\.\d+)?"),
    ("Vue.js", r"vue\s*3(?:\.\d+)?"),
    ("Vue.js", r"vue\s*2(?:\.\d+)?"),
    ("Angular", r"angular\s*\d+(?:\.\d+)?"),
    ("Node.js", r"node\s*18(?:\.\d+)?"),
    ("Java", r"java\s*\d{1,2}"),
    ("Python", r"python\s*3(?:\.\d+)?"),
)


def _merge_versioned_tech_tokens(value: str) -> str:
    merged = value
    for canonical, pattern in _VERSIONED_TECH_PATTERNS:
        merged = re.sub(pattern, canonical, merged, flags=re.IGNORECASE)
    return merged


def _is_noise_skill_token(token: str) -> bool:
    cleaned = token.strip()
    if not cleaned:
        return True
    if re.fullmatch(r"\d{1,3}(?:\.\d+)?", cleaned):
        return True
    if cleaned.lower() in {"and", "or", "with", "using"}:
        return True
    return False


_MULTI_WORD_SKILL_PATTERNS: tuple[tuple[str, str], ...] = (
    ("Tailwind CSS", r"tailwind\s*css"),
    ("Spring Boot", r"spring\s+boot"),
    ("Node.js", r"node\s*\.?\s*js"),
    ("Next.js", r"next\s*\.?\s*js"),
    ("Vue.js", r"vue\s*\.?\s*js"),
    ("React Native", r"react\s+native"),
)


def _resolve_skill_tokens(part: str, placeholders: dict[str, str]) -> list[str]:
    token = part.strip()
    if not token:
        return []
    if re.fullmatch(r"__SKILL\d+__", token):
        return [placeholders[token]] if token in placeholders else []
    if token in placeholders:
        return [placeholders[token]]
    for ph, canonical in placeholders.items():
        if not token.startswith(ph):
            continue
        suffix = token[len(ph) :].strip()
        results = [canonical]
        paren = re.match(r"^[（(]([^）)]+)[）)]", suffix)
        if paren:
            inner = paren.group(1).strip()
            if inner and inner.lower() not in {canonical.lower()}:
                for sub in re.split(r"[/、,，\s]+", inner):
                    sub = sub.strip()
                    if sub and not _is_noise_skill_token(sub):
                        results.append(sub)
        return results
    if re.search(r"__SKILL\d+__", token):
        return []
    if _is_noise_skill_token(token):
        return []
    return [token]


def _split_tech_tokens(value: str) -> list[str]:
    cleaned = _merge_versioned_tech_tokens(_clean_resume_line(value))
    placeholders: dict[str, str] = {}
    for index, (canonical, pattern) in enumerate(_MULTI_WORD_SKILL_PATTERNS):
        placeholder = f"__SKILL{index}__"
        if re.search(pattern, cleaned, flags=re.IGNORECASE):
            cleaned = re.sub(pattern, placeholder, cleaned, flags=re.IGNORECASE)
            placeholders[placeholder] = canonical

    if re.search(r"[,，/、+]", cleaned):
        raw_parts = re.split(r"[,，/、+]+", cleaned)
    else:
        raw_parts = cleaned.split()

    tokens: list[str] = []
    for part in raw_parts:
        for token in _resolve_skill_tokens(part, placeholders):
            if token and not _is_noise_skill_token(token):
                tokens.append(token)
    return tokens


def clean_skill_list(skills: list[str] | None) -> list[str]:
    """Drop version-only tokens (e.g. bare '18') and normalize versioned tech names."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in skills or []:
        for token in _split_tech_tokens(str(raw)):
            key = token.lower()
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(token)
    return cleaned


def _parse_project_entries(lines: list[str]) -> list[ProjectEntry]:
    entries: list[ProjectEntry] = []
    current: ProjectEntry | None = None
    mode = "work"
    has_explicit_headings = any(line.startswith(PROJECT_HEADING_MARKER) for line in lines)
    for line in lines:
        is_heading = line.startswith(PROJECT_HEADING_MARKER)
        is_bullet = line.startswith(PROJECT_BULLET_MARKER)
        if is_heading:
            line = line[len(PROJECT_HEADING_MARKER):]
        elif is_bullet:
            line = line[len(PROJECT_BULLET_MARKER):]
        cleaned = _clean_resume_line(line)
        if not cleaned:
            continue
        normalized = cleaned.strip("：:")
        if is_heading or (not has_explicit_headings and not is_bullet and _looks_like_project_title(cleaned)):
            if current and (current.name or current.description or current.bullets):
                entries.append(current)
            current = ProjectEntry(name=cleaned)
            mode = "work"
            continue
        if current is None:
            current = ProjectEntry(name="项目经历")
        if _looks_like_tech_stack_candidate(cleaned) and not current.tech_stack:
            current.tech_stack = _split_tech_tokens(cleaned)
            continue
        if normalized in DESCRIPTION_LABELS:
            mode = "description"
            continue
        if normalized in WORK_LABELS:
            mode = "work"
            continue
        if mode == "description" and not cleaned.startswith("http"):
            current.description = f"{current.description} {cleaned}".strip()
            continue
        current.bullets.append(cleaned)
    if current and (current.name or current.description or current.bullets):
        entries.append(current)
    return entries


def _split_skill_segments(value: str) -> list[str]:
    cleaned = _clean_resume_line(value)
    segments = [part.strip(" 、，,;；") for part in re.split(r"[、,，;；]+", cleaned)]
    return [segment for segment in segments if segment]


def _parse_skill_segment(value: str) -> SkillEntry | None:
    cleaned = _clean_resume_line(value).strip()
    if not cleaned:
        return None
    if "：" in cleaned:
        name, description = cleaned.split("：", maxsplit=1)
        return SkillEntry(name=_clean_resume_line(name), description=_clean_resume_line(description))
    if ":" in cleaned and len(cleaned.split(":", maxsplit=1)[0]) <= 16:
        name, description = cleaned.split(":", maxsplit=1)
        return SkillEntry(name=_clean_resume_line(name), description=_clean_resume_line(description))
    paren_match = re.match(r"^(.+?)[(（]([^()（）]+)[)）]$", cleaned)
    if paren_match:
        return SkillEntry(
            name=_clean_resume_line(paren_match.group(1)),
            description=_clean_resume_line(paren_match.group(2)),
        )
    return SkillEntry(name=cleaned, description="")


def _parse_skill_entries(lines: list[str]) -> list[SkillEntry]:
    entries: list[SkillEntry] = []
    for line in lines:
        cleaned = _clean_resume_line(line)
        if not cleaned:
            continue
        if "：" in cleaned or (":" in cleaned and len(cleaned.split(":", maxsplit=1)[0]) <= 16):
            entry = _parse_skill_segment(cleaned)
            if entry:
                entries.append(entry)
            continue
        if (
            entries
            and "、" not in cleaned
            and "," not in cleaned
            and "，" not in cleaned
            and len(cleaned) > 4
            and re.search(r"[\u4e00-\u9fff]", cleaned)
            and cleaned.startswith(("的", "并", "且", "以及", "同时", "因为", "所以"))
        ):
            previous = entries[-1]
            previous.description = _clean_resume_line(
                f"{previous.description}，{cleaned}" if previous.description else cleaned
            )
            continue
        segments = _split_skill_segments(cleaned)
        for segment in segments:
            entry = _parse_skill_segment(segment)
            if entry:
                entries.append(entry)
    return _dedupe_skill_entries(entries)


def _dedupe_skill_entries(entries: list[SkillEntry]) -> list[SkillEntry]:
    deduped: list[SkillEntry] = []
    seen: set[str] = set()
    for entry in entries:
        name = _clean_resume_line(entry.name)
        if not name:
            continue
        lowered = name.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        deduped.append(SkillEntry(name=name, description=_clean_resume_line(entry.description)))
    return deduped


def _filter_trait_skills(entries: list[SkillEntry]) -> tuple[list[SkillEntry], list[SkillEntry]]:
    """Separate personality trait entries from genuine technical skill entries.

    Returns (technical_skills, trait_entries).
    """
    technical: list[SkillEntry] = []
    traits: list[SkillEntry] = []
    for entry in entries:
        if entry.name in _TRAIT_WORDS:
            traits.append(entry)
        else:
            technical.append(entry)
    return technical, traits


def _outline_to_payload(outline: ResumeOutline) -> dict:
    return asdict(outline)


def _extract_json_object(raw_text: str) -> dict | None:
    text = raw_text.strip()
    if not text:
        return None
    try:
        loaded = json.loads(text)
        return loaded if isinstance(loaded, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            return None
        try:
            loaded = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
        return loaded if isinstance(loaded, dict) else None


def _outline_from_payload(payload: dict, candidate_profile: CandidateProfile, fallback_summary: str) -> ResumeOutline:
    education = [
        EducationEntry(
            title=_clean_resume_line(item.get("title", "")),
            date_range=_clean_resume_line(item.get("date_range", item.get("dateRange", ""))),
            details=_unique_values(item.get("details", [])),
        )
        for item in payload.get("education", [])
        if isinstance(item, dict)
    ]
    internships = [
        TimelineEntry(
            title=_clean_resume_line(item.get("title", "")),
            date_range=_clean_resume_line(item.get("date_range", item.get("dateRange", ""))),
            bullets=_unique_values(item.get("bullets", [])),
        )
        for item in payload.get("internships", [])
        if isinstance(item, dict)
    ]
    projects = [
        ProjectEntry(
            name=_clean_resume_line(item.get("name", "")),
            tech_stack=_unique_values(item.get("tech_stack", item.get("techStack", []))),
            description=_clean_resume_line(item.get("description", "")),
            bullets=_unique_values(item.get("bullets", [])),
        )
        for item in payload.get("projects", [])
        if isinstance(item, dict)
    ]
    skills = _dedupe_skill_entries([
        SkillEntry(
            name=_clean_resume_line(item.get("name", "")),
            description=_clean_resume_line(item.get("description", "")),
        )
        for item in payload.get("skills", [])
        if isinstance(item, dict)
    ])
    return ResumeOutline(
        title=_clean_resume_line(payload.get("title", "")) or f"{candidate_profile.name} - {candidate_profile.target_role}",
        gender=_clean_resume_line(payload.get("gender", "")),
        birth_date=_clean_resume_line(payload.get("birth_date", payload.get("birthDate", ""))),
        homepage=_clean_resume_line(payload.get("homepage", "")),
        summary=_clean_resume_line(payload.get("summary", "")) or fallback_summary,
        education=[entry for entry in education if entry.title or entry.details],
        internships=[entry for entry in internships if entry.title or entry.bullets],
        projects=[entry for entry in projects if entry.name or entry.description or entry.bullets],
        skills=skills,
    )


def _build_heuristic_resume_outline(text: str, candidate_profile: CandidateProfile) -> ResumeOutline:
    header_lines, sections = _split_resume_sections(text)
    personal = _extract_personal_fields(header_lines, candidate_profile)
    outline = ResumeOutline(
        title=personal["title"],
        gender=personal["gender"],
        birth_date=personal["birth_date"],
        homepage=personal["homepage"],
        summary=_extract_summary(header_lines, candidate_profile),
        education=_parse_education_entries(sections.get("education", [])),
        internships=_parse_timeline_entries(sections.get("internships", [])),
        projects=_parse_project_entries(sections.get("projects", [])),
        skills=_parse_skill_entries(sections.get("skills", [])),
    )
    if not outline.projects and candidate_profile.projects:
        outline.projects = [ProjectEntry(name=project) for project in candidate_profile.projects]
    if not outline.skills and candidate_profile.skills:
        outline.skills = [SkillEntry(name=skill) for skill in candidate_profile.skills]
    return outline


def _build_llm_resume_outline(text: str, candidate_profile: CandidateProfile, fallback_outline: ResumeOutline) -> ResumeOutline:
    engine = NarrativeEngine()
    if engine.mode != "llm" or not text.strip():
        return fallback_outline
    fallback_json = json.dumps(_outline_to_payload(fallback_outline), ensure_ascii=False)
    rendered = engine.render(
        system_message=(
            "你是一名中文简历结构化解析器。"
            "请严格输出 JSON，不要输出解释。"
            "必须把教育背景、实习经验、项目、技能分别提取。"
            "严禁把项目内容放进 internships。"
            "不要把“项目描述”“工作内容”等标签本身当成正文。"
            "projects 的 name 只能是项目专有名称（如“图书借阅系统”），严禁使用“项目经历”、职责短句（如“负责测试”）或状态说明（如“只在本地运行”）充当项目名。"
            "同一句话里的项目名、个人职责和运行状态属于同一个项目，应合并为一个项目的 bullets，不要拆成多个项目。"
            "如果原文缺失字段，返回空字符串或空数组。"
        ),
        human_message=(
            "请按下面 schema 返回 JSON：\n"
            "{\n"
            '  "title": "",\n'
            '  "gender": "",\n'
            '  "birthDate": "",\n'
            '  "homepage": "",\n'
            '  "summary": "",\n'
            '  "education": [{"title": "", "dateRange": "", "details": []}],\n'
            '  "internships": [{"title": "", "dateRange": "", "bullets": []}],\n'
            '  "projects": [{"name": "", "techStack": [], "description": "", "bullets": []}],\n'
            '  "skills": [{"name": "", "description": ""}]\n'
            "}\n"
            f"候选人姓名：{candidate_profile.name}\n"
            f"目标岗位：{candidate_profile.target_role}\n"
            f"原始简历文本：\n{text}"
        ),
        fallback=lambda: fallback_json,
    )
    payload = _extract_json_object(rendered)
    if not payload:
        return fallback_outline
    return _outline_from_payload(payload, candidate_profile, fallback_outline.summary)


def _extract_outline_skill_names(outline: ResumeOutline) -> list[str]:
    project_skills = [skill for project in outline.projects for skill in project.tech_stack]
    return _unique_values([entry.name for entry in outline.skills] + project_skills)


def _flatten_education(entries: list[EducationEntry]) -> list[str]:
    lines: list[str] = []
    for entry in entries:
        if entry.title:
            lines.append(entry.title)
        if entry.date_range:
            lines.append(entry.date_range)
        lines.extend(_unique_values(entry.details))
    return lines


def _flatten_timeline(entries: list[TimelineEntry]) -> list[str]:
    lines: list[str] = []
    for entry in entries:
        if entry.title:
            lines.append(entry.title)
        if entry.date_range:
            lines.append(entry.date_range)
        lines.extend(_unique_values(entry.bullets))
    return lines


def _flatten_projects(entries: list[ProjectEntry]) -> list[str]:
    lines: list[str] = []
    for entry in entries:
        if entry.name:
            lines.append(entry.name)
        if entry.tech_stack:
            lines.append(" ".join(entry.tech_stack))
        if entry.description:
            lines.append("项目描述")
            lines.append(entry.description)
        if entry.bullets:
            lines.append("工作内容")
            lines.extend(_unique_values(entry.bullets))
    return lines


def _fallback_skill_vocabulary() -> list[str]:
    return sorted({skill for job in get_data_store().load_jobs() for skill in job.skills}, key=len, reverse=True)


def _filter_outline_traits(outline: ResumeOutline) -> ResumeOutline:
    """Filter personality trait entries from outline.skills into outline.traits."""
    technical, traits = _filter_trait_skills(outline.skills)
    outline.skills = technical
    outline.traits = traits
    return outline


def build_resume_outline(
    resume_text: str | None,
    candidate: CandidateProfile | dict,
    structured_resume: StructuredResume | dict | None = None,
    *,
    fast: bool = False,
) -> ResumeOutline:
    candidate_profile = candidate if isinstance(candidate, CandidateProfile) else CandidateProfile.model_validate(candidate)
    text = _normalize_text(resume_text or candidate_profile.summary or "")
    if structured_resume is not None:
        structured = structured_resume if isinstance(structured_resume, StructuredResume) else StructuredResume.model_validate(structured_resume)
        header_lines, raw_sections = _split_resume_sections(text)
        personal = _extract_personal_fields(header_lines, candidate_profile)
        # A name-only structured skill must not erase limitations in the source.
        source_skills = {entry.name: entry for entry in _parse_skill_entries(raw_sections["skills"])}
        # Flattened project lines lose the distinction between headings and short
        # bullets. Recover known Markdown headings without discarding user edits.
        project_lines = structured.projects or candidate_profile.projects
        headings = {line.removeprefix(PROJECT_HEADING_MARKER) for line in raw_sections["projects"]
                    if line.startswith(PROJECT_HEADING_MARKER)}
        if headings and headings.issubset(project_lines):
            project_lines = [PROJECT_HEADING_MARKER + line if line in headings else line for line in project_lines]
        outline = ResumeOutline(
            title=personal["title"] or structured.headline or f"{candidate_profile.name} - {candidate_profile.target_role}",
            gender=personal["gender"],
            birth_date=personal["birth_date"],
            homepage=personal["homepage"],
            summary=_clean_resume_line(structured.summary) or _extract_summary(header_lines, candidate_profile),
            education=_parse_education_entries(structured.education),
            internships=_parse_timeline_entries(structured.internships),
            projects=_parse_project_entries(project_lines),
            skills=_dedupe_skill_entries([source_skills.get(skill, SkillEntry(name=skill)) for skill in structured.skills]),
        )
    else:
        heuristic = _build_heuristic_resume_outline(text, candidate_profile)
        outline = heuristic if fast else _build_llm_resume_outline(text, candidate_profile, heuristic)
    outline.title = normalize_resume_title(outline.title)
    outline.summary = normalize_role_terms(outline.summary)
    return _filter_outline_traits(outline)


def outline_to_structured_resume(
    outline: ResumeOutline,
    candidate_profile: CandidateProfile,
    resume_text: str | None,
) -> StructuredResume:
    text = _normalize_text(resume_text or candidate_profile.summary or "")
    vocabulary = _fallback_skill_vocabulary()
    discovered: list[str] = []
    lowered = text.lower()
    for token in vocabulary:
        if re.search(rf"(?<![a-z0-9_]){re.escape(token.lower())}(?![a-z0-9_])", lowered) and token not in discovered:
            discovered.append(token)
    skills = _unique_values([*candidate_profile.skills, *_extract_outline_skill_names(outline), *discovered])[:14]
    projects = _flatten_projects(outline.projects) or candidate_profile.projects or [PLACEHOLDER_PROJECT]
    education = _flatten_education(outline.education)
    internships = _flatten_timeline(outline.internships)
    summary = outline.summary.strip() or (f"求职方向：{candidate_profile.target_role}" if candidate_profile.target_role.strip() else "")
    return StructuredResume(
        headline=outline.title.strip() or f"{candidate_profile.name} - {candidate_profile.target_role}",
        summary=summary,
        skills=skills,
        education=education or ([candidate_profile.education] if candidate_profile.education else []),
        projects=projects,
        experience=[],
        internships=internships,
    )



def parse_resume_text(resume_text: str | None, candidate: dict, *, fast: bool = False) -> dict:
    """Parse free-form resume text into a structured resume representation."""
    candidate_profile = CandidateProfile.model_validate(candidate)
    outline = build_resume_outline(resume_text, candidate_profile, fast=fast)
    structured = outline_to_structured_resume(outline, candidate_profile, resume_text)
    logger.info(
        "tool.parse_resume targetRole=%s resumeChars=%s skills=%s projects=%s internships=%s",
        candidate_profile.target_role,
        len(_normalize_text(resume_text or candidate_profile.summary or "")),
        len(structured.skills),
        len(structured.projects),
        len(structured.internships),
    )
    return structured.model_dump()
