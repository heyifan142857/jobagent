from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..llm import NarrativeEngine
from .prompts import get_current_date_string

ALLOWED_PLAN_TOOLS = {
    "match_jobs",
    "generate_resume",
    "start_interview",
    "search_jobs",
    "search_external_jobs",
    "get_job_detail",
    "fetch_job_jd",
    "apply_zizai_job",
    "search_interview_experiences",
    "search_interview_questions",
    "search_knowledge",
    "read_portrait",
    "read_user_profile",
    "list_artifacts",
    "read_artifact",
    "web_search",
    "fetch_webpage",
    "get_current_date",
}

INTENT_TO_DEFAULT_PLAN: dict[str, list[str]] = {
    "job_match": ["match_jobs"],
    "resume_optimize": ["search_external_jobs", "generate_resume"],
    "interview_start": ["start_interview"],
    "job_search": ["search_external_jobs"],
    "career_planning": ["search_external_jobs"],
    "full_workflow": ["match_jobs", "generate_resume", "start_interview"],
    "web_search": ["web_search"],
    "knowledge_search": ["search_knowledge"],
    "web_fetch": ["fetch_webpage"],
    "current_date": ["get_current_date"],
}

# 当 LLM 生成的 plan 不包含意图核心工具时，自动补入。
# key=intent, value=必须出现在该意图 plan 中的工具列表。
INTENT_REQUIRED_TOOLS: dict[str, list[str]] = {
    "resume_optimize": ["generate_resume"],
    "job_match": ["match_jobs"],
    "interview_start": ["start_interview"],
    "full_workflow": ["match_jobs", "generate_resume", "start_interview"],
}

FINAL_REPLY_INTENTS = {"chat", "resume_status_query", "ambiguous", "match_recall"}


@dataclass(frozen=True)
class FreshnessRequirement:
    requires_freshness: bool = False
    reason: str = ""
    category: str = ""
    matched_keyword: str = ""


@dataclass
class IntentGateResult:
    intent: str
    confidence: float
    should_call_tool: bool
    plan: list[str] = field(default_factory=list)
    source: str = "rules"
    reasoning: str = ""
    reply_hint: str = ""
    requires_freshness: bool = False
    freshness_reason: str = ""
    freshness_category: str = ""

    @property
    def is_reply_only(self) -> bool:
        return not self.should_call_tool


# ── Interview session phrase sets ─────────────────────────────────────
# Shared between intent_gate.py (pre-interview intent detection) and
# chat.py (active-interview-session routing).

INTERVIEW_EXIT_PHRASES = frozenset(
    {
        "退出面试",
        "结束面试",
        "退出模拟面试",
        "不面试了",
        "结束模拟面试",
        "面试结束",
        "停止面试",
        "终止面试",
        "不用面试了",
        "先结束面试",
        "结束本场面试",
        "今天就到这",
        "先到这",
        "先到这吧",
        "不用再问了",
        "不用继续了",
        "先这样吧",
    }
)

INTERVIEW_READY_ACK_PHRASES = frozenset(
    {
        "准备好了",
        "好了",
        "ok",
        "OK",
        "可以了",
        "开始",
        "请继续",
        "听清楚了",
    }
)

INTERVIEW_RESTART_PHRASES = frozenset(
    {
        "开始面试",
        "开始模拟面试",
        "重新模拟面试",
        "重新开始面试",
        "重新面试",
        "新开模拟面试",
        "再来一轮模拟面试",
        "重新开面试",
    }
)

# Prefix-based interview start detection — used by both intent_gate and chat flow
_INTERVIEW_STARTERS = (
    "开始面试",
    "开始模拟面试",
    "重新模拟面试",
    "重新开始面试",
    "重新开始模拟面试",
    "帮我开始模拟面试",
    "我要开始模拟面试",
    "我要重新",
)


def normalize_intent_text(msg: str) -> str:
    """Normalize a message string for intent matching — strip leading #/space
    and trailing punctuation/space."""
    t = (msg or "").strip()
    t = re.sub(r"^[#\s]+", "", t)
    t = re.sub(r"[！!。.，,、\s]+$", "", t)
    return t


VOLATILE_FACT_CATEGORIES: dict[str, tuple[str, ...]] = {
    "pricing": (
        "价格",
        "定价",
        "收费",
        "费用",
        "费率",
        "资费",
        "多少钱",
        "报价",
        "套餐",
        "订阅",
        "会员",
        "token价格",
        "token费用",
        "token定价",
        "pricing",
        "price",
        "prices",
        "cost",
        "fee",
        "fees",
        "rate",
        "subscription",
    ),
    "product_version": (
        "旗舰",
        "版本",
        "型号",
        "发布",
        "上线",
        "下架",
        "更新",
        "升级",
        "可用",
        "支持哪些",
        "有哪些模型",
        "模型列表",
        "模型价格",
        "产品规格",
        "model",
        "models",
        "version",
        "versions",
        "available",
        "availability",
        "release",
        "spec",
        "specs",
    ),
    "leadership": (
        "ceo",
        "cto",
        "cfo",
        "创始人",
        "负责人",
        "现任",
        "主席",
        "总统",
        "首相",
        "总理",
    ),
    "regulation": (
        "政策",
        "法规",
        "法律",
        "规定",
        "标准",
        "规则",
        "限制",
        "许可",
        "合规",
    ),
    "schedule": (
        "报名",
        "截止",
        "考试时间",
        "赛程",
        "日程",
        "时间表",
        "schedule",
        "deadline",
    ),
    "finance_market": (
        "股价",
        "市值",
        "汇率",
        "利率",
        "通胀",
        "财报",
        "营收",
        "销量",
        "stock price",
        "exchange rate",
        "market cap",
        "earnings",
        "revenue",
    ),
    "ranking": (
        "排名",
        "榜单",
        "排行",
        "排行榜",
        "市场份额",
        "rank",
        "ranking",
        "leaderboard",
        "market share",
    ),
    "employment_market": (
        "薪资",
        "工资",
        "待遇",
        "行情",
        "趋势",
        "形势",
        "就业",
        "招聘",
        "校招",
    ),
    "weather": (
        "天气",
        "气温",
        "降雨",
        "forecast",
        "weather",
    ),
    "general": (
        "最新",
        "最近新闻",
        "有什么新",
        "新趋势",
        "新政策",
    ),
}

