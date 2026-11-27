"""MCP server assembly: two read-only tools and two runbook resources over one catalog."""

from typing import Annotated, Any

import httpx
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from opsbridge import __version__
from opsbridge.catalog import ServiceCatalog
from opsbridge.config import Settings
from opsbridge.resources import runbooks
from opsbridge.security.allowlist import Resolver
from opsbridge.tools import contracts, health

# open_world_hint=False: these tools only touch the catalog, so a client should not treat
# them as reaching arbitrary hosts.
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)


def build_instructions(catalog: ServiceCatalog) -> str:
    """Server instructions. The id lists are filled from the loaded catalog, not hardcoded."""
    return f"""\
OpsBridge gives read-only operational access to a closed catalog of approved services.

Rules:
- Refer to services only by catalog id. Known service ids: {", ".join(catalog.ids)}.
- Never invent, guess or pass hostnames, URLs, IP addresses or file paths. The server resolves
  every destination itself and rejects anything else.
- Contracts are referenced by schema id only: {", ".join(sorted(contracts.CONTRACTS))}.
  Do not send JSON Schema documents.

Suggested flow: read runbook://catalog, read runbook://{{service_id}} for the affected service,
call check_service_health, then validate any incident-note or deployment-request with
validate_payload before handing it to a human.
"""


def create_server(
    settings: Settings,
    *,
    catalog: ServiceCatalog | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
) -> MCPServer:
    """``transport`` and ``resolver`` exist for tests; production uses the real network."""
    catalog = catalog or ServiceCatalog.load(
        settings.catalog_path, allow_private_hosts=settings.allow_private_hosts
    )
    checker = health.HealthChecker(catalog, settings, transport=transport, resolver=resolver)
    library = runbooks.RunbookLibrary.load_bundled(catalog)
    known_ids = ", ".join(catalog.ids)

    mcp = MCPServer(
        name="opsbridge",
        title="OpsBridge",
        version=__version__,
        instructions=build_instructions(catalog),
        log_level=settings.log_level,
    )

    @mcp.tool(
        title="Check service health",
        description=(
            "GET a catalog service's health endpoint and return up/down/degraded, the HTTP "
            "status and latency. Response bodies are never returned."
        ),
        annotations=READ_ONLY,
    )
    async def check_service_health(
        service_id: Annotated[str, Field(description=f"Catalog service id: {known_ids}.")],
    ) -> health.HealthSummary:
        return await health.check_service_health(checker, service_id)

    @mcp.tool(
        title="Validate payload",
        description=(
            "Validate a JSON object against a registered contract and list {field, reason} "
            "errors. Unknown fields are rejected. Nothing is stored or sent anywhere."
        ),
        annotations=READ_ONLY,
    )
    def validate_payload(
        schema_id: Annotated[
            str,
            Field(description=f"Registered contract id: {', '.join(sorted(contracts.CONTRACTS))}."),
        ],
        payload: Annotated[dict[str, Any], Field(description="JSON object to validate.")],
    ) -> contracts.ValidationReport:
        return contracts.validate_payload(schema_id, payload, max_bytes=settings.max_payload_bytes)

    @mcp.resource(
        runbooks.CATALOG_URI,
        name="runbook-catalog",
        title="Runbook catalog",
        description="Index of catalog services and their runbook URIs.",
        mime_type=runbooks.RUNBOOK_MIME_TYPE,
    )
    def runbook_catalog() -> str:
        return runbooks.read_runbook_catalog(library)

    @mcp.resource(
        runbooks.TEMPLATE_URI,
        name="runbook",
        title="Service runbook",
        description=f"Markdown runbook for one catalog service ({known_ids}).",
        mime_type=runbooks.RUNBOOK_MIME_TYPE,
    )
    def runbook(service_id: str) -> str:
        return runbooks.read_runbook(library, service_id)

    return mcp
