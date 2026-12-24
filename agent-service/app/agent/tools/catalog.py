from __future__ import annotations

from ..tool_spec import ToolSpec
from .schemas import (
    COMMIT_PROFILE_UPDATE_SCHEMA,
    FETCH_JOB_JD_SCHEMA,
    GET_CURRENT_DATE_SCHEMA,
    GET_JOB_DETAIL_SCHEMA,
    INTERVIEW_TOOL_SCHEMA,
    LIST_ARTIFACTS_SCHEMA,
    MATCH_TOOL_SCHEMA,
    PROPOSE_PROFILE_UPDATE_SCHEMA,
    READ_ARTIFACT_SCHEMA,
    READ_PORTRAIT_SCHEMA,
    READ_USER_PROFILE_SCHEMA,
    RESUME_TOOL_SCHEMA,
    SEARCH_EXTERNAL_JOBS_SCHEMA,
    SEARCH_INTERVIEW_EXPERIENCES_SCHEMA,
    SEARCH_INTERVIEW_KNOWLEDGE_SCHEMA,
    SEARCH_INTERVIEW_QUESTIONS_SCHEMA,
    SEARCH_KNOWLEDGE_SCHEMA,
    SEARCH_TOOL_SCHEMA,
    UPDATE_PORTRAIT_SCHEMA,
    WEB_FETCH_SCHEMA,
    WEB_SEARCH_SCHEMA,
    ZIZAI_APPLY_SCHEMA,
)
from . import (
    _adjust_after_generate_resume,
    _adjust_after_match_jobs,
    _adjust_after_start_interview,
    _response_fetch_webpage,
    _response_generate_resume,
    _response_get_current_date,
    _response_match_jobs,
    _response_start_interview,
    _response_web_search,
    _run_apply_zizai_job,
    _run_commit_profile_update,
    _run_fetch_job_jd,
    _run_fetch_webpage,
    _run_generate_resume,
    _run_get_current_date,
    _run_get_job_detail,
    _run_list_artifacts,
    _run_match_jobs,
    _run_propose_profile_update,
    _run_read_artifact,
    _run_read_portrait,
    _run_read_user_profile,
    _run_search_external_jobs,
    _run_search_interview_experiences,
    _run_search_interview_knowledge,
    _run_search_interview_questions,
    _run_search_knowledge,
    _run_search_jobs,
    _run_start_interview,
    _run_update_portrait,
    _run_web_search,
    _summary_apply_zizai_job,
    _summary_commit_profile_update,
    _summary_fetch_job_jd,
    _summary_fetch_webpage,
    _summary_generate_resume,
    _summary_get_current_date,
    _summary_get_job_detail,
    _summary_list_artifacts,
    _summary_match_jobs,
    _summary_propose_profile_update,
    _summary_read_artifact,
    _summary_read_portrait,
    _summary_read_user_profile,
    _summary_search_external_jobs,
    _summary_search_interview_experiences,
    _summary_search_interview_knowledge,
    _summary_search_interview_questions,
    _summary_search_knowledge,
    _summary_search_jobs,
    _summary_start_interview,
    _summary_update_portrait,
    _summary_web_search,
    _response_search_knowledge,
)

def _stream_match(**arguments):
    from .match_events import iter_match_tool_events

    return iter_match_tool_events(arguments)


def _stream_resume(**arguments):
    from ..tools import _build_resume_request
    from ...workflows.resume import iter_resume_events

    return iter_resume_events(_build_resume_request(**arguments))


