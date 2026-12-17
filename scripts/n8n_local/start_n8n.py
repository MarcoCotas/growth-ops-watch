"""Start a local n8n for the live demo, reachable only from this computer.

    python scripts/n8n_local/start_n8n.py

The first run installs n8n into .n8n-local/app (a few minutes, about 1 GB). n8n then
listens on 127.0.0.1:5678 and keeps its database in .n8n-local/data. Both are ignored by git.
Telemetry, version checks and the template gallery are switched off so nothing is sent out.
Needs Node.js 24 or newer. Stop it with Ctrl+C.

Why not `npx n8n`: on Node 26 the plain install stops while compiling an optional Kafka
driver this demo never uses. Installing without build scripts and then building only the
SQLite driver n8n needs avoids that.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / ".n8n-local"
APP = BASE / "app"
N8N_VERSION = "2.50.15"  # the version the export in data/n8n_real/ came from

ENV = {
    "N8N_USER_FOLDER": str(BASE / "data"),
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


def _install(npm: str) -> None:
    APP.mkdir(parents=True, exist_ok=True)
    if not (APP / "package.json").exists():
        (APP / "package.json").write_text('{"name": "n8n-local", "private": true}\n', encoding="utf-8")
    print(f"Installing n8n {N8N_VERSION} into {APP} (first run only, a few minutes)...")
    subprocess.run([npm, "install", f"n8n@{N8N_VERSION}", "--ignore-scripts", "--no-audit", "--no-fund"],
                   cwd=APP, check=True)
    subprocess.run([npm, "rebuild", "sqlite3"], cwd=APP, check=True)


def main() -> int:
    node, npm = shutil.which("node"), shutil.which("npm")
    if not node or not npm:
        print("node and npm not found: install Node.js 24 or newer first.", file=sys.stderr)
        return 2
    entry = APP / "node_modules" / "n8n" / "bin" / "n8n"
    if not entry.exists():
        _install(npm)
    (BASE / "data").mkdir(parents=True, exist_ok=True)
    print(f"Starting n8n {N8N_VERSION} on http://127.0.0.1:5678 (data in .n8n-local/data). Ctrl+C stops it.")
    return subprocess.call([node, str(entry), "start"], env={**os.environ, **ENV})


if __name__ == "__main__":
    sys.exit(main())
