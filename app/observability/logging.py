from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from app.config import Settings

_LOGGER_NAME = "task_manager"
_HANDLER_MARKER = "_task_manager_diagnostics_handler"
_MAX_FIELD_CHARS = 1000


class JsonFormatter(logging.Formatter):
    def __init__(self, *, component: str) -> None:
        super().__init__()
        self.component = component

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "level": record.levelname,
            "component": self.component,
            "logger": record.name,
            "message": record.getMessage(),
        }
        diagnostics = getattr(record, "diagnostics", None)
        if isinstance(diagnostics, dict):
            payload.update(_json_safe_dict(diagnostics))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        if len(value) <= _MAX_FIELD_CHARS:
            return value
        return value[:_MAX_FIELD_CHARS] + "... [truncated]"
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return _json_safe_dict(value)
    return _json_safe(str(value))


def _json_safe_dict(fields: dict[str, Any]) -> dict[str, Any]:
    return {str(key): _json_safe(value) for key, value in fields.items()}


def _coerce_level(level: str) -> int:
    normalized = level.upper()
    value = getattr(logging, normalized, None)
    if isinstance(value, int):
        return value
    return logging.INFO


def configure_logging(settings: Settings, *, component: str) -> logging.Logger:
    logger = logging.getLogger(_LOGGER_NAME)
    logger.setLevel(_coerce_level(settings.diagnostics_log_level))
    logger.propagate = False

    for handler in list(logger.handlers):
        if getattr(handler, _HANDLER_MARKER, False):
            logger.removeHandler(handler)
            handler.close()

    if not settings.diagnostics_enabled:
        null_handler = logging.NullHandler()
        setattr(null_handler, _HANDLER_MARKER, True)
        logger.addHandler(null_handler)
        return logger

    log_dir = Path(settings.diagnostics_log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"{component}.log"
    formatter = JsonFormatter(component=component)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=settings.diagnostics_log_max_bytes,
        backupCount=settings.diagnostics_log_backup_count,
        encoding="utf-8",
    )
    setattr(file_handler, _HANDLER_MARKER, True)
    file_handler.setFormatter(formatter)
    file_handler.setLevel(_coerce_level(settings.diagnostics_log_level))
    logger.addHandler(file_handler)

    return logger


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(f"{_LOGGER_NAME}.{name}")
    has_null_handler = any(
        isinstance(handler, logging.NullHandler)
        and getattr(handler, _HANDLER_MARKER, False)
        for handler in logger.handlers
    )
    if not has_null_handler:
        null_handler = logging.NullHandler()
        setattr(null_handler, _HANDLER_MARKER, True)
        logger.addHandler(null_handler)
    return logger


def log_event(
    logger: logging.Logger,
    event: str,
    *,
    level: str = "info",
    **fields: Any,
) -> None:
    log_method = getattr(logger, level.lower(), logger.info)
    log_method(event, extra={"diagnostics": {"event": event, **fields}})


def log_exception(logger: logging.Logger, event: str, **fields: Any) -> None:
    logger.exception(event, extra={"diagnostics": {"event": event, **fields}})


def bounded_text_tail(text: str | None, *, max_chars: int = 4000) -> str:
    if not text:
        return ""
    stripped = text.strip()
    if len(stripped) <= max_chars:
        return stripped
    return "... [truncated] " + stripped[-max_chars:]


def safe_argv(argv: list[str] | tuple[str, ...]) -> list[str]:
    return [str(part) for part in argv]
