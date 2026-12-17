"""Command line entry point.

Exit codes (see SPEC.md section 5):
  0  no critical alerts (warnings allowed)
  1  at least one critical alert
  2  the watcher itself is broken: inputs or config could not be read, or an
     unexpected error. A crash must never look like "there is a critical alert".
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from datetime import date, datetime, timezone
from pathlib import Path

from . import loaders, n8n_api
from .engine import SEEN_FILE, SEVERITY_RANK, infer_date, mark_repeats, run_checks, window_for
from .models import CRITICAL, InputError
from .report import coverage, headline, write_reports

EXIT_OK, EXIT_CRITICAL, EXIT_BROKEN = 0, 1, 2


def _run(args) -> int:
    try:
        cfg = loaders.load_config(Path(args.config))
        n8n_runs = None
        if args.n8n_api:
            base_url, key = n8n_api.settings(Path(args.env_file))
            payload, pages = n8n_api.fetch_executions(base_url, key)
            n8n_runs = loaders.parse_n8n(payload, f"n8n API {base_url}")
            print(f"Read {len(payload['data'])} executions in {pages} page{'' if pages == 1 else 's'} from {base_url}/api/v1/executions")
        inputs = loaders.load_inputs(Path(args.data), n8n_only=args.n8n_only, n8n_runs=n8n_runs)
        tz = cfg.report["utc_offset"]
        day = date.fromisoformat(args.date) if args.date else infer_date(inputs, tz)
        as_of = loaders.parse_time(args.as_of, "--as-of") if args.as_of else None
        if as_of is None and args.n8n_api:
            # Read live and the day is not over: check up to now, not to midnight, or every
            # flow would look silent for the rest of the day.
            now = datetime.now(timezone.utc)
            if now.astimezone(tz).date() == day:
                as_of = now
        since = loaders.parse_time(args.since, "--since") if args.since else None
        window = window_for(day, tz, as_of, since)
    except (InputError, ValueError) as exc:
        print(f"growth-ops-watch: cannot read inputs: {exc}", file=sys.stderr)
        return EXIT_BROKEN

    result = run_checks(inputs, cfg, day, window, n8n_only=args.n8n_only)
    if "partner_commissions" in result.ran and not args.no_memory:
        seen_path = Path(args.out) / SEEN_FILE
        try:
            seen = json.loads(seen_path.read_text(encoding="utf-8")) if seen_path.exists() else {}
            if not isinstance(seen, dict):
                raise ValueError("expected an object")
        except ValueError as exc:
            print(f"growth-ops-watch: cannot read {seen_path}: {exc}", file=sys.stderr)
            return EXIT_BROKEN
        seen = mark_repeats(result.alerts, seen, day)
        seen_path.parent.mkdir(parents=True, exist_ok=True)
        seen_path.write_text(json.dumps(seen, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        result.alerts.sort(key=lambda a: SEVERITY_RANK.get(a.severity, 9))  # stable: keeps the check order
    n8n_source = "n8n API GET /api/v1/executions (every page)" if args.n8n_api else loaders.N8N_FILE
    sources = [n8n_source] if args.n8n_only else [
        n8n_source, loaders.MAKE_FILE, loaders.CALCULATED_FILE, loaders.STATEMENT_FILE,
        loaders.SUBSCRIPTIONS_FILE, loaders.COMMISSIONS_FILE,
    ]
    md_path, html_path = write_reports(
        Path(args.out), day, window, result.alerts, sources, result.ran, result.skipped
    )

    print(f"growth-ops-watch {day.isoformat()}: {headline(result.alerts)}")
    for a in result.alerts:
        print(f"  [{a.severity.upper():8}] {a.check:22} {a.subject}: {a.summary}")
    for line in coverage(result.ran, result.skipped)[1:]:
        print(f"  {line}")
    print(f"Report: {md_path} and {html_path}")
    return EXIT_CRITICAL if any(a.severity == CRITICAL for a in result.alerts) else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="growth-ops-watch",
        description="Check automation runs and partner payouts for one day and write a report.",
    )
    parser.add_argument("--data", default="data", help="folder with the six input files (default: data)")
    parser.add_argument("--config", default="config.toml", help="config file (default: config.toml)")
    parser.add_argument("--out", default="alerts", help="where to write the reports (default: alerts)")
    parser.add_argument("--date", help="day to check, YYYY-MM-DD (default: the day with the most runs)")
    parser.add_argument(
        "--as-of",
        help="ISO time to treat as 'now' when the day is not over yet, e.g. 2026-12-16T15:00:00Z "
        "(with --n8n-api on today's date: the current time)",
    )
    parser.add_argument(
        "--since",
        help="ISO time the window starts instead of midnight, when nothing ran before it "
        "(e.g. an n8n instance started that day)",
    )
    parser.add_argument(
        "--n8n-api", action="store_true",
        help="read n8n executions from the instance's REST API (N8N_URL and N8N_API_KEY in .env) "
        "instead of the n8n file",
    )
    parser.add_argument(
        "--n8n-only", action="store_true",
        help="check only the n8n flows; Make, payouts and commissions are not read",
    )
    parser.add_argument(
        "--no-memory", action="store_true",
        help=f"do not read or write {SEEN_FILE} in the --out folder: every commission error is critical "
        "again, even if an earlier day already reported it",
    )
    parser.add_argument("--env-file", default=".env", help="file with N8N_URL and N8N_API_KEY (default: .env)")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except Exception as exc:  # noqa: BLE001 - any crash is "the watcher is broken", never exit 1
        traceback.print_exc(file=sys.stderr)
        print(f"growth-ops-watch: internal error, the watcher is broken: {exc!r}", file=sys.stderr)
        return EXIT_BROKEN


if __name__ == "__main__":
    sys.exit(main())
