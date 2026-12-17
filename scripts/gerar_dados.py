"""Generate the sample data for growth-ops-watch.

Writes two days with a fixed random seed, so the files are identical on every run:

  data/            2026-12-16, with failures planted on purpose (see data/FALHAS_PLANTADAS.md)
  data/clean_day/  2026-12-15, a normal day that must produce no alerts

Both days also contain noise that must NOT alert: single failures below the
streak threshold, n8n executions waiting for input, a failed processor attempt
that was retried, and money differences below the thresholds.

Usage:  python scripts/gerar_dados.py [--out data]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

SEED = 42
PLANTED_DAY = date(2026, 12, 16)
CLEAN_DAY = date(2026, 12, 15)
N_PAYOUTS = 40

# Every failure planted in the dirty day. The tests assert that each one is
# reported with this check and severity, and that nothing else is reported.
PLANTED = [
    {
        "check": "consecutive_failures",
        "severity": "critical",
        "subject": "Partner payouts sync (n8n)",
        "what": "n8n workflow 102 fails at 20:00, 21:00, 22:00 and 23:00 and never recovers.",
    },
    {
        "check": "consecutive_failures",
        "severity": "warning",
        "subject": "Mercado Livre listings refresh (make)",
        "what": "Make scenario fails at 03:30, 04:30 and 05:30, then succeeds at 06:30.",
    },
    {
        "check": "missing_runs",
        "severity": "warning",
        "subject": "Seller signups to CRM (n8n)",
        "what": "n8n workflow 101 has no runs at 10:00, 11:00 and 12:00, then comes back at 13:00.",
    },
    {
        "check": "missing_runs",
        "severity": "critical",
        "subject": "Shopee orders import (make)",
        "what": "Make scenario runs until 18:05 and is silent for the rest of the day. No error is logged.",
    },
    {
        "check": "slow_run",
        "severity": "warning",
        "subject": "Seller signups to CRM (n8n)",
        "what": "The 15:00 run of n8n workflow 101 takes 30 minutes; its runs normally take 25 to 55 seconds.",
    },
    {
        "check": "duplicate_payout",
        "severity": "critical",
        "subject": "PO-20261216-007",
        "what": "Payout PO-20261216-007 appears twice in the processor statement, two minutes apart.",
    },
    {
        "check": "payout_unmatched",
        "severity": "critical",
        "subject": "PO-20261216-015",
        "what": "Payout PO-20261216-015 (1,840.00) is calculated by the app but never paid.",
    },
    {
        "check": "payout_unmatched",
        "severity": "warning",
        "subject": "PO-20261216-022",
        "what": "Payout PO-20261216-022 is calculated as 455.20 but paid as 545.20 (digits swapped).",
    },
    {
        "check": "payout_unmatched",
        "severity": "warning",
        "subject": "TX-9000500",
        "what": "Transaction TX-9000500 pays 320.00 against PO-20261216-041, which the app never calculated.",
    },
    {
        "check": "daily_total_mismatch",
        "severity": "critical",
        "subject": "daily payout total",
        "what": "Because of the rows above, the day's paid total does not match the calculated total.",
    },
]

NOISE = [
    "n8n workflow 101 fails once at 05:00 and succeeds at 06:00 (one failure, below the streak threshold of 3).",
    "n8n workflow 102 fails at 03:00 and 04:00 and succeeds at 05:00 (two failures, below the threshold).",
    "n8n workflow 103 has an execution in status `waiting` at 07:30 (waiting for approval, not a failure).",
    "Partner onboarding emails (Make) runs only when a partner signs up, so it has long quiet periods. It has no schedule.",
    "Payout PO-...-003 has a `failed` processor attempt followed by a `paid` retry. Only the paid row counts.",
    "Payout PO-20261216-030 is calculated as 120.00 and paid as 119.60 (difference 0.40, below the 50.00 threshold).",
    "Payout PO-20261216-033 (12.50) is calculated but not paid (below the 50.00 threshold).",
]


def _utc(day: date, hour: int, minute: int = 0, second: float = 0) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=timezone.utc) + timedelta(
        hours=hour, minutes=minute, seconds=second
    )


def _n8n_ts(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_day(day: date, planted: bool, seed: int = SEED) -> dict[str, str]:
    """Return {filename: file content} for one day."""
    rng = random.Random(f"{seed}-{day.isoformat()}")

    # ---- n8n -------------------------------------------------------------
    n8n = []  # (workflowId, status, start, stop)

    for h in range(24):
        if planted and h in (10, 11, 12):
            continue  # planted: Seller signups silent for 3 hours
        start = _utc(day, h, 0, rng.uniform(0.2, 90))
        status = "error" if h == 5 else "success"  # noise: one isolated failure
        dur = rng.uniform(3, 8) if status == "error" else rng.uniform(25, 55)
        if planted and h == 15:
            dur = 1800 + rng.uniform(0, 30)  # planted: slow run
        n8n.append(("101", status, start, start + timedelta(seconds=dur)))

    for h in range(24):
        start = _utc(day, h, 1, rng.uniform(0.2, 40))
        status = "success"
        if h in (3, 4):
            status = "error"  # noise: two failures, then recovers
        if planted and h >= 20:
            status = "error"  # planted: failing until the end of the day
        dur = rng.uniform(4, 12) if status == "error" else rng.uniform(60, 120)
        n8n.append(("102", status, start, start + timedelta(seconds=dur)))

    start = _utc(day, 7, 0, rng.uniform(0.2, 5))
    n8n.append(("103", "success", start, start + timedelta(seconds=rng.uniform(180, 240))))
    n8n.append(("103", "waiting", _utc(day, 7, 30, 2.5), None))  # noise: waiting for approval

    n8n.sort(key=lambda r: r[2])
    base_id = 48210 if planted else 47180
    executions = []
    for i, (wf, status, start, stop) in enumerate(n8n):
        executions.append(
            {
                "id": str(base_id + i),
                "finished": status == "success",
                "mode": "trigger",
                "retryOf": None,
                "retrySuccessId": None,
                "startedAt": _n8n_ts(start),
                "stoppedAt": _n8n_ts(stop),
                "workflowId": wf,
                "waitTill": None,
                "status": status,
            }
        )
    executions.reverse()  # the n8n API lists newest first
    n8n_json = json.dumps({"data": executions, "nextCursor": None}, indent=2) + "\n"

    # ---- Make ------------------------------------------------------------
    make = []  # (scenario, status, operations, start)
    for h in range(24):
        if planted and h > 18:
            continue  # planted: Shopee import goes silent after 18:05
        make.append(("Shopee orders import", "success", rng.randint(200, 900), _utc(day, h, 5, rng.uniform(0, 60))))
    for h in range(24):
        status = "error" if planted and h in (3, 4, 5) else "success"
        ops = rng.randint(1, 4) if status == "error" else rng.randint(400, 1600)
        make.append(("Mercado Livre listings refresh", status, ops, _utc(day, h, 30, rng.uniform(0, 60))))
    for _ in range(9):
        make.append(
            ("Partner onboarding emails", "success", rng.randint(3, 8),
             _utc(day, rng.randint(8, 21), rng.randint(0, 59), rng.uniform(0, 59)))
        )
    make.sort(key=lambda r: r[3])
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["scenario", "run_id", "status", "operations", "started_at"])
    run_base = 7700000 if planted else 7600000
    for i, (scenario, status, ops, start) in enumerate(make):
        w.writerow([scenario, f"{run_base + i}", status, ops, _iso(start)])
    make_csv = buf.getvalue()

    # ---- money -----------------------------------------------------------
    tag = day.strftime("%Y%m%d")
    period_end = (day - timedelta(days=1)).isoformat()
    payouts = []
    for n in range(1, N_PAYOUTS + 1):
        amount = Decimal(rng.randint(8000, 250000)) / 100
        payouts.append([f"PO-{tag}-{n:03d}", f"P-{1000 + n}", amount])
    if planted:
        payouts[15 - 1][2] = Decimal("1840.00")
        payouts[22 - 1][2] = Decimal("455.20")
        payouts[30 - 1][2] = Decimal("120.00")
        payouts[33 - 1][2] = Decimal("12.50")

    calc = io.StringIO()
    w = csv.writer(calc, lineterminator="\n")
    w.writerow(["payout_id", "partner_id", "amount", "currency", "period_end"])
    for pid, partner, amount in payouts:
        w.writerow([pid, partner, f"{amount:.2f}", "USD", period_end])

    stmt_rows = []  # (tx, payout_id, partner, amount, paid_at, status)
    tx = 9000000 if planted else 8000000
    pay_time = _utc(day, 9, 0)
    for n, (pid, partner, amount) in enumerate(payouts, start=1):
        pay_time += timedelta(seconds=rng.randint(20, 90))
        if n == 3:  # noise: failed attempt, then a successful retry
            tx += 1
            stmt_rows.append((f"TX-{tx}", pid, partner, amount, pay_time, "failed"))
            pay_time += timedelta(minutes=5)
        if planted and n in (15, 33):
            continue  # not paid
        paid_amount = amount
        if planted and n == 22:
            paid_amount = Decimal("545.20")
        if planted and n == 30:
            paid_amount = Decimal("119.60")
        tx += 1
        stmt_rows.append((f"TX-{tx}", pid, partner, paid_amount, pay_time, "paid"))
        if planted and n == 7:  # duplicate
            tx += 1
            stmt_rows.append((f"TX-{tx}", pid, partner, paid_amount, pay_time + timedelta(minutes=2), "paid"))
    if planted:
        stmt_rows.append(
            ("TX-9000500", f"PO-{tag}-041", "P-1041", Decimal("320.00"), pay_time + timedelta(minutes=14), "paid")
        )

    stmt = io.StringIO()
    w = csv.writer(stmt, lineterminator="\n")
    w.writerow(["transaction_id", "payout_id", "partner_id", "amount", "currency", "paid_at", "status"])
    for t, pid, partner, amount, paid_at, status in stmt_rows:
        w.writerow([t, pid, partner, f"{amount:.2f}", "USD", _iso(paid_at), status])

    return {
        "n8n_executions.json": n8n_json,
        "make_runs.csv": make_csv,
        "payouts_calculated.csv": calc.getvalue(),
        "processor_statement.csv": stmt.getvalue(),
    }


def planted_doc() -> str:
    lines = [
        "# FALHAS_PLANTADAS (planted failures)",
        "",
        f"Generated by `scripts/gerar_dados.py` (seed {SEED}). Do not edit by hand; rerun the script.",
        "",
        f"The files in `data/` describe {PLANTED_DAY.isoformat()}. The failures below were put there on",
        "purpose. `tests/test_planted.py` checks that each one is reported with the check and severity",
        "shown, and that nothing else is reported.",
        "",
        "| # | Check | Severity | About | What was planted |",
        "|---|---|---|---|---|",
    ]
    for i, p in enumerate(PLANTED, start=1):
        lines.append(f"| {i} | `{p['check']}` | {p['severity']} | {p['subject']} | {p['what']} |")
    lines += [
        "",
        "## Noise that must NOT alert",
        "",
        "These are normal things a real day contains. A watcher that alerts on them would be ignored within a week.",
        "",
    ]
    lines += [f"- {n}" for n in NOISE]
    lines += [
        "",
        f"`data/clean_day/` describes {CLEAN_DAY.isoformat()}: the same flows and partners, the same kind of",
        "noise, and no planted failures. It must produce zero alerts.",
        "",
    ]
    return "\n".join(lines)


def write_day(folder: Path, files: dict[str, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (folder / name).write_text(content, encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default="data", help="output folder (default: data)")
    args = parser.parse_args()
    out = Path(args.out)
    write_day(out, build_day(PLANTED_DAY, planted=True))
    write_day(out / "clean_day", build_day(CLEAN_DAY, planted=False))
    (out / "FALHAS_PLANTADAS.md").write_text(planted_doc(), encoding="utf-8", newline="\n")
    print(f"Wrote {PLANTED_DAY} (planted failures) to {out}/ and {CLEAN_DAY} (clean) to {out / 'clean_day'}/")


if __name__ == "__main__":
    main()
