from __future__ import annotations

from typing import Any

from ...config import get_settings


def _summary_match_jobs(result: Any) -> str:
    if isinstance(result, dict) and "matches" in result:
        return f"找到 {len(result['matches'])} 个推荐岗位"
    return "岗位匹配已完成"


def _summary_generate_resume(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("optimizedResume") or result.get("resume"):
            return "生成了优化后的简历"
        if "suggestions" in result:
            return "生成了简历优化建议"
    return "简历优化已完成"


def _summary_start_interview(result: Any) -> str:
    if isinstance(result, dict) and result.get("nextQuestion"):
        return "面试已开始，已生成首个问题"
    return "模拟面试已启动"


def _summary_search_jobs(result: Any) -> str:
    if isinstance(result, dict) and "jobs" in result:
        return f"搜索到 {len(result['jobs'])} 个岗位"
    return "岗位搜索已完成"


def _summary_get_job_detail(result: Any) -> str:
    if isinstance(result, dict):
        title = result.get("title") or result.get("jobTitle") or result.get("name")
        company = result.get("company")
        if title and company:
            return f"已读取岗位详情：{company} - {title}"
        if title:
            return f"已读取岗位详情：{title}"
    return "岗位详情已读取"


def _summary_search_external_jobs(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("jobs"), list):
        return f"检索到 {len(result['jobs'])} 个外部岗位"
    return "外部岗位检索已完成"


def _summary_fetch_job_jd(result: Any) -> str:
    if isinstance(result, dict):
        job = result.get("job") or {}
        title = job.get("title")
        company = job.get("company")
        if title and company:
            return f"已拉取 JD：{company} - {title}"
        if title:
            return f"已拉取 JD：{title}"
    return "JD 已拉取"


def _run_apply_zizai_job(work_pin: str, **_: Any) -> dict[str, Any]:
    from ...config import get_settings
    from ...tools import apply_zizai_job

    settings = get_settings()
    if not getattr(settings, "zizai_allow_apply", False):
        return {
            "error": (
                "自动投递功能未开启。"
                "如需使用，请在 .env 中设置 ZIZAI_ALLOW_APPLY=true，"
                f"然后通过自在招聘官网手动投递：https://zizai.work/work/{work_pin}"
            )
        }
    return apply_zizai_job(work_pin)


def _run_web_search(
    query: str,
    max_results: int = 5,
    search_depth: str = "basic",
    include_domains: list[str] | None = None,
    topic: str = "general",
    **_: Any,
) -> dict:
    from ...web_search import search_web

    settings = get_settings()
    if not settings.web_search_configured:
        return {
            "error": (
                "联网搜索未配置（缺少 WEB_SEARCH_API_KEY）。"
                "请在 agent-service/.env 中配置 Tavily API Key（免费注册 https://tavily.com）。"
            ),
            "results": [],
            "query": query,
            "count": 0,
        }
    return search_web(
        query=query,
        max_results=max(1, min(max_results, settings.web_search_max_results or 5)),
        search_depth=search_depth,
        include_domains=include_domains,
        topic=topic,
        _settings=settings,
    )


def _summary_apply_zizai_job(result: Any) -> str:
    if isinstance(result, dict) and result.get("success"):
        return "已向自在招聘提交投递"
    if isinstance(result, dict) and result.get("message"):
        return str(result["message"])[:200]
    return "自在招聘投递已处理"


def _summary_web_search(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return "联网搜索暂不可用"
        count = result.get("count", 0)
        query = str(result.get("query") or "")
        if count:
            answer = str(result.get("answer") or "")[:300].strip()
            top_titles: list[str] = []
            for r in (result.get("results") or [])[:3]:
                title = str(r.get("title") or "").strip()
                if title:
                    top_titles.append(title)
            parts: list[str] = [f"联网搜索「{query}」返回 {count} 条结果"]
            if answer:
                parts.append(f"搜索服务摘要（需与结果核对）：{answer}")
            if top_titles:
                parts.append(f"前 {len(top_titles)} 条标题：{'；'.join(top_titles)}")
            return "。".join(parts)
        if query:
            return f"联网搜索「{query}」暂时没有找到有效结果"
    return "联网搜索已完成"


def _response_web_search(result: Any, label: str) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"联网搜索暂时不可用：{result['error']}"
        results = result.get("results", [])
        answer = result.get("answer", "")
        if results:
            lines = [f"搜索「{result.get('query', '')}」找到 {len(results)} 条相关信息："]
            if answer:
                lines.append(f"\n**搜索服务摘要（需与结果核对）**：{answer}\n")
            for r in results[:8]:
                title = r.get("title", "无标题")
                url = r.get("url", "")
                content = (r.get("content") or "")[:200]
                lines.append(f"- **{title}**\n  {content}\n  {url}")
            return "\n".join(lines)
        return f"搜索「{result.get('query', '')}」未找到相关信息。"
    return f"{label}已完成。"


def _run_fetch_webpage(
    url: str,
    **_: Any,
) -> dict:
    """Fetch a URL and extract clean text content for the agent to analyze."""
    from ...web_fetch import fetch_webpage

    return fetch_webpage(url=url)


def _summary_fetch_webpage(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"网页抓取失败：{result['error']}"
        title = str(result.get("title") or "")
        content_length = result.get("content_length", 0)
        detail_parts = [f"{content_length} 字符"]
        if result.get("render_method") == "js_fallback":
            detail_parts.append("JS 渲染")
        elif result.get("js_render_error"):
            detail_parts.append("JS 渲染失败")
        elif result.get("js_render_skipped"):
            detail_parts.append("JS 渲染未启用")
        detail = "，".join(detail_parts)
        if title:
            return f"已抓取网页「{title}」({detail})"
        return f"已抓取网页（{detail}）"
    return "网页抓取已完成"


def _response_fetch_webpage(result: Any, label: str) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"网页抓取失败：{result['error']}"
        url = str(result.get("url") or "")
        title = str(result.get("title") or "")
        text = str(result.get("text") or "")
        warning = str(result.get("warning") or "")
        js_render_error = str(result.get("js_render_error") or "")
        js_render_skipped = str(result.get("js_render_skipped") or "")
        lines = [f"**页面标题**：{title}" if title else "（无标题）"]
        if result.get("render_method") == "js_fallback":
            lines.append("（已通过浏览器渲染 JavaScript 动态内容）")
        if warning:
            lines.append(f"⚠️ {warning}")
        if js_render_error:
            lines.append(f"⚠️ JS 渲染失败：{js_render_error}")
        if js_render_skipped:
            lines.append(f"⚠️ {js_render_skipped}")
        lines.append(f"**来源**：{url}")
        if text:
            lines.append(f"\n**页面内容**：\n\n{text}")
        return "\n".join(lines)
    return f"{label}已完成。"


def _run_get_current_date(format: str = "readable", **_: Any) -> dict:
    """Return the current date/time for the agent to use as temporal anchor."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    weekday_cn = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    return {
        "iso": now.strftime("%Y-%m-%d"),
        "readable": f"{now.year}年{now.month}月{now.day}日 {weekday_cn[now.weekday()]}",
        "timestamp": int(now.timestamp()),
        "year": now.year,
        "month": now.month,
        "day": now.day,
        "weekday": weekday_cn[now.weekday()],
        "time": now.strftime("%H:%M"),
        "hour": now.hour,
        "minute": now.minute,
        "timezone": "Asia/Shanghai",
        "utcOffset": "+08:00",
        "note": "默认按北京时间（UTC+8）返回。",
    }


def _summary_get_current_date(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("time"):
            return f"当前日期：{result.get('readable', '')}，当前时间：{result['time']}（北京时间）"
        return f"当前日期：{result.get('readable', '')}（北京时间）"
    return "已获取当前日期"


def _response_get_current_date(result: Any, label: str) -> str:
    if isinstance(result, dict):
        return f"当前日期是 {result.get('readable', '')}（北京时间）。"
    return "已获取当前日期。"


def _summary_search_interview_experiences(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        return f"检索到 {len(result['items'])} 条面经"
    return "面经检索已完成"


def _summary_search_interview_questions(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("items"), list):
        return f"检索到 {len(result['items'])} 道面试题"
    return "面试题检索已完成"


def _summary_search_knowledge(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return "知识库检索暂不可用"
        collection = str(result.get("collection") or "")
        collections_searched = result.get("collectionsSearched")
        searched_count = len(collections_searched) if isinstance(collections_searched, list) else 0
        count = result.get("count", 0)
        if collection:
            return f"在知识库 {collection} 中检索到 {count} 条片段"
        if searched_count:
            return f"检索 {searched_count} 个知识库，命中 {count} 条片段"
        return f"知识库检索到 {count} 条片段"
    return "知识库检索已完成"


def _summary_search_interview_knowledge(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return "面试知识库检索暂不可用"
        count = result.get("count", 0)
        stage = str(result.get("stage") or "question")
        collections_searched = result.get("collectionsSearched")
        searched_count = len(collections_searched) if isinstance(collections_searched, list) else 0
        if searched_count:
            return f"面试知识库检索 {searched_count} 个库，命中 {count} 条片段（{stage}）"
        return f"面试知识库命中 {count} 条片段（{stage}）"
    return "面试知识库检索已完成"


def _response_search_knowledge(result: Any, label: str) -> str:
    if isinstance(result, dict):
        if result.get("error"):
            return f"知识库检索暂时不可用：{result['error']}"
        results = result.get("results") or []
        if results:
            collections_searched = result.get("collectionsSearched")
            searched_count = len(collections_searched) if isinstance(collections_searched, list) else 0
            if searched_count:
                lines = [f"检索 {searched_count} 个知识库，找到 {len(results)} 条相关片段："]
            else:
                lines = [f"知识库中找到 {len(results)} 条相关片段："]
            for item in results[:5]:
                title = item.get("title") or item.get("url") or "知识库片段"
                section = item.get("section") or ""
                collection = str(item.get("collection") or "").strip()
                snippet = str(item.get("snippet") or "")[:220]
                label_text = f"{title} / {section}" if section and section != title else title
                if collection:
                    label_text = f"[{collection}] {label_text}"
                lines.append(f"- **{label_text}**：{snippet}")
            return "\n".join(lines)
        collection = str(result.get("collection") or "").strip()
        if collection:
            return f"知识库「{collection}」没有找到相关内容。"
        return "当前启用知识库没有找到相关内容。"
    return f"{label}已完成。"


def _summary_read_portrait(result: Any) -> str:
    if isinstance(result, dict) and result:
        return "已读取用户画像"
    return "未找到可用用户画像"


def _summary_read_user_profile(result: Any) -> str:
    if isinstance(result, dict) and result:
        return "已读取长期用户画像"
    return "未找到可用长期用户画像"


def _summary_propose_profile_update(result: Any) -> str:
    if isinstance(result, dict):
        if result.get("autoApplied") or result.get("applied"):
            return "已自动写入长期画像"
        if result.get("skipped"):
            return "本次画像无需重复写入"
    return "长期画像已处理"


def _summary_commit_profile_update(result: Any) -> str:
    if isinstance(result, dict) and result.get("event"):
        return "长期画像已提交更新"
    return "长期画像更新已提交"


def _summary_update_portrait(result: Any) -> str:
    return "用户画像已更新"


def _summary_list_artifacts(result: Any) -> str:
    if isinstance(result, dict):
        count = result.get("count")
        if count is None and isinstance(result.get("artifacts"), list):
            count = len(result["artifacts"])
        if count is not None:
            return f"列出 {count} 个上下文文件"
    return "上下文文件列表已读取"


def _summary_read_artifact(result: Any) -> str:
    if isinstance(result, dict) and isinstance(result.get("artifact"), dict):
        artifact = result["artifact"]
        name = (
            artifact.get("fileName")
            or artifact.get("filename")
            or artifact.get("title")
            or artifact.get("name")
            or artifact.get("artifact_id")
            or artifact.get("id")
        )
        if name:
            return f"已读取文件：{name}"
    return "文件内容已读取"
