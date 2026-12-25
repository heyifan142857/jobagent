"""Skill normalization — exact, synonym-based, and LLM-enhanced.

Usage:
    canonical = normalize_skill(raw_skill)
    synonym_map = normalize_skills_with_llm(all_skills, llm)   # returns {raw: canonical}
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..llm import NarrativeEngine

logger = logging.getLogger(__name__)

# ── hardcoded common synonyms (covers ~90 % of CS tech-stack variations) ─────

COMMON_SYNONYMS: dict[str, str] = {
    # JS / TS ecosystem
    "react.js": "react",
    "reactjs": "react",
    "react.jsx": "react",
    "react 18": "react",
    "react18": "react",
    "react 17": "react",
    "react17": "react",
    "react 16": "react",
    "react16": "react",
    "next.js": "next",
    "nextjs": "next",
    "node": "node.js",
    "nodejs": "node.js",
    "vue": "vue.js",
    "vue2": "vue.js",
    "vue3": "vue.js",
    "vuejs": "vue.js",
    "nuxt": "nuxt.js",
    "nuxtjs": "nuxt.js",
    "express": "express.js",
    "expressjs": "express.js",
    "angular": "angular",
    "angular2": "angular",
    "angularjs": "angular",
    "svelte": "svelte",
    "sveltejs": "svelte",
    "jquery": "jquery",
    "webpack": "webpack",
    "vite": "vite",
    "tailwind": "tailwind css",
    "tailwindcss": "tailwind css",
    "ts": "typescript",
    "js": "javascript",
    "es6": "javascript",
    "ecmascript": "javascript",
    "node.js": "node.js",
    # Python
    "python3": "python",
    "python2": "python",
    "py": "python",
    "flask": "flask",
    "fastapi": "fastapi",
    "django": "django",
    "pytorch": "pytorch",
    "tensorflow": "tensorflow",
    "tf": "tensorflow",
    # Java
    "java8": "java",
    "java11": "java",
    "java17": "java",
    "java21": "java",
    "spring": "spring boot",
    "springboot": "spring boot",
    "spring mvc": "spring boot",
    # Go
    "golang": "go",
    # Databases
    "mysql": "mysql",
    "postgres": "postgresql",
    "psql": "postgresql",
    "pg": "postgresql",
    "redis": "redis",
    "mongo": "mongodb",
    "mongodb": "mongodb",
    "es": "elasticsearch",
    "elasticsearch": "elasticsearch",
    # DevOps / infra
    "docker": "docker",
    "k8s": "kubernetes",
    "kubenetes": "kubernetes",
    "k3s": "kubernetes",
    "terraform": "terraform",
    "ansible": "ansible",
    "ci/cd": "ci/cd",
    "cicd": "ci/cd",
    "github actions": "github actions",
    "gitlab ci": "gitlab ci",
    # APIs
    "restful": "rest api",
    "restful api": "rest api",
    "restapi": "rest api",
    "rest": "rest api",
    "graphql": "graphql",
    "grpc": "grpc",
    "rpc": "rpc",
    # Communication / protocols
    "websocket": "websocket",
    "websockets": "websocket",
    "http": "http",
    "tcp/ip": "tcp/ip",
    # Other
    "git": "git",
    "linux": "linux",
    "unix": "linux",
    "shell": "shell",
    "bash": "shell",
    "zsh": "shell",
    "ai": "ai",
    "llm": "llm",
    "大模型": "llm",
    "大语言模型": "llm",
    "machine learning": "machine learning",
    "ml": "machine learning",
    "deep learning": "deep learning",
    "dl": "deep learning",
    "nlp": "nlp",
    "自然语言处理": "nlp",
    "cv": "computer vision",
    "计算机视觉": "computer vision",
}

_COMMON_LOWERCASE = {k.lower(): v for k, v in COMMON_SYNONYMS.items()}

_SOFT_SKILL_SUBSTRINGS: tuple[str, ...] = (
    "团队", "沟通", "协作", "责任心", "学习能力", "抗压", "执行力",
    "积极主动", "自驱", "口头", "书面", "学历", "经验", "优先", "熟悉",
)

_SKILL_RELATED: dict[str, frozenset[str]] = {
    "css": frozenset({"tailwind css", "scss", "less", "sass"}),
    "tailwind css": frozenset({"css"}),
    "javascript": frozenset({"typescript"}),
    "typescript": frozenset({"javascript"}),
    "react": frozenset({"javascript"}),
    "vue.js": frozenset({"javascript"}),
    "node.js": frozenset({"javascript", "typescript"}),
    "spring boot": frozenset({"java"}),
    "rest api": frozenset({"http"}),
    "vite": frozenset({"webpack"}),
    "webpack": frozenset({"vite"}),
}

RELATED_SKILL_CREDIT = 0.3


def filter_hard_technical_skills(skills: set[str]) -> set[str]:
    """Drop soft/generic JD bullets from required-skill penalty."""
    return {
        skill
        for skill in skills
        if skill and not any(marker in skill for marker in _SOFT_SKILL_SUBSTRINGS)
    }


def expand_skills_for_overlap(skills: set[str]) -> set[str]:
    expanded = {skill for skill in skills if skill}
    for skill in skills:
        expanded |= _SKILL_RELATED.get(skill, frozenset())
    return expanded


def related_skill_credit(required_skill: str, candidate_skills: set[str]) -> float:
    """1.0 for exact canonical match, partial credit for a curated related skill, else 0."""
    if not required_skill:
        return 0.0
    if required_skill in candidate_skills:
        return 1.0
    related = _SKILL_RELATED.get(required_skill)
    if related and (related & candidate_skills):
        return RELATED_SKILL_CREDIT
    return 0.0


def _is_noise_skill(skill: str) -> bool:
    import re

    cleaned = (skill or "").strip()
    if not cleaned:
        return True
    if re.fullmatch(r"\d{1,3}(?:\.\d+)?", cleaned):
        return True
    return len(cleaned) <= 1


def normalize_skill(skill: str) -> str:
    """Normalize a single skill to its canonical form.

    Strips whitespace, lowercases, then resolves common synonyms.
    """
    key = skill.strip().lower()
    if _is_noise_skill(key):
        return ""
    merged = key
    for pattern, canonical in (
        (r"^react\s*18(?:\.\d+)?$", "react"),
        (r"^react\s*17(?:\.\d+)?$", "react"),
        (r"^vue\s*3(?:\.\d+)?$", "vue.js"),
        (r"^vue\s*2(?:\.\d+)?$", "vue.js"),
    ):
        import re

        if re.match(pattern, merged):
            merged = canonical
            break
    if _is_noise_skill(merged):
        return ""
    return _COMMON_LOWERCASE.get(merged, merged)


def normalize_skills_with_llm(
    skills: list[str],
    llm: NarrativeEngine | None,
) -> dict[str, str]:
    """Return a {raw → canonical} mapping for *skills*, using LLM when available.

    When *llm* is ``None`` or in heuristic mode, falls back to the built-in
    synonym table only.  The LLM variant may resolve non-obvious synonyms
    (e.g. "CRA" → "create-react-app", "styled-components" → "css-in-js").

    Large skill sets are processed in batches to avoid API timeouts.

    Returns a dict with one entry per input skill (identity-mapped when
    unresolvable).
    """
    if llm is None or llm.mode == "heuristic" or llm._llm is None:
        return _fallback_synonym_map(skills)

    # Batch to avoid LLM API timeout on large skill sets
    batch_size = 30
    result: dict[str, str] = {}
    for start in range(0, len(skills), batch_size):
        batch = skills[start : start + batch_size]
        result.update(_call_llm_synonym_batch(batch, llm))
    logger.info("normalize.llm skills=%s mapped=%s batches=%s", len(skills), len(result), (len(skills) + batch_size - 1) // batch_size)
    return result


def _call_llm_synonym_batch(batch: list[str], llm: NarrativeEngine) -> dict[str, str]:
    prompt = (
        "你是一个技术技能名称标准化专家。"
        "将以下每个技能名称映射到最常用的规范形式。\n"
        "规则：\n"
        "- 不同版本号统一为基础名称（Vue2→Vue.js, Python3→Python）\n"
        "- 同义词映射到最常见形式（React.js→React, Node.js→Node.js）\n"
        "- 框架/库的大小写规范化\n"
        "- 中英文各自保持原语言\n"
        "- 如果输入已经是规范形式，原样输出\n\n"
        f"技能列表：{json.dumps(batch, ensure_ascii=False)}\n\n"
        "输出 JSON 格式：{{\"skill_name\": \"canonical_form\", ...}}\n"
        "仅返回 JSON，不要额外解释。"
    )
    system_msg = "你是一个技能标准化助手。只输出 JSON。"
    raw = llm.render(system_msg, prompt, fallback=lambda: json.dumps({s: normalize_skill(s) for s in batch}, ensure_ascii=False))

    try:
        mapping = json.loads(raw)
        if not isinstance(mapping, dict):
            raise ValueError(f"expected dict, got {type(mapping).__name__}")
        for s in batch:
            if s not in mapping or not mapping[s]:
                mapping[s] = normalize_skill(s)
            else:
                mapping[s] = mapping[s].strip().lower()
        return mapping
    except (json.JSONDecodeError, ValueError) as exc:
        logger.warning("normalize.llm.parse_error error=%s raw=%s", exc, raw[:200])
        return _fallback_synonym_map(batch)


def _fallback_synonym_map(skills: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for s in skills:
        out[s] = normalize_skill(s)
    return out


def filter_canonical_skills(skills: set[str] | list[str]) -> set[str]:
    return {normalize_skill(s) for s in skills if normalize_skill(s)}