EXTERNAL_ENTITY_HINTS = (
    "openai",
    "chatgpt",
    "gpt",
    "claude",
    "anthropic",
    "gemini",
    "google",
    "deepseek",
    "qwen",
    "kimi",
    "grok",
    "llama",
    "mistral",
    "api",
    "通义",
    "千问",
    "豆包",
    "智谱",
    "月之暗面",
    "阿里",
    "腾讯",
    "字节",
    "百度",
    "华为",
    "苹果",
    "微软",
    "英伟达",
    "特斯拉",
    "公司",
    "官网",
    "平台",
    "服务",
    "产品",
    "软件",
    "框架",
    "库",
    "模型",
    "手机",
    "电脑",
    "大学",
    "学校",
    "政府",
    "国家",
    "城市",
    "地区",
    "行业",
    "市场",
    "交易所",
    "央行",
)

FRESHNESS_TIME_MARKERS = (
    "当前",
    "现在",
    "今年",
    "最近",
    "近期",
    "最新",
    "目前",
    "现任",
    "今日",
    "今天",
)

TIME_MARKER_REQUIRED_FRESHNESS_CATEGORIES = {"employment_market", "general"}


def intent_text(message: str) -> str:
    return re.sub(r"\s+", "", (message or "").strip().lower())


URL_TRAILING_PUNCTUATION = ".,!?;:，。！？；：、"
URL_PATTERN = re.compile(
    r"(?P<url>"
    r"(?:https?://|www\.)[^\s<>\"'，。！？；、（）()【】\[\]{}]+"
    r"|"
    r"(?:[a-zA-Z0-9-]+\.)+"
    r"(?:com|cn|net|org|io|ai|dev|co|edu|gov|me|app|work|top|xyz|site|tech|info|biz|tv)"
    r"(?:[/?#][^\s<>\"'，。！？；、（）()【】\[\]{}]*)?"
    r")",
    re.IGNORECASE,
)


def extract_first_url(message: str) -> str:
    """Extract the first URL-like token from a user message."""
    raw = (message or "").strip()
    if not raw:
        return ""
    match = URL_PATTERN.search(raw)
    if not match:
        return ""
    return match.group("url").rstrip(URL_TRAILING_PUNCTUATION)


def user_message_declines_web_fetch(message: str) -> bool:
    text = intent_text(message)
    if not text:
        return False
    decline_phrases = (
        "不要打开",
        "别打开",
        "不用打开",
        "不要访问",
        "别访问",
        "不用访问",
        "不要抓取",
        "别抓取",
        "不用抓取",
        "不要爬",
        "别爬",
        "不用爬",
        "不要联网",
        "不用联网",
    )
    return any(phrase in text for phrase in decline_phrases)


def user_message_requests_web_fetch(message: str) -> bool:
    return bool(extract_first_url(message)) and not user_message_declines_web_fetch(
        message
    )


def user_message_requests_current_date(message: str) -> bool:
    """Detect local date/time questions that should use get_current_date, not web search."""
    text = intent_text(message)
    if not text:
        return False
    normalized = re.sub(r"[？?。.!！,，、：:\s]+$", "", text)
    exact_questions = {
        "现在是哪一年",
        "现在是什么年份",
        "当前年份",
        "现在是几几年",
        "今年是哪一年",
        "今年是几年",
        "今年是什么年份",
        "今天是几号",
        "今天几号",
        "今天日期",
        "当前日期",
        "当前日期是什么",
        "现在日期",
        "现在几号",
        "今天星期几",
        "今天周几",
        "今天礼拜几",
        "现在星期几",
        "现在周几",
        "现在几点",
        "现在时间",
        "当前时间",
    }
    if normalized in exact_questions:
        return True
    return bool(
        re.search(
            r"(今天|当前|现在).*(几号|日期|星期几|周几|礼拜几|几点|时间)", normalized
        )
        or re.search(r"(现在|当前).*(哪一年|年份|几几年)", normalized)
        or re.search(r"今年.*(哪一年|年份|几年|几几年)", normalized)
    )


def user_message_requests_current_time(message: str) -> bool:
    """Return True when the user asks for current clock time (HH:MM)."""
    if not user_message_requests_current_date(message):
        return False
    text = intent_text(message)
    return bool(re.search(r"几点|当前时间|现在时间", text))


def user_message_asks_resume_visibility(message: str) -> bool:
    text = intent_text(message)
    if not text:
        return False
    if not any(k in text for k in ("简历", "履历", "cv", "文件")):
        return False
    visibility_phrases = (
        "看得到",
        "看的到",
        "能看到",
        "能看见",
        "看见了",
        "看到了",
        "收到",
        "拿到",
        "有我的",
        "有没有我的",
        "读取到",
        "读到",
        "识别到",
        "上传成功",
        "上传了吗",
        "在你那",
        "在上下文",
        "可见",
    )
    question_markers = ("吗", "么", "嘛", "?", "？", "没有", "没")
    if any(k in text for k in visibility_phrases) and (
        any(q in text for q in question_markers)
        or text.startswith(("你", "现在", "系统"))
    ):
        return True
    if any(
        k in text
        for k in ("你有我的简历", "你那有我的简历", "我的简历在吗", "我的简历还在吗")
    ):
        return True
    if "可以看我的简历" in text or "能看我的简历" in text:
        return True
    return False


