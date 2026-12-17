from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

CRITICAL = "critical"
WARNING = "warning"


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
