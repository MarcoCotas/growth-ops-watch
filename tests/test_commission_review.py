"""Findings of the second adversarial review (2026-12-17), each on hand-written input.

The review edited a copy of the clean day and ran the watcher. Before these fixes:
an amount ten times base x rate, a base twenty times the charge, and the same line
twice all passed with no alert; a correct rate under the wrong level label raised a
critical alert of R$ 0.00; a rate written as 30 instead of 0.30 was read as 3000%;
a subscription with a coupon and no partner stopped the whole run.
"""

from datetime import date
from decimal import Decimal

from test_partner_commissions import line, run, sub, with_revenue

from growth_ops_watch.models import CRITICAL, WARNING


def subjects(alerts):
    return [(a.severity, a.subject) for a in alerts]


# Amount against base x rate ------------------------------------------------------

def test_amount_ten_times_base_x_rate_is_critical():
    alerts = run([sub("S1", price="450.00")], [line("S1", base="450.00", amount="900.00")])
    assert subjects(alerts) == [(CRITICAL, "partner PA, 2026-11: amount does not match base x rate")]
    assert alerts[0].amount == Decimal("810.00")
    assert "S1 R$ 450.00 x 20% = R$ 90.00, paid R$ 900.00" in alerts[0].summary
    assert "Overpaid by R$ 810.00." in alerts[0].summary


def test_amount_off_by_the_tolerance_is_quiet_and_one_centavo_more_alerts():
    assert run([sub("S1")], [line("S1", amount="20.05")]) == []
    assert len(run([sub("S1")], [line("S1", amount="20.06")])) == 1


def test_amount_short_is_underpaid():
    alerts = run([sub("S1")], [line("S1", amount="2.00")])
    assert "Underpaid by R$ 18.00." in alerts[0].summary


# Base against the charge ---------------------------------------------------------

def test_inflated_base_is_critical():
    alerts = run([sub("S1", price="150.00")], [line("S1", base="3000.00")])
    assert subjects(alerts) == [(CRITICAL, "partner PA, 2026-11: base does not match the charge")]
    assert "S1 base R$ 3,000.00, charged R$ 150.00" in alerts[0].summary
    assert alerts[0].amount == Decimal("570.00")  # (3000 - 150) x 20%


def test_inflated_base_does_not_also_move_the_level():
    # A base of 3000 is not revenue: the level comes from the charges, so only the base alert fires.
    alerts = run([sub("S1", price="150.00")], [line("S1", base="3000.00", level=1, rate="0.20")])
    assert len(alerts) == 1


def test_base_and_amount_both_wrong_are_counted_once_each():
    # base 3000 (should be 150) and amount 900 (3000 x 20% = 600): 300 for the arithmetic, 570 for the base.
    alerts = run([sub("S1", price="150.00")], [line("S1", base="3000.00", amount="900.00")])
    by = {a.subject.split(": ")[1]: a.amount for a in alerts}
    assert by == {"amount does not match base x rate": Decimal("300.00"),
                  "base does not match the charge": Decimal("570.00")}
    assert sum(by.values()) == Decimal("900.00") - Decimal("30.00")


# The same subscription twice ----------------------------------------------------

def test_same_subscription_twice_in_the_month_is_critical():
    alerts = run([sub("S1")], [line("S1"), line("S1")])
    assert subjects(alerts) == [(CRITICAL, "partner PA, 2026-11: paid twice for the same subscription")]
    assert alerts[0].amount == Decimal("20.00")


def test_same_subscription_in_two_months_is_not_a_duplicate():
    assert run([sub("S1")], [line("S1"), line("S1", period="2026-10")]) == []


def test_duplicate_line_is_not_also_judged_for_its_level():
    alerts = run([sub("S1")], [line("S1", level=5, rate="0.35"), line("S1", level=5, rate="0.35")])
    assert sorted(a.subject.split(": ")[1] for a in alerts) == ["paid twice for the same subscription",
                                                               "wrong level applied"]
    wrong = [a for a in alerts if "wrong level" in a.subject][0]
    assert "on 1 line(s)" in wrong.summary


# The level is judged by the rate; the label alone is a warning ---------------------

def test_right_rate_under_a_lower_label_is_a_warning_naming_the_prize():
    # Level 4 reached (15,000.01), paid at 30% but recorded as level 3.
    alerts = run([with_revenue("15000.01")], [line("S-PA", base="15000.01", level=3, rate="0.30")])
    assert subjects(alerts) == [(WARNING, "partner PA, 2026-11: level recorded wrong")]
    assert "check that the level 4 prize was given" in alerts[0].summary
    assert "R$ 0.00" not in alerts[0].summary


def test_rate_between_two_level_rates_on_a_bound_is_wrong():
    alerts = run([with_revenue("15000.00")], [line("S-PA", base="15000.00", level=3, rate="0.27")])
    assert subjects(alerts) == [(CRITICAL, "partner PA, 2026-11: wrong level applied")]
    assert "Overpaid by R$ 300.00." in alerts[0].summary  # 2% of 15,000


# Cancellation reasons and lines filed under another month --------------------------

def test_cancelled_mid_month_before_the_charge_says_when():
    s = sub("S1", started=date(2026, 10, 7), cancelled=date(2026, 11, 5))
    alerts = run([s], [line("S1")])
    assert "S1 was cancelled on 2026-11-05, before its November 2026 charge (due 2026-11-07)" in alerts[0].summary


