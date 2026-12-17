"""partner_commissions (SPEC.md section 10): level bounds, each failure on hand-written input, and inputs."""

import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from conftest import ROOT, gen

from growth_ops_watch import checks, cli, engine, loaders
from growth_ops_watch.models import CRITICAL, WARNING, CommissionLine, Subscription

CONFIG = str(ROOT / "config.toml")
LEVELS = loaders.load_config(ROOT / "config.toml").partner_commissions["levels"]
PERIOD = "2026-11"
TOL = Decimal("0.05")


def sub(sid, partner="PA", price="100.00", started=date(2026, 10, 1), cancelled=None, coupon=None):
    return Subscription(
        subscription_id=sid, partner_id=partner, coupon=coupon or f"C-{partner}", customer_id=f"CLI-{sid}",
        plan="Pro", monthly_brl=Decimal(price), status="cancelled" if cancelled else "active",
        started_on=started, cancelled_on=cancelled, evidence=f"subscription {sid}",
    )


def line(sid, partner="PA", base="100.00", level=1, rate="0.20", period=PERIOD, amount=None):
    amount = amount or str((Decimal(base) * Decimal(rate)).quantize(Decimal("0.01")))
    return CommissionLine(
        payout_id=f"CM-{partner}", partner_id=partner, period=period, subscription_id=sid,
        base_brl=Decimal(base), level=level, rate=Decimal(rate), amount_brl=Decimal(amount),
        paid_at=datetime(2026, 12, 5, 12, tzinfo=timezone.utc), evidence=f"line {sid}",
    )


def run(subs, lines):
    return checks.partner_commissions(subs, lines, LEVELS, PERIOD, tolerance=TOL)


def with_revenue(revenue: str, partner="PA"):
    """One subscription that paid `revenue` once in October and again in November."""
    return sub(f"S-{partner}", partner=partner, price=revenue, started=date(2026, 10, 1))


def levels(revenue):
    return [lv.level for lv in checks.accepted_levels(Decimal(revenue), LEVELS)]


# Level bounds ----------------------------------------------------------------

@pytest.mark.parametrize("revenue, expected", [
    ("0", [1]),
    ("5999.99", [1]),
    ("6000.00", [1, 2, 3]),  # levels 2 and 3 both start at R$ 6.000 on the page
    ("6000.01", [3]),
    ("14999.99", [3]),
    ("15000.00", [3, 4]),  # the page's ranges meet: either side is accepted
    ("15000.01", [4]),
    ("39999.99", [4]),
    ("40000.00", [4, 5]),
    ("100000.00", [5, 6]),
    ("250000.00", [6, 7]),
    ("499999.99", [7]),
    ("500000.00", [7, 8]),
    ("1000000.00", [8, 9]),
    ("1000000.01", [9]),
    ("5000000.00", [9]),
])
def test_level_bounds(revenue, expected):
    assert levels(revenue) == expected


def test_rates_are_the_ones_on_the_page():
    assert [(lv.level, str(lv.rate)) for lv in LEVELS] == [
        (1, "0.20"), (2, "0.20"), (3, "0.25"), (4, "0.30"), (5, "0.35"),
        (6, "0.40"), (7, "0.45"), (8, "0.50"), (9, "0.50"),
    ]


def test_charges_fall_on_the_last_day_of_short_months():
    s = sub("S1", started=date(2026, 1, 31))
    assert checks.charge_dates(s, date(2026, 4, 1)) == [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31)]


def test_no_charge_on_or_after_the_cancellation_date():
    s = sub("S1", started=date(2026, 9, 1), cancelled=date(2026, 11, 1))
    assert checks.charge_dates(s, date(2026, 12, 1)) == [date(2026, 9, 1), date(2026, 10, 1)]


def test_revenue_counts_only_months_before_the_period():
    assert checks.revenue_before([with_revenue("15000.00")], date(2026, 11, 1)) == Decimal("15000.00")


# Correct payments stay quiet ---------------------------------------------------

def test_correct_month_is_quiet():
    assert run([sub("S1")], [line("S1")]) == []


