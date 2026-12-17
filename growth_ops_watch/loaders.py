"""Read the four input files and the config into plain objects.

Every row keeps a short evidence string (file, line or execution id, and the raw
values) so an alert can show exactly what it is based on.

Anything malformed raises InputError: a watcher that silently skips bad rows
would hide the very problems it exists to catch.
"""

from __future__ import annotations

import csv
import json
import tomllib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .models import Flow, InputError, Payment, Payout, Run

N8N_FILE = "n8n_executions.json"
MAKE_FILE = "make_runs.csv"
CALCULATED_FILE = "payouts_calculated.csv"
STATEMENT_FILE = "processor_statement.csv"

# n8n execution statuses. "error" and "crashed" are failures; "waiting",
# "running" and "canceled" are neither failure nor success.
N8N_STATUSES = {"success", "error", "crashed", "waiting", "running", "canceled"}
N8N_FAILED = {"error", "crashed"}
# Make run statuses. "warning" means the scenario finished with warnings.
MAKE_STATUSES = {"success", "warning", "error"}
MAKE_FAILED = {"error"}


@dataclass
class Config:
    flows: list[Flow]
    checks: dict
    report: dict


def parse_time(value: str, where: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise InputError(f"{where}: bad timestamp {value!r}") from exc
    if dt.tzinfo is None:
        raise InputError(f"{where}: timestamp {value!r} has no timezone (expected UTC)")
    return dt


def parse_money(value: str, where: str) -> Decimal:
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError) as exc:
        raise InputError(f"{where}: bad amount {value!r}") from exc


def load_config(path: Path) -> Config:
    try:
        raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InputError(f"config not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise InputError(f"config is not valid TOML: {exc}") from exc
    flows = []
    for i, f in enumerate(raw.get("flows", []), start=1):
        try:
            flows.append(
                Flow(
                    source=str(f["source"]),
                    id=str(f["id"]),
                    name=str(f.get("name", f["id"])),
                    interval_minutes=int(f.get("interval_minutes", 0)),
                )
            )
        except (KeyError, ValueError) as exc:
            raise InputError(f"config flow #{i} is missing source or id") from exc
    return Config(flows=flows, checks=raw.get("checks", {}), report=raw.get("report", {}))


def _read_csv(path: Path, required: list[str]) -> list[tuple[int, dict, str]]:
    """Return (line number, row dict, raw line) for every data row."""
    if not path.exists():
        raise InputError(f"input file missing: {path}")
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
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
    if not path.exists():
        raise InputError(f"input file missing: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InputError(f"{path.name} is not valid JSON: {exc}") from exc
    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise InputError(f"{path.name}: expected an object with a 'data' list (n8n API shape)")
    runs = []
    for item in items:
        ex_id = str(item.get("id", "?"))
        where = f"{path.name} execution {ex_id}"
        status = item.get("status")
        if status not in N8N_STATUSES:
            raise InputError(f"{where}: unknown status {status!r}")
        if "workflowId" not in item or "startedAt" not in item:
            raise InputError(f"{where}: missing workflowId or startedAt")
        stopped = item.get("stoppedAt")
        runs.append(
            Run(
                source="n8n",
                flow_id=str(item["workflowId"]),
                run_id=ex_id,
                status=status,
                failed=status in N8N_FAILED,
                started_at=parse_time(item["startedAt"], where),
                stopped_at=parse_time(stopped, where) if stopped else None,
                evidence=(
                    f"{where}: workflowId={item['workflowId']} status={status} "
                    f"startedAt={item['startedAt']} stoppedAt={stopped}"
                ),
            )
        )
    return runs


def load_make(path: Path) -> list[Run]:
    rows = _read_csv(path, ["scenario", "run_id", "status", "operations", "started_at"])
    runs = []
    for line_no, row, raw in rows:
        where = f"{path.name} line {line_no}"
        status = row["status"]
        if status not in MAKE_STATUSES:
            raise InputError(f"{where}: unknown status {status!r}")
        runs.append(
            Run(
                source="make",
                flow_id=row["scenario"],
                run_id=row["run_id"],
                status=status,
                failed=status in MAKE_FAILED,
                started_at=parse_time(row["started_at"], where),
                stopped_at=None,  # the Make log has no end time
                evidence=f"{where}: {raw}",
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


@dataclass
class Inputs:
    runs: list[Run]
    payouts: list[Payout]
    payments: list[Payment]


def load_inputs(data_dir: Path) -> Inputs:
    data_dir = Path(data_dir)
    if not data_dir.is_dir():
        raise InputError(f"data folder not found: {data_dir}")
    runs = load_n8n(data_dir / N8N_FILE) + load_make(data_dir / MAKE_FILE)
    return Inputs(
        runs=runs,
        payouts=load_calculated(data_dir / CALCULATED_FILE),
        payments=load_statement(data_dir / STATEMENT_FILE),
    )
