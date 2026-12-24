"""目标岗位字符串清洗：补全不匹配的圆括号（含全角转半角计数）。

This module is the single source of truth for target-role normalization
constants and helpers.  Both ``backend_api.py`` and ``backend_store.py``
import the shared rejection-marker list from here.
"""

from __future__ import annotations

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


def normalize_target_role(text: str | None) -> str:
    """Fix unmatched parentheses in a target-role string."""
    s = (text or "").strip()
    if not s:
        return s
    for_count = s.replace("（", "(").replace("）", ")")
    opens = for_count.count("(")
    closes = for_count.count(")")
    if opens > closes:
        return s + ")" * (opens - closes)
    return s
