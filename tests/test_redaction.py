import httpx
import pytest

from opsbridge.security.redaction import (
    REDACTED,
    TRUNCATION_MARKER,
    cap_bytes,
    redact_headers,
    sanitize_log_value,
    truncate_text,
)


def test_redacts_sensitive_headers_case_insensitively() -> None:
    headers = {
        "Authorization": "Bearer abc",
        "COOKIE": "session=1",
        "Set-Cookie": "session=2",
        "x-api-key": "k",
        "Proxy-Authorization": "Basic x",
        "Content-Type": "application/json",
    }
    redacted = redact_headers(headers)
    assert redacted["Content-Type"] == "application/json"
    assert {redacted[k] for k in headers if k != "Content-Type"} == {REDACTED}


def test_redacts_httpx_headers() -> None:
    redacted = redact_headers(httpx.Headers({"authorization": "Bearer abc", "x-request-id": "r1"}))
    assert redacted == {"authorization": REDACTED, "x-request-id": "r1"}


def test_cap_bytes() -> None:
    assert cap_bytes(b"abcdef", 4) == (b"abcd", True)
    assert cap_bytes(b"abc", 4) == (b"abc", False)
    with pytest.raises(ValueError, match="non-negative"):
        cap_bytes(b"abc", -1)


def test_truncate_text() -> None:
    assert truncate_text("short", 10) == "short"
    cut = truncate_text("x" * 100, 30)
    assert len(cut) == 30
    assert cut.endswith(TRUNCATION_MARKER)


def test_sanitize_log_value_strips_control_chars_and_newlines() -> None:
    assert sanitize_log_value("a\nb\x1b[31mc") == "a b[31mc"
    assert sanitize_log_value(42) == 42
    assert sanitize_log_value(None) is None
    assert len(str(sanitize_log_value("y" * 10_000))) == 512