def user_message_declines_job_search(message: str) -> bool:
    """Return True when user explicitly declines job search/match/recommend actions."""
    raw = intent_text(message)
    if not raw:
        return False
    pattern = r"(?:不要|不用|先不|暂不|暂时不|先别|别|无需|不需要)(?:急着)?(?:帮我|给我)?(?:再|去)?(?:找|搜|搜索|匹配|推荐|推|查询|查)[^，。；;]{0,4}(?:岗位|职位|工作|机会)"
    return bool(re.search(pattern, raw))


def user_message_declines_resume_workflow(message: str) -> bool:
    """Return True when user explicitly declines rewriting/generating resume."""
    raw = intent_text(message)
    if not raw:
        return False
    if "简历" not in raw:
        return False
    if re.search(
        r"(?:不要|不用|先不|暂不|暂时不|先别|别|无需|不需要)[^，。；;]{0,7}简历", raw
    ):
        return True
    if re.search(r"简历[^，。；;]{0,6}(?:保持原样|先不改|别改|先不动)", raw):
        return True
    return False


def user_message_declines_interview(message: str) -> bool:
    """Return True when the user explicitly declines, cancels or defers an interview start."""
    raw = intent_text(message)
    if not raw:
        return False
    patterns = (
        r"(?:不要|不用|不想|先不|暂不|暂时不|先别|别|无需|不需要|不打算|不准备|不允许|不准|禁止)(?:再|去|进行|开始|启动|进入|做|参加|模拟|练习|急着|着急)*\s*(?:模拟(?![器题卷])|面试)",
        r"(?:取消|停止|终止|放弃)(?:这次|本次|本场|这场|本轮|当前)?\s*(?:模拟)?面试",
        r"面试\s*(?:先放|暂缓|先不|取消|算了|免了)",
        r"面试[^，。；;]{0,4}(?:之后|以后|稍后)[^，。；;]{0,4}再说",
    )
    return any(re.search(p, raw) for p in patterns)


def user_message_requests_interview_consultation(message: str) -> bool:
    """Return True when the user asks about interview concepts/rules rather than starting one."""
    raw = intent_text(message)
    if "面试" not in raw:
        return False
    start_verbs = (
        "开始",
        "启动",
        "进入",
        "发起",
        "来一",
        "做一",
        "来场",
        "来一轮",
        "帮我面试",
        "帮我模拟",
        "陪我练",
        "面我",
        "模拟一轮",
        "模拟一场",
        "模拟一次",
        "模拟一下",
    )
    unnegated = re.sub(
        r"(?:不要|不用|先不|暂不|暂时不|先别|别)(?:急着)?(?:开始|启动|进入)[^，。；;]{0,4}",
        "",
        raw,
    )
    if any(v in unnegated for v in start_verbs):
        return False
    info_markers = (
        "了解",
        "什么是",
        "什么叫",
        "介绍",
        "评分标准",
        "评分",
        "怎么评分",
        "如何评分",
        "流程",
        "规则",
        "考察",
        "问什么",
        "问哪些",
        "怎么准备",
        "如何准备",
        "技巧",
        "注意事项",
        "计时",
        "怎么结束",
        "如何结束",
        "打分",
        "细则",
        "区别",
        "类型",
        "为什么",
    )
    return any(k in raw for k in info_markers)


def user_message_requests_interview_workflow(message: str) -> bool:
    raw = intent_text(message)
    if not raw:
        return False
    if user_message_declines_interview(
        raw
    ) or user_message_requests_interview_consultation(raw):
        return False
    if any(
        neg in raw
        for neg in (
            "不要模拟",
            "不模拟",
            "退出模拟",
            "结束模拟",
            "不面试了",
            "别面试",
            "不用面试",
            "不需要面试",
        )
    ):
        return False

    if "开始面试" in raw or "模拟面试" in raw:
        return True
    t = normalize_intent_text(raw)
    if t in INTERVIEW_RESTART_PHRASES or raw in INTERVIEW_RESTART_PHRASES:
        return True
    if any(t.startswith(s) for s in _INTERVIEW_STARTERS) or any(
        raw.startswith(s) for s in _INTERVIEW_STARTERS
    ):
        return True
    if "重新开始" in t and "面试" in t and len(t) <= 48:
        return True
    if "模拟面试" in raw and any(
        x in raw for x in ("开始", "重新", "启动", "再来", "新开")
    ):
        return True
    if (
        len(t) <= 24
        and "面试" in t
        and any(t.startswith(p) for p in ("开始", "重新", "启动", "再来", "新开"))
    ):
        return True
    if raw.startswith("面试") and ("开始" in raw or "重新" in raw):
        return True
    if any(
        k in raw
        for k in (
            "面试练习",
            "练习面试",
            "mock面试",
            "mockinterview",
            "我想面试",
            "想面试",
            "安排面试",
            "进入面试",
            "面我",
        )
    ):
        return True
    if "面试" in raw and any(
        k in raw
        for k in (
            "进行",
            "发起",
            "开启",
            "开一个",
            "来一场",
            "做一场",
            "组织",
            "帮我面试",
        )
    ):
        return True
    return False


def user_message_requests_resume_workflow(message: str) -> bool:
    raw = (message or "").strip()
    if (
        not raw
        or user_message_asks_resume_visibility(message)
        or user_message_declines_resume_workflow(raw)
    ):
        return False
    text = intent_text(raw)
    action_phrases = (
        "优化简历",
        "改简历",
        "生成简历",
        "简历优化",
        "定制简历",
        "写简历",
        "润色简历",
        "改写简历",
        "完善简历",
        "调整简历",
        "修改简历",
        "分析简历",
        "诊断简历",
        "评价简历",
        "检查简历",
        "简历诊断",
        "简历分析",
        "简历建议",
        "简历问题",
        "简历有什么问题",
        "简历哪里有问题",
    )
    if any(k in text for k in action_phrases):
        return True
    if "简历" in text and any(
        k in text for k in ("帮我看", "帮忙看", "看一下", "看下", "看看", "过一下")
    ):
        return True
    return "cv" in text and any(
        k in text for k in ("optimize", "rewrite", "review", "improve", "polish")
    )


