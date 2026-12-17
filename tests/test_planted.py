"""Acceptance criteria 1 to 4 from SPEC.md: the planted day and the clean day."""

from pathlib import Path

import pytest
from conftest import ROOT, gen

from growth_ops_watch import cli, loaders
from growth_ops_watch.engine import infer_date, run_checks, window_for


def _alerts_for(folder: Path):
    cfg = loaders.load_config(ROOT / "config.toml")
    inputs = loaders.load_inputs(folder)
    tz = cfg.report["utc_offset"]
    day = infer_date(inputs, tz)
    return run_checks(inputs, cfg, day, window_for(day, tz)).alerts


@pytest.mark.parametrize("planted", gen.PLANTED, ids=lambda p: f"{p['check']}-{p['subject']}")
def test_each_planted_failure_is_caught(planted_dir, planted):
    alerts = _alerts_for(planted_dir)
    matches = [
        a for a in alerts
        if a.check == planted["check"] and planted["subject"] in a.subject and a.severity == planted["severity"]
    ]
    assert len(matches) == 1, f"expected exactly one alert for {planted}, got {matches}"
    assert matches[0].evidence, "every alert must carry evidence"


def test_nothing_but_the_planted_failures_is_reported(planted_dir):
    alerts = _alerts_for(planted_dir)
    assert len(alerts) == len(gen.PLANTED), "\n".join(f"{a.check} {a.subject}" for a in alerts)


def test_clean_day_has_no_alerts(clean_dir):
    assert _alerts_for(clean_dir) == []


def test_exit_code_is_1_on_planted_day(planted_dir, tmp_path):
    code = cli.main(["--data", str(planted_dir), "--config", str(ROOT / "config.toml"), "--out", str(tmp_path / "out")])
    assert code == 1


def test_exit_code_is_0_on_clean_day(clean_dir, tmp_path):
    code = cli.main(["--data", str(clean_dir), "--config", str(ROOT / "config.toml"), "--out", str(tmp_path / "out")])
    assert code == 0
    report = (tmp_path / "out" / f"{gen.CLEAN_DAY.isoformat()}.md").read_text(encoding="utf-8")
    assert "All clear" in report


def test_committed_sample_data_matches_the_generator():
    """data/ in the repo is exactly what the seeded generator produces, so the docs stay true."""

    def norm(text: str) -> str:
        return text.replace("\r\n", "\n")

    for folder, day, planted in [
        (ROOT / "data", gen.PLANTED_DAY, True),
        (ROOT / "data" / "clean_day", gen.CLEAN_DAY, False),
    ]:
        for name, content in gen.build_day(day, planted=planted).items():
            assert norm((folder / name).read_text(encoding="utf-8")) == content, f"{folder / name} is stale"
    assert norm((ROOT / "data" / "PLANTED_FAILURES.md").read_text(encoding="utf-8")) == gen.planted_doc()


def test_generator_is_deterministic():
    assert gen.build_day(gen.PLANTED_DAY, planted=True) == gen.build_day(gen.PLANTED_DAY, planted=True)


def test_daily_total_splits_explained_and_leftover(planted_dir):
    alert = next(a for a in _alerts_for(planted_dir) if a.check == "daily_total_mismatch")
    text = "\n".join(alert.evidence)
    # dup +763.67, unpaid -1840.00, mismatch +88.00 (90.00 minus the fee), stray +320.00 = -668.33
    assert "explained by the payout alerts above: -668.33" in text
    # 27 rows short by the 2.00 fee, plus the noise (0.40 short, 12.50 unpaid) = -66.90
    assert "left over, from 28 payouts each differing by 50.00 or less: -66.90" in text
    assert alert.severity == "critical"
