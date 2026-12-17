"""Bugs found by the adversarial review of the first version, reproduced before fixing.

Each test was first committed as a strict xfail (it failed on the code as it was),
then the marker was removed in the commit that fixed it.
"""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from conftest import ROOT, gen

from growth_ops_watch import checks, cli
from growth_ops_watch.models import Payment, Payout

CONFIG = str(ROOT / "config.toml")


def _run(data, tmp_path, config=CONFIG, *extra):
    return cli.main(["--data", str(data), "--config", str(config), "--out", str(tmp_path / "out"), *extra])


@pytest.mark.xfail(strict=True, reason="C1: small noise on a clean day raises a critical total alert")
def test_clean_day_plus_the_documented_noise_is_quiet(clean_dir, tmp_path):
    path = clean_dir / "processor_statement.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    # the noise the docs promise will not alert: one payment 0.40 short, one small payout unpaid
    parts = lines[1].split(",")
    parts[3] = str(Decimal(parts[3]) - Decimal("0.40"))
    lines[1] = ",".join(parts)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    calc = clean_dir / "payouts_calculated.csv"
    rows = calc.read_text(encoding="utf-8").splitlines()
    period_end = rows[1].split(",")[4]
    rows.append(f"PO-EXTRA-099,P-1099,12.50,USD,{period_end}")
    calc.write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert _run(clean_dir, tmp_path) == 0


@pytest.mark.xfail(strict=True, reason="C2: a bad threshold in the config crashes with exit 1")
def test_bad_threshold_in_config_exits_2(clean_dir, config_path, tmp_path):
    text = config_path.read_text(encoding="utf-8")
    config_path.write_text(text.replace("threshold = 3", 'threshold = "three"'), encoding="utf-8")
    assert _run(clean_dir, tmp_path, config_path) == 2


@pytest.mark.xfail(strict=True, reason="C2: NaN in an amount crashes with exit 1")
def test_nan_amount_exits_2(clean_dir, tmp_path):
    path = clean_dir / "payouts_calculated.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    parts = lines[1].split(",")
    parts[2] = "NaN"
    lines[1] = ",".join(parts)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert _run(clean_dir, tmp_path) == 2


@pytest.mark.xfail(strict=True, reason="I1: an n8n page with a nextCursor is accepted as complete")
def test_incomplete_n8n_page_exits_2(clean_dir, tmp_path):
    path = clean_dir / "n8n_executions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["nextCursor"] = "MTIzZTQ1NjctZTg5Yi0xMmQzLWE0NTYtNDI2NjE0MTc0MDA"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert _run(clean_dir, tmp_path) == 2


@pytest.mark.xfail(strict=True, reason="I5: one run just after midnight moves the checked day")
def test_a_run_after_midnight_does_not_change_the_day(clean_dir, tmp_path, capsys):
    path = clean_dir / "n8n_executions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    late = dict(payload["data"][0])
    late["id"] = "99999999"
    nxt = gen.CLEAN_DAY + timedelta(days=1)
    late["startedAt"] = f"{nxt.isoformat()}T00:00:05.000Z"
    late["stoppedAt"] = f"{nxt.isoformat()}T00:00:40.000Z"
    payload["data"].insert(0, late)
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert _run(clean_dir, tmp_path) == 0
    assert gen.CLEAN_DAY.isoformat() in capsys.readouterr().out


@pytest.mark.xfail(strict=True, reason="I6: the right amount paid to the wrong partner is not caught")
def test_right_amount_to_the_wrong_partner_is_critical():
    day = datetime(2026, 12, 16, 9, tzinfo=timezone.utc)
    payouts = [Payout("PO-1", "P-1001", Decimal("700.00"), "USD", "calc line 2")]
    payments = [Payment("TX-1", "PO-1", "P-9999", Decimal("700.00"), "USD", day, "paid", "stmt line 2")]
    alerts = checks.payout_unmatched(payouts, payments, Decimal("50.00"), Decimal("1000.00"), "USD")
    assert [a.severity for a in alerts] == ["critical"]