def user_message_requests_match_workflow(message: str) -> bool:
    from .match_recall import user_message_requests_match_recall

    raw = (message or "").strip()
    if not raw or user_message_declines_job_search(raw):
        return False
    if user_message_requests_match_recall(raw):
        return False
    if any(neg in raw for neg in ("不要匹配", "不匹配", "别匹配", "不用匹配")):
        return False
    text = raw.lower()
    if any(k in text for k in ("岗位推荐", "职位推荐", "找岗位", "找工作", "投递岗位")):
        return True
    if "岗位匹配" in raw or "职位匹配" in raw:
        return True
    if any(k in raw for k in ("外部岗位", "外部招聘", "自在招聘")):
        return True
    if any(k in raw for k in ("重新匹配", "再匹配", "刷新匹配")):
        return True
    if "匹配" in raw:
        if any(x in raw for x in ("岗位", "职位", "工作", "岗", "求职", "推荐")):
            return True
        if any(x in raw for x in ("帮我", "给我", "重新", "再", "继续", "更多")):
            return True
    # A target role in a request to adapt existing material is not a job search.
    if any(k in raw for k in ("材料", "简历")) and any(
        k in raw for k in ("贴近", "契合", "针对")
    ):
        return False
    if any(
        k in raw
        for k in ("匹配", "岗位", "职位", "适合", "推荐岗", "找工作", "方向", "哪些岗")
    ):
        return any(
            ctx in raw
            for ctx in (
                "岗位",
                "职位",
                "工作",
                "岗",
                "求职",
                "推荐",
                "找",
                "方向",
                "哪些",
            )
        )
    return False


def has_job_task_intent(text: str) -> bool:
    keywords = [
        "岗位",
        "职位",
        "工作",
        "求职",
        "简历",
        "面试",
        "匹配",
        "推荐",
        "职业",
        "规划",
        "路线",
        "方向",
        "薪资",
        "公司",
        "实习",
        "校招",
        "后端",
        "前端",
        "java",
        "python",
        "数据分析",
        "产品经理",
    ]
    return any(keyword in text for keyword in keywords)


def _contains_any(text: str, keywords: tuple[str, ...]) -> bool:
    return any(keyword in text for keyword in keywords)


def _first_match(text: str, keywords: tuple[str, ...]) -> str:
    return next((keyword for keyword in keywords if keyword in text), "")


def _external_entity_hint(message: str, text: str) -> str:
    matched = _first_match(text, EXTERNAL_ENTITY_HINTS)
    if matched:
        return matched
    # Mixed Chinese/English product names are common in tech questions: "opnai", "gpt-4o", "iPhone".
    if re.search(r"[a-z][a-z0-9.+_-]{1,}", message or "", flags=re.IGNORECASE):
        return "latin_entity"
    return ""


def _has_external_entity_hint(raw_message: str, text: str) -> bool:
    """Whether the user is asking about an outside entity/product, not local state."""
    return bool(_external_entity_hint(raw_message, text))


def detect_freshness_requirement(
    message: str, text: str | None = None
) -> FreshnessRequirement:
    """Classify whether the message asks for an external fact that needs fresh data.

    The strategy is category-level by design: prices, model availability,
    leadership, policy, schedules and financial figures are volatile even when
    the user does not literally say "latest".
    """
    normalized = text if text is not None else intent_text(message)
    if not normalized or user_message_requests_current_date(message):
        return FreshnessRequirement()

    entity_hint = _external_entity_hint(message, normalized)
    time_marker = _first_match(normalized, FRESHNESS_TIME_MARKERS)
    for category, keywords in VOLATILE_FACT_CATEGORIES.items():
        matched_keyword = _first_match(normalized, keywords)
        if not matched_keyword:
            continue
        if category in TIME_MARKER_REQUIRED_FRESHNESS_CATEGORIES:
            if time_marker:
                return FreshnessRequirement(
                    True,
                    reason="external_volatile_fact",
                    category=category,
                    matched_keyword=matched_keyword,
                )
            continue
        if entity_hint or time_marker:
            return FreshnessRequirement(
                True,
                reason="external_volatile_fact",
                category=category,
                matched_keyword=matched_keyword,
            )
    return FreshnessRequirement()


def _looks_like_volatile_external_fact(message: str, text: str) -> bool:
    return detect_freshness_requirement(message, text).requires_freshness


def _coerce_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y"}
    return bool(value)


def user_message_requests_web_search(message: str) -> bool:
    """Detect if user explicitly asks for a web / internet search or asks a time-sensitive question."""
    text = intent_text(message)
    if not text:
        return False
    if user_message_requests_current_date(message):
        return False

    # Path 1: Direct search requests (explicit search commands)
    search_phrases = (
        "搜索",
        "搜一下",
        "帮我搜",
        "查一下",
        "帮我查",
        "网上搜",
        "联网搜",
        "联网搜索",
        "上网搜",
        "上网查",
        "查查",
        "搜搜",
        "查一查",
        "检索一下",
    )
    if any(k in text for k in search_phrases):
        return True

    # Path 2: Time-sensitive markers + domain interest
    web_markers = (
        "最新",
        "最近",
        "今年",
        "当前",
        "现在",
        "目前",
        "最近新闻",
        "有什么新",
        "趋势",
        "前景",
        "近期",
        "新趋势",
        "新政策",
    )
    domain_words = (
        "技术",
        "公司",
        "行业",
        "市场",
        "招聘",
        "岗位",
        "就业",
        "ai",
        "人工智能",
        "大模型",
        "模型",
        "产品",
        "服务",
        "api",
        "token",
        "价格",
        "定价",
        "费用",
        "版本",
        "发布",
        "薪资",
        "待遇",
        "行情",
        "形势",
        "政策",
        "变化",
        "动态",
    )
    if any(k in text for k in web_markers) and any(k in text for k in domain_words):
        return True

    # Path 2b: Volatile external facts, even without an explicit "latest" marker.
    if _looks_like_volatile_external_fact(message, text):
        return True

    # Path 3: Local clock questions are handled by get_current_date, not web search.
    if user_message_requests_current_date(message):
        return False

    # Path 4: Year mentions — any explicit year reference suggests time sensitivity
    if re.search(r"20\d{2}年|20\d{2}届", text):
        return True

    # Path 5: Strong time-sensitive intent with employment topic
    strong_time_markers = (
        "现在就业",
        "今年就业",
        "最近就业",
        "当前就业",
        "今年招聘",
        "最新招聘",
    )
    if any(k in text for k in strong_time_markers):
        return True

    return False


