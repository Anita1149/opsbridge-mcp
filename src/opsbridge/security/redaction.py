"""Size caps and secret stripping for anything that leaves the process (tool output, logs)."""

import re
from collections.abc import Mapping

SENSITIVE_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "cookie", "set-cookie", "x-api-key"}
)
REDACTED = "[redacted]"
TRUNCATION_MARKER = "...[truncated]"
MAX_LOG_VALUE_CHARS = 512

_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def redact_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Blank credential headers before anything else might log or return them."""
    return {
        name: REDACTED if name.lower() in SENSITIVE_HEADERS else value
        for name, value in headers.items()
    }


def cap_bytes(data: bytes, limit: int) -> tuple[bytes, bool]:
    """Return at most ``limit`` bytes and whether anything was cut."""
    if limit < 0:
        raise ValueError("limit must be non-negative")
    return data[:limit], len(data) > limit


def truncate_text(text: str, limit: int) -> str:
    """Cut to ``limit`` characters, keeping the truncation marker inside that budget."""
    if len(text) <= limit:
        return text
    keep = max(limit - len(TRUNCATION_MARKER), 0)
    return text[:keep] + TRUNCATION_MARKER


def sanitize_log_value(value: object) -> str | int | float | bool | None:
    """Scalars pass through; everything else becomes a short single-line string."""
    if value is None or isinstance(value, bool | int | float):
        return value
    # Newlines would let one field forge a second JSON log line.
    text = _CONTROL_CHARS.sub("", str(value)).replace("\n", " ")
    return truncate_text(text, MAX_LOG_VALUE_CHARS)
