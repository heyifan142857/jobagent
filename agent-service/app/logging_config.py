from __future__ import annotations

import logging
import re
import sys
from contextvars import ContextVar
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from .config import get_settings




_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(postgres(?:ql)?(?:\+\w+)?://[^:/@\s]+:)[^@\s]+(@)"), r"\1***\2"),
    (re.compile(r"eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}"), "[REDACTED_JWT]"),
    (re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer\s+)?)[^\s,;]+"), r"\1[REDACTED]"),
    (re.compile(r'(?i)("(?:password|password_hash|oldPassword|newPassword)"\s*:\s*")[^"]*(")'), r"\1***\2"),
    (re.compile(r"(?i)(password\s*=\s*)[^\s&]+"), r"\1***"),
    (re.compile(r"(?<![\d])(1[3-9]\d)\d{4}(\d{4})(?![\d])"), r"\1****\2"),
    (re.compile(r"(?<![\w])([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![\w])"), r"\1***\2"),
    (re.compile(r"(?<![\d])(\d{6})\d{8}(\d{3}[\dXx])(?![\d])"), r"\1********\2"),
)


def redact_sensitive(text: str) -> str:
    out = str(text or "")
    for pattern, repl in _REDACT_PATTERNS:
        out = pattern.sub(repl, out)
    return out


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_sensitive(super().format(record))


def public_error_message(exception: Exception) -> str:
    module = type(exception).__module__ or ""
    name = type(exception).__name__
    if module.startswith("sqlalchemy") or module.startswith("psycopg") or name in {
        "ProgrammingError", "IntegrityError", "OperationalError", "DataError", "InternalError",
    }:
        return "服务暂时不可用，请稍后重试"
    message = redact_sensitive(str(exception or "请求处理失败")).strip()
    if not message or "select " in message.lower() and " from " in message.lower():
        return "请求处理失败，请稍后重试"
    return message[:300]


request_id_var: ContextVar[str] = ContextVar("request_id", default="no-request")
_configured = False


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get()
        return True


def setup_logging() -> Path:
    global _configured
    settings = get_settings()
    log_dir = Path(settings.log_dir).resolve()
    log_dir.mkdir(parents=True, exist_ok=True)

    if _configured:
        return log_dir

    level = getattr(logging, settings.log_level.upper(), logging.DEBUG)
    formatter = RedactingFormatter(
        "%(asctime)s %(levelname)-5s [%(process)d] [%(threadName)s] "
        "[%(request_id)s] %(name)s - %(message)s"
    )
    request_filter = RequestIdFilter()

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(request_filter)

    file_handler = TimedRotatingFileHandler(
        log_dir / "agent-service.log",
        when="midnight",
        backupCount=settings.log_backup_count,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.addFilter(request_filter)

    error_handler = TimedRotatingFileHandler(
        log_dir / "agent-service-error.log",
        when="midnight",
        backupCount=max(settings.log_backup_count, 30),
        encoding="utf-8",
    )
    error_handler.setLevel(logging.ERROR)
    error_handler.setFormatter(formatter)
    error_handler.addFilter(request_filter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(level)
    root_logger.addHandler(console_handler)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(error_handler)

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(logger_name)
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(level)

    logging.captureWarnings(True)
    _configured = True
    logging.getLogger(__name__).info("logging.configured logDir=%s level=%s", log_dir, settings.log_level.upper())
    return log_dir
