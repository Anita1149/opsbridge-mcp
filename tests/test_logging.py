import io
import json

from opsbridge.logging import configure_logging, get_logger


def _emit(**extra: object) -> dict[str, object]:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    get_logger("test").info("health check done", extra=extra)
    return json.loads(stream.getvalue())


def test_emits_one_json_object_with_allowed_fields() -> None:
    entry = _emit(service_id="payments", host="payments.ops.example", status="up", latency_ms=12)
    assert entry["msg"] == "health check done"
    assert entry["logger"] == "opsbridge.test"
    assert entry["service_id"] == "payments"
    assert entry["latency_ms"] == 12


def test_drops_fields_outside_the_allowlist() -> None:
    entry = _emit(
        service_id="payments",
        authorization="Bearer secret",
        headers={"cookie": "s=1"},
        body='{"card": "4111"}',
    )
    serialized = json.dumps(entry)
    assert "secret" not in serialized
    assert "4111" not in serialized
    assert "s=1" not in serialized


def test_exceptions_log_type_only() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    try:
        raise RuntimeError("token=abc123")
    except RuntimeError:
        get_logger("test").exception("upstream failed")
    entry = json.loads(stream.getvalue())
    assert entry["error"] == "RuntimeError"
    assert "abc123" not in stream.getvalue()


def test_log_injection_is_flattened() -> None:
    entry = _emit(service_id='payments\n{"level":"ERROR"}')
    assert "\n" not in str(entry["service_id"])
