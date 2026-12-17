"""Acceptance criterion 6: each check on small hand-written input, including the threshold boundary."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from growth_ops_watch import checks
from growth_ops_watch.models import CRITICAL, WARNING, Flow, Payment, Payout, Run

DAY = datetime(2026, 12, 16, tzinfo=timezone.utc)
WINDOW = checks.Window(start=DAY, end=DAY + timedelta(days=1))
HOURLY = Flow("n8n", "1", "Hourly flow", 60)
FLOWS = [HOURLY]


def run(hour, status="success", minute=0, seconds=40, flow=HOURLY):
    start = DAY + timedelta(hours=hour, minutes=minute)
    stop = None if status == "waiting" else start + timedelta(seconds=seconds)
    return Run(flow.source, flow.id, f"r{hour}-{minute}", status, status in ("error", "crashed"), start, stop, f"run {hour}:{minute:02d} {status}")


def hourly(statuses: dict[int, str] | None = None, skip=()):
    statuses = statuses or {}
    return [run(h, statuses.get(h, "success")) for h in range(24) if h not in skip]


# consecutive_failures ------------------------------------------------------

def test_two_failures_in_a_row_is_below_threshold():
    assert checks.consecutive_failures(hourly({3: "error", 4: "error"}), FLOWS, threshold=3) == []


def test_three_failures_then_recovery_is_a_warning():
    alerts = checks.consecutive_failures(hourly({3: "error", 4: "error", 5: "error"}), FLOWS, threshold=3)
    assert [(a.severity, len(a.evidence)) for a in alerts] == [(WARNING, 3)]


def test_failures_until_the_last_run_are_critical():
    alerts = checks.consecutive_failures(hourly({21: "error", 22: "error", 23: "error"}), FLOWS, threshold=3)
    assert [a.severity for a in alerts] == [CRITICAL]


def test_waiting_run_does_not_break_a_streak():
    runs = hourly({3: "error", 4: "error", 6: "error"}) + [run(5, "waiting", minute=30)]
    runs = [r for r in runs if not (r.started_at.hour == 5 and r.status == "success")]
    alerts = checks.consecutive_failures(runs, FLOWS, threshold=3)
    assert len(alerts) == 1 and len(alerts[0].evidence) == 3


def test_crashed_counts_as_a_failure():
    alerts = checks.consecutive_failures(hourly({21: "crashed", 22: "error", 23: "crashed"}), FLOWS, threshold=3)
    assert [a.severity for a in alerts] == [CRITICAL]


# missing_runs --------------------------------------------------------------

def test_gap_exactly_at_the_limit_does_not_alert():
    runs = [run(h) for h in range(0, 24)]
    runs = [r for r in runs if r.started_at.hour != 5] + [run(4, minute=30)]
    runs = [r for r in runs if r.started_at.hour != 4 or r.started_at.minute == 30]
    # 03:00 -> 04:30 is exactly 90 minutes, 04:30 -> 06:00 also 90
    assert checks.missing_runs(runs, FLOWS, WINDOW, gap_factor=1.5) == []


def test_gap_over_the_limit_then_recovery_is_a_warning():
    alerts = checks.missing_runs(hourly(skip=(10, 11)), FLOWS, WINDOW, gap_factor=1.5)
    assert [a.severity for a in alerts] == [WARNING]
    assert "09:00" in alerts[0].summary and "12:00" in alerts[0].summary


def test_silent_until_the_end_is_critical():
    alerts = checks.missing_runs(hourly(skip=range(20, 24)), FLOWS, WINDOW, gap_factor=1.5)
    assert [a.severity for a in alerts] == [CRITICAL]


def test_flow_with_no_runs_at_all_is_critical():
    alerts = checks.missing_runs([], FLOWS, WINDOW, gap_factor=1.5)
    assert [a.severity for a in alerts] == [CRITICAL]


def test_event_driven_flow_is_never_silent():
    flow = Flow("make", "emails", "Emails", 0)
    assert checks.missing_runs([], [flow], WINDOW, gap_factor=1.5) == []


def test_daily_flow_with_one_run_is_fine():
    flow = Flow("n8n", "d", "Daily", 1440)
    assert checks.missing_runs([run(7, flow=flow)], [flow], WINDOW, gap_factor=1.5) == []


def test_as_of_window_does_not_flag_hours_that_have_not_happened():
    window = checks.Window(start=DAY, end=DAY + timedelta(hours=10, minutes=30))
    runs = [r for r in hourly() if r.started_at < window.end]
    assert checks.missing_runs(runs, FLOWS, window, gap_factor=1.5) == []


# slow_run ------------------------------------------------------------------

def test_slow_run_needs_enough_history():
    runs = [run(h) for h in range(4)] + [run(4, seconds=1000)]
    assert checks.slow_run(runs, FLOWS, factor=3.0, min_runs=6) == []


def test_exactly_three_times_the_median_does_not_alert():
    runs = [run(h) for h in range(10)] + [run(10, seconds=120)]
    assert checks.slow_run(runs, FLOWS, factor=3.0, min_runs=5) == []


def test_over_three_times_the_median_is_a_warning():
    runs = [run(h) for h in range(10)] + [run(10, seconds=121)]
    alerts = checks.slow_run(runs, FLOWS, factor=3.0, min_runs=5)
    assert [a.severity for a in alerts] == [WARNING]


# money ---------------------------------------------------------------------

def payout(pid, amount, currency="USD"):
    return Payout(pid, "P-1", Decimal(amount), currency, f"calc {pid}")


def paid(pid, amount, tx="TX-1", status="paid", currency="USD"):
    return Payment(tx, pid, "P-1", Decimal(amount), currency, DAY, status, f"stmt {tx}")


def unmatched(payouts, payments):
    return checks.payout_unmatched(payouts, payments, Decimal("50.00"), Decimal("1000.00"), "USD")


def test_failed_then_paid_is_not_a_duplicate():
    assert checks.duplicate_payout([paid("A", "10", "T1", "failed"), paid("A", "10", "T2")], "USD") == []


def test_paid_twice_is_a_critical_duplicate():
    alerts = checks.duplicate_payout([paid("A", "10", "T1"), paid("A", "10", "T2")], "USD")
    assert [(a.severity, len(a.evidence)) for a in alerts] == [(CRITICAL, 2)]


def test_unpaid_at_threshold_is_ignored_and_above_is_a_warning():
    assert unmatched([payout("A", "50.00")], []) == []
    assert [a.severity for a in unmatched([payout("A", "50.01")], [])] == [WARNING]


def test_unpaid_above_critical_amount_is_critical():
    assert [a.severity for a in unmatched([payout("A", "1000.01")], [])] == [CRITICAL]
    assert [a.severity for a in unmatched([payout("A", "1000.00")], [])] == [WARNING]


def test_amount_difference_uses_the_same_threshold():
    assert unmatched([payout("A", "120.00")], [paid("A", "119.60")]) == []
    assert [a.severity for a in unmatched([payout("A", "455.20")], [paid("A", "545.20")])] == [WARNING]


def test_paid_but_never_calculated():
    alerts = unmatched([], [paid("Z", "320.00", "TX-9")])
    assert len(alerts) == 1 and "TX-9" in alerts[0].subject


def test_currency_mismatch_is_reported():
    alerts = unmatched([payout("A", "100.00", "USD")], [paid("A", "100.00", currency="BRL")])
    assert len(alerts) == 1


def test_matching_payouts_are_quiet():
    assert unmatched([payout("A", "100.00"), payout("B", "2500.00")], [paid("A", "100.00", "T1"), paid("B", "2500.00", "T2")]) == []


def test_daily_total_within_tolerance_is_quiet_and_over_is_critical():
    tol = Decimal("1.00")
    assert checks.daily_total_mismatch([payout("A", "100.00")], [paid("A", "101.00")], tol, "USD") == []
    alerts = checks.daily_total_mismatch([payout("A", "100.00")], [paid("A", "101.01")], tol, "USD")
    assert [a.severity for a in alerts] == [CRITICAL]


def test_daily_total_ignores_failed_rows():
    rows = [paid("A", "100.00", "T1", "failed"), paid("A", "100.00", "T2")]
    assert checks.daily_total_mismatch([payout("A", "100.00")], rows, Decimal("1.00"), "USD") == []