def test_started_after_the_month_says_so():
    s = sub("S1", started=date(2026, 12, 2))
    alerts = run([s], [line("S1")])
    assert "S1 started on 2026-12-02, after November 2026" in alerts[0].summary


def test_november_line_filed_as_october_is_pointed_at():
    alerts = run([sub("S1")], [line("S1", period="2026-10")])
    assert [a.subject for a in alerts] == ["partner PA, 2026-11: commission not paid"]
    assert "under another period" in alerts[0].summary


# Coupon with no partner -------------------------------------------------------------

def test_coupon_with_no_partner_is_one_alert_and_names_the_owner():
    orphan = sub("S9", partner="", coupon="C-PA")
    alerts = run([sub("S1"), orphan], [line("S1")])
    assert subjects(alerts) == [(CRITICAL, "coupon C-PA: subscription with no partner")]
    assert "belong to PA" in alerts[0].summary
    assert "charged R$ 100.00 in November 2026" in alerts[0].summary


# Inputs ----------------------------------------------------------------------------

import csv
import json

from conftest import ROOT

from growth_ops_watch import cli, loaders


def _rewrite_lines(folder, change):
    path = folder / loaders.COMMISSIONS_FILE
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    fields = list(rows[0].keys())
    change(rows)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def _main(data, tmp_path, *extra):
    return cli.main(["--data", str(data), "--config", str(ROOT / "config.toml"),
                     "--out", str(tmp_path / "out"), "--date", "2026-12-15", *extra])


def test_rate_written_as_a_percentage_exits_2(clean_dir, tmp_path, capsys):
    _rewrite_lines(clean_dir, lambda rows: rows[0].update(rate="30"))
    assert _main(clean_dir, tmp_path) == 2
    assert "write it as a fraction (0.30 for 30%)" in capsys.readouterr().err


def test_subscription_with_no_partner_is_reported_and_the_run_goes_on(clean_dir, tmp_path, capsys):
    path = clean_dir / loaders.SUBSCRIPTIONS_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["subscriptions"][0]["partner_id"] = None
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert _main(clean_dir, tmp_path) == 1
    out = capsys.readouterr().out
    assert "subscription with no partner" in out
    assert out.count("[CRITICAL]") == 1  # the line paid on it to the coupon's owner is not judged twice
    assert "1 commission line(s) for November 2026 were paid on them anyway, to PARC-01" in out


def test_each_review_edit_of_the_clean_day_alerts(clean_dir, tmp_path, capsys):
    """The three edits the review made by hand, on the committed clean day, through the command line."""
    def edit(rows):
        rows[0]["amount_brl"] = str(Decimal(rows[0]["amount_brl"]) * 10)
        rows[1]["base_brl"] = str(Decimal(rows[1]["base_brl"]) * 20)
        rows.append(dict(rows[2]))
    _rewrite_lines(clean_dir, edit)
    assert _main(clean_dir, tmp_path) == 1
    out = capsys.readouterr().out
    for what in ("amount does not match base x rate", "base does not match the charge",
                 "paid twice for the same subscription"):
        assert what in out


# Paged once, not every day ------------------------------------------------------------

def _run_day(data, out, day):
    return cli.main(["--data", str(data), "--config", str(ROOT / "config.toml"), "--out", str(out), "--date", day])


def _commission_lines(text):
    return [ln for ln in text.splitlines() if "partner_commissions" in ln and ln.startswith("  [")]


def test_commission_errors_page_once_then_stay_as_warnings(planted_dir, tmp_path, capsys):
    out = tmp_path / "out"
    _run_day(planted_dir, out, "2026-12-11")
    first = _commission_lines(capsys.readouterr().out)
    assert first and all("[CRITICAL]" in ln for ln in first)
    _run_day(planted_dir, out, "2026-12-11")  # a rerun of the same day pages again
    assert all("[CRITICAL]" in ln for ln in _commission_lines(capsys.readouterr().out))
    _run_day(planted_dir, out, "2026-12-28")
    later = _commission_lines(capsys.readouterr().out)
    assert len(later) == len(first)
    assert all("[WARNING ]" in ln and "Still open, first reported (critical) on 2026-12-11" in ln for ln in later)


def test_a_changed_amount_pages_again(clean_dir, tmp_path, capsys):
    out = tmp_path / "out"
    _rewrite_lines(clean_dir, lambda rows: rows[0].update(amount_brl="900.00"))
    _run_day(clean_dir, out, "2026-12-11")
    _rewrite_lines(clean_dir, lambda rows: rows[0].update(amount_brl="950.00"))
    capsys.readouterr()
    assert _run_day(clean_dir, out, "2026-12-12") == 1


def test_no_memory_pages_every_day(planted_dir, tmp_path, capsys):
    out = tmp_path / "out"
    _run_day(planted_dir, out, "2026-12-11")
    capsys.readouterr()
    cli.main(["--data", str(planted_dir), "--config", str(ROOT / "config.toml"), "--out", str(out),
              "--date", "2026-12-28", "--no-memory"])
    assert all("[CRITICAL]" in ln for ln in _commission_lines(capsys.readouterr().out))
