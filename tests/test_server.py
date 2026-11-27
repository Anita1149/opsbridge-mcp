"""End-to-end MCP behavior through the SDK's in-process client.

Each test opens ``async with Client(server)`` itself: the client's anyio task group must be
entered and exited in the same task, which an async yield fixture does not guarantee.
"""

import httpx
import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.shared.exceptions import MCPError

from opsbridge.config import Settings
from opsbridge.server import create_server

PUBLIC_IP = "93.184.215.14"


async def _public_resolver(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


@pytest.fixture
def upstream_requests() -> list[httpx.Request]:
    return []


@pytest.fixture
def server(upstream_requests: list[httpx.Request]) -> MCPServer:
    def handler(request: httpx.Request) -> httpx.Response:
        upstream_requests.append(request)
        if request.url.host == "inventory.ops.example":
            return httpx.Response(200, json={"status": "degraded"})
        return httpx.Response(200, json={"status": "UP"})

    return create_server(
        Settings(), transport=httpx.MockTransport(handler), resolver=_public_resolver
    )


async def test_lists_exactly_two_read_only_tools(server: MCPServer) -> None:
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {"check_service_health", "validate_payload"}
    for tool in tools.values():
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False
        assert tool.output_schema is not None


async def test_tool_inputs_take_ids_not_urls(server: MCPServer) -> None:
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    health_props = tools["check_service_health"].input_schema["properties"]
    assert set(health_props) == {"service_id"}
    assert "payments" in health_props["service_id"]["description"]
    assert set(tools["validate_payload"].input_schema["properties"]) == {"schema_id", "payload"}


async def test_check_service_health_returns_structured_summary(
    server: MCPServer, upstream_requests: list[httpx.Request]
) -> None:
    async with Client(server) as client:
        result = await client.call_tool("check_service_health", {"service_id": "inventory"})
    assert not result.is_error
    assert result.structured_content is not None
    assert result.structured_content["service_id"] == "inventory"
    assert result.structured_content["status"] == "degraded"
    assert result.structured_content["http_status"] == 200
    [request] = upstream_requests
    assert str(request.url) == "https://inventory.ops.example/health"


@pytest.mark.parametrize(
    ("service_id", "message"),
    [
        ("billing", "Unknown service_id. Known ids: inventory, notifications, payments."),
        ("../payments", "service_id must match"),
        ("http://169.254.169.254/", "service_id must match"),
    ],
)
async def test_bad_service_ids_are_tool_errors(
    server: MCPServer, upstream_requests: list[httpx.Request], service_id: str, message: str
) -> None:
    async with Client(server) as client:
        result = await client.call_tool("check_service_health", {"service_id": service_id})
    assert result.is_error
    assert message in result.content[0].text
    assert upstream_requests == []


async def test_validate_payload_round_trip(server: MCPServer) -> None:
    payload = {
        "service_id": "payments",
        "severity": "sev9",
        "title": "Declines",
        "body": "Rising.",
        "occurred_at": "2026-11-27T14:05:00Z",
        "assignee": "bob",
    }
    async with Client(server) as client:
        result = await client.call_tool(
            "validate_payload", {"schema_id": "incident-note", "payload": payload}
        )
    assert not result.is_error
    report = result.structured_content
    assert report is not None
    assert report["valid"] is False
    assert {e["field"] for e in report["errors"]} == {"severity", "assignee"}


async def test_validate_payload_unknown_schema_is_tool_error(server: MCPServer) -> None:
    async with Client(server) as client:
        result = await client.call_tool(
            "validate_payload", {"schema_id": "change-freeze", "payload": {}}
        )
    assert result.is_error
    assert "Known ids: deployment-request, incident-note" in result.content[0].text


async def test_validate_payload_rejects_non_object_payload(server: MCPServer) -> None:
    async with Client(server) as client:
        result = await client.call_tool(
            "validate_payload", {"schema_id": "incident-note", "payload": ["not", "an", "object"]}
        )
    assert result.is_error


async def test_resources_and_template_are_listed(server: MCPServer) -> None:
    async with Client(server) as client:
        resources = (await client.list_resources()).resources
        templates = (await client.list_resource_templates()).resource_templates
    assert [str(r.uri) for r in resources] == ["runbook://catalog"]
    assert [t.uri_template for t in templates] == ["runbook://{service_id}"]
    assert templates[0].mime_type == "text/markdown"


async def test_reads_catalog_and_one_runbook(server: MCPServer) -> None:
    async with Client(server) as client:
        index = (await client.read_resource("runbook://catalog")).contents[0]
        runbook = (await client.read_resource("runbook://payments")).contents[0]
    assert index.text.startswith("# Runbook catalog")
    assert index.mime_type == "text/markdown"
    assert runbook.text.startswith("# Runbook: payments")


@pytest.mark.parametrize(
    "uri",
    ["runbook://..%2F..%2Fetc%2Fpasswd", "runbook://%2E%2E", "runbook://billing"],
)
async def test_runbook_traversal_is_a_protocol_error(server: MCPServer, uri: str) -> None:
    async with Client(server) as client:
        with pytest.raises(MCPError):
            await client.read_resource(uri)


def test_instructions_forbid_invented_hosts() -> None:
    server = create_server(Settings())
    assert server.instructions is not None
    assert "Never invent" in server.instructions
    assert "inventory, notifications, payments" in server.instructions
