"""Command line entry point.

Exit codes (see SPEC.md section 5):
  0  no critical alerts (warnings allowed)
  1  at least one critical alert
  2  the watcher itself is broken: inputs or config could not be read, or an
     unexpected error. A crash must never look like "there is a critical alert".
"""

from __future__ import annotations

import argparse
import sys
import traceback
from datetime import date
from pathlib import Path

from . import loaders
from .engine import infer_date, run_checks, window_for
from .models import CRITICAL, InputError
from .report import coverage, headline, write_reports

EXIT_OK, EXIT_CRITICAL, EXIT_BROKEN = 0, 1, 2


def _run(args) -> int:
    try:
        cfg = loaders.load_config(Path(args.config))
        inputs = loaders.load_inputs(Path(args.data))
        tz = cfg.report["utc_offset"]
        day = date.fromisoformat(args.date) if args.date else infer_date(inputs, tz)
        as_of = loaders.parse_time(args.as_of, "--as-of") if args.as_of else None
        window = window_for(day, tz, as_of)
    except (InputError, ValueError) as exc:
        print(f"growth-ops-watch: cannot read inputs: {exc}", file=sys.stderr)
        return EXIT_BROKEN

    result = run_checks(inputs, cfg, day, window)
    sources = [
        loaders.N8N_FILE, loaders.MAKE_FILE, loaders.CALCULATED_FILE, loaders.STATEMENT_FILE,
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
        help="ISO time to treat as 'now' when the day is not over yet, e.g. 2026-12-16T15:00:00Z",
    )
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except Exception as exc:  # noqa: BLE001 - any crash is "the watcher is broken", never exit 1
        traceback.print_exc(file=sys.stderr)
        print(f"growth-ops-watch: internal error, the watcher is broken: {exc!r}", file=sys.stderr)
        return EXIT_BROKEN


if __name__ == "__main__":
    sys.exit(main())
