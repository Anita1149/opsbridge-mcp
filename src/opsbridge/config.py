"""Process configuration, read once from ``OPSBRIDGE_*`` environment variables."""

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

type LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    """Frozen process settings. Unknown env names fail startup instead of being ignored."""

    model_config = SettingsConfigDict(env_prefix="OPSBRIDGE_", frozen=True, extra="forbid")

    catalog_path: Path | None = Field(
        default=None,
        description="Operator-provided catalog JSON. None uses the bundled sample catalog.",
    )
    connect_timeout_seconds: float = Field(default=2.0, gt=0, le=30)
    read_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    max_response_bytes: int = Field(default=64 * 1024, ge=1024, le=1024 * 1024)
    max_payload_bytes: int = Field(default=32 * 1024, ge=256, le=1024 * 1024)
    allow_private_hosts: bool = Field(
        default=False,
        description="Permit loopback/private catalog hosts for local demos. Metadata is blocked.",
    )
    log_level: LogLevel = "INFO"
    http_host: str = "127.0.0.1"
    http_port: int = Field(default=8000, ge=1, le=65535)
    http_allowed_hosts: tuple[str, ...] = Field(
        default=(),
        description='Extra Host header values for /mcp, e.g. ["ops.example.com"]. JSON list.',
    )

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value
