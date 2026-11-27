"""The demo upstream and catalog, end to end over real loopback sockets (no external network)."""

import importlib.util
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest

from opsbridge.catalog import CatalogError, ServiceCatalog
from opsbridge.config import Settings
from opsbridge.tools.health import HealthChecker

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


demo = _load("demo_upstream")


def test_demo_catalog_requires_private_flag() -> None:
    path = EXAMPLES / "demo-catalog.json"
    with pytest.raises(CatalogError, match="private_address"):
        ServiceCatalog.load(path)
    catalog = ServiceCatalog.load(path, allow_private_hosts=True)
    assert catalog.ids == ("inventory", "notifications", "payments")


def test_demo_catalog_matches_demo_upstream() -> None:
    catalog = ServiceCatalog.load(EXAMPLES / "demo-catalog.json", allow_private_hosts=True)
    for service in demo.DEMO_SERVICES:
        entry = catalog.get(service.service_id)
        assert entry.health_url == f"http://127.0.0.1:{service.port}{service.health_path}"


@pytest.fixture
def live_catalog() -> Iterator[ServiceCatalog]:
    servers = [demo.make_server(s, port=0) for s in demo.DEMO_SERVICES]
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    services = [
        {
            "id": s.service_id,
            "base_url": f"http://127.0.0.1:{server.server_address[1]}",
            "health_path": s.health_path,
            "summary": "demo",
        }
        for s, server in zip(demo.DEMO_SERVICES, servers, strict=True)
    ]
    try:
        yield ServiceCatalog.from_json(json.dumps({"services": services}), allow_private_hosts=True)
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


async def test_real_http_path_against_demo_upstream(live_catalog: ServiceCatalog) -> None:
    checker = HealthChecker(live_catalog, Settings(allow_private_hosts=True))
    results = {sid: await checker.check(sid) for sid in live_catalog.ids}

    assert results["payments"].status == "up"
    assert results["inventory"].status == "degraded"
    assert (results["notifications"].status, results["notifications"].http_status) == ("down", 503)
    assert "demo-secret" not in results["notifications"].model_dump_json()


@pytest.mark.usefixtures("restore_root_logger")
def test_inspector_entry_exposes_module_level_mcp() -> None:
    module = _load("inspector_server")
    assert module.settings.allow_private_hosts is True
    assert "payments" in (module.mcp.instructions or "")


@pytest.mark.usefixtures("restore_root_logger")
def test_inspector_entry_respects_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    catalog = tmp_path / "catalog.json"
    catalog.write_text(
        '{"services":[{"id":"billing","base_url":"https://billing.ops.example","summary":"b"}]}'
    )
    monkeypatch.setenv("OPSBRIDGE_CATALOG_PATH", str(catalog))
    module = _load("inspector_server")
    assert module.settings.catalog_path == catalog
    assert "billing" in (module.mcp.instructions or "")
