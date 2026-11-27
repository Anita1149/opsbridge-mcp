"""FastAPI host: probes, lifespan, and JSON-RPC through the /mcp mount."""

from collections.abc import Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

from opsbridge.config import Settings
from opsbridge.http_app import create_app

BASE_URL = "http://127.0.0.1:8000"
MCP_HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-06-18",
}


async def _public_resolver(host: str, port: int) -> list[str]:
    return ["93.184.215.14"]


def _app(**settings: object):
    return create_app(
        Settings(**settings),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"status": "UP"})),
        resolver=_public_resolver,
    )


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(_app(), base_url=BASE_URL) as test_client:
        yield test_client


def _rpc(client: TestClient, method: str, params: dict | None = None, **kwargs) -> httpx.Response:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post("/mcp", json=body, headers=MCP_HEADERS | kwargs.pop("headers", {}), **kwargs)


def test_healthz(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_after_lifespan_start(client: TestClient) -> None:
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "services": 3}


def test_readyz_is_503_without_lifespan() -> None:
    response = TestClient(_app(), base_url=BASE_URL).get("/readyz")
    assert response.status_code == 503


def test_lifespan_resets_readiness_on_shutdown() -> None:
    app = _app()
    with TestClient(app, base_url=BASE_URL):
        assert app.state.ready is True
    assert app.state.ready is False


def test_docs_and_openapi_are_disabled(client: TestClient) -> None:
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_mcp_mount_serves_both_paths_without_redirect(client: TestClient, path: str) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    response = client.post(path, json=body, headers=MCP_HEADERS, follow_redirects=False)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    names = {t["name"] for t in response.json()["result"]["tools"]}
    assert names == {"check_service_health", "validate_payload"}


def test_initialize_returns_instructions(client: TestClient) -> None:
    response = _rpc(
        client,
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1"},
        },
    )
    result = response.json()["result"]
    assert result["serverInfo"]["name"] == "opsbridge"
    assert "Never invent" in result["instructions"]


def test_tool_call_over_http(client: TestClient) -> None:
    response = _rpc(
        client,
        "tools/call",
        {"name": "check_service_health", "arguments": {"service_id": "payments"}},
    )
    result = response.json()["result"]
    assert result["isError"] is False
    assert result["structuredContent"]["status"] == "up"


def test_resource_read_over_http(client: TestClient) -> None:
    response = _rpc(client, "resources/read", {"uri": "runbook://notifications"})
    [content] = response.json()["result"]["contents"]
    assert content["mimeType"] == "text/markdown"
    assert content["text"].startswith("# Runbook: notifications")


def test_foreign_host_header_is_rejected(client: TestClient) -> None:
    response = _rpc(client, "tools/list", headers={"host": "evil.example"})
    assert response.status_code == 421


def test_foreign_origin_is_rejected(client: TestClient) -> None:
    response = _rpc(client, "tools/list", headers={"origin": "https://evil.example"})
    assert response.status_code == 403


def test_configured_public_hostname_is_accepted() -> None:
    app = _app(http_allowed_hosts=("ops.example.com",))
    with TestClient(app, base_url="https://ops.example.com") as test_client:
        response = _rpc(test_client, "tools/list", headers={"origin": "https://ops.example.com"})
    assert response.status_code == 200


def test_probes_are_not_host_restricted(client: TestClient) -> None:
    assert client.get("/healthz", headers={"host": "10.0.0.12:8000"}).status_code == 200
