"""Stdlib-only fake upstreams for examples/demo-catalog.json.

    uv run python examples/demo_upstream.py

payments (8081) is up, inventory (8082) is degraded, notifications (8083) is down with a body
containing a fake secret, which OpsBridge must never echo back to the agent.
"""

import argparse
import json
import sys
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"


@dataclass(frozen=True, slots=True)
class FakeService:
    service_id: str
    port: int
    health_path: str
    status_code: int
    body: dict[str, object] = field(default_factory=dict)


DEMO_SERVICES = (
    FakeService("payments", 8081, "/healthz", 200, {"status": "UP"}),
    FakeService("inventory", 8082, "/health", 200, {"status": "degraded", "lag_seconds": 42}),
    FakeService(
        "notifications",
        8083,
        "/healthz",
        503,
        {"status": "DOWN", "error": "provider throttled", "token": "demo-secret-do-not-echo"},
    ),
)


def make_server(service: FakeService, port: int | None = None) -> ThreadingHTTPServer:
    """``port=0`` binds an ephemeral port (used by tests)."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "demo-upstream"
        sys_version = ""

        def do_GET(self) -> None:
            if self.path != service.health_path:
                self._send(404, {"error": "not found"})
                return
            self._send(service.status_code, service.body)

        def _send(self, status: int, body: dict[str, object]) -> None:
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:
            print(f"[{service.service_id}] {format % args}", file=sys.stderr)

    return ThreadingHTTPServer((HOST, service.port if port is None else port), Handler)


def main() -> None:
    """Serve all three fakes until Ctrl+C. Nothing here is imported by the package."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.parse_args()

    servers = [make_server(s) for s in DEMO_SERVICES]
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for service, thread in zip(DEMO_SERVICES, threads, strict=True):
        thread.start()
        print(f"{service.service_id:<14} http://{HOST}:{service.port}{service.health_path}")
    print("Ctrl+C to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        for server in servers:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
