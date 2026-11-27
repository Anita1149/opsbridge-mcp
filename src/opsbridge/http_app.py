"""HTTP host: FastAPI probes plus the MCP Streamable HTTP app mounted at /mcp."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from opsbridge import __version__
from opsbridge.catalog import ServiceCatalog
from opsbridge.config import Settings
from opsbridge.security.allowlist import Resolver
from opsbridge.server import create_server

MCP_PATH = "/mcp"
MIN_REQUEST_BODY_BYTES = 64 * 1024
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


def transport_security(settings: Settings) -> TransportSecuritySettings:
    """Always explicit: the SDK only enables Host/Origin checks by default for localhost binds."""
    hosts = [*_LOCAL_HOSTS, *settings.http_allowed_hosts]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[pattern for h in hosts for pattern in (h, f"{h}:*")],
        allowed_origins=[
            f"{scheme}://{h}{port}"
            for h in hosts
            for scheme in ("http", "https")
            for port in ("", ":*")
        ],
    )


class _McpPathAlias:
    """Serve ``/mcp`` directly; Starlette's Mount only matches ``/mcp/`` and would 307."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] == MCP_PATH:
            scope = {**scope, "path": f"{MCP_PATH}/", "raw_path": f"{MCP_PATH}/".encode()}
        await self.app(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
) -> FastAPI:
    """Build a fresh app. The MCP session manager can only run once, so never share servers."""
    settings = settings or Settings()
    catalog = ServiceCatalog.load(
        settings.catalog_path, allow_private_hosts=settings.allow_private_hosts
    )
    mcp = create_server(settings, catalog=catalog, transport=transport, resolver=resolver)
    mcp_app = mcp.streamable_http_app(
        # Mounted at /mcp, so the inner route is "/". The default "/mcp" would publish /mcp/mcp.
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security(settings),
        max_request_body_size=max(settings.max_payload_bytes * 2, MIN_REQUEST_BODY_BYTES),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Mounted sub-app lifespans never run, so the session manager is started here.
        async with mcp.session_manager.run():
            app.state.ready = True
            try:
                yield
            finally:
                app.state.ready = False

    app = FastAPI(
        title="OpsBridge MCP",
        version=__version__,
        lifespan=lifespan,
        # Probes and /mcp are the whole HTTP surface; no generated schema endpoint.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.ready = False

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        if not app.state.ready:
            return JSONResponse({"status": "starting"}, status_code=503)
        return JSONResponse({"status": "ready", "services": len(catalog)})

    app.mount(MCP_PATH, mcp_app)
    app.add_middleware(_McpPathAlias)
    return app