def user_message_requests_knowledge_search(
    message: str, rag_catalog_text: str | None = None
) -> bool:
    """Detect stable technical reference questions suitable for imported RAG docs."""
    text = intent_text(message)
    if (
        not text
        or user_message_requests_web_search(message)
        or user_message_requests_web_fetch(message)
    ):
        return False
    if _message_matches_enabled_rag_catalog(
        message, text, rag_catalog_text=rag_catalog_text
    ):
        return True
    technical_markers = (
        "c语言",
        "c标准库",
        "c库",
        "creference",
        "cppreference",
        "c reference",
        "malloc",
        "calloc",
        "realloc",
        "free",
        "printf",
        "scanf",
        "fopen",
        "fclose",
        "memcpy",
        "memmove",
        "strlen",
        "strcpy",
        "strcmp",
        "sizeof",
        "指针",
        "数组",
        "结构体",
        "标准库函数",
        "头文件",
        "undefinedbehavior",
        "未定义行为",
    )
    question_markers = (
        "是什么",
        "区别",
        "怎么用",
        "用法",
        "参数",
        "返回值",
        "示例",
        "解释",
        "含义",
        "为什么",
        "如何",
        "函数",
        "标准",
        "语义",
    )
    return any(marker in text for marker in technical_markers) and any(
        marker in text for marker in question_markers
    )


def _message_matches_enabled_rag_catalog(
    message: str, text: str, rag_catalog_text: str | None = None
) -> bool:
    if not _looks_like_knowledge_question(text):
        return False
    terms = _enabled_rag_catalog_terms(rag_catalog_text)
    return any(term and term in text for term in terms)


def _looks_like_knowledge_question(text: str) -> bool:
    question_markers = (
        "是什么",
        "区别",
        "怎么用",
        "如何",
        "为什么",
        "解释",
        "讲讲",
        "介绍",
        "用法",
        "参数",
        "返回值",
        "示例",
        "含义",
        "原理",
        "概念",
        "标准",
        "规范",
        "函数",
        "方法",
        "配置",
        "教程",
        "文档",
        "reference",
        "docs",
    )
    return any(marker in text for marker in question_markers)


def _enabled_rag_catalog_terms(rag_catalog_text: str | None = None) -> set[str]:
    raw_terms: list[str] = []
    if rag_catalog_text:
        raw_terms.extend(_extract_catalog_terms_from_text(rag_catalog_text))
    else:
        try:
            from ..rag.management import list_enabled_rag_collections

            for item in list_enabled_rag_collections():
                raw_terms.append(str(item.get("name") or ""))
                raw_terms.append(str(item.get("description") or ""))
                raw_terms.append(str(item.get("source") or ""))
                raw_terms.append(str(item.get("kind") or ""))
                raw_terms.extend(str(topic) for topic in item.get("topics") or [])
        except Exception:
            raw_terms = []

    terms: set[str] = set()
    for raw in raw_terms:
        for part in _split_catalog_term(raw):
            normalized = intent_text(part)
            if len(normalized) >= 2:
                terms.add(normalized)
    return terms


def _extract_catalog_terms_from_text(catalog_text: str) -> list[str]:
    terms: list[str] = []
    for line in str(catalog_text or "").splitlines():
        stripped = line.strip(" -\t")
        if not stripped or stripped.startswith("当前启用知识库目录"):
            continue
        terms.extend(re.split(r"[：:；;，,、|/()\[\]（）]+", stripped))
    return terms


def _split_catalog_term(raw: str) -> list[str]:
    text = str(raw or "").strip()
    if not text:
        return []
    parts = [text]
    if re.search(r"[_\-\s,，;；、|/]", text):
        parts.extend(re.split(r"[_\-\s,，;；、|/]+", text))
    return [part.strip() for part in parts if part.strip()]


def is_chat_only_intent(message: str) -> bool:
    text = intent_text(message)
    if not text:
        return True
    if user_message_asks_resume_visibility(message):
        return True
    if has_job_task_intent(text):
        return False
    chat_only_phrases = [
        "你好",
        "您好",
        "hello",
        "hi",
        "嗨",
        "在吗",
        "谢谢",
        "感谢",
        "再见",
        "拜拜",
        "你是谁",
        "你能做什么",
        "介绍一下",
        "我刚刚说了什么",
        "刚刚说了什么",
        "我说了什么",
        "上一句",
        "上句说",
    ]
    if text in chat_only_phrases:
        return True
    return any(phrase in text for phrase in ["刚刚说", "之前说", "上次说", "对话历史"])


