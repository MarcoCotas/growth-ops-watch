"""Generate the sample data for growth-ops-watch.

Writes two days with a fixed random seed, so the files are identical on every run:

  data/            2026-12-16, with failures planted on purpose (see data/PLANTED_FAILURES.md)
  data/clean_day/  2026-12-15, a normal day that must produce no alerts

Both days also contain noise that must NOT alert: single failures below the
streak threshold, a failed n8n execution that a retry completed, executions
waiting for input, a scenario edit in the Make log, a failed processor attempt
that was retried, and money differences below the thresholds.

Both days also carry the November 2026 partner commissions (BRL) of an invented set
of partners in the JoomPulse partner programme: the subscriptions they brought in
and the commission lines paid for November. Only the level table and the rules come
from the programme's public page (docs/joompulse-partner-rules.md); every partner,
coupon, plan, price and amount is invented.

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

# The partner programme levels, from docs/joompulse-partner-rules.md. Written out here
# again on purpose: the generator does not import the watcher, so a bug in one is not
# copied into the other. (level, reached at this revenue in BRL, rate)
JP_LEVELS = [
    (1, 0, "0.20"), (2, 6000, "0.20"), (3, 6000, "0.25"), (4, 15000, "0.30"), (5, 40000, "0.35"),
    (6, 100000, "0.40"), (7, 250000, "0.45"), (8, 500000, "0.50"), (9, 1000000, "0.50"),
]
# Invented plans and monthly prices. JoomPulse prices are not on the partner page.
PLANS = [("Start", Decimal("150.00")), ("Pro", Decimal("300.00")), ("Ultra", Decimal("500.00"))]
COMMISSION_PERIOD = "2026-11"
COMMISSION_PAID_AT = "2026-12-05T12:00:00Z"

PLANTED += [
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "partner PARC-05, 2026-11: should have moved up a level",
        "what": (
            "PARC-05's subscribers had paid R$ 36,600.00 by the end of September and R$ 40,750.00 by the end of "
            "October, so November is level 5 (35%). November was paid at level 4 (30%)."
        ),
    },
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "partner PARC-07, 2026-11: wrong level applied",
        "what": "PARC-07 is at level 3 (R$ 8,900.00 of revenue, 25%) but November was paid at level 5 (35%).",
    },
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "partner PARC-08, 2026-11: commission on a subscription that paid nothing",
        "what": "Subscription SUB-0803 was cancelled on 2026-10-18, so it was not charged in November, but November commission was paid on it.",
    },
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "coupon CUPOM-09",
        "what": "Subscription SUB-1091 belongs to PARC-10 but carries PARC-09's coupon CUPOM-09.",
    },
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "partner PARC-11, 2026-11: commission not paid",
        "what": "PARC-11's subscriptions were charged in November and no commission line was paid for the partner at all.",
    },
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "partner PARC-13, 2026-11: amount does not match base x rate",
        "what": "SUB-1301 (Ultra, R$ 500.00 at 25%) should pay R$ 125.00; the line pays R$ 152.00 (digits swapped). Level and rate on the line are right.",
    },
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "partner PARC-14, 2026-11: base does not match the charge",
        "what": "SUB-1402 is a Pro subscription charged R$ 300.00 in November; its line uses a base of R$ 500.00 (the Ultra price). Rate and arithmetic are right.",
    },
    {
        "check": "partner_commissions",
        "severity": "critical",
        "subject": "partner PARC-15, 2026-11: paid twice for the same subscription",
        "what": "SUB-1501 has two identical commission lines for November.",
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
    "Partner commissions: PARC-03's subscribers had paid exactly R$ 15,000.00 before November, the point where the page's level 3 range ends and level 4 begins. November was paid at level 3 (25%); the page allows either.",
    "Partner commissions: subscription SUB-0490 was cancelled on 2026-12-03, after its November charge. Its status is `cancelled` today, and its November commission is still owed and paid.",
    "Partner commissions: subscription SUB-0690 was cancelled on 2026-09-12. It has no November charge and no November commission line.",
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

    subs_json, commissions_csv = build_commissions(day, planted, seed)
    return {
        "n8n_executions.json": n8n_json,
        "make_scenario_logs.json": make_json,
        "payouts_calculated.csv": calc.getvalue(),
        "processor_statement.csv": stmt.getvalue(),
        "subscriptions.json": subs_json,
        "partner_commissions_paid.csv": commissions_csv,
    }


def _months_later(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    year, month = d.year + y, m + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(d.day, last))


def _charges(sub: dict, before: date) -> int:
    """How many monthly charges a subscription had before a date."""
    start = date.fromisoformat(sub["started_on"])
    stop = date.fromisoformat(sub["cancelled_on"]) if sub["cancelled_on"] else None
    n = 0
    while True:
        c = _months_later(start, n)
        if c >= before or (stop and c >= stop):
            return n
        n += 1


def _level_for(revenue: Decimal) -> tuple[int, Decimal]:
    level, rate = 1, Decimal("0.20")
    for lv, from_brl, r in JP_LEVELS:
        if revenue >= from_brl:
            level, rate = lv, Decimal(r)
    return level, rate


def build_commissions(day: date, planted: bool, seed: int = SEED) -> tuple[str, str]:
    """The partners' subscriptions and the commission paid for November 2026.

    A separate random stream, so adding this did not change the other files.
    """
    rng = random.Random(f"{seed}-{day.isoformat()}-commissions")
    period_start = date(2026, 11, 1)
    period_end = date(2026, 12, 1)
    exported = day - timedelta(days=1)
    subs = []

    def add(partner: str, n: int, plan: int, started: date, cancelled: date | None = None, coupon: str | None = None):
        name, price = PLANS[plan]
        subs.append({
            "subscription_id": f"SUB-{partner[-2:]}{n:02d}",
            "partner_id": partner,
            "coupon": coupon or f"CUPOM-{partner[-2:]}",
            "customer_id": f"CLI-{rng.randint(10000, 99999)}",
            "plan": name,
            "monthly_amount_brl": f"{price:.2f}",
            "status": "cancelled" if cancelled else "active",
            "started_on": started.isoformat(),
            "cancelled_on": cancelled.isoformat() if cancelled else None,
        })

    # Partners with random histories. Each is a few dozen subscriptions over the last 16 months.
    for p in (1, 2, 4, 6, 9, 10, 12):
        partner = f"PARC-{p:02d}"
        for n in range(1, rng.randint(4, 30) + 1):
            started = date(2025, 8, 1) + timedelta(days=rng.randint(0, 470))  # up to 2026-11-14
            cancelled = None
            if rng.random() < 0.25:
                cancelled = started + timedelta(days=rng.randint(20, 400))
                if cancelled > exported:
                    cancelled = None
            add(partner, n, rng.randrange(3), started, cancelled)
    # Fixed partners, so the planted failures and the noise sit exactly where they should.
    for n in range(1, 4):  # PARC-03: 3 Ultra x 10 charges (Jan to Oct) = exactly R$ 15,000.00 before November
        add("PARC-03", n, 2, date(2026, 1, 15))
    for n in range(1, 9):  # PARC-05: 8 Ultra from January plus 1 Start from June: R$ 40,750.00 before November
        add("PARC-05", n, 2, date(2026, 1, 10))
    add("PARC-05", 9, 0, date(2026, 6, 10))
    add("PARC-07", 1, 1, date(2026, 2, 3))  # PARC-07: R$ 8,900.00 before November, level 3
    add("PARC-07", 2, 1, date(2026, 2, 3))
    add("PARC-07", 3, 2, date(2026, 4, 20))
    add("PARC-08", 1, 1, date(2026, 3, 5))
    add("PARC-08", 2, 0, date(2026, 5, 22))
    add("PARC-08", 3, 2, date(2026, 3, 5), cancelled=date(2026, 10, 18))
    for n in range(1, 4):
        add("PARC-11", n, rng.randrange(3), date(2026, 2, 1) + timedelta(days=rng.randint(0, 200)))
    # Noise: cancelled after its November charge (still owed), and cancelled long before November.
    add("PARC-04", 90, 1, date(2025, 11, 5), cancelled=date(2026, 12, 3))
    add("PARC-06", 90, 0, date(2026, 2, 12), cancelled=date(2026, 9, 12))
    # Planted: a PARC-10 subscription recorded with PARC-09's coupon.
    add("PARC-10", 91, 1, date(2026, 7, 8), coupon="CUPOM-09" if planted else None)
    # Three partners for the line-level failures (added after the others, so earlier rows keep their
    # random customer ids): a wrong amount, a wrong base, a line written twice.
    for n in range(1, 4):  # PARC-13: 3 Ultra x 8 charges (Mar to Oct) = R$ 12,000.00, level 3
        add("PARC-13", n, 2, date(2026, 3, 20))
    add("PARC-14", 1, 1, date(2026, 7, 1))
    add("PARC-14", 2, 1, date(2026, 7, 1))
    add("PARC-15", 1, 0, date(2026, 5, 10))
    add("PARC-15", 2, 0, date(2026, 5, 10))
    subs.sort(key=lambda s: s["subscription_id"])

    # Commission lines for November, computed the way the programme pays (see the rules doc).
    rows = []
    by_partner: dict[str, list[dict]] = {}
    for sub in subs:
        by_partner.setdefault(sub["partner_id"], []).append(sub)
    for partner, psubs in sorted(by_partner.items()):
        if planted and partner == "PARC-11":
            continue  # planted: the partner was left out of the commission run
        revenue = sum((Decimal(x["monthly_amount_brl"]) * _charges(x, period_start) for x in psubs), Decimal("0"))
        level, rate = _level_for(revenue)
        if partner == "PARC-03":
            level, rate = 3, Decimal("0.25")  # noise: exactly on the level 3/4 bound, the lower level
        if planted and partner == "PARC-05":
            level, rate = 4, Decimal("0.30")  # planted: the level-up was missed
        if planted and partner == "PARC-07":
            level, rate = 5, Decimal("0.35")  # planted: a level it never reached
        for sub in psubs:
            charged = _charges(sub, period_end) - _charges(sub, period_start)
            if charged == 0 and not (planted and sub["subscription_id"] == "SUB-0803"):
                continue  # planted above: paid on a subscription cancelled in October
            base = Decimal(sub["monthly_amount_brl"]) * max(charged, 1)
            sid = sub["subscription_id"]
            if planted and sid == "SUB-1402":
                base = PLANS[2][1]  # planted: the Ultra list price used as the base of a Pro subscription
            amount = (base * rate).quantize(Decimal("0.01"))
            if planted and sid == "SUB-1301":
                assert amount == Decimal("125.00")
                amount = Decimal("152.00")  # planted: 125.00 typed with two digits swapped
            row = [
                f"CM-{COMMISSION_PERIOD.replace('-', '')}-{partner}", partner, COMMISSION_PERIOD,
                sid, f"{base:.2f}", level, f"{rate:.2f}", f"{amount:.2f}", COMMISSION_PAID_AT,
            ]
            rows.append(row)
            if planted and sid == "SUB-1501":
                rows.append(list(row))  # planted: the same line written twice
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["payout_id", "partner_id", "period", "subscription_id", "base_brl", "level", "rate", "amount_brl", "paid_at"])
    w.writerows(rows)
    subs_json = json.dumps({"exported_at": f"{exported.isoformat()}T23:00:00Z", "subscriptions": subs}, indent=2) + "\n"
    return subs_json, out.getvalue()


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
