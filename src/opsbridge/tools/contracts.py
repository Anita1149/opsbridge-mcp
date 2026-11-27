"""validate_payload: check a JSON object against a registered contract. Schemas are never
caller-supplied, so there is no JSON Schema evaluation (and no ReDoS or $ref surface)."""

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from opsbridge.security.identifiers import InvalidIdentifierError, ServiceId, validate_identifier

MAX_REPORTED_ERRORS = 20

type Tag = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")]


class _Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class IncidentNote(_Contract):
    """An operator note attached to an ongoing incident."""

    service_id: ServiceId
    severity: Literal["sev1", "sev2", "sev3", "sev4"]
    title: str = Field(min_length=3, max_length=120)
    body: str = Field(min_length=1, max_length=4000)
    occurred_at: AwareDatetime
    tags: tuple[Tag, ...] = Field(default=(), max_length=10)


class DeploymentRequest(_Contract):
    """A request to deploy a released version to an environment."""

    service_id: ServiceId
    version: str = Field(pattern=r"^\d{1,4}\.\d{1,4}\.\d{1,6}(?:-[0-9A-Za-z.-]{1,32})?$")
    environment: Literal["staging", "production"]
    change_ticket: str = Field(pattern=r"^[A-Z]{2,10}-\d{1,8}$")
    requested_by: str = Field(pattern=r"^[a-z][a-z0-9._-]{1,63}$")
    rollback_plan: str = Field(min_length=10, max_length=2000)


CONTRACTS: Mapping[str, type[_Contract]] = MappingProxyType(
    {
        "incident-note": IncidentNote,
        "deployment-request": DeploymentRequest,
    }
)


class FieldError(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: str
    reason: str


class ValidationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_id: str
    valid: bool
    errors: tuple[FieldError, ...] = ()
    truncated: bool = Field(default=False, description="True if more errors existed.")


def validate_payload(schema_id: object, payload: object, *, max_bytes: int) -> ValidationReport:
    """Unknown or malformed schema ids raise ToolError; payload problems are a report."""
    try:
        key = validate_identifier(schema_id, "schema_id")
    except InvalidIdentifierError as exc:
        raise ToolError(f"{exc}. Caller-supplied schemas are not accepted.") from None
    contract = CONTRACTS.get(key)
    if contract is None:
        raise ToolError(f"Unknown schema_id. Known ids: {', '.join(sorted(CONTRACTS))}.")

    if not isinstance(payload, dict):
        return _invalid(key, FieldError(field="$", reason="payload must be a JSON object"))
    try:
        # One serialization does both jobs: the size cap, and validation of those exact bytes.
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    except (TypeError, ValueError, RecursionError):
        return _invalid(key, FieldError(field="$", reason="payload is not serializable JSON"))
    if len(raw) > max_bytes:
        return _invalid(key, FieldError(field="$", reason=f"payload exceeds {max_bytes} bytes"))

    try:
        contract.model_validate_json(raw)
    except ValidationError as exc:
        return _report(key, exc)
    return ValidationReport(schema_id=key, valid=True)


def _report(schema_id: str, exc: ValidationError) -> ValidationReport:
    # include_input would copy the rejected value (a token, a ticket) into the tool result.
    details = exc.errors(include_url=False, include_input=False, include_context=False)
    errors = tuple(
        FieldError(field=".".join(str(p) for p in d["loc"]) or "$", reason=d["msg"])
        for d in details[:MAX_REPORTED_ERRORS]
    )
    return ValidationReport(
        schema_id=schema_id,
        valid=False,
        errors=errors,
        truncated=len(details) > MAX_REPORTED_ERRORS,
    )


def _invalid(schema_id: str, error: FieldError) -> ValidationReport:
    return ValidationReport(schema_id=schema_id, valid=False, errors=(error,))
