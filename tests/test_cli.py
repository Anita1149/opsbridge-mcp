import os
import sys
from unittest.mock import patch

import pytest
from mcp import Client, StdioServerParameters

from opsbridge import cli

pytestmark = pytest.mark.usefixtures("restore_root_logger")


def test_requires_a_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main([])
    assert excinfo.value.code == 2


def test_stdio_runs_mcp_over_stdio() -> None:
    with patch("mcp.server.MCPServer.run") as run:
        assert cli.main(["stdio"]) == 0
    run.assert_called_once_with(transport="stdio")


def test_serve_runs_uvicorn_with_cli_overrides() -> None:
    with patch("uvicorn.run") as run:
        assert cli.main(["serve", "--host", "0.0.0.0", "--port", "9100"]) == 0  # noqa: S104
    app = run.call_args.args[0]
    assert run.call_args.kwargs["host"] == "0.0.0.0"  # noqa: S104
    assert run.call_args.kwargs["port"] == 9100
    assert {r.path for r in app.routes} >= {"/healthz", "/readyz", "/mcp"}


def test_invalid_env_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPSBRIDGE_HTTP_PORT", "not-a-port")
    assert cli.main(["serve"]) == 2
    assert "invalid configuration" in capsys.readouterr().err


async def test_stdio_subprocess_speaks_clean_mcp_on_stdout() -> None:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "opsbridge.cli", "stdio"],
        env={**os.environ, "OPSBRIDGE_LOG_LEVEL": "DEBUG"},
    )
    async with Client(params) as client:
        tools = {t.name for t in (await client.list_tools()).tools}
        runbook = (await client.read_resource("runbook://payments")).contents[0]
    assert tools == {"check_service_health", "validate_payload"}
    assert runbook.text.startswith("# Runbook: payments")


def test_bad_catalog_fails_startup(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    catalog = tmp_path / "catalog.json"
    catalog.write_text(
        '{"services":[{"id":"x","base_url":"http://169.254.169.254","summary":"meta"}]}'
    )
    monkeypatch.setenv("OPSBRIDGE_CATALOG_PATH", str(catalog))
    with patch("mcp.server.MCPServer.run") as run:
        assert cli.main(["stdio"]) == 2
    run.assert_not_called()
