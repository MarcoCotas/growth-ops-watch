"""docs/index.html is written from the watcher's own alerts, never from numbers typed by hand."""

import importlib.util
import re
import sys
from decimal import Decimal

from conftest import ROOT

spec = importlib.util.spec_from_file_location("build_demo_page", ROOT / "scripts" / "build_demo_page.py")
page = importlib.util.module_from_spec(spec)
sys.modules["build_demo_page"] = page  # dataclasses look the module up
spec.loader.exec_module(page)


def _run():
    return page.run_watcher(ROOT / "data", ROOT / "config.toml")


def test_money_alerts_carry_their_amount():
    run = _run()
    amounts = {a.subject: (a.amount, a.currency) for a in run.alerts if a.amount is not None}
    assert amounts["partner PARC-05, 2026-11: should have moved up a level"] == (Decimal("207.50"), "BRL")
    assert amounts["partner PARC-07, 2026-11: wrong level applied"] == (Decimal("110.00"), "BRL")
    assert amounts["partner PARC-08, 2026-11: commission on a subscription that paid nothing"] == (Decimal("125.00"), "BRL")
    assert amounts["partner PARC-11, 2026-11: commission not paid"] == (Decimal("90.00"), "BRL")
    assert amounts["payout PO-20261216-015 (partner P-1015)"] == (Decimal("1840.00"), "USD")
    assert amounts["payout PO-20261216-007 (partner P-1007)"] == (Decimal("763.67"), "USD")
    # A coupon on two partners has no single amount.
    assert all(a.amount is None for a in run.alerts if a.subject.startswith("coupon "))


def test_featured_are_the_costliest_commission_errors():
    top = page.featured(_run().alerts)
    assert [a.amount for a in top] == [Decimal("207.50"), Decimal("125.00"), Decimal("110.00")]


def test_page_shows_the_run_and_every_alert(tmp_path):
    run = _run()
    out = tmp_path / "index.html"
    assert page.main(["--out", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert "Built as a work sample for the JoomPulse growth team." in html
    assert "All data is invented" in html
    assert "R$ 442.50" in html and "R$ 629.50" in html
    for a in run.alerts:
        assert a.subject.replace("&", "&amp;") in html or page.title_of(a) in html
    for lv in run.levels:
        assert f"{lv.rate * 100:.0f}%" in html
    assert "\u2014" not in html  # no em dash
    assert not re.search(r"<img|logo", html, re.IGNORECASE)


def test_committed_page_is_up_to_date(tmp_path):
    out = tmp_path / "index.html"
    page.main(["--out", str(out)])
    assert out.read_text(encoding="utf-8") == (ROOT / "docs" / "index.html").read_text(encoding="utf-8")


def test_more_lines_counts_only_the_rows_not_shown():
    """The review found "9 more line(s)" under an alert on 9 lines with one shown: the rules note was counted."""
    run = _run()
    html = page.render(run)
    parc05 = next(a for a in run.alerts if a.subject.startswith("partner PARC-05"))
    rows = [e for e in parc05.evidence if e.startswith("partner_commissions_paid.csv")]
    assert len(rows) == 9
    # On screen: where_level, level bound and 2 rows shown; 7 rows left. In print: 1 row shown; 8 left.
    assert "7 more line(s) in the" in html and "8 more line(s) in the full report" in html
