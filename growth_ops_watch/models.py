from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

CRITICAL = "critical"
WARNING = "warning"


def format_amount(value: Decimal, currency: str | None) -> str:
    """A number with two decimals, grouped the way the currency is written: R$ amounts in the
    Brazilian style (40.750,00), everything else in the English style (1,840.00)."""
    text = f"{value:,.2f}"
    if currency == "BRL":
        text = text.translate(str.maketrans(",.", ".,"))
    return text


def format_money(value: Decimal, currency: str | None) -> str:
    """R$ 40.750,00 for BRL, 1,840.00 USD for any other currency."""
    if currency == "BRL":
        return f"R$ {format_amount(value, currency)}"
    return f"{format_amount(value, currency)} {currency}"


class InputError(Exception):
    """The inputs or the config could not be read. The watcher itself is broken."""


@dataclass(frozen=True)
class Flow:
    source: str  # "n8n" or "make"
    id: str  # n8n workflowId, or the Make scenarioId
    name: str
    interval_minutes: int  # 0 = event-driven, no schedule
    min_runs_per_day: int = 0  # for event-driven flows: fewer runs than this in a full day is a warning


@dataclass(frozen=True)
class Run:
    source: str
    flow_id: str
    run_id: str
    status: str
    failed: bool
    started_at: datetime
    stopped_at: datetime | None
    evidence: str  # where this run came from, quoted in alerts
    recovered: bool = False  # a failed n8n execution that a later retry completed

    @property
    def duration_seconds(self) -> float | None:
        if self.stopped_at is None:
            return None
        return (self.stopped_at - self.started_at).total_seconds()


@dataclass(frozen=True)
class Payout:
    payout_id: str
    partner_id: str
    amount: Decimal
    currency: str
    evidence: str
    period_end: date | None = None


@dataclass(frozen=True)
class Payment:
    transaction_id: str
    payout_id: str
    partner_id: str
    amount: Decimal
    currency: str
    paid_at: datetime
    status: str
    evidence: str


@dataclass
class Alert:
    check: str
    severity: str
    subject: str
    summary: str
    action: str
    evidence: list[str] = field(default_factory=list)
    # Money this alert puts at risk, when it has a single amount: paid twice, not paid,
    # overpaid or underpaid. None for alerts about runs, or with no amount (a disputed coupon).
    amount: Decimal | None = None
    currency: str | None = None


@dataclass(frozen=True)
class Level:
    """One level of the partner programme: reached at `from_brl` of revenue, pays `rate`."""

    level: int
    from_brl: Decimal
    rate: Decimal  # 0.20 for 20%


@dataclass(frozen=True)
class Subscription:
    """A subscription brought in by a partner, from the billing export."""

    subscription_id: str
    partner_id: str
    coupon: str
    customer_id: str
    plan: str
    monthly_brl: Decimal
    status: str  # "active" or "cancelled"
    started_on: date
    cancelled_on: date | None
    evidence: str


@dataclass(frozen=True)
class CommissionLine:
    """One line of a monthly commission payout: one subscription, one month."""

    payout_id: str
    partner_id: str
    period: str  # "YYYY-MM"
    subscription_id: str
    base_brl: Decimal
    level: int
    rate: Decimal
    amount_brl: Decimal
    paid_at: datetime
    evidence: str
