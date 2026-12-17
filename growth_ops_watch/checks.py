"""The seven checks. Each one takes plain data plus its settings and returns alerts.

Checks never stop on the first problem: they report everything they find in one
pass, so the morning report is complete. Times in alerts are shown in UTC.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import calendar
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from .models import (
    CRITICAL, WARNING, Alert, CommissionLine, Flow, Level, Payment, Payout, Run, Subscription, format_amount,
    format_money,
)

CHECK_ORDER = [
    "consecutive_failures",
    "missing_runs",
    "slow_run",
    "duplicate_payout",
    "payout_unmatched",
    "daily_total_mismatch",
    "partner_commissions",
]


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime  # the "as of" moment; a flow silent until here is still silent
    full_day: bool = True


def _fmt_time(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%H:%M UTC")


def _fmt_datetime(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _fmt_money(value: Decimal, currency: str) -> str:
    return format_amount(value, currency)


def _runs_by_flow(runs: list[Run], flows: list[Flow]) -> dict[tuple[str, str], list[Run]]:
    grouped: dict[tuple[str, str], list[Run]] = {(f.source, f.id): [] for f in flows}
    for run in runs:
        grouped.setdefault((run.source, run.flow_id), []).append(run)
    for key in grouped:
        grouped[key].sort(key=lambda r: r.started_at)
    return grouped


def _flow_label(key: tuple[str, str], flows: list[Flow]) -> str:
    for f in flows:
        if (f.source, f.id) == key:
            return f"{f.name} ({f.source})"
    return f"{key[1]} ({key[0]}, not in config)"


# --- automations ----------------------------------------------------------


def consecutive_failures(runs: list[Run], flows: list[Flow], threshold: int) -> list[Alert]:
    alerts = []
    for key, flow_runs in _runs_by_flow(runs, flows).items():
        label = _flow_label(key, flows)
        streak: list[Run] = []

        def emit(ongoing: bool) -> None:
            first, last = streak[0], streak[-1]
            if ongoing:
                alerts.append(
                    Alert(
                        check="consecutive_failures",
                        severity=CRITICAL,
                        subject=label,
                        summary=(
                            f"{len(streak)} failed runs in a row since {_fmt_time(first.started_at)}, "
                            f"still failing at the last run ({_fmt_time(last.started_at)})."
                        ),
                        action=(
                            "Open the last failed execution, read the error, and fix or pause the flow. "
                            "Check what it should have moved since the first failure and replay it."
                        ),
                        evidence=[r.evidence for r in streak],
                    )
                )
            else:
                alerts.append(
                    Alert(
                        check="consecutive_failures",
                        severity=WARNING,
                        subject=label,
                        summary=(
                            f"{len(streak)} failed runs in a row between {_fmt_time(first.started_at)} "
                            f"and {_fmt_time(last.started_at)}; it recovered afterwards."
                        ),
                        action=(
                            "Confirm the records from the failed runs were picked up by the next "
                            "successful run; if not, replay those runs."
                        ),
                        evidence=[r.evidence for r in streak],
                    )
                )

        for run in flow_runs:
            if run.failed and not run.recovered:
                streak.append(run)
            elif run.recovered or run.status in ("success", "warning"):
                # a failure that a retry later completed closes the streak like a success
                if len(streak) >= threshold:
                    emit(ongoing=False)
                streak = []
            # new / waiting / running / canceled: neither breaks nor extends the streak
        if len(streak) >= threshold:
            emit(ongoing=True)
    return alerts


def missing_runs(runs: list[Run], flows: list[Flow], window: Window, gap_factor: float) -> list[Alert]:
    alerts = []
    grouped = _runs_by_flow(runs, flows)
    for flow in flows:
        label = f"{flow.name} ({flow.source})"
        flow_runs = grouped.get((flow.source, flow.id), [])
        if flow.interval_minutes <= 0:
            # Event-driven: no schedule, so a quiet hour means nothing. A whole day
            # below the expected minimum can still mean the trigger is dead.
            if flow.min_runs_per_day and window.full_day and len(flow_runs) < flow.min_runs_per_day:
                alerts.append(
                    Alert(
                        check="missing_runs",
                        severity=WARNING,
                        subject=label,
                        summary=(
                            f"{len(flow_runs)} runs in the whole day; at least {flow.min_runs_per_day} expected. "
                            "It has no schedule, so this is the only sign a dead trigger gives."
                        ),
                        action="Check the trigger (webhook, watch module) is still connected and receiving events.",
                        evidence=[r.evidence for r in flow_runs]
                        or [f"no rows for {flow.source} flow id {flow.id!r} in the inputs"],
                    )
                )
            continue
        interval = timedelta(minutes=flow.interval_minutes)
        allowed = interval * gap_factor
        times = [r.started_at for r in flow_runs]
        window_len = window.end - window.start

        if not times:
            # Compared with one interval, not interval x gap_factor: the window cannot see
            # yesterday, so with the gap factor a daily flow could never be caught at all.
            if interval <= window_len:
                alerts.append(
                    Alert(
                        check="missing_runs",
                        severity=CRITICAL,
                        subject=label,
                        summary=(
                            f"No runs at all between {_fmt_datetime(window.start)} and "
                            f"{_fmt_datetime(window.end)}; it should run every {_every(flow.interval_minutes)}."
                        ),
                        action="Check the flow is active and its trigger or schedule is still attached.",
                        evidence=[f"no rows for {flow.source} flow id {flow.id!r} in the inputs"],
                    )
                )
            continue

        # Treat the window start as a run: we cannot see yesterday, so the first
        # gap is measured generously from midnight.
        points = [window.start] + times
        for prev, nxt in zip(points, points[1:]):
            gap = nxt - prev
            if gap > allowed:
                missed = int(gap / interval) - 1 if prev != window.start else int(gap / interval)
                alerts.append(
                    Alert(
                        check="missing_runs",
                        severity=WARNING,
                        subject=label,
                        summary=(
                            f"Silent for {_hours(gap)} between {_fmt_time(prev)} and {_fmt_time(nxt)} "
                            f"(about {max(missed, 1)} scheduled runs missing); it came back afterwards."
                        ),
                        action=(
                            "Find out why the schedule did not fire (paused, deploy, quota) and backfill "
                            "the period it missed."
                        ),
                        evidence=[_evidence_at(flow_runs, prev), _evidence_at(flow_runs, nxt)],
                    )
                )
        tail = window.end - times[-1]
        if tail > allowed:
            alerts.append(
                Alert(
                    check="missing_runs",
                    severity=CRITICAL,
                    subject=label,
                    summary=(
                        f"No run since {_fmt_time(times[-1])}: silent for {_hours(tail)} at the end of "
                        f"the window; it should run every {_every(flow.interval_minutes)}."
                    ),
                    action=(
                        "Check whether the flow was switched off or its trigger broke. Nothing has "
                        "errored, so nobody else will notice. Backfill once it runs again."
                    ),
                    evidence=[flow_runs[-1].evidence],
                )
            )
    return alerts


def _evidence_at(flow_runs: list[Run], when: datetime) -> str:
    for r in flow_runs:
        if r.started_at == when:
            return r.evidence
    return f"start of window {when.isoformat()}"


def _every(minutes: int) -> str:
    return "minute" if minutes == 1 else f"{minutes} minutes"


def _hours(delta: timedelta) -> str:
    """A gap in hours, or in minutes when under an hour (a 5-minute gap is not "0.1 h")."""
    seconds = delta.total_seconds()
    if seconds < 3600:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def slow_run(
    runs: list[Run], flows: list[Flow], factor: float, min_runs: int, min_seconds: float = 10.0
) -> list[Alert]:
    """A run over factor x the flow's median. Runs under min_seconds are never slow: on a
    flow that takes a tenth of a second, half a second is jitter, not a problem."""
    alerts = []
    for key, flow_runs in _runs_by_flow(runs, flows).items():
        finished = [r for r in flow_runs if r.duration_seconds is not None and r.status not in ("waiting", "running")]
        if len(finished) < min_runs:
            continue
        med = median(r.duration_seconds for r in finished)
        if med <= 0:
            continue
        for r in finished:
            if r.duration_seconds > factor * med and r.duration_seconds >= min_seconds:
                alerts.append(
                    Alert(
                        check="slow_run",
                        severity=WARNING,
                        subject=_flow_label(key, flows),
                        summary=(
                            f"Run at {_fmt_time(r.started_at)} took {_duration(r.duration_seconds)}, "
                            f"{r.duration_seconds / med:.0f}x the usual {_duration(med)} "
                            f"(median of {len(finished)} runs)."
                        ),
                        action=(
                            "Look at which step was slow. Usually an API rate limit or a much bigger "
                            "batch than normal; check the next runs are not overlapping."
                        ),
                        evidence=[r.evidence],
                    )
                )
    return alerts


def _duration(seconds: float) -> str:
    if seconds < 120:
        return f"{seconds:.0f} s"
    return f"{seconds / 60:.1f} min"


# --- money ----------------------------------------------------------------


def _paid_by_payout(payments: list[Payment]) -> dict[str, list[Payment]]:
    grouped: dict[str, list[Payment]] = defaultdict(list)
    for p in payments:
        if p.status == "paid":
            grouped[p.payout_id].append(p)
    return grouped


def duplicate_payout(payments: list[Payment]) -> list[Alert]:
    alerts = []
    for payout_id, rows in _paid_by_payout(payments).items():
        if payout_id and len(rows) > 1:
            extra = sum((r.amount for r in rows[1:]), Decimal("0"))
            alerts.append(
                Alert(
                    check="duplicate_payout",
                    severity=CRITICAL,
                    subject=f"payout {payout_id} (partner {rows[0].partner_id})",
                    summary=(
                        f"Paid {len(rows)} times by the processor; {format_money(extra, rows[0].currency)} "
                        f"paid more than once."
                    ),
                    action=(
                        "Stop the next payout run for this partner, ask finance to recover or offset the "
                        "extra amount, and find why the payout was sent twice (retry without an "
                        "idempotency key is the usual cause)."
                    ),
                    evidence=[r.evidence for r in rows],
                    amount=extra,
                    currency=rows[0].currency,
                )
            )
    return alerts


def payout_unmatched(
    payouts: list[Payout],
    payments: list[Payment],
    min_amount: Decimal,
    critical_amount: Decimal,
) -> list[Alert]:
    alerts = []
    paid = _paid_by_payout(payments)
    calculated = {p.payout_id: p for p in payouts}

    def severity(amount: Decimal) -> str:
        return CRITICAL if amount > critical_amount else WARNING

    for p in payouts:
        rows = paid.get(p.payout_id)
        if not rows:
            if p.amount > min_amount:
                alerts.append(
                    Alert(
                        check="payout_unmatched",
                        severity=severity(p.amount),
                        subject=f"payout {p.payout_id} (partner {p.partner_id})",
                        summary=(
                            f"Calculated {format_money(p.amount, p.currency)} but no paid row in the "
                            f"processor statement."
                        ),
                        action=(
                            "Check whether the payment failed or was never sent. The partner will ask "
                            "about it; pay it or tell them why before they do."
                        ),
                        evidence=[p.evidence, "processor_statement.csv: no paid row for this payout_id"],
                        amount=p.amount,
                        currency=p.currency,
                    )
                )
            continue
        wrong_partner = [r for r in rows if r.partner_id != p.partner_id]
        if wrong_partner:
            alerts.append(
                Alert(
                    check="payout_unmatched",
                    severity=CRITICAL,
                    subject=f"payout {p.payout_id} (partner {p.partner_id})",
                    summary=(
                        f"Calculated for partner {p.partner_id}, but the processor paid it to partner "
                        f"{', '.join(sorted({r.partner_id for r in wrong_partner}))}."
                    ),
                    action=(
                        "Treat it as money sent to the wrong account: ask finance to recall it, pay the "
                        "right partner, and check how the partner reference got mixed up in the payout file."
                    ),
                    evidence=[p.evidence, *(r.evidence for r in wrong_partner)],
                )
            )
        first = rows[0]  # duplicates are reported by duplicate_payout
        diff = first.amount - p.amount
        if first.currency != p.currency or abs(diff) > min_amount:
            shown = abs(diff) if first.currency == p.currency else p.amount
            alerts.append(
                Alert(
                    check="payout_unmatched",
                    severity=severity(shown),
                    subject=f"payout {p.payout_id} (partner {p.partner_id})",
                    summary=(
                        f"App calculated {format_money(p.amount, p.currency)}, processor paid "
                        f"{format_money(first.amount, first.currency)}"
                        + (f" (difference {_fmt_money(diff, p.currency)})." if first.currency == p.currency else
                           " (different currencies).")
                    ),
                    action=(
                        "Find which side is right. If the app changed after the payout file was sent, "
                        "pay or recover the difference; if the file was edited by hand, find who and why."
                    ),
                    evidence=[p.evidence, first.evidence],
                    amount=shown,
                    currency=p.currency,
                )
            )

    for payout_id, rows in paid.items():
        if payout_id in calculated:
            continue
        for r in rows:
            if r.amount > min_amount:
                alerts.append(
                    Alert(
                        check="payout_unmatched",
                        severity=severity(r.amount),
                        subject=f"transaction {r.transaction_id} (partner {r.partner_id})",
                        summary=(
                            f"Processor paid {format_money(r.amount, r.currency)} with payout reference "
                            f"{payout_id or '(empty)'}, which the app never calculated."
                        ),
                        action=(
                            "Find who sent this payment. A payout outside the app is either a manual "
                            "correction that needs recording or money that should not have left."
                        ),
                        evidence=[r.evidence, "payouts_calculated.csv: no row with this payout_id"],
                        amount=r.amount,
                        currency=r.currency,
                    )
                )
    return alerts


def daily_total_mismatch(
    payouts: list[Payout],
    payments: list[Payment],
    max_unexplained: Decimal,
    min_amount: Decimal = Decimal("50.00"),
) -> list[Alert]:
    """Compare the day's totals, one currency at a time.

    The gap is split into the part the per-payout alerts already explain and the
    part left over from differences that stayed below the per-payout threshold.
    Only a large left over is critical: that is money missing that no other alert
    points to. Small left overs are normal noise and stay quiet.
    """
    paid_rows = [p for p in payments if p.status == "paid"]
    paid_by_payout = _paid_by_payout(payments)
    calc_by_id = {p.payout_id: p for p in payouts}
    alerts = []
    for currency in sorted({p.currency for p in payouts} | {p.currency for p in paid_rows}):
        calc = [p for p in payouts if p.currency == currency]
        paid = [p for p in paid_rows if p.currency == currency]
        calc_total = sum((p.amount for p in calc), Decimal("0"))
        paid_total = sum((p.amount for p in paid), Decimal("0"))
        diff = paid_total - calc_total
        if diff == 0:
            continue

        per_payout: dict[str, Decimal] = defaultdict(Decimal)
        for p in calc:
            per_payout[p.payout_id] -= p.amount
        for p in paid:
            per_payout[p.payout_id] += p.amount

        def alerted(payout_id: str, d: Decimal) -> bool:
            rows = paid_by_payout.get(payout_id, [])
            calc_row = calc_by_id.get(payout_id)
            return (
                abs(d) > min_amount
                or len(rows) > 1  # duplicate_payout
                or (calc_row is not None and any(r.partner_id != calc_row.partner_id for r in rows))
            )

        explained = sum((d for pid, d in per_payout.items() if d and alerted(pid, d)), Decimal("0"))
        small = [d for pid, d in per_payout.items() if d and not alerted(pid, d)]
        leftover = diff - explained
        if abs(leftover) > max_unexplained:
            severity = CRITICAL
            action = (
                "Do not approve the next payout run. The alerts above do not account for "
                f"{format_money(leftover, currency)}: many small differences in the same direction usually "
                "mean a fee, a rounding rule or an exchange rate changed on one side. Compare a few rows line by line."
            )
        elif explained:
            severity = WARNING
            action = (
                "The payout alerts above explain this difference; resolve them and the totals match. "
                f"The {format_money(leftover, currency)} left over is within the normal noise "
                f"({_fmt_money(max_unexplained, currency)} allowed)."
            )
        else:
            continue  # only small noise, within the allowed left over
        alerts.append(
            Alert(
                check="daily_total_mismatch",
                severity=severity,
                subject=f"daily payout total ({currency})",
                summary=(
                    f"App calculated {format_money(calc_total, currency)} across {len(calc)} payouts; "
                    f"processor paid {format_money(paid_total, currency)} across {len(paid)} rows. "
                    f"Difference {format_money(diff, currency)}, of which {_fmt_money(leftover, currency)} is not "
                    f"explained by any alert above."
                ),
                action=action,
                evidence=[
                    f"payouts_calculated.csv: {len(calc)} rows in {currency}, sum {calc_total}",
                    f"processor_statement.csv: {len(paid)} rows in {currency} with status=paid, sum {paid_total}",
                    f"explained by the payout alerts above: {_fmt_money(explained, currency)}",
                    f"left over, from {len(small)} payouts each differing by {min_amount} or less: "
                    f"{_fmt_money(leftover, currency)} (critical above {_fmt_money(max_unexplained, currency)})",
                ],
                amount=abs(leftover),
                currency=currency,
            )
        )
    return alerts


# partner_commissions ---------------------------------------------------------
#
# The rules come from the public page of the JoomPulse partner programme, transcribed
# with the date it was read in docs/joompulse-partner-rules.md. Where the page is
# ambiguous, the reading chosen is written down there and in SPEC.md section 10.

CENT = Decimal("0.01")


def _brl(value: Decimal) -> str:
    return format_money(value, "BRL")


def _count(n: int, singular: str, plural: str | None = None) -> str:
    """'1 line', '3 lines'."""
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def _pct(rate: Decimal) -> str:
    return f"{(rate * 100).normalize():f}%"


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def month_start(period: str) -> date:
    return date.fromisoformat(f"{period}-01")


def charge_dates(sub: Subscription, before: date) -> list[date]:
    """The monthly charges of a subscription before a date: one on the start day of each
    month (the last day in shorter months), none on or after the cancellation date."""
    out, n = [], 0
    while True:
        c = _add_months(sub.started_on, n)
        if c >= before or (sub.cancelled_on is not None and c >= sub.cancelled_on):
            return out
        out.append(c)
        n += 1


def revenue_before(subs: list[Subscription], before: date) -> Decimal:
    return sum((s.monthly_brl * len(charge_dates(s, before)) for s in subs), Decimal("0"))


def accepted_levels(revenue: Decimal, levels: tuple[Level, ...]) -> list[Level]:
    """The levels the page allows for this much revenue, lowest first.

    A level is reached when the revenue reaches its lower bound. The page writes the
    ranges so that they meet ("R$ 6.000 - R$ 15.000", then "R$ 15.000 - R$ 40.000"), so a
    revenue exactly on a bound is ambiguous: the level below and every level starting
    there are all accepted, and nothing alerts. Anywhere else there is one level.
    """
    reached = [lv for lv in levels if lv.from_brl <= revenue]
    on_bound = [lv for lv in levels if lv.from_brl == revenue and revenue > 0]
    if not on_bound:
        return [reached[-1]]
    below = [lv for lv in levels if lv.from_brl < revenue]
    return [below[-1], *on_bound]


def commission(base: Decimal, rate: Decimal) -> Decimal:
    return (base * rate).quantize(CENT, rounding=ROUND_HALF_UP)


def _charge_due_in(sub: Subscription, start: date, end: date) -> date | None:
    """The day a subscription would be charged in [start, end) if it had not been cancelled."""
    n = 0
    while True:
        c = _add_months(sub.started_on, n)
        if c >= end:
            return None
        if c >= start:
            return c
        n += 1


def _prizes(crossed: list[Level]) -> str:
    if not crossed:
        return ""
    if len(crossed) == 1:
        return f"check that the level {crossed[0].level} prize was given"
    names = ", ".join(str(lv.level) for lv in crossed[:-1]) + f" and {crossed[-1].level}"
    return f"check that the prizes of levels {names} were given"


def _over_under(diffs: list[Decimal]) -> tuple[str, Decimal]:
    """'Overpaid by R$ x.', 'Underpaid by R$ y.' or both; and the total wrong, as a positive amount."""
    over = sum((d for d in diffs if d > 0), Decimal("0"))
    under = -sum((d for d in diffs if d < 0), Decimal("0"))
    parts = []
    if over:
        parts.append(f"Overpaid by {_brl(over)}")
    if under:
        parts.append(f"underpaid by {_brl(under)}" if over else f"Underpaid by {_brl(under)}")
    return (" and ".join(parts) + "." if parts else ""), over + under


def partner_commissions(
    subscriptions: list[Subscription],
    lines: list[CommissionLine],
    levels: tuple[Level, ...],
    period: str,
    tolerance: Decimal,
    rules_note: str = "",
) -> list[Alert]:
    """Check one month of partner commissions against the programme rules.

    `period` is the month being paid ("2026-11"). Revenue for the level is everything the
    partner's subscribers paid before that month; the rate of that level applies to the
    whole month (see SPEC.md section 10 for why this reading).

    Each line is checked in steps, and each step is measured from the one before, so no
    centavo is counted by two alerts: the line itself (paid twice? on a subscription
    charged that month?), its arithmetic (amount = base x rate), its base (= what the
    subscription was charged that month) and its rate (= the rate of the level reached).
    """
    start = month_start(period)
    end = _add_months(start, 1)
    by_level = {lv.level: lv for lv in levels}
    period_lines = [ln for ln in lines if ln.period == period]
    subs_by_id = {s.subscription_id: s for s in subscriptions}
    subs_by_partner: dict[str, list[Subscription]] = defaultdict(list)
    for s in subscriptions:
        if s.partner_id:
            subs_by_partner[s.partner_id].append(s)
    month = start.strftime("%B %Y")
    alerts: list[Alert] = []

    def charged(s: Subscription) -> list[date]:
        return [c for c in charge_dates(s, end) if c >= start]

    def charged_brl(s: Subscription) -> Decimal:
        return s.monthly_brl * len(charged(s))

    # 1. A coupon recorded for more than one partner: only one of them brought the customer.
    partners_by_coupon: dict[str, set[str]] = defaultdict(set)
    for s in subscriptions:
        if s.partner_id:
            partners_by_coupon[s.coupon].add(s.partner_id)
    disputed = {c for c, ps in partners_by_coupon.items() if len(ps) > 1}
    for coupon in sorted(disputed):
        rows = [s for s in subscriptions if s.coupon == coupon and s.partner_id]
        alerts.append(
            Alert(
                check="partner_commissions",
                severity=CRITICAL,
                subject=f"coupon {coupon}",
                summary=(
                    f"Coupon {coupon} is attributed to {len(partners_by_coupon[coupon])} partners "
                    f"({', '.join(sorted(partners_by_coupon[coupon]))}). A coupon belongs to one partner, so one "
                    "of them is being paid for a customer the other brought."
                ),
                action=(
                    "Find which partner owns the coupon and move the other subscriptions to them. Until then "
                    "the commission on these subscriptions is not checked further; hold it rather than pay it twice."
                ),
                evidence=[s.evidence for s in rows],
            )
        )

    # 2. A subscription with a coupon but no partner: whoever owns the coupon gets no credit for it.
    orphans: dict[str, list[Subscription]] = defaultdict(list)
    for s in subscriptions:
        if not s.partner_id:
            orphans[s.coupon].append(s)
    for coupon, rows in sorted(orphans.items()):
        owners = sorted(partners_by_coupon.get(coupon, set()))
        base = sum((charged_brl(s) for s in rows), Decimal("0"))
        ids = {s.subscription_id for s in rows}
        paid_anyway = [ln for ln in period_lines if ln.subscription_id in ids]
        alerts.append(
            Alert(
                check="partner_commissions",
                severity=CRITICAL,
                subject=f"coupon {coupon}: subscription with no partner",
                summary=(
                    f"{_count(len(rows), 'subscription')} used coupon {coupon} but "
                    f"{'has' if len(rows) == 1 else 'have'} no partner in the subscriptions "
                    f"export ({', '.join(s.subscription_id for s in rows)}), so no partner earns commission or "
                    f"level revenue on {'it' if len(rows) == 1 else 'them'}. "
                    + (f"Other subscriptions with this coupon belong to {', '.join(owners)}. " if owners else
                       "No other subscription carries this coupon. ")
                    + (f"{'It was' if len(rows) == 1 else 'They were'} charged {_brl(base)} in {month}." if base else
                       f"{'It' if len(rows) == 1 else 'They'} had no charge in {month}.")
                    + (f" {_count(len(paid_anyway), 'commission line')} for {month} "
                       f"{'was' if len(paid_anyway) == 1 else 'were'} paid on "
                       f"{'it' if len(rows) == 1 else 'them'} anyway, to "
                       f"{', '.join(sorted({ln.partner_id for ln in paid_anyway}))}; "
                       f"{'it is' if len(paid_anyway) == 1 else 'they are'} not judged further."
                       if paid_anyway else "")
                ),
                action=(
                    "Find the partner who owns the coupon and set it on these subscriptions, then pay the "
                    "commission owed for every month they were charged. The partner sees on their dashboard "
                    "who subscribed with their coupon, so a missing customer is something they will ask about."
                ),
                evidence=[*(s.evidence for s in rows), *(ln.evidence for ln in paid_anyway)],
            )
        )

    # 3. The same subscription paid more than once for the month. The first line is judged below;
    # the others are money paid twice.
    lines_by_partner: dict[str, list[CommissionLine]] = defaultdict(list)
    extra_by_partner: dict[str, list[tuple[CommissionLine, CommissionLine]]] = defaultdict(list)
    first: dict[tuple[str, str], CommissionLine] = {}
    for ln in period_lines:
        key = (ln.partner_id, ln.subscription_id)
        if key in first:
            extra_by_partner[ln.partner_id].append((first[key], ln))
        else:
            first[key] = ln
            lines_by_partner[ln.partner_id].append(ln)

    for partner in sorted((set(subs_by_partner) | set(lines_by_partner) | set(extra_by_partner)) - {""}):
        subs = subs_by_partner.get(partner, [])
        plines = lines_by_partner.get(partner, [])
        revenue = revenue_before(subs, start)
        allowed = accepted_levels(revenue, levels)
        low, high = allowed[0], allowed[-1]
        allowed_levels = {lv.level for lv in allowed}
        ok_rates = {lv.rate for lv in allowed}
        where_level = (
            f"Revenue from this partner's subscribers before {month}: {_brl(revenue)}, which is level "
            + (f"{low.level} ({_pct(low.rate)})" if low is high else
               f"{low.level} to {high.level} (exactly on a bound, {_pct(low.rate)} to {_pct(high.rate)} accepted)")
            + "."
        )

        extras = extra_by_partner.get(partner, [])
        if extras:
            total = sum((ln.amount_brl for _, ln in extras), Decimal("0"))
            subs_twice = sorted({ln.subscription_id for _, ln in extras})
            alerts.append(
                Alert(
                    check="partner_commissions",
                    severity=CRITICAL,
                    subject=f"partner {partner}, {period}: paid twice for the same subscription",
                    summary=(
                        f"{_count(len(subs_twice), 'subscription')} {'has' if len(subs_twice) == 1 else 'have'} more "
                        f"than one commission line for {month} "
                        f"({', '.join(subs_twice)}): {_count(len(extras), 'extra line')}, {_brl(total)} paid more "
                        "than once. "
                        "A subscription earns one commission a month."
                    ),
                    action=(
                        "Take the extra amount off the next payout (tell the partner first) and check why the "
                        "commission run wrote the subscription twice (a rerun, or two payout batches for one month)."
                    ),
                    evidence=[x for f, ln in extras for x in (f.evidence, ln.evidence)],
                    amount=total,
                    currency="BRL",
                )
            )

        # 4. Commission paid on a subscription with no charge this month (cancelled, or not this partner's).
        no_charge = []
        for ln in plines:
            s = subs_by_id.get(ln.subscription_id)
            if s is not None and (not s.partner_id or s.coupon in disputed):
                continue  # reported above, as a coupon with no partner or on two partners
            if s is None or s.partner_id != partner or not charged(s):
                no_charge.append((ln, s))
        if no_charge:
            total = sum((ln.amount_brl for ln, _ in no_charge), Decimal("0"))
            reasons = []
            for ln, s in no_charge:
                if s is None:
                    reasons.append(f"{ln.subscription_id} is not in the subscriptions export")
                elif s.partner_id != partner:
                    reasons.append(f"{ln.subscription_id} belongs to partner {s.partner_id}")
                elif s.cancelled_on is not None and s.cancelled_on < end:
                    due = _charge_due_in(s, start, end)
                    reasons.append(
                        f"{ln.subscription_id} was cancelled on {s.cancelled_on.isoformat()}"
                        + (f", before its {month} charge (due {due.isoformat()})"
                           if due is not None and s.cancelled_on > start else "")
                    )
                elif s.started_on >= end:
                    reasons.append(f"{ln.subscription_id} started on {s.started_on.isoformat()}, after {month}")
                else:
                    reasons.append(f"{ln.subscription_id} had no charge in {month}")
            if total > tolerance:
                alerts.append(
                    Alert(
                        check="partner_commissions",
                        severity=CRITICAL,
                        subject=f"partner {partner}, {period}: commission on a subscription that paid nothing",
                        summary=(
                            f"Paid {_brl(total)} of commission for {month} on {_count(len(no_charge), 'subscription')} that "
                            f"{'was' if len(no_charge) == 1 else 'were'} not charged that month: {'; '.join(reasons)}. The programme pays only while the "
                            f"customer is a subscriber."
                        ),
                        action=(
                            "Take it off the next payout (tell the partner first, with the cancellation date) and "
                            "check why the cancellation did not reach the commission run."
                        ),
                        evidence=[*(ln.evidence for ln, _ in no_charge), *(s.evidence for _, s in no_charge if s)],
                        amount=total,
                        currency="BRL",
                    )
                )

        not_judged = {id(ln) for ln, _ in no_charge}
        judged = [
            ln for ln in plines
            if id(ln) not in not_judged and subs_by_id[ln.subscription_id].coupon not in disputed
            and subs_by_id[ln.subscription_id].partner_id
        ]
        true_base = {id(ln): charged_brl(subs_by_id[ln.subscription_id]) for ln in judged}

        # 5. The line's own arithmetic: amount = base x rate.
        sums = [(ln, ln.amount_brl - commission(ln.base_brl, ln.rate)) for ln in judged]
        sums = [(ln, d) for ln, d in sums if abs(d) > tolerance]
        if sums:
            said, wrong = _over_under([d for _, d in sums])
            alerts.append(
                Alert(
                    check="partner_commissions",
                    severity=CRITICAL,
                    subject=f"partner {partner}, {period}: amount does not match base x rate",
                    summary=(
                        f"On {_count(len(sums), 'line')} for {month} the amount paid is not the line's own base times its "
                        "rate: "
                        + "; ".join(
                            f"{ln.subscription_id} {_brl(ln.base_brl)} x {_pct(ln.rate)} = "
                            f"{_brl(commission(ln.base_brl, ln.rate))}, paid {_brl(ln.amount_brl)}"
                            for ln, _ in sums
                        )
                        + f". {said}"
                    ),
                    action=(
                        "Settle the difference on the next payout and find where the amount was changed after the "
                        "calculation (a manual edit, a typo, a currency or decimal mix-up)."
                    ),
                    evidence=[ln.evidence for ln, _ in sums],
                    amount=wrong,
                    currency="BRL",
                )
            )

        # 6. The base: what the subscription was charged this month.
        bases = [
            (ln, commission(ln.base_brl, ln.rate) - commission(true_base[id(ln)], ln.rate)) for ln in judged
        ]
        bases = [(ln, d) for ln, d in bases if abs(d) > tolerance]
        if bases:
            said, wrong = _over_under([d for _, d in bases])
            alerts.append(
                Alert(
                    check="partner_commissions",
                    severity=CRITICAL,
                    subject=f"partner {partner}, {period}: base does not match the charge",
                    summary=(
                        f"On {_count(len(bases), 'line')} the commission base is not what the subscription was charged in "
                        f"{month}: "
                        + "; ".join(
                            f"{ln.subscription_id} base {_brl(ln.base_brl)}, charged "
                            f"{_brl(true_base[id(ln)])} ({subs_by_id[ln.subscription_id].plan}, "
                            f"{_brl(subs_by_id[ln.subscription_id].monthly_brl)}/month)"
                            for ln, _ in bases
                        )
                        + f". At the rate paid, {said[0].lower() + said[1:]}"
                    ),
                    action=(
                        "Settle the difference on the next payout and check what the commission run used as the "
                        "base (a yearly amount, the plan's list price, or another subscription's charge)."
                    ),
                    evidence=[*(ln.evidence for ln, _ in bases),
                              *(subs_by_id[ln.subscription_id].evidence for ln, _ in bases)],
                    amount=wrong,
                    currency="BRL",
                )
            )

        # 7 and 8. The rate, judged on the charged base. The level label alone moves no money.
        def at(ln: CommissionLine, rate: Decimal) -> Decimal:
            return commission(true_base[id(ln)], rate)

        missed = [ln for ln in judged if ln.rate < low.rate]
        too_high = [ln for ln in judged if ln.rate > high.rate]
        off_rate = [ln for ln in judged if low.rate <= ln.rate <= high.rate and ln.rate not in ok_rates]
        mislabelled = [
            ln for ln in judged
            if ln.rate in ok_rates and not (ln.level in allowed_levels and by_level[ln.level].rate == ln.rate)
        ]
        if missed:
            diff = sum((at(ln, low.rate) - at(ln, ln.rate) for ln in missed), Decimal("0"))
            crossed = [lv for lv in levels if max(ln.level for ln in missed) < lv.level <= low.level]
            alerts.append(
                Alert(
                    check="partner_commissions",
                    severity=CRITICAL,
                    subject=f"partner {partner}, {period}: should have moved up a level",
                    summary=(
                        f"{month} was paid at {', '.join(sorted({_pct(ln.rate) for ln in missed}))} (recorded as "
                        f"level {', '.join(sorted({str(ln.level) for ln in missed}))}), but the partner had already "
                        f"reached level {low.level} ({_pct(low.rate)}). {where_level} Underpaid by {_brl(diff)} "
                        f"on {_count(len(missed), 'line')}"
                        + (f"; also {_prizes(crossed)}." if crossed else ".")
                    ),
                    action=(
                        f"Pay the {_brl(diff)} difference with the next payout and update the partner's level "
                        "in the dashboard. The partner dashboard shows how far they are from the next level, so they "
                        "may already have seen it."
                    ),
                    evidence=[
                        where_level,
                        f"level {low.level} starts at {_brl(low.from_brl)} (config [partner_commissions] levels)",
                        *(ln.evidence for ln in missed),
                    ],
                    amount=diff,
                    currency="BRL",
                )
            )
        if too_high or off_rate:
            wrong_lines = too_high + off_rate

            def owed_rate(ln: CommissionLine) -> Decimal:
                if ln in off_rate and ln.level in allowed_levels:
                    return by_level[ln.level].rate
                return low.rate

            diff = sum((at(ln, ln.rate) - at(ln, owed_rate(ln)) for ln in wrong_lines), Decimal("0"))
            alerts.append(
                Alert(
                    check="partner_commissions",
                    severity=CRITICAL,
                    subject=f"partner {partner}, {period}: wrong level applied",
                    summary=(
                        f"{month} was paid as "
                        + ", ".join(sorted({f"level {ln.level} at {_pct(ln.rate)}" for ln in wrong_lines}))
                        + f" on {_count(len(wrong_lines), 'line')}. {where_level} "
                        + (f"Overpaid by {_brl(diff)}." if diff > 0 else f"Underpaid by {_brl(-diff)}.")
                    ),
                    action=(
                        "Check how the level was set for this partner (a manual override, or revenue counted from "
                        "another partner). Correct the level, then settle the difference on the next payout."
                    ),
                    evidence=[where_level, *(ln.evidence for ln in wrong_lines)],
                    amount=abs(diff),
                    currency="BRL",
                )
            )
        if mislabelled:
            below = [lv for lv in levels if min(ln.level for ln in mislabelled) < lv.level <= low.level]
            alerts.append(
                Alert(
                    check="partner_commissions",
                    severity=WARNING,
                    subject=f"partner {partner}, {period}: level recorded wrong",
                    summary=(
                        f"{month} was paid at the right rate ("
                        + ", ".join(sorted({_pct(ln.rate) for ln in mislabelled}))
                        + ") but recorded as level "
                        + ", ".join(sorted({str(ln.level) for ln in mislabelled}))
                        + f" on {_count(len(mislabelled), 'line')}. {where_level} No money is wrong, but the partner's "
                        "dashboard shows the wrong level"
                        + (f"; {_prizes(below)}." if below else ".")
                    ),
                    action="Correct the level on the partner's record so the dashboard and the prizes follow it.",
                    evidence=[where_level, *(ln.evidence for ln in mislabelled)],
                )
            )

        # 9. Subscriptions charged this month with no commission line.
        paid_subs = {ln.subscription_id for ln in plines}
        unpaid = [s for s in subs if s.coupon not in disputed and charged(s) and s.subscription_id not in paid_subs]
        if unpaid:
            base = sum((charged_brl(s) for s in unpaid), Decimal("0"))
            owed = commission(base, low.rate)
            elsewhere = [
                ln for ln in lines
                if ln.period != period and ln.subscription_id in {s.subscription_id for s in unpaid}
                and ln.paid_at.date() >= end
            ]
            if owed > tolerance:
                alerts.append(
                    Alert(
                        check="partner_commissions",
                        severity=CRITICAL,
                        subject=f"partner {partner}, {period}: commission not paid",
                        summary=(
                            f"{_count(len(unpaid), 'subscription')} of this partner "
                            f"{'was' if len(unpaid) == 1 else 'were'} charged {_brl(base)} in {month} and "
                            f"no commission was paid on {'it' if len(unpaid) == 1 else 'them'}: {_brl(owed)} owed at {_pct(low.rate)} "
                            f"(level {low.level})."
                            + (" No commission line at all for this partner this month." if not plines else "")
                            + (f" {_count(len(elsewhere), 'line')} for "
                               f"{'this subscription' if len(unpaid) == 1 else 'these subscriptions'} "
                               f"{'was' if len(elsewhere) == 1 else 'were'} paid after {month} under "
                               f"another period: check whether {'it is' if len(elsewhere) == 1 else 'they are'} "
                               "this month's commission filed under the wrong "
                               "month." if elsewhere else "")
                        ),
                        action=(
                            "Pay it with the next payout and find why these subscriptions were left out of the "
                            "commission run (a new plan, a coupon typo, a partner missing from the run)."
                        ),
                        evidence=[where_level, *(s.evidence for s in unpaid),
                                  f"{_count(len(plines), 'commission line')} for this partner in {period}",
                                  *(ln.evidence for ln in elsewhere)],
                        amount=owed,
                        currency="BRL",
                    )
                )
    if rules_note:
        for a in alerts:
            a.evidence.append(rules_note)
    return alerts
