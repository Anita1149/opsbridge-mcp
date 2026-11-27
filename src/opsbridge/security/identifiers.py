"""Caller-supplied identifiers. They are only ever used as dict keys, never as paths."""

import re
from typing import Annotated

from pydantic import AfterValidator

# fullmatch, not match: with re.match, "$" also matches before a trailing "\n".
IDENTIFIER_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,63}")
IDENTIFIER_RULE = "^[a-z][a-z0-9-]{0,63}$"


class InvalidIdentifierError(ValueError):
    """Raised for ids that fail the pattern. The message never echoes the raw input."""


def validate_identifier(value: object, kind: str = "identifier") -> str:
    """Reject anything that is not a catalog key. The error text never includes ``value``."""
    if not isinstance(value, str):
        raise InvalidIdentifierError(f"{kind} must be a string")
    if IDENTIFIER_PATTERN.fullmatch(value) is None:
        raise InvalidIdentifierError(f"{kind} must match {IDENTIFIER_RULE}")
    return value


def _service_id(value: str) -> str:
    return validate_identifier(value, "service_id")


def _schema_id(value: str) -> str:
    return validate_identifier(value, "schema_id")


type ServiceId = Annotated[str, AfterValidator(_service_id)]
type SchemaId = Annotated[str, AfterValidator(_schema_id)]