@pytest.mark.parametrize("level, rate", [(3, "0.25"), (4, "0.30")])
def test_exactly_on_a_bound_either_level_is_quiet(level, rate):
    assert run([with_revenue("15000.00")], [line("S-PA", base="15000.00", level=level, rate=rate)]) == []


@pytest.mark.parametrize("level, rate", [(1, "0.20"), (2, "0.20"), (3, "0.25")])
def test_exactly_6000_accepts_levels_1_to_3(level, rate):
    assert run([with_revenue("6000.00")], [line("S-PA", base="6000.00", level=level, rate=rate)]) == []


def test_cancelled_after_the_november_charge_is_still_owed():
    s = sub("S1", started=date(2026, 9, 5), cancelled=date(2026, 12, 3))
    assert run([s], [line("S1")]) == []


def test_lines_of_other_months_are_ignored():
    assert run([sub("S1")], [line("S1"), line("S1", period="2026-10")]) == []


# Should have moved up a level --------------------------------------------------

def test_just_over_a_bound_and_paid_at_the_old_level_is_a_missed_level_up():
    alerts = run([with_revenue("15000.01")], [line("S-PA", base="15000.01", level=3, rate="0.25")])
    assert [(a.severity, a.subject) for a in alerts] == [(CRITICAL, "partner PA, 2026-11: should have moved up a level")]
    assert "Underpaid by R$ 750,00" in alerts[0].summary  # 15,000.01 x 5%, rounded
    assert "check that the level 4 prize was given" in alerts[0].summary


def test_kept_at_level_2_after_passing_6000_is_flagged_even_at_the_same_rate_as_level_1():
    alerts = run([with_revenue("7000.00")], [line("S-PA", base="7000.00", level=2, rate="0.20")])
    assert len(alerts) == 1 and "should have moved up" in alerts[0].subject
    assert "Underpaid by R$ 350,00" in alerts[0].summary


def test_a_jump_of_two_levels_names_both_prizes():
    # Exactly 6000 accepts 1 to 3; 6000.01 is level 3, so level 1 there is missed: 5% and two prizes.
    alerts = run([with_revenue("6000.01")], [line("S-PA", base="6000.01", level=1, rate="0.20")])
    assert "check that the prizes of levels 2 and 3 were given" in alerts[0].summary


# Wrong level applied -----------------------------------------------------------

def test_paid_above_the_level_reached_is_overpaid():
    alerts = run([sub("S1")], [line("S1", level=5, rate="0.35")])
    assert [a.subject for a in alerts] == ["partner PA, 2026-11: wrong level applied"]
    assert "Overpaid by R$ 15,00" in alerts[0].summary


def test_right_level_with_the_wrong_rate():
    alerts = run([sub("S1")], [line("S1", level=1, rate="0.25")])
    assert [a.subject for a in alerts] == ["partner PA, 2026-11: wrong level applied"]
    assert "Overpaid by R$ 5,00" in alerts[0].summary


def test_level_too_high_at_the_same_rate_is_a_warning_that_no_money_is_wrong():
    alerts = run([with_revenue("100.00")], [line("S-PA", level=2, rate="0.20")])
    assert [(a.severity, a.subject) for a in alerts] == [(WARNING, "partner PA, 2026-11: level recorded wrong")]
    assert "No money is wrong" in alerts[0].summary


# Commission on a subscription that paid nothing ----------------------------------

@pytest.mark.parametrize("cancelled", [date(2026, 10, 31), date(2026, 11, 1)])
def test_commission_on_a_subscription_cancelled_before_its_november_charge(cancelled):
    s = sub("S1", started=date(2026, 9, 1), cancelled=cancelled)
    alerts = run([s], [line("S1")])
    assert [a.subject for a in alerts] == ["partner PA, 2026-11: commission on a subscription that paid nothing"]
    assert f"cancelled on {cancelled.isoformat()}" in alerts[0].summary


def test_cancelled_the_day_after_the_charge_is_owed():
    s = sub("S1", started=date(2026, 9, 1), cancelled=date(2026, 11, 2))
    assert run([s], [line("S1")]) == []