def classify_intent_by_rules(
    message: str, rag_catalog_text: str | None = None
) -> IntentGateResult:
    text = intent_text(message)
    if not text:
        return IntentGateResult(
            "chat", 1.0, False, reasoning="空消息。", reply_hint="direct_reply"
        )
    if user_message_asks_resume_visibility(message):
        return IntentGateResult(
            "resume_status_query",
            1.0,
            False,
            reasoning="用户在确认简历/文件是否可见。",
            reply_hint="resume_visibility",
        )
    from .match_recall import user_message_requests_match_recall

    if user_message_requests_match_recall(message):
        return IntentGateResult(
            "match_recall",
            0.93,
            False,
            reasoning="用户回顾本会话已有岗位匹配结果，应直接回答而非重新执行 match_jobs。",
            reply_hint="match_recall",
        )
    if user_message_requests_web_fetch(message):
        return IntentGateResult(
            "web_fetch",
            0.98,
            True,
            ["fetch_webpage"],
            reasoning="用户提供了明确 URL，需要抓取网页内容。",
        )
    if user_message_requests_current_date(message):
        return IntentGateResult(
            "current_date",
            0.99,
            True,
            ["get_current_date"],
            reasoning="用户询问当前日期或时间，应使用本地日期工具。",
        )

    wants_match = user_message_requests_match_workflow(message)
    wants_resume = user_message_requests_resume_workflow(message)
    wants_interview = user_message_requests_interview_workflow(message)

    if any(k in text for k in ["一键", "全部", "完整", "全流程", "从头到尾"]):
        return IntentGateResult(
            "full_workflow",
            0.92,
            True,
            ["match_jobs", "generate_resume", "start_interview"],
            reasoning="用户请求完整求职流程。",
        )
    if not wants_match and not wants_resume and not wants_interview:
        if user_message_requests_interview_consultation(text):
            return IntentGateResult(
                "chat",
                0.88,
                False,
                reasoning="用户咨询面试知识或评分规则，应直接解释而非启动面试。",
                reply_hint="direct_reply",
            )
        if user_message_declines_interview(text):
            return IntentGateResult(
                "chat",
                0.92,
                False,
                reasoning="用户明确否定或取消面试，不应启动模拟面试。",
                reply_hint="direct_reply",
            )
        if user_message_declines_job_search(text):
            return IntentGateResult(
                "chat",
                0.9,
                False,
                reasoning="用户明确否定查岗或推岗，不应检索岗位。",
                reply_hint="direct_reply",
            )
        if user_message_declines_resume_workflow(text):
            return IntentGateResult(
                "chat",
                0.9,
                False,
                reasoning="用户明确否定简历改写，不应执行简历优化。",
                reply_hint="direct_reply",
            )
    if wants_match and wants_resume and wants_interview:
        return IntentGateResult(
            "full_workflow",
            0.94,
            True,
            ["match_jobs", "generate_resume", "start_interview"],
            reasoning="用户请求岗位匹配、简历优化和模拟面试完整流程。",
        )
    if wants_match and wants_resume:
        return IntentGateResult(
            "job_match",
            0.9,
            True,
            ["match_jobs", "generate_resume"],
            reasoning="用户请求岗位匹配并处理简历。",
        )
    if wants_match and wants_interview:
        return IntentGateResult(
            "job_match",
            0.9,
            True,
            ["match_jobs", "start_interview"],
            reasoning="用户请求岗位匹配并开始面试。",
        )
    if wants_resume and wants_interview:
        return IntentGateResult(
            "resume_optimize",
            0.9,
            True,
            ["search_external_jobs", "generate_resume", "start_interview"],
            reasoning="用户请求简历处理并开始面试。",
        )
    if wants_match:
        return IntentGateResult(
            "job_match", 0.9, True, ["match_jobs"], reasoning="用户请求岗位匹配或找岗。"
        )
    if wants_resume:
        return IntentGateResult(
            "resume_optimize",
            0.9,
            True,
            ["search_external_jobs", "generate_resume"],
            reasoning="用户请求简历优化/诊断。",
        )
    if wants_interview:
        return IntentGateResult(
            "interview_start",
            0.9,
            True,
            ["start_interview"],
            reasoning="用户请求开始模拟面试。",
        )
    if user_message_requests_knowledge_search(
        message, rag_catalog_text=rag_catalog_text
    ):
        return IntentGateResult(
            "knowledge_search",
            0.88,
            True,
            ["search_knowledge"],
            reasoning="用户询问已导入知识库覆盖的稳定技术知识。",
        )
    if any(
        k in text
        for k in ("搜索岗位", "搜岗位", "有哪些岗位", "岗位列表", "搜一下岗位")
    ):
        return IntentGateResult(
            "job_search",
            0.82,
            True,
            ["search_external_jobs"],
            reasoning="用户请求岗位检索。",
        )
    if any(
        k in text for k in ["规划", "路线", "求职路线", "职业路线", "方向", "求职规划"]
    ):
        return IntentGateResult(
            "career_planning",
            0.75,
            True,
            ["search_external_jobs"],
            reasoning="用户请求职业/求职方向建议。",
        )
    if user_message_requests_web_search(message):
        freshness = detect_freshness_requirement(message, text)
        reasoning = (
            f"用户询问外部可变事实，需要联网核验（{freshness.category}）。"
            if freshness.requires_freshness
            else "用户明确需要联网搜索信息。"
        )
        return IntentGateResult(
            "web_search",
            0.92,
            True,
            ["web_search"],
            reasoning=reasoning,
            requires_freshness=freshness.requires_freshness,
            freshness_reason=freshness.reason,
            freshness_category=freshness.category,
        )
    if is_chat_only_intent(message):
        return IntentGateResult(
            "chat",
            0.95,
            False,
            reasoning="普通对话或历史确认。",
            reply_hint="direct_reply",
        )
    if has_job_task_intent(text):
        return IntentGateResult(
            "ambiguous",
            0.45,
            False,
            reasoning="存在求职领域词，但任务动作不明确。",
            reply_hint="clarify",
        )
    return IntentGateResult(
        "chat", 0.5, False, reasoning="普通对话。", reply_hint="direct_reply"
    )


