"""Module-level server for ``uv run mcp dev examples/inspector_server.py``.

``mcp dev`` imports this file and looks for a global named ``mcp``. It cannot forward
environment variables, so this entry defaults to the loopback demo catalog. Any OPSBRIDGE_*
variable that is set still wins. This file lives outside ``src/opsbridge`` because ``mcp dev``
puts the file's directory on sys.path, where ``opsbridge/logging.py`` would shadow the stdlib.
"""

import os
from pathlib import Path

from opsbridge.config import Settings
from opsbridge.logging import configure_logging
from opsbridge.server import create_server

_DEMO_DEFAULTS: dict[str, object] = {
    "catalog_path": Path(__file__).with_name("demo-catalog.json"),
    "allow_private_hosts": True,
}

settings = Settings(
    **{k: v for k, v in _DEMO_DEFAULTS.items() if f"OPSBRIDGE_{k.upper()}" not in os.environ}
)
configure_logging(settings.log_level, include_root=True)
mcp = create_server(settings)