def test_commission_on_an_unknown_subscription():
    alerts = run([sub("S1")], [line("S1"), line("S9")])
    assert len(alerts) == 1 and "S9 is not in the subscriptions export" in alerts[0].summary


def test_commission_on_another_partners_subscription():
    alerts = run([sub("S1"), sub("S2", partner="PB")], [line("S1"), line("S2", partner="PA"), line("S2", partner="PB")])
    assert len(alerts) == 1 and "S2 belongs to partner PB" in alerts[0].summary


# Coupon attributed to two partners ---------------------------------------------

def test_coupon_on_two_partners_is_one_alert_and_nothing_else():
    subs = [sub("S1", partner="PA", coupon="X1"), sub("S2", partner="PB", coupon="X1")]
    # The PB line is at a wrong level too: it is not judged until the coupon is settled.
    alerts = run(subs, [line("S1", partner="PA"), line("S2", partner="PB", level=5, rate="0.35")])
    assert [(a.severity, a.subject) for a in alerts] == [(CRITICAL, "coupon X1")]
    assert len(alerts[0].evidence) == 2


def test_two_coupons_for_one_partner_are_fine():
    subs = [sub("S1", coupon="X1"), sub("S2", coupon="X2")]
    assert run(subs, [line("S1"), line("S2")]) == []


# Commission not paid ------------------------------------------------------------

def test_one_subscription_left_out():
    alerts = run([sub("S1"), sub("S2", price="300.00")], [line("S1")])
    assert [a.subject for a in alerts] == ["partner PA, 2026-11: commission not paid"]
    assert "R$ 60,00 owed at 20% (level 1)" in alerts[0].summary
    assert "No commission line at all" not in alerts[0].summary


def test_partner_missing_from_the_run():
    alerts = run([sub("S1")], [])
    assert "No commission line at all for this partner" in alerts[0].summary


def test_missing_amount_at_the_tolerance_is_quiet_and_above_alerts():
    assert run([sub("S1", price="0.25")], []) == []  # 0.05 owed, at the 0.05 tolerance
    assert len(run([sub("S1", price="0.30")], [])) == 1  # 0.06 owed


def test_owed_on_a_bound_uses_the_lower_rate():
    alerts = run([with_revenue("15000.00")], [])
    assert "R$ 3.750,00 owed at 25% (level 3)" in alerts[0].summary


# When the check runs ---------------------------------------------------------------

def test_not_run_before_the_payment_day(planted_dir, tmp_path, capsys):
    code = cli.main(["--data", str(planted_dir), "--config", CONFIG, "--out", str(tmp_path / "o"), "--date", "2026-12-09"])
    out = capsys.readouterr().out
    assert code == 1  # no runs that day: missing_runs is critical
    assert "Not run: partner_commissions, commissions for 2026-11 are checked from day 10" in out
    assert "PARC-" not in out


def test_not_run_by_the_hourly_run_before_checks_after(planted_dir, tmp_path, capsys):
    cli.main(["--data", str(planted_dir), "--config", CONFIG, "--out", str(tmp_path / "o"), "--as-of", "2026-12-16T08:00:00Z"])
    out = capsys.readouterr().out
    assert "Not run: partner_commissions, checked once a day with the payouts, from 12:00" in out
    assert "PARC-" not in out


def test_disabled_in_config(planted_dir, config_path, tmp_path, capsys):
    text = config_path.read_text(encoding="utf-8")
    text = text.replace('[checks.partner_commissions]\nenabled = true', '[checks.partner_commissions]\nenabled = false')
    config_path.write_text(text, encoding="utf-8")
    cli.main(["--data", str(planted_dir), "--config", str(config_path), "--out", str(tmp_path / "o")])
    out = capsys.readouterr().out
    assert "Not run: partner_commissions, disabled in config.toml" in out and "PARC-" not in out


def test_period_is_the_month_before_the_day_checked(planted_dir):
    cfg = loaders.load_config(ROOT / "config.toml")
    inputs = loaders.load_inputs(planted_dir)
    result = engine.run_checks(inputs, cfg, gen.PLANTED_DAY, engine.window_for(gen.PLANTED_DAY, cfg.report["utc_offset"]))
    assert all("2026-11" in a.subject or a.subject.startswith("coupon") for a in result.alerts if a.check == "partner_commissions")