def classify_intent(
    *,
    message: str,
    context_summary: str,
    engine: NarrativeEngine,
    max_plan_steps: int,
    rag_catalog_text: str | None = None,
) -> IntentGateResult:
    """Classify user intent — LLM-first for semantic intents, rules as fallback.

    Strategy:
    - **Fast path (rules only)**: URL fetch, date/time, and direct web-search
      markers are structural patterns where rules are faster and equally accurate.
    - **Primary path (LLM)**: For all semantic intents (interview, match, resume,
      chat, etc.), the LLM classifies first when available.
    - **Fallback (rules)**: When the LLM is unavailable or produces low-confidence
      results, fall back to the keyword-based rule classifier.
    """
    # ── Fast path — structural patterns where rules are sufficient ────
    text = intent_text(message)
    if not text:
        return IntentGateResult(
            "chat", 1.0, False, reasoning="空消息。", reply_hint="direct_reply"
        )

    if extract_first_url(message) and not user_message_declines_web_fetch(message):
        return IntentGateResult(
            "web_fetch",
            0.98,
            True,
            ["fetch_webpage"],
            reasoning="用户提供了明确 URL，需要抓取网页内容。",
        )

    if user_message_requests_current_date(message):
        return IntentGateResult(
            "current_date",
            0.99,
            True,
            ["get_current_date"],
            reasoning="用户询问当前日期或时间，应使用本地日期工具。",
        )

    # ── Fast path — pure chat patterns where LLM is wasteful ────────────
    # Greetings, thanks, goodbyes, and identity questions are reliably
    # classified by rules without LLM overhead.
    _SIMPLE_CHAT_SET = frozenset(
        {
            "你好",
            "您好",
            "hello",
            "hi",
            "嗨",
            "在吗",
            "谢谢",
            "感谢",
            "多谢",
            "再见",
            "拜拜",
            "你是谁",
            "你能做什么",
            "介绍一下",
        }
    )
    if text in _SIMPLE_CHAT_SET:
        return classify_intent_by_rules(message, rag_catalog_text=rag_catalog_text)

    from .match_recall import user_message_requests_match_recall

    if user_message_requests_match_recall(message):
        return classify_intent_by_rules(message)

    # ── Fast path — high-confidence rule matches (skip LLM intent RTT) ──
    rules_fast = classify_intent_by_rules(message, rag_catalog_text=rag_catalog_text)
    if rules_fast.confidence >= 0.85 and (
        rules_fast.should_call_tool
        or rules_fast.intent
        in {"resume_status_query", "chat", "web_fetch", "current_date", "match_recall"}
    ):
        return rules_fast

    # ── Primary path — LLM classification for semantic intents ───────
    if engine.mode == "llm":
        llm_result = _classify_intent_with_llm(
            message=message,
            context_summary=context_summary,
            engine=engine,
            max_plan_steps=max_plan_steps,
            rag_catalog_text=rag_catalog_text,
        )
        if llm_result is not None:
            # Freshness safety net: if rules detect an external volatile fact
            # but the LLM missed it, prefer the rules result.  This prevents
            # the LLM from falsely classifying pricing/version queries as chat.
            rules_freshness = detect_freshness_requirement(message, text)
            if (
                rules_freshness.requires_freshness
                and llm_result.intent in FINAL_REPLY_INTENTS
            ):
                # Rules say "needs fresh data" but LLM says "just chat" → rules win
                return classify_intent_by_rules(
                    message, rag_catalog_text=rag_catalog_text
                )

            rules_knowledge = user_message_requests_knowledge_search(
                message, rag_catalog_text=rag_catalog_text
            )
            if rules_knowledge and llm_result.intent in FINAL_REPLY_INTENTS:
                return classify_intent_by_rules(
                    message, rag_catalog_text=rag_catalog_text
                )

            if (
                user_message_declines_job_search(message)
                or user_message_declines_resume_workflow(message)
                or user_message_declines_interview(message)
                or user_message_requests_interview_consultation(message)
            ) and llm_result.intent in (
                "job_match",
                "resume_optimize",
                "interview_start",
            ):
                return classify_intent_by_rules(
                    message, rag_catalog_text=rag_catalog_text
                )

            # Accept LLM result when confidence meets thresholds
            if (
                llm_result.intent in FINAL_REPLY_INTENTS
                and llm_result.confidence >= 0.7
            ):
                return llm_result
            if llm_result.should_call_tool and llm_result.confidence >= 0.55:
                return llm_result

    # ── Fallback — keyword-based rules when LLM is unavailable or unsure ─
    return classify_intent_by_rules(message, rag_catalog_text=rag_catalog_text)


