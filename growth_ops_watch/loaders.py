"""Read the six input files and the config into plain objects.

Every row keeps a short evidence string (file, line or execution id, and the raw
values) so an alert can show exactly what it is based on.

Anything malformed raises InputError: a watcher that silently skips bad rows
would hide the very problems it exists to catch.
"""

from __future__ import annotations

import csv
import json
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import CommissionLine, Flow, InputError, Level, Payment, Payout, Run, Subscription

N8N_FILE = "n8n_executions.json"
MAKE_FILE = "make_scenario_logs.json"
CALCULATED_FILE = "payouts_calculated.csv"
STATEMENT_FILE = "processor_statement.csv"
SUBSCRIPTIONS_FILE = "subscriptions.json"
COMMISSIONS_FILE = "partner_commissions_paid.csv"

# Every n8n execution status (ExecutionStatusList in the n8n source).
# "error", "crashed" and "unknown" are failures; "new", "waiting", "running"
# and "canceled" are neither failure nor success.
N8N_STATUSES = {"success", "error", "crashed", "unknown", "new", "waiting", "running", "canceled"}
N8N_FAILED = {"error", "crashed", "unknown"}

# Make scenario log status codes: 1 success, 2 warning, 3 error. Executions still
# running or parked have no status, only a displayStatus or an eventType.
MAKE_STATUS_CODES = {1: "success", 2: "warning", 3: "error"}
MAKE_FAILED = {"error"}

STATEMENT_STATUSES = {"paid", "failed", "reversed", "pending"}
SUBSCRIPTION_STATUSES = {"active", "cancelled"}


# --- config ---------------------------------------------------------------


