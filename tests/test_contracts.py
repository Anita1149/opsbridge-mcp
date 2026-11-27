import pytest
from mcp.server.mcpserver.exceptions import ToolError

from opsbridge.tools.contracts import CONTRACTS, MAX_REPORTED_ERRORS, validate_payload

MAX = 32 * 1024

INCIDENT = {
    "service_id": "payments",
    "severity": "sev2",
    "title": "Elevated card declines",
    "body": "Decline rate at 4% since 14:05 UTC; issuer timeouts suspected.",
    "occurred_at": "2026-11-27T14:05:00Z",
    "tags": ["issuer", "declines"],
}

DEPLOYMENT = {
    "service_id": "inventory",
    "version": "2.14.0-rc.1",
    "environment": "staging",
    "change_ticket": "CHG-4821",
    "requested_by": "anita.r",
    "rollback_plan": "Redeploy 2.13.4 via the standard pipeline.",
}


def _fields(report) -> dict[str, str]:
    return {e.field: e.reason for e in report.errors}


def test_registry_ids_are_kebab_case() -> None:
    assert set(CONTRACTS) == {"incident-note", "deployment-request"}


@pytest.mark.parametrize(
    ("schema_id", "payload"), [("incident-note", INCIDENT), ("deployment-request", DEPLOYMENT)]
)
def test_valid_payloads(schema_id: str, payload: dict) -> None:
    report = validate_payload(schema_id, payload, max_bytes=MAX)
    assert report.valid
    assert report.errors == ()


def test_extra_fields_are_rejected() -> None:
    report = validate_payload("incident-note", INCIDENT | {"assignee": "bob"}, max_bytes=MAX)
    assert not report.valid
    assert _fields(report) == {"assignee": "Extra inputs are not permitted"}


def test_errors_are_field_reason_pairs_with_paths() -> None:
    payload = INCIDENT | {"severity": "critical", "tags": ["ok", "Bad Tag"]}
    payload.pop("title")
    fields = _fields(validate_payload("incident-note", payload, max_bytes=MAX))
    assert set(fields) == {"severity", "title", "tags.1"}
    assert fields["title"] == "Field required"


def test_errors_never_echo_input_values() -> None:
    sentinel = "sk_live_should_not_echo"
    report = validate_payload(
        "deployment-request", DEPLOYMENT | {"version": sentinel}, max_bytes=MAX
    )
    assert not report.valid
    assert sentinel not in report.model_dump_json()


def test_naive_datetimes_are_rejected() -> None:
    report = validate_payload(
        "incident-note", INCIDENT | {"occurred_at": "2026-11-27T14:05:00"}, max_bytes=MAX
    )
    assert "occurred_at" in _fields(report)


def test_json_mode_is_strict_about_types() -> None:
    report = validate_payload("incident-note", INCIDENT | {"title": 12345}, max_bytes=MAX)
    assert _fields(report)["title"] == "Input should be a valid string"


def test_nested_service_id_uses_identifier_rule() -> None:
    report = validate_payload(
        "deployment-request", DEPLOYMENT | {"service_id": "../inventory"}, max_bytes=MAX
    )
    assert "service_id must match" in _fields(report)["service_id"]


def test_oversize_payload_is_rejected_before_validation() -> None:
    report = validate_payload("incident-note", INCIDENT | {"body": "x" * MAX}, max_bytes=MAX)
    assert _fields(report) == {"$": f"payload exceeds {MAX} bytes"}


@pytest.mark.parametrize("payload", [["a"], "text", 42, None])
def test_payload_must_be_an_object(payload: object) -> None:
    report = validate_payload("incident-note", payload, max_bytes=MAX)
    assert _fields(report) == {"$": "payload must be a JSON object"}


def test_error_list_is_capped() -> None:
    payload = {f"extra{i}": i for i in range(50)}
    report = validate_payload("incident-note", payload, max_bytes=MAX)
    assert len(report.errors) == MAX_REPORTED_ERRORS
    assert report.truncated


def test_unknown_schema_is_tool_error() -> None:
    with pytest.raises(ToolError, match="Known ids: deployment-request, incident-note"):
        validate_payload("change-freeze", {}, max_bytes=MAX)


@pytest.mark.parametrize(
    "schema_id",
    [
        {"type": "object", "properties": {"x": {"pattern": "^(a+)+$"}}},
        '{"$ref": "http://evil.example/schema.json"}',
        "../contracts/incident-note",
        "incident_note",
        None,
    ],
)
def test_caller_supplied_schemas_are_rejected(schema_id: object) -> None:
    with pytest.raises(ToolError, match="Caller-supplied schemas are not accepted"):
        validate_payload(schema_id, INCIDENT, max_bytes=MAX)
