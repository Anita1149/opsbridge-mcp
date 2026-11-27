import json

import pytest
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ResourceNotFoundError

from opsbridge.catalog import ServiceCatalog
from opsbridge.resources.runbooks import (
    CATALOG_URI,
    MAX_RUNBOOK_BYTES,
    RUNBOOK_MIME_TYPE,
    TEMPLATE_URI,
    RunbookError,
    RunbookLibrary,
    read_runbook,
    read_runbook_catalog,
)


@pytest.fixture(scope="module")
def library() -> RunbookLibrary:
    return RunbookLibrary.load_bundled(ServiceCatalog.load())


def _catalog(*ids: str) -> ServiceCatalog:
    services = [
        {"id": i, "base_url": f"https://{i}.ops.example", "summary": f"{i} service."} for i in ids
    ]
    return ServiceCatalog.from_json(json.dumps({"services": services}))


def test_bundled_runbooks_cover_sample_catalog(library: RunbookLibrary) -> None:
    assert library.ids == ("inventory", "notifications", "payments")
    assert read_runbook(library, "payments").startswith("# Runbook: payments")


def test_index_lists_every_catalog_service(library: RunbookLibrary) -> None:
    index = read_runbook_catalog(library)
    for service_id in ("payments", "inventory", "notifications"):
        assert f"`runbook://{service_id}`" in index


def test_runbooks_outside_the_catalog_are_not_exposed() -> None:
    library = RunbookLibrary({"payments": "# p", "billing": "# b"}, _catalog("payments", "search"))
    assert library.ids == ("payments",)
    assert "- **search**: search service. (no runbook)" in library.index()
    with pytest.raises(ResourceNotFoundError):
        read_runbook(library, "billing")


@pytest.mark.parametrize(
    "service_id",
    [
        "..",
        "../payments",
        "..%2Fpayments",
        "payments/../../secrets",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "payments.md",
        "payments\x00",
        "PAYMENTS",
        "billing",
        "",
    ],
)
def test_traversal_and_unknown_ids_are_not_found(library: RunbookLibrary, service_id: str) -> None:
    with pytest.raises(ResourceNotFoundError) as excinfo:
        read_runbook(library, service_id)
    message = str(excinfo.value)
    assert message.startswith("Unknown runbook. Known service ids: inventory")
    if service_id:
        assert service_id not in message


def test_reserved_catalog_id_fails_startup() -> None:
    with pytest.raises(RunbookError, match="reserved"):
        RunbookLibrary({}, _catalog("catalog"))


@pytest.mark.parametrize("runbook_id", ["../escape", "Payments", "pay ments"])
def test_bad_bundled_file_names_fail_startup(runbook_id: str) -> None:
    with pytest.raises(RunbookError, match="runbook id must match"):
        RunbookLibrary({runbook_id: "# x"}, _catalog("payments"))


def test_oversize_runbook_fails_startup() -> None:
    with pytest.raises(RunbookError, match="exceeds"):
        RunbookLibrary({"payments": "x" * (MAX_RUNBOOK_BYTES + 1)}, _catalog("payments"))


@pytest.fixture
def server(library: RunbookLibrary) -> MCPServer:
    mcp = MCPServer("runbook-test")

    @mcp.resource(CATALOG_URI, mime_type=RUNBOOK_MIME_TYPE)
    def catalog() -> str:
        return read_runbook_catalog(library)

    @mcp.resource(TEMPLATE_URI, mime_type=RUNBOOK_MIME_TYPE)
    def runbook(service_id: str) -> str:
        return read_runbook(library, service_id)

    return mcp


async def test_static_catalog_wins_over_template(server: MCPServer) -> None:
    [content] = list(await server.read_resource(CATALOG_URI))
    assert content.content.startswith("# Runbook catalog")
    assert content.mime_type == RUNBOOK_MIME_TYPE


async def test_template_reads_a_runbook(server: MCPServer) -> None:
    [content] = list(await server.read_resource("runbook://inventory"))
    assert content.content.startswith("# Runbook: inventory")


@pytest.mark.parametrize(
    "uri",
    [
        "runbook://..",
        "runbook://%2E%2E",
        "runbook://..%2F..%2Fetc%2Fpasswd",
        "runbook://%2Fetc%2Fpasswd",
        "runbook://payments%00",
        "runbook://payments/../../x",
        "runbook://billing",
    ],
)
async def test_sdk_and_library_both_refuse_traversal_uris(server: MCPServer, uri: str) -> None:
    with pytest.raises(ResourceError):
        await server.read_resource(uri)
