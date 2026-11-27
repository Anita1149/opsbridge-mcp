"""check_service_health: one GET to a catalog service's health endpoint, summarized."""

import asyncio
import json
import time
from collections.abc import Callable
from typing import Literal

import httpx
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from opsbridge import __version__
from opsbridge.catalog import ServiceCatalog, ServiceEntry, UnknownServiceError
from opsbridge.config import Settings
from opsbridge.logging import get_logger
from opsbridge.security.allowlist import Resolver, UrlPolicyError
from opsbridge.security.identifiers import InvalidIdentifierError

type HealthStatus = Literal["up", "down", "degraded"]

_DEGRADED_BODY_STATES = frozenset({"degraded", "warn", "warning", "partial"})
_DOWN_BODY_STATES = frozenset({"down", "out_of_service", "fail", "failed", "error"})
_REQUEST_HEADERS = {
    "accept": "application/json, text/plain;q=0.5",
    # "identity" keeps the byte cap on the real body; gzip would count the compressed size.
    "accept-encoding": "identity",
    "user-agent": f"opsbridge-mcp/{__version__}",
}

log = get_logger("health")


class HealthSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    service_id: str
    status: HealthStatus
    http_status: int | None = Field(description="Upstream HTTP status, if a response arrived.")
    latency_ms: int = Field(ge=0)
    summary: str = Field(max_length=200)


class HealthChecker:
    """Owns the outbound policy for health checks. The transport is injectable for tests."""

    def __init__(
        self,
        catalog: ServiceCatalog,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._catalog = catalog
        self._settings = settings
        self._transport = transport
        self._resolver = resolver
        self._clock = clock
        self._timeout = httpx.Timeout(
            connect=settings.connect_timeout_seconds,
            read=settings.read_timeout_seconds,
            write=settings.connect_timeout_seconds,
            pool=settings.connect_timeout_seconds,
        )
        self._deadline = settings.connect_timeout_seconds + settings.read_timeout_seconds

    @property
    def catalog_ids(self) -> tuple[str, ...]:
        return self._catalog.ids

    async def check(self, service_id: str) -> HealthSummary:
        """Raises InvalidIdentifierError/UnknownServiceError; every network outcome is a summary."""
        entry = self._catalog.get(service_id)
        started = self._clock()
        result = await self._probe(entry, started)
        log.info(
            "health check",
            extra={
                "event": "health_check",
                "service_id": entry.id,
                "host": entry.host,
                "status": result.status,
                "latency_ms": result.latency_ms,
            },
        )
        return result

    async def _probe(self, entry: ServiceEntry, started: float) -> HealthSummary:
        def summary(
            status: HealthStatus, text: str, http_status: int | None = None
        ) -> HealthSummary:
            latency = max(int((self._clock() - started) * 1000), 0)
            return HealthSummary(
                service_id=entry.id,
                status=status,
                http_status=http_status,
                latency_ms=latency,
                summary=text,
            )

        policy = self._catalog.policy
        try:
            target = policy.check_url(entry.health_url)
            await policy.resolve_and_check(target, self._resolver)
        except UrlPolicyError as exc:
            return summary("down", f"Blocked by outbound policy ({exc.reason}).")

        try:
            # httpx's read timeout resets on every chunk, so a slow drip needs its own deadline.
            async with asyncio.timeout(self._deadline):
                status_code, body = await self._get(entry.health_url)
        except (TimeoutError, httpx.TimeoutException):
            return summary("down", "Health endpoint timed out.")
        except httpx.HTTPError as exc:
            return summary("down", f"Request failed ({type(exc).__name__}).")

        status, text = _classify(status_code, body)
        return summary(status, text, status_code)

    async def _get(self, url: str) -> tuple[int, bytes]:
        limit = self._settings.max_response_bytes
        async with (
            httpx.AsyncClient(
                transport=self._transport,
                timeout=self._timeout,
                # A 302 to 169.254.169.254 must be reported, not followed.
                follow_redirects=False,
                # Ignore HTTP(S)_PROXY so a process environment cannot reroute the GET.
                trust_env=False,
                headers=_REQUEST_HEADERS,
            ) as client,
            client.stream("GET", url) as response,
        ):
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk[: limit - len(body)])
                if len(body) >= limit:
                    break
            return response.status_code, bytes(body)


def _classify(status_code: int, body: bytes) -> tuple[HealthStatus, str]:
    if 300 <= status_code < 400:
        return "down", f"Redirect refused (HTTP {status_code})."
    if status_code >= 400:
        return "down", f"Health endpoint returned HTTP {status_code}."
    if status_code < 200:
        return "down", f"Unexpected HTTP {status_code}."

    reported = _reported_state(body)
    if reported in _DOWN_BODY_STATES:
        return "down", f"HTTP {status_code}, service reports {reported}."
    if reported in _DEGRADED_BODY_STATES:
        return "degraded", f"HTTP {status_code}, service reports {reported}."
    return "up", f"HTTP {status_code}."


def _reported_state(body: bytes) -> str | None:
    """Read only a top-level ``status`` string from a JSON body. The body itself is discarded."""
    try:
        document = json.loads(body)
    except (ValueError, RecursionError):
        return None
    state = document.get("status") if isinstance(document, dict) else None
    return state.strip().lower() if isinstance(state, str) and len(state) <= 32 else None


async def check_service_health(checker: HealthChecker, service_id: str) -> HealthSummary:
    """Tool body: id problems become a short ToolError, everything else a HealthSummary."""
    try:
        return await checker.check(service_id)
    except InvalidIdentifierError as exc:
        raise ToolError(str(exc)) from None
    except UnknownServiceError:
        raise ToolError(
            f"Unknown service_id. Known ids: {', '.join(checker.catalog_ids)}."
        ) from None