def _agent_tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name="match_jobs",
            description=(
                "When to use: 用户要求根据画像/简历/偏好做岗位推荐、匹配度评分、排序或适配分析。"
                "No explicit target and requests like '按我的画像匹配岗位' should use this tool. "
                "When NOT to use: 用户只是给出公司/城市/岗位/技术栈等条件并要求查找或列出在招岗位时，"
                "先用 search_external_jobs；只有需要个人适配排序时再配合 match_jobs。"
            ),
            parameters=MATCH_TOOL_SCHEMA,
            handler=_run_match_jobs,
            stream_handler=_stream_match,
            category="workflow",
            display_name="岗位匹配",
            summary_handler=_summary_match_jobs,
            response_handler=_response_match_jobs,
            plan_adjustment_handler=_adjust_after_match_jobs,
            tags=("job", "workflow"),
        ),
        ToolSpec(
            name="generate_resume",
            description="基于当前会话活动简历稿与目标岗位直接生成可用的优化终稿；支持携带用户本轮修改要求继续修改；缺项目时可返回需要补充的信息。",
            parameters=RESUME_TOOL_SCHEMA,
            handler=_run_generate_resume,
            stream_handler=_stream_resume,
            category="workflow",
            display_name="简历优化",
            summary_handler=_summary_generate_resume,
            response_handler=_response_generate_resume,
            plan_adjustment_handler=_adjust_after_generate_resume,
            tags=("resume", "workflow"),
        ),
        ToolSpec(
            name="start_interview",
            description="基于当前会话与目标岗位启动模拟面试。",
            parameters=INTERVIEW_TOOL_SCHEMA,
            handler=_run_start_interview,
            category="workflow",
            display_name="模拟面试",
            summary_handler=_summary_start_interview,
            response_handler=_response_start_interview,
            plan_adjustment_handler=_adjust_after_start_interview,
            tags=("interview", "workflow"),
            requires_confirmation=True,
        ),
        ToolSpec(
            name="search_jobs",
            description="When to use: 测试/演示环境，按关键词与技能偏好检索本地岗位库。When NOT to use: 生产环境搜索真实在招岗位时，用 search_external_jobs。",
            parameters=SEARCH_TOOL_SCHEMA,
            handler=_run_search_jobs,
            category="query",
            display_name="岗位搜索",
            summary_handler=_summary_search_jobs,
            tags=("job", "retrieval", "local"),
        ),
        ToolSpec(
            name="get_job_detail",
            description="When to use: 已确定目标岗位后，按 jobId/canonicalJobId/providerJobId 读取单个岗位详情。When NOT to use: 尚未搜索岗位时，先用 search_external_jobs 或 search_jobs。",
            parameters=GET_JOB_DETAIL_SCHEMA,
            handler=_run_get_job_detail,
            category="query",
            display_name="岗位详情",
            summary_handler=_summary_get_job_detail,
            tags=("job", "retrieval"),
        ),
        ToolSpec(
            name="search_external_jobs",
            description=(
                "When to use: 用户要求找工作、搜索/列出在招岗位，或提供明确检索条件"
                "（公司、城市、岗位、行业、技术栈、薪资等）来查询外部招聘平台（优先自在招聘，需 ZAI_API_KEY）。"
                "This is condition-based retrieval, not personal fit scoring. "
                "When NOT to use: 用户要求根据画像/简历匹配、推荐、评分或排序岗位时，使用 match_jobs；"
                "测试/演示数据时，可用 search_jobs。"
            ),
            parameters=SEARCH_EXTERNAL_JOBS_SCHEMA,
            handler=_run_search_external_jobs,
            category="query",
            display_name="外部岗位检索",
            summary_handler=_summary_search_external_jobs,
            tags=("job", "retrieval", "external"),
        ),
        ToolSpec(
            name="fetch_job_jd",
            description="拉取完整岗位 JD 与 JobSnapshot，查询键与 get_job_detail 相同。When NOT to use: 仅需岗位简要信息时，用 get_job_detail。",
            parameters=FETCH_JOB_JD_SCHEMA,
            handler=_run_fetch_job_jd,
            category="query",
            display_name="拉取岗位JD",
            summary_handler=_summary_fetch_job_jd,
            tags=("job", "retrieval", "external"),
        ),
        ToolSpec(
            name="apply_zizai_job",
            description="向自在招聘提交岗位申请（workPin）。需在服务端配置 ZAI_API_KEY，且默认需用户确认。",
            parameters=ZIZAI_APPLY_SCHEMA,
            handler=_run_apply_zizai_job,
            category="workflow",
            display_name="自在招聘投递",
            summary_handler=_summary_apply_zizai_job,
            risk="high",
            requires_confirmation=True,
            tags=("job", "external", "write"),
        ),
        ToolSpec(
            name="search_interview_experiences",
            description="When to use: 用户询问面经、面试经验、公司面试流程、面试分享。When NOT to use: 用户询问面试题目时，用 search_interview_questions。",
            parameters=SEARCH_INTERVIEW_EXPERIENCES_SCHEMA,
            handler=_run_search_interview_experiences,
            category="query",
            display_name="面经检索",
            summary_handler=_summary_search_interview_experiences,
            tags=("interview", "retrieval"),
        ),
        ToolSpec(
            name="search_interview_questions",
            description="When to use: 用户询问面试题目、题库练习、技术面试题。When NOT to use: 用户询问面试流程/经验时，用 search_interview_experiences。",
            parameters=SEARCH_INTERVIEW_QUESTIONS_SCHEMA,
            handler=_run_search_interview_questions,
            category="query",
            display_name="面试题检索",
            summary_handler=_summary_search_interview_questions,
            tags=("interview", "retrieval"),
        ),
        ToolSpec(
            name="search_interview_knowledge",
            description=(
                "When to use: 面试官侧参考 — 面试计划制定、问题设计、答案评估、最终反馈。"
                "When NOT to use: 求职者侧面试练习时，用 search_interview_questions 或 search_knowledge。"
            ),
            parameters=SEARCH_INTERVIEW_KNOWLEDGE_SCHEMA,
            handler=_run_search_interview_knowledge,
            category="query",
            display_name="面试知识库检索",
            summary_handler=_summary_search_interview_knowledge,
            tags=("interview", "rag", "retrieval", "knowledge"),
        ),
        ToolSpec(
            name="search_knowledge",
            description=(
                "When to use: 用户询问已导入知识库覆盖的稳定技术知识（函数用法、技术规范、编程概念等）。"
                "省略 collection 以搜索所有启用知识库。When NOT to use: 用户询问最新/当前外部事实时，用 web_search。"
            ),
            parameters=SEARCH_KNOWLEDGE_SCHEMA,
            handler=_run_search_knowledge,
            category="query",
            display_name="知识库检索",
            summary_handler=_summary_search_knowledge,
            response_handler=_response_search_knowledge,
            tags=("rag", "retrieval", "knowledge"),
        ),
        ToolSpec(
            name="web_search",
            description=(
                "When to use: 用户询问最新信息、当前动态、新闻、行业趋势、公司动态、价格等外部可变事实。"
                "通过 Tavily 联网搜索。When NOT to use: 岗位匹配、简历优化、或已导入知识库覆盖的稳定技术知识。"
            ),
            parameters=WEB_SEARCH_SCHEMA,
            handler=_run_web_search,
            category="query",
            display_name="联网搜索",
            summary_handler=_summary_web_search,
            response_handler=_response_web_search,
            risk="medium",
            tags=("web", "retrieval", "external"),
        ),
        ToolSpec(
            name="fetch_webpage",
            description=(
                "When to use: 用户提供 URL 并要求总结、分析、查看或提取页面内容。"
                "When NOT to use: 用户未提供 URL 时，用 web_search。"
            ),
            parameters=WEB_FETCH_SCHEMA,
            handler=_run_fetch_webpage,
            category="query",
            display_name="网页抓取",
            summary_handler=_summary_fetch_webpage,
            response_handler=_response_fetch_webpage,
            risk="medium",
            tags=("web", "retrieval", "external"),
        ),
        ToolSpec(
            name="get_current_date",
            description="获取当前日期与时间，用于时效性判断或用户直接询问日期。",
            parameters=GET_CURRENT_DATE_SCHEMA,
            handler=_run_get_current_date,
            category="utility",
            display_name="获取当前日期",
            summary_handler=_summary_get_current_date,
            response_handler=_response_get_current_date,
            tags=("utility", "time"),
        ),
        ToolSpec(
            name="read_portrait",
            description="读取本会话已保存的用户画像（portrait）。",
            parameters=READ_PORTRAIT_SCHEMA,
            handler=_run_read_portrait,
            category="memory",
            display_name="读取画像",
            summary_handler=_summary_read_portrait,
            tags=("memory", "profile"),
        ),
        ToolSpec(
            name="read_user_profile",
            description="读取跨会话的长期用户档案（user_profile）。",
            parameters=READ_USER_PROFILE_SCHEMA,
            handler=_run_read_user_profile,
            category="memory",
            display_name="读取长期画像",
            summary_handler=_summary_read_user_profile,
            tags=("memory", "profile"),
        ),
        ToolSpec(
            name="propose_profile_update",
            description="在长期记忆自动写入开启时，将通过质量过滤的稳定用户事实直接写入长期画像并记录审计；关闭则不写入。",
            parameters=PROPOSE_PROFILE_UPDATE_SCHEMA,
            handler=_run_propose_profile_update,
            category="memory",
            display_name="更新长期画像",
            summary_handler=_summary_propose_profile_update,
            risk="medium",
            tags=("memory", "profile", "write"),
        ),
        ToolSpec(
            name="commit_profile_update",
            description="确认并提交长期档案更新，写入审计记录。",
            parameters=COMMIT_PROFILE_UPDATE_SCHEMA,
            handler=_run_commit_profile_update,
            category="memory",
            display_name="提交画像更新",
            summary_handler=_summary_commit_profile_update,
            risk="medium",
            tags=("memory", "profile", "write"),
        ),
        ToolSpec(
            name="update_portrait",
            description="更新本会话的用户画像（portrait）。",
            parameters=UPDATE_PORTRAIT_SCHEMA,
            handler=_run_update_portrait,
            category="memory",
            display_name="更新画像",
            summary_handler=_summary_update_portrait,
            risk="medium",
            tags=("memory", "profile", "write"),
        ),
        ToolSpec(
            name="list_artifacts",
            description="列出会话中已上传的文件与上下文产物（仅元信息）。",
            parameters=LIST_ARTIFACTS_SCHEMA,
            handler=_run_list_artifacts,
            category="memory",
            display_name="列出文件",
            summary_handler=_summary_list_artifacts,
            tags=("memory", "artifact"),
        ),
        ToolSpec(
            name="read_artifact",
            description="按 artifact id 读取文件或产物的完整内容。",
            parameters=READ_ARTIFACT_SCHEMA,
            handler=_run_read_artifact,
            category="memory",
            display_name="读取文件",
            summary_handler=_summary_read_artifact,
            tags=("memory", "artifact"),
        ),
    ]


def list_agent_tool_specs() -> list[ToolSpec]:
    return _agent_tool_specs()


def list_agent_tool_names() -> list[str]:
    return [spec.name for spec in _agent_tool_specs()]
