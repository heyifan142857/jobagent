from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

_WEEKDAY_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
_DEFAULT_TIMEZONE = ZoneInfo("Asia/Shanghai")


def get_current_date_string() -> str:
    """返回格式化的当前日期字符串，用于注入 prompt。

    示例：2026年6月5日（星期五，北京时间）
    """
    now = datetime.now(_DEFAULT_TIMEZONE)
    weekday = _WEEKDAY_CN[now.weekday()]
    return f"{now.year}年{now.month}月{now.day}日（{weekday}，北京时间）"


def get_current_datetime_string() -> str:
    """返回带具体时分（北京时间）的当前日期时间字符串。"""
    now = datetime.now(_DEFAULT_TIMEZONE)
    weekday = _WEEKDAY_CN[now.weekday()]
    return f"{now.year}年{now.month}月{now.day}日（{weekday}，北京时间 {now:%H:%M}）"


RESPONSE_PROMPT = """你是求职助手 Agent，刚刚执行了工具调用。请根据结果向用户清晰地呈现信息。

对话历史：
{history}

你的思考过程：{reasoning}

工具调用结果摘要：
{tool_result_summary}

已执行的工具：{tools_executed}

上下文信息：
{context_summary}

请注意：当前日期是 {current_date}。回复中涉及时效性陈述时应与当前日期一致，必要时注明信息来源的时效性。

请生成回复。要求：
1. 用自然语言总结工具返回的关键信息（岗位名、匹配分、文件状态等要具体）
2. 根据结果主动建议用户下一步可以做什么时，用一句话点明，不要用空洞套话
3. 不要重复用户已经知道的信息
4. 语言简洁友好
5. 禁止使用「流程已完成」「你可以继续下一步操作」「任务已完成」等模板句；也不要说「系统已为你」这类机械用语
6. 若工具结果里已有清晰结论，优先把结论说清楚，再略带一句可选的下一步，不要两头敷衍
7. 默认输出 Markdown，不要使用 HTML
8. 多个结果用列表展示；需要突出字段时用 `**字段**：内容`
9. 只有存在明确对比维度时才使用 Markdown 表格"""
