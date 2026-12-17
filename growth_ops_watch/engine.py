"""Run every enabled check over one day of inputs."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from . import checks
from .loaders import Config, Inputs, InputError
from .models import CRITICAL, Alert

SEVERITY_RANK = {CRITICAL: 0, "warning": 1}


def infer_date(inputs: Inputs) -> date:
    if not inputs.runs:
        raise InputError("no runs in the inputs and no --date given; cannot tell which day to check")
    return max(r.started_at for r in inputs.runs).astimezone(timezone.utc).date()


def window_for(day: date, as_of: datetime | None = None) -> checks.Window:
    start = datetime.combine(day, time(0, 0), tzinfo=timezone.utc)
    end = start + timedelta(days=1)
    if as_of is not None and start < as_of < end:
        end = as_of
    return checks.Window(start=start, end=end)


def _setting(cfg: Config, check: str, key: str, default):
    return cfg.checks.get(check, {}).get(key, default)


def _enabled(cfg: Config, check: str) -> bool:
    return bool(_setting(cfg, check, "enabled", True))


def run_checks(inputs: Inputs, cfg: Config, window: checks.Window, currency: str = "USD") -> list[Alert]:
    runs = [r for r in inputs.runs if window.start <= r.started_at < window.end]
    flows = cfg.flows
    alerts: list[Alert] = []

    if _enabled(cfg, "consecutive_failures"):
        alerts += checks.consecutive_failures(
            runs, flows, threshold=int(_setting(cfg, "consecutive_failures", "threshold", 3))
        )
    if _enabled(cfg, "missing_runs"):
        alerts += checks.missing_runs(
            runs, flows, window, gap_factor=float(_setting(cfg, "missing_runs", "gap_factor", 1.5))
        )
    if _enabled(cfg, "slow_run"):
        alerts += checks.slow_run(
            runs,
            flows,
            factor=float(_setting(cfg, "slow_run", "factor", 3.0)),
            min_runs=int(_setting(cfg, "slow_run", "min_runs", 5)),
        )
    if _enabled(cfg, "duplicate_payout"):
        alerts += checks.duplicate_payout(inputs.payments, currency)
    if _enabled(cfg, "payout_unmatched"):
        alerts += checks.payout_unmatched(
            inputs.payouts,
            inputs.payments,
            min_amount=Decimal(str(_setting(cfg, "payout_unmatched", "min_amount", "50.00"))),
            critical_amount=Decimal(str(_setting(cfg, "payout_unmatched", "critical_amount", "1000.00"))),
            currency=currency,
        )
    if _enabled(cfg, "daily_total_mismatch"):
        alerts += checks.daily_total_mismatch(
            inputs.payouts,
            inputs.payments,
            tolerance=Decimal(str(_setting(cfg, "daily_total_mismatch", "tolerance", "1.00"))),
            currency=currency,
            min_amount=Decimal(str(_setting(cfg, "payout_unmatched", "min_amount", "50.00"))),
        )

    alerts.sort(
        key=lambda a: (SEVERITY_RANK.get(a.severity, 9), checks.CHECK_ORDER.index(a.check), a.subject)
    )
    return alerts