def _pos_int(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("expected a whole number of 1 or more")
    return value


def _non_neg_int(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("expected a whole number of 0 or more")
    return value


def _pos_float(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        raise ValueError("expected a number above 0")
    return float(value)


def _money_setting(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("expected an amount such as \"50.00\"")
    return parse_money(str(value), "value")


def _bool(value):
    if not isinstance(value, bool):
        raise ValueError("expected true or false")
    return value


def _clock(value):
    try:
        return time.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("expected a time such as \"12:00\"") from exc


def _utc_offset(value):
    try:
        offset = datetime.fromisoformat(f"2000-01-01T00:00:00{value}").utcoffset()
    except (TypeError, ValueError) as exc:
        raise ValueError("expected an offset such as \"+00:00\" or \"-03:00\"") from exc
    if offset is None:
        raise ValueError("expected an offset such as \"+00:00\" or \"-03:00\"")
    return timezone(offset)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected some text")
    return value


def _iso_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("expected a date such as \"2026-12-17\"") from exc


def _day_of_month(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 28:
        raise ValueError("expected a day of the month from 1 to 28")
    return value


def _levels(value):
    """The level table of the partner programme, as transcribed in docs/joompulse-partner-rules.md."""
    if not isinstance(value, list) or not value:
        raise ValueError("expected a list of levels such as { level = 1, from_brl = \"0\", rate = \"0.20\" }")
    levels = []
    for n, row in enumerate(value, start=1):
        if not isinstance(row, dict) or set(row) != {"level", "from_brl", "rate"}:
            raise ValueError(f"level #{n} must have exactly level, from_brl and rate")
        number = _pos_int(row["level"])
        from_brl = _money_setting(row["from_brl"])
        rate = _money_setting(row["rate"])
        if not 0 < rate <= 1:
            raise ValueError(f"level {number}: rate {row['rate']!r} must be above 0 and at most 1 (0.20 is 20%)")
        levels.append(Level(level=number, from_brl=from_brl, rate=rate))
    if levels[0].from_brl != 0:
        raise ValueError("the first level must start at from_brl = \"0\"")
    for a, b in zip(levels, levels[1:]):
        if b.level != a.level + 1 or b.from_brl < a.from_brl or b.rate < a.rate:
            raise ValueError(
                f"levels must be numbered 1, 2, 3 ... with from_brl and rate never going down (level {b.level})"
            )
    return tuple(levels)


# check name -> {setting: (parser, default)}. "enabled" is added to every check.
CHECK_SETTINGS = {
    "consecutive_failures": {"threshold": (_pos_int, 3)},
    "missing_runs": {"gap_factor": (_pos_float, 1.5)},
    "slow_run": {"factor": (_pos_float, 3.0), "min_runs": (_pos_int, 5), "min_seconds": (_pos_float, 10.0)},
    "duplicate_payout": {},
    "payout_unmatched": {"min_amount": (_money_setting, "50.00"), "critical_amount": (_money_setting, "1000.00")},
    "daily_total_mismatch": {"max_unexplained": (_money_setting, "50.00")},
    "partner_commissions": {"tolerance_brl": (_money_setting, "0.05")},
}
SECTION_SETTINGS = {
    "report": {"utc_offset": (_utc_offset, "+00:00")},
    "payouts": {
        "period_end_days_before": (_non_neg_int, 1),
        "checks_after": (_clock, "12:00"),
        "late_payment_grace_hours": (_non_neg_int, 6),
    },
    "partner_commissions": {
        "rules_source": (_text, None),
        "rules_read_on": (_iso_date, None),
        "checks_from_day": (_day_of_month, 10),
        "levels": (_levels, None),
    },
}


@dataclass
class Config:
    flows: list[Flow]
    checks: dict = field(default_factory=dict)  # check -> {setting: parsed value}
    report: dict = field(default_factory=dict)
    payouts: dict = field(default_factory=dict)
    partner_commissions: dict = field(default_factory=dict)

    def setting(self, check: str, key: str):
        return self.checks[check][key]

    def enabled(self, check: str) -> bool:
        return self.checks[check]["enabled"]


def _parse_section(raw: dict, schema: dict, where: str) -> dict:
    if not isinstance(raw, dict):
        raise InputError(f"config [{where}] must be a table")
    unknown = sorted(set(raw) - set(schema))
    if unknown:
        raise InputError(f"config [{where}]: unknown setting {unknown[0]!r}")
    parsed = {}
    for key, (parser, default) in schema.items():
        value = raw.get(key, default)
        try:
            parsed[key] = parser(value)
        except (ValueError, InputError) as exc:
            raise InputError(f"config [{where}] {key} = {value!r}: {exc}") from exc
    return parsed


def _parse_flow(i: int, f) -> Flow:
    where = f"config flow #{i}"
    if not isinstance(f, dict):
        raise InputError(f"{where} must be a table")
    unknown = sorted(set(f) - {"source", "id", "name", "interval_minutes", "min_runs_per_day"})
    if unknown:
        raise InputError(f"{where}: unknown setting {unknown[0]!r}")
    if f.get("source") not in ("n8n", "make"):
        raise InputError(f"{where}: source must be \"n8n\" or \"make\", got {f.get('source')!r}")
    flow_id = f.get("id")
    if isinstance(flow_id, bool) or not isinstance(flow_id, (str, int)) or str(flow_id) == "":
        raise InputError(f"{where}: missing id")
    if f["source"] == "make" and not str(flow_id).isdigit():
        raise InputError(f"{where}: a Make id is the numeric scenarioId, got {flow_id!r}")
    try:
        interval = _non_neg_int(f.get("interval_minutes", 0))
        min_runs = _non_neg_int(f.get("min_runs_per_day", 0))
    except ValueError as exc:
        raise InputError(f"{where}: interval_minutes and min_runs_per_day: {exc}") from exc
    return Flow(
        source=f["source"],
        id=str(flow_id),
        name=str(f.get("name", flow_id)),
        interval_minutes=interval,
        min_runs_per_day=min_runs,
    )


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise InputError(f"config not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise InputError(f"config is not valid TOML: {exc}") from exc
    unknown = sorted(set(raw) - {"flows", "checks", *SECTION_SETTINGS})
    if unknown:
        raise InputError(f"config: unknown section {unknown[0]!r}")

    flows = [_parse_flow(i, f) for i, f in enumerate(raw.get("flows", []), start=1)]
    seen = set()
    for f in flows:
        if (f.source, f.id) in seen:
            raise InputError(f"config: flow {f.source} {f.id!r} is listed twice")
        seen.add((f.source, f.id))

    raw_checks = raw.get("checks", {})
    if not isinstance(raw_checks, dict):
        raise InputError("config [checks] must be a table")
    unknown = sorted(set(raw_checks) - set(CHECK_SETTINGS))
    if unknown:
        raise InputError(f"config: unknown check {unknown[0]!r}")
    checks = {
        name: _parse_section(
            raw_checks.get(name, {}), {"enabled": (_bool, True), **schema}, f"checks.{name}"
        )
        for name, schema in CHECK_SETTINGS.items()
    }
    sections = {
        name: _parse_section(raw.get(name, {}), schema, name) for name, schema in SECTION_SETTINGS.items()
    }
    return Config(flows=flows, checks=checks, **sections)


# --- values ---------------------------------------------------------------


def parse_time(value, where: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise InputError(f"{where}: bad timestamp {value!r}") from exc
    if dt.tzinfo is None:
        raise InputError(f"{where}: timestamp {value!r} has no timezone (expected UTC)")
    return dt


def parse_date(value, where: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise InputError(f"{where}: bad date {value!r}") from exc


def parse_money(value, where: str) -> Decimal:
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise InputError(f"{where}: bad amount {value!r}") from exc
    if not amount.is_finite():
        raise InputError(f"{where}: bad amount {value!r}")
    if amount < 0:
        raise InputError(f"{where}: negative amount {value!r}")
    return amount


# --- files ----------------------------------------------------------------


def _read_text(path: Path) -> str:
    if not path.exists():
        raise InputError(f"input file missing: {path}")
    try:
        return path.read_text(encoding="utf-8-sig")  # -sig: files saved by Excel start with a BOM
    except UnicodeDecodeError as exc:
        raise InputError(f"{path.name} is not UTF-8 text: {exc}") from exc


def _read_json(path: Path):
    try:
        return json.loads(_read_text(path))
    except json.JSONDecodeError as exc:
        raise InputError(f"{path.name} is not valid JSON: {exc}") from exc


def _read_csv(path: Path, required: list[str]) -> list[tuple[int, dict, str]]:
    """Return (line number, row dict, raw line) for every data row."""
    lines = _read_text(path).splitlines()
    if not lines:
        raise InputError(f"input file is empty: {path}")
    reader = csv.DictReader(lines)
    missing = [c for c in required if c not in (reader.fieldnames or [])]
    if missing:
        raise InputError(f"{path.name}: missing columns {missing}")
    rows = []
    for row in reader:
        line_no = reader.line_num  # header is line 1
        if None in row or any(v is None for v in row.values()):
            raise InputError(f"{path.name} line {line_no}: wrong number of columns: {lines[line_no - 1]!r}")
        rows.append((line_no, row, lines[line_no - 1]))
    return rows


def load_n8n(path: Path) -> list[Run]:
    """Read one response of the n8n public API, GET /api/v1/executions."""
    return parse_n8n(_read_json(path), path.name)


def parse_n8n(payload, name: str) -> list[Run]:
    """Turn an n8n executions payload (from a file or straight from the API) into runs."""
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise InputError(f"{name}: expected an object with a 'data' list (n8n API shape)")
    if payload.get("nextCursor"):
        raise InputError(
            f"{name}: nextCursor is set, so this is only one page of executions. "
            "Fetch every page (pass the cursor back until it is null) before running the checks."
        )
    runs = []
    for n, item in enumerate(items):
        if not isinstance(item, dict):
            raise InputError(f"{name}: item {n} in 'data' is not an object")
        ex_id = str(item.get("id", "?"))
        where = f"{name} execution {ex_id}"
        status = item.get("status")
        if status not in N8N_STATUSES:
            raise InputError(f"{where}: unknown status {status!r}")
        if "workflowId" not in item or "startedAt" not in item:
            raise InputError(f"{where}: missing workflowId or startedAt")
        stopped = item.get("stoppedAt")
        failed = status in N8N_FAILED
        retry_ok = item.get("retrySuccessId")
        runs.append(
            Run(
                source="n8n",
                flow_id=str(item["workflowId"]),
                run_id=ex_id,
                status=status,
                failed=failed,
                started_at=parse_time(item["startedAt"], where),
                stopped_at=parse_time(stopped, where) if stopped else None,
                evidence=(
                    f"{where}: workflowId={item['workflowId']} status={status} "
                    f"startedAt={item['startedAt']} stoppedAt={stopped}"
                    + (f" retrySuccessId={retry_ok}" if retry_ok else "")
                    + (f" retryOf={item['retryOf']}" if item.get("retryOf") else "")
                ),
                recovered=failed and bool(retry_ok),
            )
        )
    return runs


def load_make(path: Path) -> list[Run]:
    """Read the Make API scenario logs, GET /api/v2/scenarios/{scenarioId}/logs.

    The file holds one API response per scenario: {"<scenarioId>": {"scenarioLogs": [...], "pg": {...}}}.
    Rows that are not executions (for example type "modify", a scenario edit) carry no status and
    are skipped. The log timestamp is read as the start of the execution and duration (ms) as its length.
    """
    payload = _read_json(path)
    if not isinstance(payload, dict):
        raise InputError(f"{path.name}: expected an object keyed by scenarioId")
    runs = []
    for scenario_id, response in payload.items():
        if not str(scenario_id).isdigit():
            raise InputError(f"{path.name}: key {scenario_id!r} is not a numeric scenarioId")
        logs = response.get("scenarioLogs") if isinstance(response, dict) else None
        if not isinstance(logs, list):
            raise InputError(f"{path.name} scenario {scenario_id}: expected a 'scenarioLogs' list (Make API shape)")
        limit = (response.get("pg") or {}).get("limit")
        if isinstance(limit, int) and len(logs) >= limit:
            raise InputError(
                f"{path.name} scenario {scenario_id}: {len(logs)} logs with pg.limit {limit}, so there may be "
                "more pages. Fetch them all (pg[last]) before running the checks."
            )
        for n, log in enumerate(logs):
            if not isinstance(log, dict):
                raise InputError(f"{path.name} scenario {scenario_id}: log {n} is not an object")
            log_id = str(log.get("id", "?"))
            where = f"{path.name} scenario {scenario_id} log {log_id}"
            if "status" in log:
                status = MAKE_STATUS_CODES.get(log["status"])
                if status is None:
                    raise InputError(f"{where}: unknown status {log['status']!r}")
            elif log.get("displayStatus") == "RUNNING":
                status = "running"
            elif log.get("displayStatus") == "WAITING" or log.get("eventType") == "EXECUTION_PAUSED":
                status = "waiting"
            else:
                continue  # not an execution (scenario edit, activation and so on)
            if "timestamp" not in log:
                raise InputError(f"{where}: missing timestamp")
            started = parse_time(log["timestamp"], where)
            duration = log.get("duration")
            if status in ("running", "waiting"):
                stopped = None
            elif isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
                stopped = started + timedelta(milliseconds=duration)
            else:
                raise InputError(f"{where}: finished execution without a valid duration ({duration!r})")
            runs.append(
                Run(
                    source="make",
                    flow_id=str(scenario_id),
                    run_id=log_id,
                    status=status,
                    failed=status in MAKE_FAILED,
                    started_at=started,
                    stopped_at=stopped,
                    evidence=(
                        f"{where}: status={log.get('status', log.get('displayStatus'))} "
                        f"timestamp={log['timestamp']} duration={duration}ms operations={log.get('operations')}"
                    ),
                )
            )
    return runs


def load_calculated(path: Path) -> list[Payout]:
    rows = _read_csv(path, ["payout_id", "partner_id", "amount", "currency", "period_end"])
    payouts, seen = [], set()
    for line_no, row, raw in rows:
        where = f"{path.name} line {line_no}"
        if row["payout_id"] in seen:
            raise InputError(f"{where}: payout_id {row['payout_id']} appears twice in the app export")
        seen.add(row["payout_id"])
        payouts.append(
            Payout(
                payout_id=row["payout_id"],
                partner_id=row["partner_id"],
                amount=parse_money(row["amount"], where),
                currency=row["currency"],
                evidence=f"{where}: {raw}",
                period_end=parse_date(row["period_end"], where),
            )
        )
    return payouts


def load_statement(path: Path) -> list[Payment]:
    rows = _read_csv(
        path,
        ["transaction_id", "payout_id", "partner_id", "amount", "currency", "paid_at", "status"],
    )
    payments = []
    for line_no, row, raw in rows:
        where = f"{path.name} line {line_no}"
        if row["status"] not in STATEMENT_STATUSES:
            raise InputError(f"{where}: unknown status {row['status']!r} (expected one of {sorted(STATEMENT_STATUSES)})")
        payments.append(
            Payment(
                transaction_id=row["transaction_id"],
                payout_id=row["payout_id"],
                partner_id=row["partner_id"],
                amount=parse_money(row["amount"], where),
                currency=row["currency"],
                paid_at=parse_time(row["paid_at"], where),
                status=row["status"],
                evidence=f"{where}: {raw}",
            )
        )
    return payments


def load_subscriptions(path: Path) -> list[Subscription]:
    """Read the billing export of subscriptions brought in by partners.

    {"exported_at": "...", "subscriptions": [{"subscription_id", "partner_id", "coupon", "customer_id",
    "plan", "monthly_amount_brl", "status", "started_on", "cancelled_on"}, ...]}
    """
    payload = _read_json(path)
    items = payload.get("subscriptions") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise InputError(f"{path.name}: expected an object with a 'subscriptions' list")
    keys = ["subscription_id", "partner_id", "coupon", "customer_id", "plan", "monthly_amount_brl",
            "status", "started_on", "cancelled_on"]
    subs, seen = [], set()
    for n, item in enumerate(items):
        if not isinstance(item, dict):
            raise InputError(f"{path.name}: item {n} is not an object")
        where = f"{path.name} subscription {item.get('subscription_id', '#' + str(n))}"
        missing = [k for k in keys if k not in item]
        if missing:
            raise InputError(f"{where}: missing {missing}")
        # A subscription with a coupon but no partner is read, not refused: the check reports it,
        # because it is a partner losing credit, and the rest of the run still happens.
        if item["partner_id"] is None:
            item["partner_id"] = ""
        if not isinstance(item["partner_id"], str):
            raise InputError(f"{where}: partner_id must be text or null")
        for k in [k for k in keys[:6] if k != "partner_id"]:
            if not isinstance(item[k], str) or not item[k]:
                raise InputError(f"{where}: {k} must be non-empty text")
        if item["subscription_id"] in seen:
            raise InputError(f"{where}: subscription_id appears twice")
        seen.add(item["subscription_id"])
        status = item["status"]
        if status not in SUBSCRIPTION_STATUSES:
            raise InputError(f"{where}: unknown status {status!r} (expected active or cancelled)")
        started = parse_date(item["started_on"], where)
        cancelled = parse_date(item["cancelled_on"], where) if item["cancelled_on"] is not None else None
        if (status == "cancelled") != (cancelled is not None):
            raise InputError(f"{where}: status {status!r} does not agree with cancelled_on {item['cancelled_on']!r}")
        if cancelled is not None and cancelled < started:
            raise InputError(f"{where}: cancelled_on is before started_on")
        subs.append(
            Subscription(
                subscription_id=item["subscription_id"],
                partner_id=item["partner_id"],
                coupon=item["coupon"],
                customer_id=item["customer_id"],
                plan=item["plan"],
                monthly_brl=parse_money(item["monthly_amount_brl"], where),
                status=status,
                started_on=started,
                cancelled_on=cancelled,
                evidence=(
                    f"{where}: partner={item['partner_id']} coupon={item['coupon']} customer={item['customer_id']} "
                    f"plan={item['plan']} monthly_amount_brl={item['monthly_amount_brl']} status={status} "
                    f"started_on={item['started_on']} cancelled_on={item['cancelled_on']}"
                ),
            )
        )
    return subs


def load_commission_lines(path: Path) -> list[CommissionLine]:
    rows = _read_csv(
        path,
        ["payout_id", "partner_id", "period", "subscription_id", "base_brl", "level", "rate", "amount_brl", "paid_at"],
    )
    lines = []
    for line_no, row, raw in rows:
        where = f"{path.name} line {line_no}"
        period = row["period"]
        try:
            date.fromisoformat(f"{period}-01")
        except ValueError as exc:
            raise InputError(f"{where}: bad period {period!r} (expected YYYY-MM)") from exc
        if not row["level"].isdigit() or int(row["level"]) < 1:
            raise InputError(f"{where}: bad level {row['level']!r}")
        rate = parse_money(row["rate"], where)
        if rate > 1:
            raise InputError(f"{where}: rate {row['rate']!r} is above 1; write it as a fraction (0.30 for 30%)")
        lines.append(
            CommissionLine(
                payout_id=row["payout_id"],
                partner_id=row["partner_id"],
                period=period,
                subscription_id=row["subscription_id"],
                base_brl=parse_money(row["base_brl"], where),
                level=int(row["level"]),
                rate=rate,
                amount_brl=parse_money(row["amount_brl"], where),
                paid_at=parse_time(row["paid_at"], where),
                evidence=f"{where}: {raw}",
            )
        )
    return lines


@dataclass
class Inputs:
    runs: list[Run]
    payouts: list[Payout]
    payments: list[Payment]
    subscriptions: list[Subscription] = field(default_factory=list)
    commission_lines: list[CommissionLine] = field(default_factory=list)


def load_inputs(data_dir: Path, n8n_only: bool = False, n8n_runs: list[Run] | None = None) -> Inputs:
    """Read the input files. n8n_runs, when given, replaces the n8n file (read from the API).
    n8n_only reads nothing but the n8n executions."""
    data_dir = Path(data_dir)
    if n8n_only and n8n_runs is not None:
        return Inputs(runs=n8n_runs, payouts=[], payments=[])
    if not data_dir.is_dir():
        raise InputError(f"data folder not found: {data_dir}")
    n8n = n8n_runs if n8n_runs is not None else load_n8n(data_dir / N8N_FILE)
    if n8n_only:
        return Inputs(runs=n8n, payouts=[], payments=[])
    runs = n8n + load_make(data_dir / MAKE_FILE)
    return Inputs(
        runs=runs,
        payouts=load_calculated(data_dir / CALCULATED_FILE),
        payments=load_statement(data_dir / STATEMENT_FILE),
        subscriptions=load_subscriptions(data_dir / SUBSCRIPTIONS_FILE),
        commission_lines=load_commission_lines(data_dir / COMMISSIONS_FILE),
    )
