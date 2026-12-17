"""Pick the day, the rows that belong to it, and run every enabled check."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, tzinfo

from . import checks
from .loaders import Config, Inputs
from .models import CRITICAL, WARNING, Alert, InputError

SEVERITY_RANK = {CRITICAL: 0, "warning": 1}
MONEY_CHECKS = ("duplicate_payout", "payout_unmatched", "daily_total_mismatch")


@dataclass
class Result:
    alerts: list[Alert]
    ran: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (check, why)


def infer_date(inputs: Inputs, tz: tzinfo) -> date:
    """The day with the most runs. An export of "the last 24 hours" usually spills a few
    runs into the next or previous day, so the latest run alone is not a safe guide."""
    if not inputs.runs:
        raise InputError("no runs in the inputs and no --date given; cannot tell which day to check")
    counts = Counter(r.started_at.astimezone(tz).date() for r in inputs.runs)
    return max(counts, key=lambda d: (counts[d], d))


def window_for(
    day: date, tz: tzinfo, as_of: datetime | None = None, since: datetime | None = None
) -> checks.Window:
    """The day checked, cut short at as_of (the day is not over) or from since (nothing
    existed before it, e.g. an n8n instance started that morning)."""
    start = datetime.combine(day, time(0, 0), tzinfo=tz)
    end = start + timedelta(days=1)
    day_start, day_end = start, end
    if since is not None:
        if not day_start <= since < day_end:
            raise InputError(
                f"--since {since.isoformat()} is outside the day checked "
                f"({day_start.isoformat()} to {day_end.isoformat()})"
            )
        start = since
    if as_of is not None:
        if not start < as_of <= day_end:
            raise InputError(
                f"--as-of {as_of.isoformat()} is outside the day checked "
                f"({start.isoformat()} to {end.isoformat()})"
            )
        end = as_of
    return checks.Window(start=start, end=end, full_day=start == day_start and end == day_end)


def payout_rows(inputs: Inputs, cfg: Config, day: date, window: checks.Window):
    """The payouts in the day's batch and the statement rows that settle it.

    The batch is every calculated payout whose period ended `period_end_days_before`
    the checked day. Statement rows count when they were paid inside the window
    (plus a grace period for late retries) and either belong to the batch or to no
    calculated payout at all. Rows for other batches are left to that batch's day.
    """
    period_end = day - timedelta(days=cfg.payouts["period_end_days_before"])
    batch = [p for p in inputs.payouts if p.period_end == period_end]
    batch_ids = {p.payout_id for p in batch}
    known_ids = {p.payout_id for p in inputs.payouts}
    until = window.end
    if window.full_day:
        until += timedelta(hours=cfg.payouts["late_payment_grace_hours"])
    payments = [
        p for p in inputs.payments
        if window.start <= p.paid_at < until and (p.payout_id in batch_ids or p.payout_id not in known_ids)
    ]
    return batch, payments, period_end


def run_checks(
    inputs: Inputs, cfg: Config, day: date, window: checks.Window, n8n_only: bool = False
) -> Result:
    """n8n_only: only n8n executions were read, so only the n8n flows and the run checks."""
    runs = [r for r in inputs.runs if window.start <= r.started_at < window.end]
    flows = [f for f in cfg.flows if f.source == "n8n"] if n8n_only else cfg.flows
    result = Result(alerts=[])
    alerts = result.alerts

    def wanted(check: str) -> bool:
        if not cfg.enabled(check):
            result.skipped.append((check, "disabled in config.toml"))
            return False
        result.ran.append(check)
        return True

    if wanted("consecutive_failures"):
        alerts += checks.consecutive_failures(runs, flows, threshold=cfg.setting("consecutive_failures", "threshold"))
    if wanted("missing_runs"):
        alerts += checks.missing_runs(runs, flows, window, gap_factor=cfg.setting("missing_runs", "gap_factor"))
    if wanted("slow_run"):
        alerts += checks.slow_run(
            runs, flows,
            factor=cfg.setting("slow_run", "factor"),
            min_runs=cfg.setting("slow_run", "min_runs"),
            min_seconds=cfg.setting("slow_run", "min_seconds"),
        )

    if n8n_only:
        why = "--n8n-only: only n8n executions were read"
        for check in (*MONEY_CHECKS, "partner_commissions"):
            result.skipped.append((check, why))
        alerts.sort(key=lambda a: (SEVERITY_RANK.get(a.severity, 9), checks.CHECK_ORDER.index(a.check), a.subject))
        return result

    batch_due = datetime.combine(day, cfg.payouts["checks_after"], tzinfo=window.start.tzinfo)
    if window.end < batch_due:
        why = f"the payout batch is not checked before {cfg.payouts['checks_after'].strftime('%H:%M')} (config [payouts] checks_after)"
        for check in MONEY_CHECKS:
            result.skipped.append((check, why if cfg.enabled(check) else "disabled in config.toml"))
    else:
        payouts, payments, _ = payout_rows(inputs, cfg, day, window)
        min_amount = cfg.setting("payout_unmatched", "min_amount")
        if wanted("duplicate_payout"):
            alerts += checks.duplicate_payout(payments)
        if wanted("payout_unmatched"):
            alerts += checks.payout_unmatched(
                payouts, payments,
                min_amount=min_amount,
                critical_amount=cfg.setting("payout_unmatched", "critical_amount"),
            )
        if wanted("daily_total_mismatch"):
            alerts += checks.daily_total_mismatch(
                payouts, payments,
                max_unexplained=cfg.setting("daily_total_mismatch", "max_unexplained"),
                min_amount=min_amount,
            )

    pc = cfg.partner_commissions
    period_start = (day.replace(day=1) - timedelta(days=1)).replace(day=1)
    period = period_start.strftime("%Y-%m")
    if not cfg.enabled("partner_commissions"):
        result.skipped.append(("partner_commissions", "disabled in config.toml"))
    elif day.day < pc["checks_from_day"]:
        result.skipped.append((
            "partner_commissions",
            f"commissions for {period} are checked from day {pc['checks_from_day']} of the next month "
            "(config [partner_commissions] checks_from_day)",
        ))
    elif window.end < batch_due:
        result.skipped.append((
            "partner_commissions",
            f"checked once a day with the payouts, from {cfg.payouts['checks_after'].strftime('%H:%M')} "
            "(config [payouts] checks_after)",
        ))
    else:
        result.ran.append("partner_commissions")
        alerts += checks.partner_commissions(
            inputs.subscriptions, inputs.commission_lines, pc["levels"], period,
            tolerance=cfg.setting("partner_commissions", "tolerance_brl"),
            rules_note=f"(Rules as read from {pc['rules_source']} on {pc['rules_read_on'].isoformat()}.)",
        )

    alerts.sort(key=lambda a: (SEVERITY_RANK.get(a.severity, 9), checks.CHECK_ORDER.index(a.check), a.subject))
    return result


SEEN_FILE = "partner_commissions_seen.json"


def mark_repeats(alerts: list[Alert], seen: dict[str, str], day: date) -> dict[str, str]:
    """Page once for a commission error, not every day until it is fixed.

    The commission check runs every day from `checks_from_day` to the end of the month,
    on the same month's data, so an unfixed error would page someone each morning. A
    critical commission alert already reported on an earlier day is kept in the report
    as a warning that says when it was first reported. Rerunning the same day keeps it
    critical. `seen` maps an alert (subject and amount) to the first day it was reported;
    the updated map is returned for the caller to save.
    """
    out = dict(seen)
    for a in alerts:
        if a.check != "partner_commissions" or a.severity != CRITICAL:
            continue
        key = f"{a.subject} | {a.amount}"
        first = out.get(key)
        if first is not None and date.fromisoformat(first) < day:
            a.severity = WARNING
            a.summary = f"Still open, first reported (critical) on {first}. {a.summary}"
        else:
            out[key] = day.isoformat()
    return out
