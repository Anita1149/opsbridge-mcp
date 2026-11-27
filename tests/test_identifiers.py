import pytest
from pydantic import BaseModel, ValidationError

from opsbridge.security.identifiers import (
    InvalidIdentifierError,
    SchemaId,
    ServiceId,
    validate_identifier,
)


@pytest.mark.parametrize("value", ["payments", "a", "incident-note", "svc-2", "a" + "b" * 63])
def test_accepts_valid_ids(value: str) -> None:
    assert validate_identifier(value) == value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "../payments",
        "..",
        "payments/../../etc/passwd",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "\\\\server\\share",
        "payments%2f..",
        "payments\n",
        "payments ",
        "Payments",
        "1payments",
        "-payments",
        "incident_note",
        "payments.json",
        "pay\x00ments",
        "a" + "b" * 64,
        "\uff50ayments",
    ],
)
def test_rejects_invalid_ids(value: str) -> None:
    with pytest.raises(InvalidIdentifierError):
        validate_identifier(value)


@pytest.mark.parametrize("value", [None, 1, ["payments"], b"payments"])
def test_rejects_non_strings(value: object) -> None:
    with pytest.raises(InvalidIdentifierError, match="must be a string"):
        validate_identifier(value)


def test_error_message_does_not_echo_input() -> None:
    with pytest.raises(InvalidIdentifierError) as excinfo:
        validate_identifier("../../secret", "service_id")
    assert "secret" not in str(excinfo.value)
    assert str(excinfo.value).startswith("service_id")


class _Request(BaseModel):
    service_id: ServiceId
    schema_id: SchemaId


def test_annotated_types_validate_in_models() -> None:
    assert _Request(service_id="payments", schema_id="incident-note").service_id == "payments"
    with pytest.raises(ValidationError) as excinfo:
        _Request(service_id="../x", schema_id="ok")
    assert excinfo.value.errors()[0]["loc"] == ("service_id",)
