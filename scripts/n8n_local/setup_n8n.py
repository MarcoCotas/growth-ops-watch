"""Prepare a fresh local n8n (started with start_n8n.py) for the live demo.

    python scripts/n8n_local/setup_n8n.py              # owner, API key, four workflows, all active
    python scripts/n8n_local/setup_n8n.py switch-off "Partner signups to CRM"

`setup` (the default):
  1. creates the instance owner (a local account in .n8n-local/, nothing online),
  2. creates a public API key and writes it with N8N_URL to .env (ignored by git; the key
     is never printed),
  3. creates and activates the four demo workflows below through the public API,
  4. writes config.n8n_local.toml with their workflow ids, ready for growth-ops-watch.

The workflows are small on purpose. Two are healthy, one fails on every run, one is slow
now and then. Their names follow the partner programme; every value in them is invented.

`switch-off NAME` deactivates one workflow, so it goes silent the way a flow switched off by
mistake does. Nothing errors; only missing_runs can see it.
"""

from __future__ import annotations

import argparse
import json
import secrets
import string
import sys
import time
import urllib.error
import urllib.request
import uuid
from http.cookiejar import CookieJar
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5678"
ENV_FILE = ROOT / ".env"
CONFIG_OUT = ROOT / "config.n8n_local.toml"
OWNER_EMAIL = "owner@growth-ops-watch.local"
DEAD_ENDPOINT = "http://127.0.0.1:5999/partner-levels"  # nothing listens on this port


def schedule(rule: dict, name: str = "Schedule") -> dict:
    return {
        "id": str(uuid.uuid4()), "name": name, "type": "n8n-nodes-base.scheduleTrigger",
        "typeVersion": 1.2, "position": [0, 0], "parameters": {"rule": {"interval": [rule]}},
    }


def set_fields(name: str, fields: dict[str, str]) -> dict:
    return {
        "id": str(uuid.uuid4()), "name": name, "type": "n8n-nodes-base.set", "typeVersion": 3.4,
        "position": [220, 0],
        "parameters": {
            "assignments": {"assignments": [
                {"id": str(uuid.uuid4()), "name": k, "value": v, "type": "string"} for k, v in fields.items()
            ]},
            "options": {},
        },
    }


def chain(name: str, nodes: list[dict]) -> dict:
    connections = {
        a["name"]: {"main": [[{"node": b["name"], "type": "main", "index": 0}]]} for a, b in zip(nodes, nodes[1:])
    }
    return {"name": name, "nodes": nodes, "connections": connections, "settings": {"executionOrder": "v1"}}


EVERY_MINUTE = {"field": "minutes", "minutesInterval": 1}

WORKFLOWS = [
    # Healthy, every minute. The one to switch off to show a silent flow.
    (chain("Partner signups to CRM", [
        schedule(EVERY_MINUTE),
        set_fields("Invented signup", {"partner": "PARC-DEMO-01", "coupon": "CUPOM-DEMO", "note": "invented data"}),
    ]), 1),
    # Fails on every run: calls an endpoint that does not exist.
    (chain("Coupon attribution sync", [
        schedule(EVERY_MINUTE),
        {
            "id": str(uuid.uuid4()), "name": "Fetch partner levels", "type": "n8n-nodes-base.httpRequest",
            "typeVersion": 4.2, "position": [220, 0],
            "parameters": {"url": DEAD_ENDPOINT, "options": {"timeout": 5000}},
        },
    ]), 1),
    # Usually 2 seconds; 30 seconds on every fifth minute.
    (chain("Commission statement build", [
        schedule(EVERY_MINUTE),
        {
            "id": str(uuid.uuid4()), "name": "Build statement", "type": "n8n-nodes-base.wait",
            "typeVersion": 1.1, "position": [220, 0], "webhookId": str(uuid.uuid4()),
            "parameters": {"resume": "timeInterval", "amount": "={{ $now.minute % 5 === 0 ? 30 : 2 }}",
                           "unit": "seconds"},
        },
    ]), 1),
    # Healthy, hourly.
    (chain("Partner level digest", [
        schedule({"field": "hours", "hoursInterval": 1, "triggerAtMinute": 0}),
        set_fields("Invented digest", {"report": "levels of invented partners"}),
    ]), 60),
]


