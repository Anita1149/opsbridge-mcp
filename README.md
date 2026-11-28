# OpsBridge MCP
(Python 3.12+ | MCP SDK v2 | FastAPI | Pydantic v2 | 245 tests)

A read-only [Model Context Protocol](https://modelcontextprotocol.io) server that lets AI agents
check service health, validate payloads against registered contracts, and read runbooks, over a
**closed catalog** of approved services.

Agents name a `service_id` or a `schema_id`. The server resolves everything else. There are no
caller-supplied URLs, hosts, file paths or schemas, and no tool that changes anything.

## Architecture

```mermaid
flowchart LR
  agent[AI agent]
  stdio["opsbridge stdio"]
  http["opsbridge serve (FastAPI)"]
  mcp[MCPServer]
  probes["/healthz /readyz"]
  health[check_service_health]
  contracts[validate_payload]
  runbooks["runbook:// resources"]
  guards[Guardrails]
  catalog[Service catalog]
  upstream[Approved HTTP services]

  agent --> stdio --> mcp
  agent --> http --> mcp
  http --> probes
  mcp --> health --> guards
  mcp --> contracts --> guards
  mcp --> runbooks --> guards
  guards --> catalog
  health --> upstream
```

Two transports, never in the same process:

| Command | Transport | Use |
| --- | --- | --- |
| `opsbridge stdio` | MCP over stdin/stdout | MCP Inspector, IDE clients (Cursor, Claude Desktop) |
| `opsbridge serve` | Streamable HTTP at `/mcp`, plus `/healthz` and `/readyz` | Containers, shared deployments |

In HTTP mode the MCP Starlette app is mounted on FastAPI (`stateless_http=True`,
`json_response=True`). FastAPI's lifespan starts `mcp.session_manager.run()`, because Starlette
never runs a mounted sub-app's lifespan.

### Tools and resources

| Name | Kind | Input | Output |
| --- | --- | --- | --- |
| `check_service_health` | tool (read-only, closed-world) | `service_id` | `{service_id, status: up/down/degraded, http_status, latency_ms, summary}` |
| `validate_payload` | tool (read-only, closed-world) | `schema_id`, `payload` | `{schema_id, valid, errors: [{field, reason}], truncated}` |
| `runbook://catalog` | resource, `text/markdown` | none | Index of services and their runbook URIs |
| `runbook://{service_id}` | resource template, `text/markdown` | `service_id` | That service's runbook |

Registered contracts: `incident-note` and `deployment-request`, both with `extra="forbid"`.

## Security model

**Closed catalog.** Upstream services come from a JSON catalog that is validated at startup
(`OPSBRIDGE_CATALOG_PATH`, or the bundled sample). Every entry's health URL must pass the
outbound policy, or the process refuses to start. Agents can only pass an id.

**SSRF gate** (`security/allowlist.py`) runs at catalog load and again before every request:

- `http`/`https` only; no userinfo (`user@host`), backslashes, whitespace or control characters.
- The host must exactly match a catalog host.
- Loopback, RFC 1918, link-local, CGNAT and ULA addresses are blocked unless
  `OPSBRIDGE_ALLOW_PRIVATE_HOSTS=true` (meant for the local demo).
- Cloud metadata endpoints (`169.254.169.254`, `fd00:ec2::254`, `100.100.100.200`,
  `metadata.google.internal`, and similar) are **always** blocked, even with that flag.
- Non-canonical numeric hosts (`2130706433`, `0x7f000001`, `127.1`) are rejected.
- DNS is resolved just before connecting and **every** returned address must pass, which stops
  rebinding to an internal IP. This is best-effort, since httpx resolves again when it connects;
  the hard guarantee is the closed catalog.
- Redirects are never followed, proxy environment variables are ignored (`trust_env=False`),
  requests are GET only, and nothing from the agent is forwarded upstream.

**Path traversal.** Ids must fully match `^[a-z][a-z0-9-]{0,63}$` and are only used as dict keys.
Runbooks are read into memory once at startup with `importlib.resources`, so no file path is ever
built from a request. The MCP SDK's resource checks (`..`, absolute paths, NUL, after URL
decoding) back this up.

**Context caps.** The agent only ever gets compact Pydantic models.