def test_every_alert_names_the_rules_and_the_date_read(planted_dir):
    cfg = loaders.load_config(ROOT / "config.toml")
    result = engine.run_checks(
        loaders.load_inputs(planted_dir), cfg, gen.PLANTED_DAY, engine.window_for(gen.PLANTED_DAY, cfg.report["utc_offset"])
    )
    mine = [a for a in result.alerts if a.check == "partner_commissions"]
    assert len(mine) == 8
    for a in mine:
        assert a.evidence[-1] == "(Rules as read from https://br.joompulse.com/jp-programa-parceiros/ on 2026-12-17.)"


# Inputs and config -------------------------------------------------------------------

def _run(data, tmp_path, config=CONFIG):
    return cli.main(["--data", str(data), "--config", str(config), "--out", str(tmp_path / "out")])


def _edit_subs(folder, change):
    path = folder / loaders.SUBSCRIPTIONS_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    change(payload["subscriptions"])
    path.write_text(json.dumps(payload), encoding="utf-8")


@pytest.mark.parametrize("name", [loaders.SUBSCRIPTIONS_FILE, loaders.COMMISSIONS_FILE])
def test_missing_commission_input_exits_2(clean_dir, tmp_path, name):
    (clean_dir / name).unlink()
    assert _run(clean_dir, tmp_path) == 2


@pytest.mark.parametrize("change", [
    lambda subs: subs[0].update(status="paused"),
    lambda subs: subs[0].update(status="cancelled", cancelled_on=None),
    lambda subs: subs[0].update(status="active", cancelled_on="2026-10-01"),
    lambda subs: subs[0].update(monthly_amount_brl="-10.00"),
    lambda subs: subs[0].update(started_on="2026-13-01"),
    lambda subs: subs.append(dict(subs[0])),
], ids=["unknown status", "cancelled without date", "active with date", "negative price", "bad date", "duplicate id"])
def test_bad_subscription_rows_exit_2(clean_dir, tmp_path, change):
    _edit_subs(clean_dir, change)
    assert _run(clean_dir, tmp_path) == 2


def test_bad_commission_period_exits_2(clean_dir, tmp_path):
    path = clean_dir / loaders.COMMISSIONS_FILE
    text = path.read_text(encoding="utf-8").replace(",2026-11,", ",2026-13,", 1)
    path.write_text(text, encoding="utf-8")
    assert _run(clean_dir, tmp_path) == 2


@pytest.mark.parametrize("old, new", [
    ('rate = "0.25"', 'rate = "25"'),  # a percentage typed as a whole number
    ('{ level = 4, from_brl = "15000"', '{ level = 4, from_brl = "5000"'),  # bound going down
    ('{ level = 5,', '{ level = 6,'),  # numbering skips
    ('rules_read_on = "2026-12-17"', 'rules_read_on = "17-12-2026"'),
    ('checks_from_day = 10', 'checks_from_day = 31'),
])
def test_bad_level_config_exits_2(clean_dir, config_path, tmp_path, old, new):
    text = config_path.read_text(encoding="utf-8")
    assert old in text
    config_path.write_text(text.replace(old, new, 1), encoding="utf-8")
    assert _run(clean_dir, tmp_path, config=config_path) == 2


def test_committed_rules_doc_matches_the_config():
    """The level table in config.toml is the one transcribed in docs/joompulse-partner-rules.md."""
    doc = (ROOT / "docs" / "joompulse-partner-rules.md").read_text(encoding="utf-8")
    rows = {int(r.split("|")[1]): r for r in doc.splitlines() if r.startswith("| ") and "NÍVEL" in r}
    assert sorted(rows) == [lv.level for lv in LEVELS]
    for lv in LEVELS:
        assert f"{int(lv.rate * 100)}% de comissão" in rows[lv.level]
    assert "Read on: 2026-12-17" in doc
    assert 'rules_read_on = "2026-12-17"' in (ROOT / "config.toml").read_text(encoding="utf-8")
