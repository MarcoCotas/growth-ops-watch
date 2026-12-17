"""Start a local n8n for the live demo, reachable only from this computer.

    python scripts/n8n_local/start_n8n.py

n8n listens on 127.0.0.1:5678 and keeps its database in .n8n-local/ (ignored by git).
Telemetry, version checks and the template gallery are switched off so nothing is sent out.
Needs Node.js 24 or newer; npx downloads n8n the first time. Stop it with Ctrl+C.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
N8N_VERSION = "2.50.15"  # the version the export in data/n8n_real/ came from

ENV = {
    "N8N_USER_FOLDER": str(ROOT / ".n8n-local"),
    "N8N_LISTEN_ADDRESS": "127.0.0.1",
    "N8N_HOST": "127.0.0.1",
    "N8N_PORT": "5678",
    "N8N_PROTOCOL": "http",
    "N8N_SECURE_COOKIE": "false",          # plain http on localhost
    "N8N_DIAGNOSTICS_ENABLED": "false",
    "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
    "N8N_TEMPLATES_ENABLED": "false",
    "N8N_PERSONALIZATION_ENABLED": "false",
    "N8N_PUBLIC_API_DISABLED": "false",
    "EXECUTIONS_DATA_SAVE_ON_SUCCESS": "all",  # otherwise every healthy flow looks silent
    "EXECUTIONS_DATA_SAVE_ON_ERROR": "all",
    "GENERIC_TIMEZONE": "UTC",
}


def main() -> int:
    npx = shutil.which("npx")
    if not npx:
        print("npx not found: install Node.js 24 or newer first.", file=sys.stderr)
        return 2
    (ROOT / ".n8n-local").mkdir(exist_ok=True)
    env = {**os.environ, **ENV}
    print(f"Starting n8n {N8N_VERSION} on http://127.0.0.1:5678 (data in .n8n-local/). Ctrl+C stops it.")
    return subprocess.call([npx, "--yes", f"n8n@{N8N_VERSION}", "start"], env=env)


if __name__ == "__main__":
    sys.exit(main())
