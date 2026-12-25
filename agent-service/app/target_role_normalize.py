"""岗位术语、简历标题和目标岗位的共享清洗规则。

This module is the single source of truth for target-role normalization
constants and helpers.  Both ``backend_api.py`` and ``backend_store.py``
import the shared rejection-marker list from here.
"""

from __future__ import annotations

import re

# Strings that indicate the text is not a valid target-role but rather
# a fragment of a resume/profile dump.  Shared across modules.
REJECT_MARKERS: tuple[str, ...] = (
    "性别:",
    "出生年月",
    "教育背景",
    "项目",
    "实习",
    "工作经历",
    "个人主⻚",
    "个人主页",
    "简历",
)


_TITLE_SEPARATOR = re.compile(r"\s*(?:[—–]+|[|｜]|\s+-\s+)\s*")
_JAVA = re.compile(r"(?<![a-zA-Z0-9_])java(?![a-zA-Z0-9_])", re.I)


def normalize_role_terms(text: str) -> str:
    """Normalize job vocabulary without rewriting JavaScript or arbitrary identifiers."""
    text = re.sub(r"(后端|前端|开发|测试|算法|运维|软件|全栈|数据|网络|安全|研发|架构|系统|硬件|客户端|服务端|Java|Python|Go)\s*攻城狮",
                  r"\1工程师", text, flags=re.I)
    text = _JAVA.sub("Java", text)
    return re.sub(r"Java(?=后端|前端|开发|工程师|全栈)", "Java ", text)


def normalize_resume_title(text: str) -> str:
    """Canonicalize the heading and collapse duplicated role suffixes in legacy drafts."""
    title = re.sub(r"^\s*#{1,6}\s+", "", text.strip())
    parts = [normalize_role_terms(part.strip()) for part in _TITLE_SEPARATOR.split(title) if part.strip()]
    while len(parts) > 1 and parts[-1] == parts[-2]:
        parts.pop()
    return " - ".join(parts)


def normalize_resume_heading(markdown: str) -> str:
    return re.sub(r"^#[ \t]+([^\r\n]+)", lambda m: "# " + normalize_resume_title(m[1]),
                  markdown, count=1, flags=re.MULTILINE)


def normalize_target_role(text: str | None) -> str:
    """Fix unmatched parentheses in a target-role string."""
    s = normalize_role_terms((text or "").strip())
    if not s:
        return s
    for_count = s.replace("（", "(").replace("）", ")")
    opens = for_count.count("(")
    closes = for_count.count(")")
    if opens > closes:
        return s + ")" * (opens - closes)
    return s
