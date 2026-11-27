import asyncio
import json
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from opsbridge.catalog import ServiceCatalog
from opsbridge.config import Settings
from opsbridge.tools.health import HealthChecker, check_service_health

PUBLIC_IP = "93.184.215.14"

type Handler = Callable[[httpx.Request], httpx.Response]


def _catalog() -> ServiceCatalog:
    return ServiceCatalog.from_json(
        json.dumps(
            {
                "services": [
                    {
                        "id": "payments",
                        "base_url": "https://payments.ops.example",
                        "health_path": "/healthz",
                        "summary": "Payments API.",
                    }
                ]
            }
        )
    )


def _resolver(*addresses: str):
    async def resolve(host: str, port: int) -> list[str]:
        return list(addresses or (PUBLIC_IP,))

    return resolve


class Recorder:
    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        result = self.handler(request)
        return await result if asyncio.iscoroutine(result) else result


def _checker(
    handler: Handler, *, resolver=None, **settings: object
) -> tuple[HealthChecker, Recorder]:
    recorder = Recorder(handler)
    checker = HealthChecker(
        _catalog(),
        Settings(**settings),
        transport=httpx.MockTransport(recorder),
        resolver=resolver or _resolver(),
    )
    return checker, recorder


async def test_happy_path_sends_one_plain_get() -> None:
    checker, recorder = _checker(lambda r: httpx.Response(200, json={"status": "UP"}))

    result = await checker.check("payments")

    assert result.status == "up"
    assert result.http_status == 200
    assert result.service_id == "payments"
    assert result.latency_ms >= 0
    [request] = recorder.requests
    assert request.method == "GET"
    assert str(request.url) == "https://payments.ops.example/healthz"
    assert request.headers["accept-encoding"] == "identity"
    assert "authorization" not in request.headers
    assert "cookie" not in request.headers


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"status": "degraded"}, "degraded"),
        ({"status": "WARN"}, "degraded"),
        ({"status": "OUT_OF_SERVICE"}, "down"),
        ({"status": "UP", "components": {"db": {"status": "DOWN"}}}, "up"),
        (["not", "an", "object"], "up"),
    ],
)
async def test_body_status_refines_2xx(body: object, status: str) -> None:
    checker, _ = _checker(lambda r: httpx.Response(200, json=body))
    assert (await checker.check("payments")).status == status


async def test_non_json_2xx_is_up() -> None:
    checker, _ = _checker(lambda r: httpx.Response(204))
    result = await checker.check("payments")
    assert (result.status, result.http_status) == ("up", 204)


@pytest.mark.parametrize("code", [400, 401, 404, 500, 503])
async def test_non_2xx_is_down_without_echoing_body(code: int) -> None:
    checker, _ = _checker(
        lambda r: httpx.Response(code, text="Traceback: password=hunter2 at db.internal")
    )
    result = await checker.check("payments")
    assert (result.status, result.http_status) == ("down", code)
    assert "hunter2" not in result.model_dump_json()
    assert "db.internal" not in result.model_dump_json()


@pytest.mark.parametrize("code", [301, 302, 307, 308])
async def test_redirects_are_refused_not_followed(code: int) -> None:
    checker, recorder = _checker(
        lambda r: httpx.Response(code, headers={"location": "http://169.254.169.254/latest/"})
    )
    result = await checker.check("payments")
    assert result.status == "down"
    assert "Redirect refused" in result.summary
    assert len(recorder.requests) == 1


@pytest.mark.parametrize(
    "error", [httpx.ConnectTimeout("t"), httpx.ReadTimeout("t"), httpx.PoolTimeout("t")]
)
async def test_httpx_timeouts_become_down(error: Exception) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    checker, _ = _checker(handler)
    result = await checker.check("payments")
    assert (result.status, result.http_status) == ("down", None)
    assert result.summary == "Health endpoint timed out."


async def test_overall_deadline_bounds_slow_upstreams() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    checker, _ = _checker(slow, connect_timeout_seconds=0.05, read_timeout_seconds=0.05)
    result = await asyncio.wait_for(checker.check("payments"), timeout=2)
    assert result.summary == "Health endpoint timed out."


async def test_connection_errors_become_down() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    checker, _ = _checker(handler)
    result = await checker.check("payments")
    assert result.status == "down"
    assert result.summary == "Request failed (ConnectError)."


async def test_response_body_is_capped() -> None:
    chunks_sent = 0

    async def endless() -> AsyncIterator[bytes]:
        nonlocal chunks_sent
        for _ in range(10_000):
            chunks_sent += 1
            yield b"x" * 1024

    checker, _ = _checker(lambda r: httpx.Response(200, content=endless()), max_response_bytes=4096)
    result = await checker.check("payments")
    assert result.status == "up"
    assert chunks_sent <= 5


@pytest.mark.parametrize(
    ("addresses", "reason"),
    [(("169.254.169.254",), "metadata_host"), ((PUBLIC_IP, "10.0.0.7"), "private_address")],
)
async def test_dns_rebinding_blocks_before_any_request(
    addresses: tuple[str, ...], reason: str
) -> None:
    checker, recorder = _checker(lambda r: httpx.Response(200), resolver=_resolver(*addresses))
    result = await checker.check("payments")
    assert result.status == "down"
    assert reason in result.summary
    assert recorder.requests == []


@pytest.mark.parametrize("service_id", ["../payments", "/etc/passwd", "PAYMENTS", ""])
async def test_invalid_ids_are_tool_errors(service_id: str) -> None:
    checker, recorder = _checker(lambda r: httpx.Response(200))
    with pytest.raises(ToolError, match="service_id must match"):
        await check_service_health(checker, service_id)
    assert recorder.requests == []


async def test_unknown_id_is_short_tool_error() -> None:
    checker, recorder = _checker(lambda r: httpx.Response(200))
    with pytest.raises(ToolError, match=r"Unknown service_id\. Known ids: payments\."):
        await check_service_health(checker, "billing")
    assert recorder.requests == []