- Upstream bodies are read up to `OPSBRIDGE_MAX_RESPONSE_BYTES`, used only to read a top-level
  `status` field, then dropped. They are never returned.
- Payloads larger than `OPSBRIDGE_MAX_PAYLOAD_BYTES` are rejected before validation.
- Validation errors are `{field, reason}` pairs, capped at 20, and never include the submitted
  values.
- Caller-supplied JSON Schema is refused, so there is no ReDoS or `$ref` surface.

**Timeouts.** Separate connect and read timeouts, plus an overall deadline so a slowly dripping
body can't run past `connect + read` seconds.

**DNS-rebinding protection on `/mcp`.** `Host` and `Origin` are always checked: a foreign `Host`
gets `421` and a foreign `Origin` gets `403`. localhost, `127.0.0.1` and `[::1]` (any port) are
allowed by default. When the server sits behind a real hostname, add it with
`OPSBRIDGE_HTTP_ALLOWED_HOSTS`. The SDK only enables this check by default for localhost binds;
OpsBridge enables it on every bind, including `0.0.0.0` in Docker.

**Logs.** JSON lines on stderr, so stdout stays reserved for stdio. Only `event`, `service_id`,
`host`, `status` and `latency_ms` are emitted. Exceptions are logged by type only, and control
characters are stripped to prevent log injection. Headers such as `Authorization`, `Cookie`,
`Set-Cookie` and `X-API-Key` are redacted by `security/redaction.py`.

**Out of scope.** No mutating tools, no SSE transport, no built-in auth (put an authenticating
gateway in front of `/mcp` for shared deployments), and no metrics stack.

## Local setup

