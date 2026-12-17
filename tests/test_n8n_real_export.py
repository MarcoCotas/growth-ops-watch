"""The export from a real local n8n 2.50.15 instance (data/n8n_real/), read as the API returned it.

Four workflows ran for about 24 minutes on 2026-12-17. One called an endpoint that does not
exist, one waited 30 s on every fifth minute instead of 2 s, one was switched off at
11:10:06 UTC, one runs hourly. The watcher must report those three and nothing else.
"""

import json
from collections import Counter

from conftest import ROOT

from growth_ops_watch import cli

DATA = ROOT / "data" / "n8n_real"
CONFIG = str(ROOT / "config.n8n_real.toml")
ARGS = ["--n8n-only", "--data", str(DATA), "--config", CONFIG,
        "--since", "2026-12-17T10:56:41Z", "--as-of", "2026-12-17T11:21:29Z"]


def test_export_is_complete_and_has_no_key():
    payload = json.loads((DATA / "n8n_executions.json").read_text(encoding="utf-8"))
    assert payload["nextCursor"] is None
    assert len(payload["data"]) == 62
    assert len({e["id"] for e in payload["data"]}) == 62
    statuses = Counter(e["status"] for e in payload["data"])
    assert statuses == {"success": 38, "error": 24}
    for name in ("n8n_executions.json", "n8n_workflows.json"):
        text = (DATA / name).read_text(encoding="utf-8").lower()
        assert "api_key" not in text and "x-n8n-api-key" not in text


def test_real_export_reports_the_three_real_failures_and_nothing_else(tmp_path, capsys):
    code = cli.main([*ARGS, "--out", str(tmp_path)])
    out = capsys.readouterr().out
    alerts = [line for line in out.splitlines() if line.startswith("  [")]
    assert code == 1
    assert len(alerts) == 7
    assert "[CRITICAL] consecutive_failures   Coupon attribution sync (n8n): 24 failed runs in a row" in out
    assert "[CRITICAL] missing_runs           Partner signups to CRM (n8n): No run since 11:09 UTC" in out
    slow = [a for a in alerts if "slow_run" in a]
    assert len(slow) == 5 and all("Commission statement build" in a and "took 30 s" in a for a in slow)
    assert "Partner level digest" not in out
