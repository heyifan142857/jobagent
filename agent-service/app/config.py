from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 勿使用相对路径 ".env"：那会随进程当前工作目录变化。从项目根启动 uvicorn 时读不到 agent-service/.env。
_AGENT_SERVICE_DIR = Path(__file__).resolve().parent.parent
_DEFAULT_ENV_FILE = _AGENT_SERVICE_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_DEFAULT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    llm_base_url: str | None = Field(default=None, alias="LLM_BASE_URL")
    llm_api_key: str | None = Field(default=None, alias="LLM_API_KEY")
    llm_model: str | None = Field(default=None, alias="LLM_MODEL")
    llm_enable_reasoning: bool = Field(default=False, alias="LLM_ENABLE_REASONING")
    llm_timeout_seconds: float = Field(default=45.0, alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(default=1, alias="LLM_MAX_RETRIES")
    data_dir: str = Field(default="../data", alias="JOBAGENT_DATA_DIR")
    database_url: str = Field(
        default="postgresql+psycopg://jobagent_app:jobagent_app_pw@127.0.0.1:15432/jobagent",
        alias="DATABASE_URL",
    )
    database_admin_url: str = Field(
        default="postgresql+psycopg://jobagent_owner:jobagent_owner_pw@127.0.0.1:15432/jobagent",
        alias="DATABASE_ADMIN_URL",
    )
    auth_jwt_secret: str = Field(
        default="jobagent-local-dev-secret-change-me-0123456789",
        alias="AUTH_JWT_SECRET",
    )
    auth_jwt_algorithm: str = Field(default="HS256", alias="AUTH_JWT_ALGORITHM")
    auth_access_token_ttl_minutes: int = Field(default=720, alias="AUTH_ACCESS_TOKEN_TTL_MINUTES")
    auth_cookie_name: str = Field(default="jobagent_token", alias="AUTH_COOKIE_NAME")
    auth_cookie_secure: bool = Field(default=False, alias="AUTH_COOKIE_SECURE")
    enable_legacy_agent_routes: bool = Field(default=True, alias="ENABLE_LEGACY_AGENT_ROUTES")
    llm_daily_call_quota: int = Field(default=1000, alias="LLM_DAILY_CALL_QUOTA")
    llm_daily_token_quota: int = Field(default=5_000_000, alias="LLM_DAILY_TOKEN_QUOTA")
    log_dir: str = Field(default=str(Path(__file__).resolve().parents[1] / "logs"), alias="JOBAGENT_AGENT_LOG_DIR")
    log_level: str = Field(default="INFO", alias="JOBAGENT_LOG_LEVEL")
    log_backup_count: int = Field(default=14, alias="JOBAGENT_LOG_BACKUP_COUNT")
    agent_execution_log_enabled: bool = Field(default=True, alias="AGENT_EXECUTION_LOG_ENABLED")
    agent_max_plan_steps: int = Field(default=6, alias="AGENT_MAX_PLAN_STEPS")
    agent_max_iterations: int = Field(default=8, alias="AGENT_MAX_ITERATIONS")
    agent_max_repair_attempts: int = Field(default=2, alias="AGENT_MAX_REPAIR_ATTEMPTS")
    agent_react_on_empty_plan: bool = Field(default=True, alias="AGENT_REACT_ON_EMPTY_PLAN")
    agent_context_plan_dialogue_limit: int = Field(default=6, alias="AGENT_CONTEXT_PLAN_DIALOGUE_LIMIT")
    agent_context_plan_tool_limit: int = Field(default=3, alias="AGENT_CONTEXT_PLAN_TOOL_LIMIT")
    agent_context_plan_observation_limit: int = Field(default=3, alias="AGENT_CONTEXT_PLAN_OBSERVATION_LIMIT")
    agent_context_decision_dialogue_limit: int = Field(default=8, alias="AGENT_CONTEXT_DECISION_DIALOGUE_LIMIT")
    agent_context_decision_tool_limit: int = Field(default=5, alias="AGENT_CONTEXT_DECISION_TOOL_LIMIT")
    agent_context_decision_observation_limit: int = Field(default=5, alias="AGENT_CONTEXT_DECISION_OBSERVATION_LIMIT")
    agent_context_response_dialogue_limit: int = Field(default=8, alias="AGENT_CONTEXT_RESPONSE_DIALOGUE_LIMIT")
    agent_context_response_tool_limit: int = Field(default=6, alias="AGENT_CONTEXT_RESPONSE_TOOL_LIMIT")
    agent_context_response_observation_limit: int = Field(default=6, alias="AGENT_CONTEXT_RESPONSE_OBSERVATION_LIMIT")
    agent_context_continue_dialogue_limit: int = Field(default=8, alias="AGENT_CONTEXT_CONTINUE_DIALOGUE_LIMIT")
    agent_context_continue_tool_limit: int = Field(default=5, alias="AGENT_CONTEXT_CONTINUE_TOOL_LIMIT")
    agent_context_continue_observation_limit: int = Field(default=5, alias="AGENT_CONTEXT_CONTINUE_OBSERVATION_LIMIT")
    agent_context_repair_dialogue_limit: int = Field(default=8, alias="AGENT_CONTEXT_REPAIR_DIALOGUE_LIMIT")
    agent_context_repair_tool_limit: int = Field(default=5, alias="AGENT_CONTEXT_REPAIR_TOOL_LIMIT")
    agent_context_repair_observation_limit: int = Field(default=5, alias="AGENT_CONTEXT_REPAIR_OBSERVATION_LIMIT")
    agent_context_dialogue_chars: int = Field(default=800, alias="AGENT_CONTEXT_DIALOGUE_CHARS")
    agent_context_tool_result_chars: int = Field(default=6000, alias="AGENT_CONTEXT_TOOL_RESULT_CHARS")
    agent_context_artifact_limit: int = Field(default=10, alias="AGENT_CONTEXT_ARTIFACT_LIMIT")
    # P1 context budget — controls prompt injection caps (raw results stay in AgentContext).
    agent_context_recent_turns: int = Field(default=8, alias="AGENT_CONTEXT_RECENT_TURNS")
    agent_context_session_summary_chars: int = Field(default=1200, alias="AGENT_CONTEXT_SESSION_SUMMARY_CHARS")
    agent_context_session_summary_use_llm: bool = Field(default=True, alias="AGENT_CONTEXT_SESSION_SUMMARY_USE_LLM")
    agent_context_profile_chars: int = Field(default=800, alias="AGENT_CONTEXT_PROFILE_CHARS")
    agent_context_tool_summary_chars: int = Field(default=1000, alias="AGENT_CONTEXT_TOOL_SUMMARY_CHARS")
    agent_context_artifact_summary_chars: int = Field(default=1200, alias="AGENT_CONTEXT_ARTIFACT_SUMMARY_CHARS")
    agent_context_rag_chunks: int = Field(default=5, alias="AGENT_CONTEXT_RAG_CHUNKS")
    agent_context_compress_every_turns: int = Field(default=8, alias="AGENT_CONTEXT_COMPRESS_EVERY_TURNS")
    agent_context_json_compress_threshold: int = Field(default=48000, alias="AGENT_CONTEXT_JSON_COMPRESS_THRESHOLD")
    # P2 cross-session history retrieval
    agent_context_cross_session_enabled: bool = Field(default=True, alias="AGENT_CONTEXT_CROSS_SESSION_ENABLED")
    agent_context_history_min_score: float = Field(default=2.0, alias="AGENT_CONTEXT_HISTORY_MIN_SCORE")
    agent_context_history_chars: int = Field(default=800, alias="AGENT_CONTEXT_HISTORY_CHARS")
    agent_context_history_source_limit: int = Field(default=40, alias="AGENT_CONTEXT_HISTORY_SOURCE_LIMIT")
    # match_jobs / search_jobs / search_external_jobs：低于此值的 limit 会被抬升，避免模型传 5 导致结果过少
    agent_jobs_list_min_limit: int = Field(default=15, alias="AGENT_JOBS_LIST_MIN_LIMIT")

    # Real external job API (optional). When enabled, search_external_jobs / detail use HTTP first.
    external_jobs_http_enabled: bool = Field(default=False, alias="EXTERNAL_JOBS_HTTP_ENABLED")
    external_jobs_search_url: str | None = Field(default=None, alias="EXTERNAL_JOBS_SEARCH_URL")
    external_jobs_detail_url_template: str | None = Field(default=None, alias="EXTERNAL_JOBS_DETAIL_URL_TEMPLATE")
    external_jobs_api_key: str | None = Field(default=None, alias="EXTERNAL_JOBS_API_KEY")
    external_jobs_api_auth_header: str = Field(default="Authorization", alias="EXTERNAL_JOBS_API_AUTH_HEADER")
    external_jobs_api_auth_prefix: str = Field(default="Bearer ", alias="EXTERNAL_JOBS_API_AUTH_PREFIX")
    external_jobs_provider: str = Field(default="http-external", alias="EXTERNAL_JOBS_PROVIDER")
    external_jobs_timeout_seconds: float = Field(default=15.0, alias="EXTERNAL_JOBS_TIMEOUT_SECONDS")
    external_jobs_search_method: str = Field(default="GET", alias="EXTERNAL_JOBS_SEARCH_METHOD")
    external_jobs_search_query_param: str = Field(default="q", alias="EXTERNAL_JOBS_SEARCH_QUERY_PARAM")
    external_jobs_search_limit_param: str = Field(default="limit", alias="EXTERNAL_JOBS_SEARCH_LIMIT_PARAM")
    external_jobs_search_skills_param: str | None = Field(default=None, alias="EXTERNAL_JOBS_SEARCH_SKILLS_PARAM")

    # 网页抓取（通用 URL → 纯文本）。Timeout / 长度限制 / User-Agent。
    web_fetch_timeout_seconds: float = Field(default=15.0, alias="WEB_FETCH_TIMEOUT_SECONDS")
    web_fetch_max_content_length: int = Field(default=30000, alias="WEB_FETCH_MAX_CONTENT_LENGTH")
    web_fetch_user_agent: str = Field(
        default="JobAgent/1.0 (job-seeking agent; academic project)",
        alias="WEB_FETCH_USER_AGENT",
    )
    # 显式代理（可选）。例如 http://127.0.0.1:7897。留空则使用系统代理（trust_env）。
    web_fetch_proxy: str | None = Field(default=None, alias="WEB_FETCH_PROXY")

    # JS 渲染回退（处理 SPA 页面，如 join.qq.com）。新环境需先执行：
    #   python -m playwright install chromium
    web_fetch_js_render_enabled: bool = Field(default=True, alias="WEB_FETCH_JS_RENDER_ENABLED")
    web_fetch_js_render_min_content_length: int = Field(default=500, alias="WEB_FETCH_JS_RENDER_MIN_CONTENT_LENGTH")
    web_fetch_js_render_timeout_seconds: float = Field(default=25.0, alias="WEB_FETCH_JS_RENDER_TIMEOUT_SECONDS")
    web_fetch_js_render_headless: bool = Field(default=True, alias="WEB_FETCH_JS_RENDER_HEADLESS")

    # 联网搜索（Tavily REST API）。配置 WEB_SEARCH_API_KEY 后可用；未配置时工具返回友好提示。
    web_search_enabled: bool = Field(default=True, alias="WEB_SEARCH_ENABLED")
    web_search_api_key: str | None = Field(default=None, alias="WEB_SEARCH_API_KEY")
    web_search_base_url: str = Field(default="https://api.tavily.com", alias="WEB_SEARCH_BASE_URL")
    web_search_timeout_seconds: float = Field(default=30.0, alias="WEB_SEARCH_TIMEOUT_SECONDS")
    web_search_max_results: int = Field(default=5, alias="WEB_SEARCH_MAX_RESULTS")
    web_search_max_retries: int = Field(default=1, alias="WEB_SEARCH_MAX_RETRIES")
    # 显式代理（可选）。例如 http://127.0.0.1:7897。留空则使用系统代理（trust_env）。
    web_search_proxy: str | None = Field(default=None, alias="WEB_SEARCH_PROXY")

    # RAG / knowledge base retrieval. Embeddings are generated through
    # SiliconFlow's OpenAI-compatible embeddings endpoint.
    rag_enabled: bool = Field(default=True, alias="RAG_ENABLED")
    rag_chroma_dir: str = Field(default="./rag/chroma", alias="RAG_CHROMA_DIR")
    rag_default_collection: str = Field(default="creference", alias="RAG_DEFAULT_COLLECTION")
    rag_strategy: str = Field("hybrid", pattern="^(dense|sparse|hybrid)$", alias="RAG_STRATEGY")
    rag_candidates: int = Field(24, ge=1, le=200, alias="RAG_CANDIDATES")
    rag_dense_only_min: float = Field(0.5, ge=0, le=1, alias="RAG_DENSE_ONLY_MIN")
    rag_rrf_k: int = Field(60, ge=1, alias="RAG_RRF_K")
    rag_reranker: str = Field("off", pattern="^(off|local|remote)$", alias="RAG_RERANKER")
    rag_rerank_model: str = Field("BAAI/bge-reranker-v2-m3", alias="RAG_RERANK_MODEL")
    rag_rerank_timeout: float = Field(5, gt=0, alias="RAG_RERANK_TIMEOUT")
    rag_remote_rank_weight: float = Field(0.4, ge=0, le=1, alias="RAG_REMOTE_RANK_WEIGHT")
    rag_rerank_min: float = Field(0.0, ge=0, le=1, alias="RAG_RERANK_MIN")
    rag_top_k: int = Field(default=5, alias="RAG_TOP_K")
    rag_chunk_chars: int = Field(default=900, alias="RAG_CHUNK_CHARS")
    rag_chunk_overlap: int = Field(default=150, alias="RAG_CHUNK_OVERLAP")
    rag_min_score: float = Field(default=0.0, alias="RAG_MIN_SCORE")
    rag_http_timeout_seconds: float = Field(default=30.0, alias="RAG_HTTP_TIMEOUT_SECONDS")
    rag_http_max_retries: int = Field(default=2, alias="RAG_HTTP_MAX_RETRIES")
    siliconflow_api_key: str | None = Field(default=None, alias="SILICONFLOW_API_KEY")
    siliconflow_base_url: str = Field(default="https://api.siliconflow.cn/v1", alias="SILICONFLOW_BASE_URL")
    siliconflow_embedding_model: str = Field(
        default="BAAI/bge-m3",
        alias="SILICONFLOW_EMBEDDING_MODEL",
    )
    siliconflow_embedding_dimensions: int = Field(default=0, alias="SILICONFLOW_EMBEDDING_DIMENSIONS")
    github_token: str | None = Field(default=None, alias="GITHUB_TOKEN")
    gh_token: str | None = Field(default=None, alias="GH_TOKEN")

    # 自在招聘：配置 ZAI_API_KEY 后默认走 API；若需强制仅用本地 mock，设 ZIZAI_JOBS_ENABLED=false
    zizai_jobs_enabled: bool = Field(default=True, alias="ZIZAI_JOBS_ENABLED")
    zai_api_key: str | None = Field(default=None, alias="ZAI_API_KEY")
    zizai_api_base_url: str = Field(default="https://zizai.work/api/v3", alias="ZIZAI_API_BASE_URL")
    zizai_public_origin: str = Field(default="https://zizai.work", alias="ZIZAI_PUBLIC_ORIGIN")
    zizai_work_list_path: str = Field(default="/work/list", alias="ZIZAI_WORK_LIST_PATH")
    zizai_work_apply_path: str = Field(default="/work/apply", alias="ZIZAI_WORK_APPLY_PATH")
    zizai_api_key_header: str = Field(default="zai-api-key", alias="ZIZAI_API_KEY_HEADER")
    zizai_recruit_type: int = Field(default=1, alias="ZIZAI_RECRUIT_TYPE")
    zizai_provider_slug: str = Field(default="zizaiwork", alias="ZIZAI_PROVIDER_SLUG")
    zizai_timeout_seconds: float = Field(default=6.0, alias="ZIZAI_TIMEOUT_SECONDS")
    zizai_search_deadline_seconds: float = Field(default=12.0, alias="ZIZAI_SEARCH_DEADLINE_SECONDS")
    zizai_search_max_requests: int = Field(default=10, alias="ZIZAI_SEARCH_MAX_REQUESTS")
    zizai_search_max_keyword_variants: int = Field(default=6, alias="ZIZAI_SEARCH_MAX_KEYWORD_VARIANTS")
    # 默认不读取系统 HTTP(S)_PROXY，避免本机代理导致 zizai.work API 连接失败；需要走代理时显式设 true。
    zizai_trust_env: bool = Field(default=False, alias="ZIZAI_TRUST_ENV")
    # 关键词无命中时：自动尝试缩短词、轮换社招/校招/实习、空关键词推荐列表，再回退 mock
    zizai_search_fallback_enabled: bool = Field(default=True, alias="ZIZAI_SEARCH_FALLBACK_ENABLED")
    zizai_search_cache_ttl_seconds: float = Field(default=300.0, alias="ZIZAI_SEARCH_CACHE_TTL_SECONDS")
    external_jobs_search_cache_ttl_seconds: float = Field(default=300.0, alias="EXTERNAL_JOBS_SEARCH_CACHE_TTL_SECONDS")
    # 是否允许 Agent 自主提交岗位申请（apply_zizai_job 工具）。
    # 默认关闭；若需启用，在 .env 中设置 ZIZAI_ALLOW_APPLY=true。
    zizai_allow_apply: bool = Field(default=False, alias="ZIZAI_ALLOW_APPLY")

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir).resolve()

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and self.llm_model)

    @property
    def zizai_configured(self) -> bool:
        return bool(self.zizai_jobs_enabled and self.zai_api_key)

    @property
    def zizai_missing(self) -> bool:
        return bool(self.zizai_jobs_enabled and not self.zai_api_key)

    @property
    def web_search_configured(self) -> bool:
        return bool(self.web_search_enabled and self.web_search_api_key)

    @property
    def rag_configured(self) -> bool:
        return bool(self.rag_enabled and (self.rag_strategy != "dense" or self.siliconflow_api_key))

    # ── secrets redaction ────────────────────────────────────────────────
    _SECRET_FIELD_NAMES: set[str] = {
        "llm_api_key",
        "zai_api_key",
        "web_search_api_key",
        "external_jobs_api_key",
        "siliconflow_api_key",
        "github_token",
        "gh_token",
        "database_url",
        "database_admin_url",
        "auth_jwt_secret",
    }

    def to_safe_dict(self) -> dict[str, object]:
        """Return a dict copy with API keys redacted (safe for logging)."""
        safe: dict[str, object] = {}
        for name in self.model_fields:
            value = getattr(self, name)
            if name in self._SECRET_FIELD_NAMES and value:
                safe[name] = _redact_key(str(value))
            else:
                safe[name] = value
        return safe

    def __repr__(self) -> str:
        return f"Settings({self.to_safe_dict()!r})"


def _redact_key(key: str) -> str:
    """Redact an API key string, keeping only a short prefix/suffix for tracing.

    Example output: first6...last
    """
    if len(key) <= 12:
        return key[:4] + "***"
    return key[:6] + "…" + key[-4:]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """配置单例：首次 import 时读取 .env 与系统环境变量；修改 .env 后须重启进程才会生效。"""
    return Settings()
