"""Command line entry point.

Exit codes (see SPEC.md section 5):
  0  no critical alerts (warnings allowed)
  1  at least one critical alert
  2  inputs or config could not be read
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

from . import loaders
from .engine import infer_date, run_checks, window_for
from .models import CRITICAL, InputError
from .report import headline, write_reports

EXIT_OK, EXIT_CRITICAL, EXIT_INPUT_ERROR = 0, 1, 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="growth-ops-watch",
        description="Check automation runs and partner payouts for one day and write a report.",
    )
    parser.add_argument("--data", default="data", help="folder with the four input files (default: data)")
    parser.add_argument("--config", default="config.toml", help="config file (default: config.toml)")
    parser.add_argument("--out", default="alerts", help="where to write the reports (default: alerts)")
    parser.add_argument("--date", help="day to check, YYYY-MM-DD (default: day of the latest run)")
    parser.add_argument(
        "--as-of",
        help="ISO time to treat as 'now' when the day is not over yet, e.g. 2026-12-16T15:00:00Z",
    )
    args = parser.parse_args(argv)

    try:
        cfg = loaders.load_config(Path(args.config))
        inputs = loaders.load_inputs(Path(args.data))
        day = date.fromisoformat(args.date) if args.date else infer_date(inputs)
        as_of = loaders.parse_time(args.as_of, "--as-of") if args.as_of else None
    except (InputError, ValueError) as exc:
        print(f"growth-ops-watch: cannot read inputs: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    currency = cfg.report.get("currency_label", "USD")
    window = window_for(day, as_of)
    alerts = run_checks(inputs, cfg, window, currency=currency)
    sources = [loaders.N8N_FILE, loaders.MAKE_FILE, loaders.CALCULATED_FILE, loaders.STATEMENT_FILE]
    md_path, html_path = write_reports(Path(args.out), day, window, alerts, sources)

    print(f"growth-ops-watch {day.isoformat()}: {headline(alerts)}")
    for a in alerts:
        print(f"  [{a.severity.upper():8}] {a.check:22} {a.subject}: {a.summary}")
    print(f"Report: {md_path} and {html_path}")
    return EXIT_CRITICAL if any(a.severity == CRITICAL for a in alerts) else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
