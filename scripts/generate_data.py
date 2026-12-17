"""Generate the sample data for growth-ops-watch.

Writes two days with a fixed random seed, so the files are identical on every run:

  data/            2026-12-16, with failures planted on purpose (see data/PLANTED_FAILURES.md)
  data/clean_day/  2026-12-15, a normal day that must produce no alerts

Both days also contain noise that must NOT alert: single failures below the
streak threshold, a failed n8n execution that a retry completed, executions
waiting for input, a scenario edit in the Make log, a failed processor attempt
that was retried, and money differences below the thresholds.

Usage:  python scripts/generate_data.py [--out data]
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
FEE = Decimal("2.00")
FEE_FROM = 11  # planted: payouts from this number on lose FEE at the processor

# n8n 1.x workflow ids are 16 character strings; Make scenario ids are integers.
WF_SIGNUPS = "kR8vN2pXq4LmT7sA"
WF_STOCK = "Hc5wJ9tYb3EuF6gZ"
WF_KPI = "pD2xM7kQr9VnW4hS"
SC_SHOPEE = 4281157
SC_MELI = 4281163
SC_ONBOARDING = 4290032

# Every failure planted in the dirty day. The tests assert that each one is
# reported with this check and severity, and that nothing else is reported.
PLANTED = [
    {
        "check": "consecutive_failures",
        "severity": "critical",
        "subject": "Marketplace stock sync (n8n)",
        "what": "n8n workflow Marketplace stock sync fails at 20:00, 21:00, 22:00 and 23:00 and never recovers.",
    },
    {
        "check": "consecutive_failures",
        "severity": "warning",
        "subject": "Mercado Livre listings refresh (make)",
        "what": "Make scenario fails (status 3) at 03:30, 04:30 and 05:30, then succeeds at 06:30.",
    },
    {
        "check": "missing_runs",
        "severity": "warning",
        "subject": "Seller signups to CRM (n8n)",
        "what": "n8n workflow Seller signups to CRM has no runs at 10:00, 11:00 and 12:00, then comes back at 13:00.",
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
        "what": "The 15:00 run of Seller signups to CRM takes 30 minutes; its runs normally take 25 to 55 seconds.",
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
        "what": (
            f"From payout {FEE_FROM:03d} on, the processor takes a {FEE} fee off every payment. Each row is "
            f"only {FEE} short, far below the 50.00 per-payout threshold, so only the daily total can see it: "
            "together with the noise below, more than 50.00 is missing that no other alert explains."
        ),
    },
]

NOISE = [
    "Seller signups to CRM fails at 05:00; a retry at 05:12 completes it (n8n sets `retrySuccessId` on the failed execution).",
    "Marketplace stock sync fails at 03:00 and 04:00 and succeeds at 05:00 (two failures, below the threshold of 3).",
    "Daily KPI digest has an execution in status `waiting` at 07:30 (waiting for approval, not a failure).",
    "The Make log of Mercado Livre listings refresh has a `modify` row at 14:12 (someone edited the scenario). It is not an execution.",
    "Partner onboarding emails (Make) runs only when a partner signs up, so it has long quiet periods. It has no schedule; it only needs one run a day.",
    "Payout ...-003 has a `failed` processor attempt followed by a `paid` retry. Only the paid row counts.",
    "Payout ...-030 is calculated as 120.00 and paid as 119.60 (difference 0.40, below the 50.00 threshold).",
    "Payout ...-033 (12.50) is calculated but not paid (below the 50.00 threshold).",
    "Together the last two leave 12.90 that no alert explains, below the 50.00 the daily total allows.",
]


def _utc(day: date, hour: int, minute: int = 0, second: float = 0) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=timezone.utc) + timedelta(
        hours=hour, minutes=minute, seconds=second
    )


def _ms_ts(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_day(day: date, planted: bool, seed: int = SEED) -> dict[str, str]:
    """Return {filename: file content} for one day."""
    rng = random.Random(f"{seed}-{day.isoformat()}")

    # ---- n8n -------------------------------------------------------------
    n8n = []  # (workflowId, status, start, stop, mode)

    for h in range(24):
        if planted and h in (10, 11, 12):
            continue  # planted: Seller signups silent for 3 hours
        start = _utc(day, h, 0, rng.uniform(0.2, 90))
        status = "error" if h == 5 else "success"  # noise: one failure, retried below
        dur = rng.uniform(3, 8) if status == "error" else rng.uniform(25, 55)
        if planted and h == 15:
            dur = 1800 + rng.uniform(0, 30)  # planted: slow run
        n8n.append((WF_SIGNUPS, status, start, start + timedelta(seconds=dur), "trigger"))
    retry_start = _utc(day, 5, 12, rng.uniform(0, 30))
    n8n.append((WF_SIGNUPS, "success", retry_start, retry_start + timedelta(seconds=rng.uniform(25, 55)), "retry"))

    for h in range(24):
        start = _utc(day, h, 1, rng.uniform(0.2, 40))
        status = "success"
        if h in (3, 4):
            status = "error"  # noise: two failures, then recovers
        if planted and h >= 20:
            status = "error"  # planted: failing until the end of the day
        dur = rng.uniform(4, 12) if status == "error" else rng.uniform(60, 120)
        n8n.append((WF_STOCK, status, start, start + timedelta(seconds=dur), "trigger"))

    start = _utc(day, 7, 0, rng.uniform(0.2, 5))
    n8n.append((WF_KPI, "success", start, start + timedelta(seconds=rng.uniform(180, 240)), "trigger"))
    n8n.append((WF_KPI, "waiting", _utc(day, 7, 30, 2.5), None, "trigger"))  # noise: waiting for approval

    n8n.sort(key=lambda r: r[2])
    base_id = 48210 if planted else 47180
    executions = []
    for i, (wf, status, start, stop, mode) in enumerate(n8n):
        executions.append(
            {
                "id": str(base_id + i),
                "finished": status == "success",
                "mode": mode,
                "retryOf": None,
                "retrySuccessId": None,
                "startedAt": _ms_ts(start),
                "stoppedAt": _ms_ts(stop),
                "workflowId": wf,
                "waitTill": None,
                "status": status,
            }
        )
    failed = next(e for e in executions if e["workflowId"] == WF_SIGNUPS and e["status"] == "error")
    retry = next(e for e in executions if e["mode"] == "retry")
    retry["retryOf"] = failed["id"]
    failed["retrySuccessId"] = retry["id"]
    executions.reverse()  # the n8n API lists newest first
    n8n_json = json.dumps({"data": executions, "nextCursor": None}, indent=2) + "\n"

    # ---- Make ------------------------------------------------------------
    make: dict[int, list] = {SC_SHOPEE: [], SC_MELI: [], SC_ONBOARDING: []}  # scenario -> (start, status, ms, ops, instant)
    for h in range(24):
        if planted and h > 18:
            continue  # planted: Shopee import goes silent after 18:05
        make[SC_SHOPEE].append((_utc(day, h, 5, rng.uniform(0, 60)), 1, rng.randint(20000, 60000), rng.randint(200, 900), False))
    for h in range(24):
        status = 3 if planted and h in (3, 4, 5) else 1
        ms = rng.randint(1000, 3000) if status == 3 else rng.randint(30000, 90000)
        ops = rng.randint(1, 4) if status == 3 else rng.randint(400, 1600)
        make[SC_MELI].append((_utc(day, h, 30, rng.uniform(0, 60)), status, ms, ops, False))
    for _ in range(9):
        make[SC_ONBOARDING].append(
            (_utc(day, rng.randint(8, 21), rng.randint(0, 59), rng.uniform(0, 59)), 1,
             rng.randint(2000, 6000), rng.randint(3, 8), True)
        )
    logs_by_scenario = {}
    for scenario, rows in make.items():
        logs = []
        for start, status, ms, ops, instant in rows:
            logs.append(
                {
                    "id": f"{rng.getrandbits(128):032x}",
                    "type": "auto",
                    "instant": instant,
                    "timestamp": _ms_ts(start),
                    "status": status,
                    "duration": ms,
                    "operations": ops,
                    "transfer": rng.randint(500, 90000),
                }
            )
        if scenario == SC_MELI:  # noise: a scenario edit, not an execution
            logs.append({"id": f"{rng.getrandbits(128):032x}", "type": "modify", "timestamp": _ms_ts(_utc(day, 14, 12, 7))})
        logs.sort(key=lambda log: log["timestamp"], reverse=True)  # newest first, like the API
        logs_by_scenario[str(scenario)] = {"scenarioLogs": logs, "pg": {"sortDir": "desc", "limit": 1000}}
    make_json = json.dumps(logs_by_scenario, indent=2) + "\n"

    # ---- money -----------------------------------------------------------
    tag = day.strftime("%Y%m%d")
    period_end = (day - timedelta(days=1)).isoformat()
    payouts = []
    for n in range(1, N_PAYOUTS + 1):
        amount = Decimal(rng.randint(8000, 250000)) / 100
        payouts.append([f"PO-{tag}-{n:03d}", f"P-{1000 + n}", amount])
    payouts[30 - 1][2] = Decimal("120.00")  # noise
    payouts[33 - 1][2] = Decimal("12.50")  # noise
    if planted:
        payouts[15 - 1][2] = Decimal("1840.00")
        payouts[22 - 1][2] = Decimal("455.20")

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
        if n == 33 or (planted and n == 15):
            continue  # not paid
        paid_amount = amount
        if n == 30:
            paid_amount = Decimal("119.60")  # noise
        if planted and n == 22:
            paid_amount = Decimal("545.20")
        if planted and n >= FEE_FROM:
            paid_amount -= FEE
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
        "make_scenario_logs.json": make_json,
        "payouts_calculated.csv": calc.getvalue(),
        "processor_statement.csv": stmt.getvalue(),
    }


def planted_doc() -> str:
    lines = [
        "# Planted failures",
        "",
        f"Generated by `scripts/generate_data.py` (seed {SEED}). Do not edit by hand; rerun the script.",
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
    (out / "PLANTED_FAILURES.md").write_text(planted_doc(), encoding="utf-8", newline="\n")
    print(f"Wrote {PLANTED_DAY} (planted failures) to {out}/ and {CLEAN_DAY} (clean) to {out / 'clean_day'}/")


if __name__ == "__main__":
    main()