class Session:
    """Cookie session for n8n's internal /rest endpoints, used only to set the instance up."""

    def __init__(self) -> None:
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.browser_id = str(uuid.uuid4())

    def call(self, method: str, path: str, body: dict | None = None, api_key: str | None = None) -> dict:
        headers = {"Content-Type": "application/json", "browser-id": self.browser_id}
        if api_key:
            headers["X-N8N-API-KEY"] = api_key
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=30) as resp:
                text = resp.read().decode()
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"{method} {path}: HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}")
        return json.loads(text) if text else {}


def _password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "Aa1" + "".join(secrets.choice(alphabet) for _ in range(21))


def _wait_for_n8n(s: Session) -> None:
    for _ in range(60):
        try:
            s.call("GET", "/healthz")
            return
        except (urllib.error.URLError, ConnectionError, OSError):
            time.sleep(2)
    raise SystemExit(f"n8n is not answering on {BASE}; start it with scripts/n8n_local/start_n8n.py")


def setup() -> int:
    s = Session()
    _wait_for_n8n(s)
    password = _password()
    s.call("POST", "/rest/owner/setup", {
        "email": OWNER_EMAIL, "firstName": "Demo", "lastName": "Owner", "password": password,
    })
    scopes = s.call("GET", "/rest/api-keys/scopes").get("data", [])
    created = s.call("POST", "/rest/api-keys", {"label": "growth-ops-watch", "expiresAt": None, "scopes": scopes})
    key = created.get("data", {}).get("rawApiKey") or created.get("data", {}).get("apiKey")
    if not key:
        raise SystemExit("n8n did not return an API key")
    ENV_FILE.write_text(
        f"N8N_URL={BASE}\nN8N_API_KEY={key}\nN8N_OWNER_EMAIL={OWNER_EMAIL}\nN8N_OWNER_PASSWORD={password}\n",
        encoding="utf-8",
    )
    print(f"Owner {OWNER_EMAIL} created; API key written to {ENV_FILE.name} (not shown).")

    flows = []
    for workflow, interval in WORKFLOWS:
        made = s.call("POST", "/api/v1/workflows", workflow, api_key=key)
        s.call("POST", f"/api/v1/workflows/{made['id']}/activate", api_key=key)
        flows.append((made["id"], workflow["name"], interval))
        print(f"  active: {workflow['name']} ({made['id']})")

    lines = [
        "# Written by scripts/n8n_local/setup_n8n.py for the local n8n instance. Thresholds as in config.toml.",
        (ROOT / "config.toml").read_text(encoding="utf-8").split("[[flows]]")[0].rstrip(),
        "",
    ]
    for wid, name, interval in flows:
        lines += ["[[flows]]", 'source = "n8n"', f'id = "{wid}"', f'name = "{name}"', f"interval_minutes = {interval}", ""]
    CONFIG_OUT.write_text("\n".join(lines), encoding="utf-8")
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    print(f"Wrote {CONFIG_OUT.name}. Let the workflows run for 20 minutes or more, then run the watcher:")
    print(f"  python -m growth_ops_watch --n8n-api --n8n-only --config {CONFIG_OUT.name} --since {since}")
    return 0


def switch_off(name: str) -> int:
    from growth_ops_watch.n8n_api import settings  # noqa: PLC0415 - needs ROOT on sys.path first

    base, key = settings(ENV_FILE)
    s = Session()
    workflows = s.call("GET", "/api/v1/workflows?limit=250", api_key=key).get("data", [])
    match = [w for w in workflows if w["name"] == name]
    if not match:
        raise SystemExit(f"no workflow named {name!r}")
    s.call("POST", f"/api/v1/workflows/{match[0]['id']}/deactivate", api_key=key)
    print(f"Switched off {name} ({match[0]['id']}) at {time.strftime('%H:%M:%S', time.gmtime())} UTC.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("action", nargs="?", default="setup", choices=["setup", "switch-off"])
    parser.add_argument("name", nargs="?", help="workflow name, for switch-off")
    args = parser.parse_args(argv)
    if args.action == "switch-off":
        if not args.name:
            parser.error("switch-off needs the workflow name")
        sys.path.insert(0, str(ROOT))
        return switch_off(args.name)
    return setup()


if __name__ == "__main__":
    sys.exit(main())
