"""Runbook resources: ``runbook://catalog`` (index) and ``runbook://{service_id}`` (markdown).

Bundled files are read once at startup into a dict; requests only ever do a dict lookup.
"""

from collections.abc import Mapping
from importlib import resources
from types import MappingProxyType
from typing import Self

from mcp.server.mcpserver.exceptions import ResourceNotFoundError

from opsbridge.catalog import ServiceCatalog
from opsbridge.security.identifiers import InvalidIdentifierError, validate_identifier

RUNBOOK_MIME_TYPE = "text/markdown"
CATALOG_URI = "runbook://catalog"
TEMPLATE_URI = "runbook://{service_id}"
MAX_RUNBOOK_BYTES = 64 * 1024
_RESERVED_IDS = frozenset({"catalog"})


class RunbookError(Exception):
    """Bundled runbooks are malformed or collide with a reserved URI."""


class RunbookLibrary:
    """Runbook text keyed by service id. A request never builds a filesystem path."""

    __slots__ = ("_catalog", "_runbooks")

    def __init__(self, runbooks: Mapping[str, str], catalog: ServiceCatalog) -> None:
        reserved = sorted(_RESERVED_IDS.intersection(catalog.ids))
        if reserved:
            raise RunbookError(f"service ids collide with reserved runbook URIs: {reserved}")
        for runbook_id, text in runbooks.items():
            try:
                validate_identifier(runbook_id, "runbook id")
            except InvalidIdentifierError as exc:
                raise RunbookError(str(exc)) from exc
            if len(text.encode()) > MAX_RUNBOOK_BYTES:
                raise RunbookError(f"runbook {runbook_id!r} exceeds {MAX_RUNBOOK_BYTES} bytes")
        self._catalog = catalog
        self._runbooks = MappingProxyType({k: v for k, v in runbooks.items() if k in catalog})

    @classmethod
    def load_bundled(cls, catalog: ServiceCatalog) -> Self:
        """Read package data once. This works from an installed wheel, not only a checkout."""
        root = resources.files("opsbridge").joinpath("data/runbooks")
        runbooks = {
            item.name.removesuffix(".md"): item.read_text(encoding="utf-8")
            for item in root.iterdir()
            if item.is_file() and item.name.endswith(".md")
        }
        return cls(runbooks, catalog)

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(sorted(self._runbooks))

    def read(self, service_id: object) -> str:
        key = validate_identifier(service_id, "service_id")
        try:
            return self._runbooks[key]
        except KeyError:
            raise LookupError("no runbook for this service id") from None

    def index(self) -> str:
        lines = ["# Runbook catalog", "", "Read one with `runbook://{service_id}`.", ""]
        for entry in self._catalog:
            where = f"`runbook://{entry.id}`" if entry.id in self._runbooks else "no runbook"
            lines.append(f"- **{entry.id}**: {entry.summary} ({where})")
        return "\n".join(lines) + "\n"


def read_runbook(library: RunbookLibrary, service_id: str) -> str:
    """Resource body for ``runbook://{service_id}``. The error never echoes the input."""
    try:
        return library.read(service_id)
    except (InvalidIdentifierError, LookupError):
        known = ", ".join(library.ids) or "none"
        raise ResourceNotFoundError(f"Unknown runbook. Known service ids: {known}.") from None


def read_runbook_catalog(library: RunbookLibrary) -> str:
    """Resource body for the static ``runbook://catalog`` index."""
    return library.index()
