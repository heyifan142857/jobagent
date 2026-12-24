from __future__ import annotations

import logging
import sys
from contextvars import ContextVar
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from .config import get_settings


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
    formatter = logging.Formatter(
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
