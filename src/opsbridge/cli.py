"""``opsbridge stdio`` and ``opsbridge serve``. Never both in one process."""

import argparse
import sys
from collections.abc import Sequence

from pydantic import ValidationError

from opsbridge.catalog import CatalogError
from opsbridge.config import Settings
from opsbridge.logging import configure_logging, get_logger
from opsbridge.resources.runbooks import RunbookError


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="opsbridge", description="OpsBridge MCP server.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stdio", help="Serve MCP over stdin/stdout (Inspector, IDE clients).")
    serve = commands.add_parser("serve", help="Serve /healthz, /readyz and MCP at /mcp over HTTP.")
    serve.add_argument("--host", help="Bind address (default: OPSBRIDGE_HTTP_HOST).")
    serve.add_argument("--port", type=int, help="Bind port (default: OPSBRIDGE_HTTP_PORT).")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one transport. Configuration and catalog errors exit 2 before anything serves."""
    args = _parser().parse_args(argv)
    overrides: dict[str, object] = {}
    if args.command == "serve":
        candidates = {"http_host": args.host, "http_port": args.port}
        overrides = {k: v for k, v in candidates.items() if v is not None}
    try:
        settings = Settings(**overrides)  # init kwargs take precedence over OPSBRIDGE_* env
    except ValidationError as exc:
        print(f"opsbridge: invalid configuration\n{exc}", file=sys.stderr)
        return 2

    configure_logging(settings.log_level, include_root=True)
    try:
        if args.command == "stdio":
            _run_stdio(settings)
        else:
            _run_http(settings)
    except (CatalogError, RunbookError) as exc:
        get_logger("cli").error("startup failed: %s", exc)
        return 2
    return 0


def _run_stdio(settings: Settings) -> None:
    # Imported here so ``opsbridge stdio`` does not load FastAPI, and the reverse for HTTP.
    from opsbridge.server import create_server

    create_server(settings).run(transport="stdio")


def _run_http(settings: Settings) -> None:
    import uvicorn

    from opsbridge.http_app import create_app

    uvicorn.run(
        create_app(settings),
        host=settings.http_host,
        port=settings.http_port,
        log_config=None,  # keep the JSON handler installed above; uvicorn's default replaces it
        log_level=settings.log_level.lower(),
        access_log=False,
        server_header=False,
    )


if __name__ == "__main__":
    sys.exit(main())
