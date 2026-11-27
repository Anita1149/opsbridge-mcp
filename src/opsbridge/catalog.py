"""Closed catalog of approved upstream services. Startup fails if any entry breaks the policy."""

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from importlib import resources
from pathlib import Path
from types import MappingProxyType
from typing import Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from opsbridge.security.allowlist import UrlPolicy, UrlPolicyError, parse_target
from opsbridge.security.identifiers import ServiceId, validate_identifier

MAX_CATALOG_BYTES = 256 * 1024
_HEALTH_PATH = re.compile(r"/[A-Za-z0-9._~/-]*")


class CatalogError(Exception):
    """The catalog file is missing, malformed, or violates the outbound URL policy."""


class UnknownServiceError(LookupError):
    """A well-formed id that is not in the catalog. The message does not repeat the id."""

    def __init__(self, service_id: str) -> None:
        super().__init__("unknown service id")
        self.service_id = service_id


class ServiceEntry(BaseModel):
    """One approved upstream. ``base_url`` is an origin; the path lives only in ``health_path``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: ServiceId
    base_url: str = Field(max_length=2048)
    health_path: str = Field(default="/healthz", max_length=256)
    summary: str = Field(min_length=1, max_length=280)

    @field_validator("base_url")
    @classmethod
    def _origin_only(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.path not in ("", "/") or parts.query or parts.fragment:
            raise ValueError(
                "base_url must be scheme://host[:port] with no path, query or fragment"
            )
        return value.rstrip("/")

    @field_validator("health_path")
    @classmethod
    def _safe_path(cls, value: str) -> str:
        segments = value.split("/")[1:]
        if (
            not _HEALTH_PATH.fullmatch(value)
            or "//" in value
            or any(s in {".", ".."} for s in segments)
        ):
            raise ValueError("health_path must be an absolute path without '.', '..' or '//'")
        return value

    @property
    def health_url(self) -> str:
        return f"{self.base_url}{self.health_path}"

    @property
    def host(self) -> str:
        return parse_target(self.base_url).host


class CatalogDocument(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    services: tuple[ServiceEntry, ...] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        counts = Counter(s.id for s in self.services)
        duplicates = sorted(service_id for service_id, n in counts.items() if n > 1)
        if duplicates:
            raise ValueError(f"duplicate service ids: {', '.join(duplicates)}")
        return self


class ServiceCatalog:
    """Immutable id-to-service map. Construction is the fail-closed point for bad catalog URLs."""

    __slots__ = ("_entries", "_policy")

    def __init__(self, entries: Iterable[ServiceEntry], *, allow_private_hosts: bool = False):
        entries = tuple(entries)
        # Collect every host first: check_url rejects a host that is not in the finished set.
        hosts: set[str] = set()
        for entry in entries:
            try:
                hosts.add(parse_target(entry.base_url).host)
            except UrlPolicyError as exc:
                raise CatalogError(f"service {entry.id!r}: {exc}") from exc

        policy = UrlPolicy(allowed_hosts=frozenset(hosts), allow_private=allow_private_hosts)
        for entry in entries:
            try:
                policy.check_url(entry.health_url)
            except UrlPolicyError as exc:
                raise CatalogError(f"service {entry.id!r}: {exc}") from exc

        self._entries = MappingProxyType({e.id: e for e in entries})
        self._policy = policy

    @classmethod
    def from_json(cls, raw: str | bytes, *, allow_private_hosts: bool = False) -> Self:
        if len(raw) > MAX_CATALOG_BYTES:
            raise CatalogError(f"catalog exceeds {MAX_CATALOG_BYTES} bytes")
        try:
            document = CatalogDocument.model_validate_json(raw)
        except ValidationError as exc:
            raise CatalogError(f"invalid catalog:\n{exc}") from exc
        return cls(document.services, allow_private_hosts=allow_private_hosts)

    @classmethod
    def load(cls, path: Path | None = None, *, allow_private_hosts: bool = False) -> Self:
        """Load an operator-provided file, or the bundled sample catalog when ``path`` is None."""
        try:
            if path is None:
                raw = resources.files("opsbridge").joinpath("data/catalog.json").read_bytes()
            else:
                raw = path.read_bytes()
        except OSError as exc:
            raise CatalogError(f"cannot read catalog: {exc.strerror or exc}") from exc
        return cls.from_json(raw, allow_private_hosts=allow_private_hosts)

    def get(self, service_id: object) -> ServiceEntry:
        """Validate the id before the dict lookup, so a bad id is never used as a key."""
        key = validate_identifier(service_id, "service_id")
        try:
            return self._entries[key]
        except KeyError:
            raise UnknownServiceError(key) from None

    @property
    def policy(self) -> UrlPolicy:
        return self._policy

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._entries))

    def __contains__(self, service_id: object) -> bool:
        return service_id in self._entries

    def __iter__(self) -> Iterator[ServiceEntry]:
        return iter(self._entries[k] for k in self.ids)

    def __len__(self) -> int:
        return len(self._entries)