def _classify_intent_with_llm(
    *,
    message: str,
    context_summary: str,
    engine: NarrativeEngine,
    max_plan_steps: int,
    rag_catalog_text: str | None = None,
) -> IntentGateResult | None:
    freshness_categories = ", ".join(sorted(VOLATILE_FACT_CATEGORIES))
    prompt = (
        f"当前日期：{get_current_date_string()}。\n"
        "请判断用户本轮消息的真实意图。不要只按关键词判断，要结合语义和上下文。\n"
        "只能输出 JSON，不要输出解释文本。\n"
        "可选 intent: chat, resume_status_query, resume_optimize, job_match, match_recall, interview_start, "
        "job_search, career_planning, full_workflow, knowledge_search, web_search, web_fetch, current_date, ambiguous。\n"
        '字段 schema: {"intent":"...","confidence":0.0,"should_call_tool":true,'
        '"plan":["tool_name"],"reasoning":"...","reply_hint":"...",'
        '"requires_freshness":false,"freshness_reason":"","freshness_category":""}\n'
        f"freshness_category 可选值：{freshness_categories}。\n"
        "规则（基于语义理解，不依赖关键词匹配）：\n"
        "- 用户只是问是否看得到/收到/读取到简历或文件，intent=resume_status_query, should_call_tool=false。\n"
        "- 用户只是寒暄、问你是谁、问历史状态，intent=chat, should_call_tool=false。\n"
        "- 用户询问本会话**已有**岗位匹配结果（如之前/刚才匹配了哪些、匹配结果怎么样），"
        "intent=match_recall, should_call_tool=false；不要再次执行 match_jobs。\n"
        '- 用户消息中含有明确 URL 且没有拒绝访问/抓取时，intent=web_fetch, should_call_tool=true, plan=["fetch_webpage"]。\n'
        '- 用户询问今天几号、星期几、当前年份或当前时间时，intent=current_date, should_call_tool=true, plan=["get_current_date"]；不要用 web_search。\n'
        "- 用户询问价格/定价、模型或产品版本、负责人、政策法规、赛程日程、股价汇率、排名榜单等外部可变事实时，"
        'requires_freshness=true, freshness_reason="external_volatile_fact"，intent=web_search, should_call_tool=true, plan=["web_search"]。\n'
        "- 用户询问当前启用知识库覆盖的稳定知识（例如技术文档中的概念、函数、参数、返回值、用法、区别、规范行为）时，"
        'intent=knowledge_search, should_call_tool=true, plan=["search_knowledge"]；默认由后端搜索所有启用知识库，不要求你选择数据库名；除非用户明确要求最新/联网核验，否则不要用 web_search。\n'
        "- 用户目标不明确时 intent=ambiguous, should_call_tool=false，后续应追问。\n"
        "- 除 URL 抓取、日期查询和 freshness 核验外，只有明确要执行岗位匹配、简历优化/诊断/改写、开始模拟面试、岗位检索或完整流程时才 should_call_tool=true。\n"
        "- **意图核心工具约束（必须遵守）**：\n"
        "  - resume_optimize: plan 必须包含 generate_resume（否则简历优化工作流不会启动）\n"
        "  - job_match: plan 必须包含 match_jobs\n"
        "  - interview_start: plan 必须包含 start_interview\n"
        "  - full_workflow: plan 必须包含 match_jobs, generate_resume, start_interview\n"
        "- **resume_optimize 前置工具选择**：当上下文**已有**岗位匹配结果（match_jobs 执行过且有 matches）或对话中已有目标岗位信息（job_snapshot、target_job_id）时，"
        "plan 只需包含 generate_resume，不要重复加 search_external_jobs。"
        "当上下文**没有**岗位信息且用户提到具体公司名称（如百度、字节跳动）或明确的岗位方向时，"
        'plan 应为 ["search_external_jobs", "generate_resume"]，先查岗再优化。'
        "其他情况（如纯简历诊断、无具体求职目标）plan 可以只包含 generate_resume。\n"
        "- **岗位检索工具选择**：search_external_jobs 搜索真实招聘平台（自在招聘/zizai.work）的在招岗位，是生产环境的默认岗位检索方式。"
        "search_jobs 仅搜索本地调试/演示数据，不应在用户有真实求职需求时使用。"
        "当用户在简历优化中提到具体公司名称（如百度、腾讯、阿里等）或明确要找工作岗位时，plan 中必须使用 search_external_jobs，不能用 search_jobs。\n"
        "- plan 只能从这些工具中选择："
        + ", ".join(sorted(ALLOWED_PLAN_TOOLS))
        + f"，最多 {max_plan_steps} 个。\n\n"
        + (f"\n{rag_catalog_text}\n" if rag_catalog_text else "")
        + f"当前用户消息：\n{message}\n\n"
        f"上下文：\n{context_summary}\n"
    )
    raw = engine.render(
        system_message="你是 Agent 的意图门禁，负责判断本轮是否允许调用工具，并输出严格 JSON。",
        human_message=prompt,
        fallback=lambda: "",
    )
    if not raw:
        return None
    parsed = _parse_json_object(raw)
    if not parsed:
        return None
    intent = str(parsed.get("intent") or "ambiguous").strip()
    try:
        confidence = float(parsed.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0
    should_call_tool = _coerce_bool(parsed.get("should_call_tool"))
    requires_freshness = _coerce_bool(parsed.get("requires_freshness"))
    freshness_reason = str(parsed.get("freshness_reason") or "").strip()
    freshness_category = str(parsed.get("freshness_category") or "").strip()
    if requires_freshness:
        if not freshness_reason:
            freshness_reason = "external_volatile_fact"
        if freshness_category not in VOLATILE_FACT_CATEGORIES:
            freshness_category = "general"
        if intent not in {"web_fetch", "current_date"}:
            intent = "web_search"
            should_call_tool = True
    raw_plan = parsed.get("plan") if isinstance(parsed.get("plan"), list) else []
    plan = [
        str(item)
        for item in raw_plan
        if isinstance(item, str) and item in ALLOWED_PLAN_TOOLS
    ][:max_plan_steps]
    if requires_freshness and intent == "web_search":
        plan = ["web_search"][:max_plan_steps]
    if should_call_tool and not plan:
        plan = INTENT_TO_DEFAULT_PLAN.get(intent, [])[:max_plan_steps]
    # 确保 LLM 生成的 plan 包含该意图的核心工具（例如 resume_optimize 必须包含 generate_resume）
    if should_call_tool and intent in INTENT_REQUIRED_TOOLS:
        required = INTENT_REQUIRED_TOOLS[intent]
        for tool_name in required:
            if tool_name not in plan and tool_name in ALLOWED_PLAN_TOOLS:
                plan.append(tool_name)
        plan = plan[:max_plan_steps]
    if intent in FINAL_REPLY_INTENTS:
        should_call_tool = False
        plan = []
    return IntentGateResult(
        intent=intent,
        confidence=max(0.0, min(1.0, confidence)),
        should_call_tool=should_call_tool,
        plan=plan,
        source="llm",
        reasoning=str(parsed.get("reasoning") or "LLM intent gate."),
        reply_hint=str(parsed.get("reply_hint") or ""),
        requires_freshness=requires_freshness,
        freshness_reason=freshness_reason,
        freshness_category=freshness_category,
    )


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    text = raw.strip()
    candidates = [text]
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None