Requires [uv](https://docs.astral.sh/uv/). uv installs Python 3.12 itself if needed.

```bash
uv sync
uv run pytest                 # offline; only test_demo.py opens loopback sockets
uv run ruff check && uv run ruff format --check
```

### Demo with MCP Inspector (no LLM key, no real backend)

The demo upstream (`examples/demo_upstream.py`, stdlib only) serves three fake services on
loopback: `payments` on port 8081 is up, `inventory` on 8082 is degraded, and `notifications` on
8083 returns 503 with a fake secret in the body, which OpsBridge never returns.

#### Inspector Walkthrough

![MCP Inspector connected to OpsBridge](docs/Servers_page.png)

<details>
<summary><strong>Click to view Tools &amp; Resources screenshots</strong></summary>

| Health Checks (`check_service_health`) | Contract Validation (`validate_payload`) |
| --- | --- |
| ![Tools page](docs/Tools_page.png) | ![Validate payload](docs/Validate_payload_page.png) |

| Runbook Catalog (`runbook://catalog`) | Service Runbook (`runbook://{service_id}`) |
| --- | --- |
| ![Resources runbook catalog](docs/Resources_runbook.png) | ![Service runbook](docs/Service_runbook.png) |

</details>

```bash
# terminal 1
uv run python examples/demo_upstream.py

# terminal 2 (needs Node.js for npx)
uv run mcp dev examples/inspector_server.py
```

`examples/inspector_server.py` exposes a module-level `mcp` object and defaults to
`examples/demo-catalog.json` with private hosts allowed. Any `OPSBRIDGE_*` variable you set still
takes precedence. Equivalent without `mcp dev`:

```bash
npx @modelcontextprotocol/inspector \
  -e OPSBRIDGE_CATALOG_PATH=examples/demo-catalog.json \
  -e OPSBRIDGE_ALLOW_PRIVATE_HOSTS=true \
  uv run opsbridge stdio
```

In the Inspector:

1. **Resources:** read `runbook://catalog`, then `runbook://payments`.
2. **Tools:** call `check_service_health` with `payments`, `inventory` and `notifications`. You
   should get `up`, `degraded` and `down` (HTTP 503).
3. **Tools:** call `validate_payload` with `schema_id: incident-note` and an incomplete payload to
   see the `{field, reason}` errors.
4. Try `service_id: ../payments` or `http://169.254.169.254/` and watch it be rejected.

### HTTP mode locally

```bash
uv run opsbridge serve                  # 127.0.0.1:8000
curl http://127.0.0.1:8000/healthz      # {"status":"ok"}
curl http://127.0.0.1:8000/readyz       # {"status":"ready","services":3}
```

The MCP endpoint is `http://127.0.0.1:8000/mcp` (Inspector transport: "Streamable HTTP").

### Using it from an IDE client

```json
{
  "mcpServers": {
    "opsbridge": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/opsbridge-mcp", "opsbridge", "stdio"],
      "env": { "OPSBRIDGE_CATALOG_PATH": "/etc/opsbridge/catalog.json" }
    }
  }
}
```

## Docker

Multi-stage build: uv resolves `uv.lock` in the builder stage, and the runtime is
`python:3.12-slim` with only the virtual environment copied in. It runs as non-root UID 10001,
with no pip or uv in the final image and a stdlib `HEALTHCHECK` against `/healthz`.
`OPSBRIDGE_HTTP_HOST=0.0.0.0` is set in the image.

```bash
docker build -t opsbridge-mcp .
docker run --rm -p 8000:8000 opsbridge-mcp
curl http://localhost:8000/healthz
```

With your own catalog, behind a real hostname:

```bash
docker run --rm -p 8000:8000 \
  -v "$PWD/catalog.json:/etc/opsbridge/catalog.json:ro" \
  -e OPSBRIDGE_CATALOG_PATH=/etc/opsbridge/catalog.json \
  -e 'OPSBRIDGE_HTTP_ALLOWED_HOSTS=["ops.example.com"]' \
  opsbridge-mcp
```

`OPSBRIDGE_HTTP_ALLOWED_HOSTS` is a JSON list of extra `Host` values for `/mcp`. Each entry allows
that host on any port, plus `http(s)://` origins for it. Without it, requests through a proxy or
ingress that forwards `Host: ops.example.com` get `421`. The probes are not host-restricted, so
orchestrator health checks work regardless.

The image's entrypoint is `opsbridge`, so `docker run --rm -i opsbridge-mcp stdio` serves stdio
instead. The bundled sample catalog uses the reserved `.ops.example` domain, so its health checks
report `down` (DNS failure) until you mount a real catalog.

## Configuration

Settings are read from environment variables. An invalid value exits with code 2 before anything
starts serving.

| Variable | Default | Notes |
| --- | --- | --- |
| `OPSBRIDGE_CATALOG_PATH` | bundled sample | Catalog JSON (see below). |
| `OPSBRIDGE_ALLOW_PRIVATE_HOSTS` | `false` | Allow loopback/private catalog hosts. Metadata stays blocked. |
| `OPSBRIDGE_CONNECT_TIMEOUT_SECONDS` | `2.0` | 0–30. |
| `OPSBRIDGE_READ_TIMEOUT_SECONDS` | `5.0` | 0–60. |
| `OPSBRIDGE_MAX_RESPONSE_BYTES` | `65536` | Upstream body read cap. |
| `OPSBRIDGE_MAX_PAYLOAD_BYTES` | `32768` | `validate_payload` input cap. |
| `OPSBRIDGE_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`. |
| `OPSBRIDGE_HTTP_HOST` | `127.0.0.1` | `0.0.0.0` in the Docker image. |
| `OPSBRIDGE_HTTP_PORT` | `8000` | |
| `OPSBRIDGE_HTTP_ALLOWED_HOSTS` | `[]` | JSON list of extra hostnames allowed for `/mcp`. |

Catalog format (unknown keys are rejected):

```json
{
  "services": [
    {
      "id": "payments",
      "base_url": "https://payments.internal.example.com",
      "health_path": "/healthz",
      "summary": "Card authorization and settlement API."
    }
  ]
}
```

`base_url` must be an origin only (scheme, host, optional port). `health_path` must be an absolute
path with no `.`, `..`, `//`, query or fragment. Runbooks are bundled as
`src/opsbridge/data/runbooks/<service_id>.md`.

## Project layout

```text
src/opsbridge/
  config.py            Settings (pydantic-settings)
  catalog.py           Closed service catalog, validated at startup
  logging.py           JSON logs on stderr
  security/            identifiers, SSRF allowlist, redaction
  tools/               health.py, contracts.py
  resources/           runbooks.py
  server.py            create_server(): tools, resources, instructions
  http_app.py          FastAPI host: probes and the /mcp mount
  cli.py               opsbridge stdio | serve
  data/                sample catalog and runbooks
examples/              demo upstream, demo catalog, Inspector entry
tests/                 pytest suite
```
