"""JSON log lines on stderr. stdout belongs to the MCP stdio transport."""

import json
import logging
import sys
from datetime import UTC, datetime
from typing import TextIO

from opsbridge.security.redaction import sanitize_log_value

LOGGER_NAME = "opsbridge"

# Only these ``extra=`` fields are emitted; anything else passed to a log call is dropped.
LOG_FIELDS = ("event", "service_id", "host", "status", "latency_ms")


class JsonFormatter(logging.Formatter):
    """One JSON object per line. Exceptions contribute their type only, never ``str(exc)``."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": sanitize_log_value(record.getMessage()),
        }
        for field in LOG_FIELDS:
            value = record.__dict__.get(field)
            if value is not None:
                entry[field] = sanitize_log_value(value)
        if record.exc_info and record.exc_info[0] is not None:
            entry["error"] = record.exc_info[0].__name__
        return json.dumps(entry, ensure_ascii=False, separators=(",", ":"))


def configure_logging(
    level: str = "INFO", stream: TextIO | None = None, *, include_root: bool = False
) -> logging.Logger:
    """``include_root`` also routes third-party loggers (SDK, httpx, uvicorn) through JSON.

    The root handler must exist before MCPServer() is built, or the SDK's basicConfig call
    installs its own Rich handler.
    """
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger(LOGGER_NAME)
    logger.handlers[:] = [handler]
    logger.setLevel(level)
    logger.propagate = False
    if include_root:
        root = logging.getLogger()
        root.handlers[:] = [handler]
        root.setLevel(logging.WARNING)
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(f"{LOGGER_NAME}.{name}")
