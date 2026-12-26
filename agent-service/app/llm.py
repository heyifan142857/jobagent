import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlparse, urlunparse

from langchain_core.messages import HumanMessage, SystemMessage

from .config import get_settings
from .quota import reserve_llm_call


def _redact_url_credentials(url: str | None) -> str:
    """Redact user:password from a URL for safe logging."""
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        if parsed.username or parsed.password:
            # Replace credentials with "***"
            redacted = parsed._replace(
                netloc=f"***:***@{parsed.hostname}" + (f":{parsed.port}" if parsed.port else "")
            )
            return urlunparse(redacted)
    except Exception:
        pass
    return url

try:
    import openai
    from langchain_openai import ChatOpenAI
except Exception:  # pragma: no cover
    openai = None
    ChatOpenAI = None

logger = logging.getLogger(__name__)


def _extract_usage_tokens(response, *, fallback_input: str = "", fallback_output_chars: int = 0) -> tuple[int, int]:
    usage = getattr(response, "usage_metadata", None) if response is not None else None
    if isinstance(usage, dict) and (usage.get("input_tokens") is not None or usage.get("output_tokens") is not None):
        return int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    meta = getattr(response, "response_metadata", None) if response is not None else None
    token_usage = (meta or {}).get("token_usage") if isinstance(meta, dict) else None
    if isinstance(token_usage, dict) and token_usage.get("prompt_tokens") is not None:
        return int(token_usage.get("prompt_tokens") or 0), int(token_usage.get("completion_tokens") or 0)
    est_in = max(1, len(fallback_input or "") // 4) if fallback_input else 0
    est_out = max(1, int(fallback_output_chars) // 4) if fallback_output_chars else 0
    return est_in, est_out


@dataclass(frozen=True)
class LlmRenderResult:
    text: str
    warnings: list[str]


def render_result(engine, system_message: str, human_message: str, fallback: Callable[[], str]) -> LlmRenderResult:
    """Module-level convenience: works on any object with render() and warnings()."""
    text = engine.render(system_message, human_message, fallback)
    return LlmRenderResult(text=text, warnings=engine.warnings())


class NarrativeEngine:
    # Consecutive transient failures before we give up for this engine instance.
    _MAX_CONSECUTIVE_FAILURES = 3

    def __init__(self, timeout_override: float | None = None, retries_override: int | None = None) -> None:
        self.settings = get_settings()
        self._warnings: list[str] = []
        self.mode = "heuristic"
        self._llm = None
        self._consecutive_failures = 0
        if not self.settings.llm_configured:
            self._append_warning("未检测到 LLM 配置，当前使用启发式模式；如需真实模型推理，请设置 LLM_BASE_URL、LLM_API_KEY、LLM_MODEL。")
            logger.info("llm.mode heuristic reason=missing_config")
            return
        if ChatOpenAI is None:
            self._append_warning("LLM 客户端未正确安装，当前使用启发式模式。")
            logger.warning("llm.mode heuristic reason=client_unavailable")
            return
        try:
            timeout = timeout_override if timeout_override is not None else self.settings.llm_timeout_seconds
            retries = retries_override if retries_override is not None else self.settings.llm_max_retries
            llm_kwargs = {
                "model": self.settings.llm_model,
                "api_key": self.settings.llm_api_key,
                "base_url": self.settings.llm_base_url,
                "timeout": timeout,
                "max_retries": retries,
                "temperature": 0.3,
            }
            if urlparse(self.settings.llm_base_url).hostname == "api.deepseek.com":
                # DeepSeek defaults to thinking even when reasoning_effort is omitted.
                thinking = "enabled" if self.settings.llm_enable_reasoning else "disabled"
                llm_kwargs["extra_body"] = {"thinking": {"type": thinking}}
            elif self.settings.llm_enable_reasoning:
                llm_kwargs["reasoning_effort"] = "medium"
            self._llm = ChatOpenAI(
                **llm_kwargs,
            )
            self.mode = "llm"
            logger.info(
                "llm.mode llm model=%s baseUrl=%s timeoutSeconds=%s maxRetries=%s reasoningEnabled=%s",
                self.settings.llm_model,
                _redact_url_credentials(self.settings.llm_base_url),
                timeout,
                retries,
                self.settings.llm_enable_reasoning,
            )
        except Exception as exception:
            self._append_warning("LLM 客户端初始化失败，当前使用启发式模式。")
            logger.exception("llm.init.error message=%s", exception)

    def _append_warning(self, message: str) -> None:
        if message not in self._warnings:
            self._warnings.append(message)

    def warnings(self) -> list[str]:
        return list(self._warnings)

    def warning(self) -> str | None:
        return self._warnings[0] if self._warnings else None

    def _serialize_content(self, content: object) -> str:
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item.strip())
                elif isinstance(item, dict) and "text" in item:
                    parts.append(str(item["text"]).strip())
            return "\n".join(part for part in parts if part)
        return str(content).strip()

    def _serialize_stream_content(self, content: object) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and "text" in item:
                    parts.append(str(item["text"]))
            return "".join(parts)
        return str(content)

    @staticmethod
    def chunk_text(text: str, max_chars: int = 48) -> Iterator[str]:
        source = str(text or "")
        if not source:
            return

        parts = re.findall(r".+?(?:\n\n|[。！？!?]\s*|\n|$)", source, flags=re.DOTALL)
        buffer = ""
        for part in parts:
            if not part:
                continue
            if buffer and len(buffer) + len(part) > max_chars:
                yield buffer
                buffer = ""
            if len(part) <= max_chars:
                buffer += part
                continue
            if buffer:
                yield buffer
                buffer = ""
            for index in range(0, len(part), max_chars):
                yield part[index:index + max_chars]
        if buffer:
            yield buffer

    # ── error classification ────────────────────────────────────────────
    @staticmethod
    def _is_permanent_llm_error(exception: Exception) -> bool:
        """Authentication / bad-credentials errors won't heal → degrade now."""
        if openai is not None and isinstance(exception, openai.AuthenticationError):
            return True
        return False

    def _handle_llm_error(self, exception: Exception) -> str:
        """Decide whether to degrade to heuristic based on error type and history.

        Returns a user-facing warning message.
        """
        message: str
        if isinstance(exception, TimeoutError) or (openai is not None and isinstance(exception, openai.APITimeoutError)):
            message = f"LLM API 调用超时（{self.settings.llm_timeout_seconds:g} 秒），已自动回退到本地生成结果。"
        elif openai is not None and isinstance(exception, openai.AuthenticationError):
            message = "LLM API 鉴权失败，已自动回退到本地生成结果，请检查 LLM_API_KEY、LLM_MODEL 和服务地址。"
        elif openai is not None and isinstance(exception, openai.RateLimitError):
            message = "LLM API 调用过于频繁，已自动回退到本地生成结果，请稍后重试。"
        elif openai is not None and isinstance(exception, (openai.APIConnectionError, openai.APIError)):
            message = "LLM 服务暂时不可用，已自动回退到本地生成结果。"
        else:
            message = "LLM 调用失败，已自动回退到本地生成结果。"

        if self._is_permanent_llm_error(exception):
            self.mode = "heuristic"
            self._llm = None
            logger.warning("llm.degrade.permanent reason=%s consecutiveFailures=%s",
                           type(exception).__name__, self._consecutive_failures + 1)
        else:
            self._consecutive_failures += 1
            if self._consecutive_failures >= self._MAX_CONSECUTIVE_FAILURES:
                self.mode = "heuristic"
                self._llm = None
                logger.warning("llm.degrade.consecutive failures=%s/%s",
                               self._consecutive_failures, self._MAX_CONSECUTIVE_FAILURES)
            else:
                logger.warning("llm.error.transient failures=%s/%s error=%s",
                               self._consecutive_failures, self._MAX_CONSECUTIVE_FAILURES,
                               type(exception).__name__)
        return message

    # ── public API ──────────────────────────────────────────────────────
    def render(self, system_message: str, human_message: str, fallback: Callable[[], str]) -> str:
        if self.mode == "heuristic" or self._llm is None:
            logger.debug("llm.render.fallback mode=heuristic humanChars=%s", len(human_message))
            return fallback()
        messages = [
            SystemMessage(content=system_message),
            HumanMessage(content=human_message),
        ]
        reservation = reserve_llm_call()
        try:
            logger.debug("llm.render.start systemChars=%s humanChars=%s", len(system_message), len(human_message))
            try:
                response = self._llm.invoke(messages)
            except BaseException:
                if reservation:
                    reservation.finish()
                raise
            content = self._serialize_content(response.content)
            if reservation:
                reservation.finish(_extract_usage_tokens(
                    response, fallback_input=system_message + human_message, fallback_output_chars=len(content)
                ))
            if self._consecutive_failures > 0:
                prev = self._consecutive_failures
                self._consecutive_failures = 0
                logger.info("llm.render.recovered consecutiveFailures=%s", prev)
            if content:
                logger.info("llm.render.end contentChars=%s", len(content))
                return content
            logger.warning("llm.render.empty_response fallback=true")
            return fallback()
        except Exception as exception:
            warning = self._handle_llm_error(exception)
            self._append_warning(warning)
            logger.exception("llm.render.error fallback=true message=%s", exception)
            return fallback()

    def render_result(self, system_message: str, human_message: str, fallback: Callable[[], str]) -> LlmRenderResult:
        return render_result(self, system_message, human_message, fallback)

    def render_and_warnings(self, system_message: str, human_message: str, fallback: Callable[[], str]) -> tuple[str, list[str]]:
        rr = self.render_result(system_message, human_message, fallback)
        return rr.text, rr.warnings

    def render_stream(self, system_message: str, human_message: str, fallback: Callable[[], str]) -> Iterator[str]:
        if self.mode == "heuristic" or self._llm is None:
            logger.debug("llm.render_stream.fallback mode=heuristic humanChars=%s", len(human_message))
            yield from self.chunk_text(fallback())
            return

        messages = [
            SystemMessage(content=system_message),
            HumanMessage(content=human_message),
        ]
        reservation = reserve_llm_call()
        emitted_chars = 0
        final_chunk = None
        try:
            logger.debug("llm.render_stream.start systemChars=%s humanChars=%s", len(system_message), len(human_message))
            try:
                for chunk in self._llm.stream(messages):
                    final_chunk = chunk
                    content = self._serialize_stream_content(getattr(chunk, "content", ""))
                    if not content:
                        continue
                    emitted_chars += len(content)
                    yield content
            finally:
                if reservation:
                    usage = None
                    if final_chunk is not None:
                        usage = _extract_usage_tokens(
                            final_chunk, fallback_input=system_message + human_message,
                            fallback_output_chars=emitted_chars,
                        )
                    reservation.finish(usage)
            if self._consecutive_failures > 0:
                prev = self._consecutive_failures
                self._consecutive_failures = 0
                logger.info("llm.render_stream.recovered consecutiveFailures=%s", prev)
            if emitted_chars:
                logger.info("llm.render_stream.end contentChars=%s", emitted_chars)
                return
            logger.warning("llm.render_stream.empty_response fallback=true")
            yield from self.chunk_text(fallback())
        except Exception as exception:
            warning = self._handle_llm_error(exception)
            self._append_warning(warning)
            logger.exception("llm.render_stream.error fallback=%s message=%s", emitted_chars == 0, exception)
            if emitted_chars == 0:
                yield from self.chunk_text(fallback())
