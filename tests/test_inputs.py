"""Input formats, config validation, which day and which rows are checked, and many generated days."""

import json

import pytest
from conftest import ROOT, gen

from growth_ops_watch import cli, engine, loaders
from growth_ops_watch.models import InputError

CONFIG = str(ROOT / "config.toml")


def _run(data, tmp_path, *extra, config=CONFIG):
    return cli.main(["--data", str(data), "--config", str(config), "--out", str(tmp_path / "out"), *extra])


def _edit_json(path, change):
    payload = json.loads(path.read_text(encoding="utf-8"))
    change(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _make_logs(payload, scenario):
    return payload[str(scenario)]["scenarioLogs"]


# Make scenario logs (GET /api/v2/scenarios/{scenarioId}/logs) ---------------

def test_make_status_codes_and_duration(planted_dir):
    runs = [r for r in loaders.load_make(planted_dir / loaders.MAKE_FILE) if r.flow_id == str(gen.SC_MELI)]
    assert {r.status for r in runs} == {"success", "error"}
    assert all(r.duration_seconds and r.duration_seconds > 0 for r in runs)


def test_make_rows_that_are_not_executions_are_skipped(planted_dir):
    payload = json.loads((planted_dir / loaders.MAKE_FILE).read_text(encoding="utf-8"))
    assert any(log["type"] == "modify" for log in _make_logs(payload, gen.SC_MELI))
    runs = loaders.load_make(planted_dir / loaders.MAKE_FILE)
    assert len([r for r in runs if r.flow_id == str(gen.SC_MELI)]) == 24


def test_make_unknown_status_code_exits_2(clean_dir, tmp_path):
    _edit_json(clean_dir / loaders.MAKE_FILE, lambda p: _make_logs(p, gen.SC_SHOPEE)[0].update(status=7))
    assert _run(clean_dir, tmp_path) == 2


def test_make_full_page_may_be_incomplete_exits_2(clean_dir, tmp_path, capsys):
    _edit_json(clean_dir / loaders.MAKE_FILE, lambda p: p[str(gen.SC_SHOPEE)]["pg"].update(limit=24))
    assert _run(clean_dir, tmp_path) == 2
    assert "more pages" in capsys.readouterr().err


def test_make_running_execution_counts_as_a_run_without_a_duration(clean_dir):
    def change(p):
        log = _make_logs(p, gen.SC_SHOPEE)[0]
        del log["status"], log["duration"]
        log["displayStatus"] = "RUNNING"
    _edit_json(clean_dir / loaders.MAKE_FILE, change)
    runs = [r for r in loaders.load_make(clean_dir / loaders.MAKE_FILE) if r.status == "running"]
    assert len(runs) == 1 and runs[0].stopped_at is None


def test_slow_run_now_covers_make(clean_dir, tmp_path, capsys):
    _edit_json(clean_dir / loaders.MAKE_FILE, lambda p: _make_logs(p, gen.SC_SHOPEE)[5].update(duration=900000))
    assert _run(clean_dir, tmp_path) == 0
    assert "] slow_run               Shopee orders import (make)" in capsys.readouterr().out


# n8n -----------------------------------------------------------------------

@pytest.mark.parametrize("status", ["new", "running", "canceled"])
def test_n8n_statuses_that_are_neither_failure_nor_success(clean_dir, tmp_path, status):
    _edit_json(clean_dir / loaders.N8N_FILE, lambda p: p["data"][0].update(status=status))
    assert _run(clean_dir, tmp_path) == 0


def test_n8n_unknown_status_counts_as_a_failure(clean_dir):
    _edit_json(clean_dir / loaders.N8N_FILE, lambda p: p["data"][0].update(status="unknown"))
    run = next(r for r in loaders.load_n8n(clean_dir / loaders.N8N_FILE) if r.status == "unknown")
    assert run.failed


def test_n8n_failure_with_a_successful_retry_is_marked(planted_dir):
    runs = loaders.load_n8n(planted_dir / loaders.N8N_FILE)
    recovered = [r for r in runs if r.recovered]
    assert len(recovered) == 1 and "retrySuccessId=" in recovered[0].evidence


def test_n8n_item_that_is_not_an_object_exits_2(clean_dir, tmp_path):
    _edit_json(clean_dir / loaders.N8N_FILE, lambda p: p["data"].insert(0, "oops"))
    assert _run(clean_dir, tmp_path) == 2


# CSV details ---------------------------------------------------------------

def test_csv_saved_with_a_bom_is_read(clean_dir, tmp_path):
    path = clean_dir / "payouts_calculated.csv"
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    assert _run(clean_dir, tmp_path) == 0


@pytest.mark.parametrize("value", ["Infinity", "-10.00"])
def test_infinite_or_negative_amount_exits_2(clean_dir, tmp_path, value):
    path = clean_dir / "processor_statement.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    parts = lines[1].split(",")
    parts[3] = value
    lines[1] = ",".join(parts)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert _run(clean_dir, tmp_path) == 2


def test_unknown_statement_status_exits_2(clean_dir, tmp_path, capsys):
    path = clean_dir / "processor_statement.csv"
    path.write_text(path.read_text(encoding="utf-8").replace(",paid\n", ",Paid\n", 1), encoding="utf-8")
    assert _run(clean_dir, tmp_path) == 2
    assert "'Paid'" in capsys.readouterr().err


# config --------------------------------------------------------------------

@pytest.mark.parametrize(
    "old,new",
    [
        ("gap_factor = 1.5", "gap_factor = 0"),
        ('min_amount = "50.00"', 'min_amount = "fifty"'),
        ("threshold = 3", "treshold = 3"),  # a typo must not silently fall back to the default
        ('utc_offset = "+00:00"', 'utc_offset = "Brasilia"'),
        ("id = 4281157", 'id = "Shopee orders import"'),  # Make flows are identified by scenarioId
    ],
)
def test_bad_config_values_exit_2(clean_dir, config_path, tmp_path, old, new):
    text = config_path.read_text(encoding="utf-8")
    assert old in text
    config_path.write_text(text.replace(old, new), encoding="utf-8")
    assert _run(clean_dir, tmp_path, config=config_path) == 2


def test_unexpected_crash_exits_2_not_1(clean_dir, tmp_path, monkeypatch, capsys):
    def boom(*args, **kwargs):
        raise RuntimeError("bug in a check")
    monkeypatch.setattr(cli, "run_checks", boom)
    assert _run(clean_dir, tmp_path) == 2
    assert "watcher is broken" in capsys.readouterr().err


# which day, which rows -----------------------------------------------------

def test_as_of_outside_the_day_exits_2(planted_dir, tmp_path):
    assert _run(planted_dir, tmp_path, "--as-of", "2026-12-18T10:00:00Z") == 2


def test_hourly_run_before_the_payout_batch_has_no_false_payout_alerts(planted_dir, tmp_path, capsys):
    # The batch is paid from 09:00. At 08:00 nothing is paid yet, which is not a problem.
    code = _run(planted_dir, tmp_path, "--as-of", "2026-12-16T08:00:00Z")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "payout" not in out.split("Not run")[0]
    assert "Not run: payout_unmatched, the payout batch is not checked before 12:00" in out


def test_payouts_of_another_day_are_not_checked(planted_dir, tmp_path, capsys):
    code = _run(planted_dir, tmp_path, "--date", "2026-12-15")
    out = capsys.readouterr().out
    assert code == 1  # no runs at all that day: missing_runs is critical
    assert "PO-20261216" not in out and "TX-9000500" not in out


def test_timezone_offset_moves_the_window(planted_dir, config_path):
    text = config_path.read_text(encoding="utf-8").replace('utc_offset = "+00:00"', 'utc_offset = "-03:00"')
    config_path.write_text(text, encoding="utf-8")
    cfg = loaders.load_config(config_path)
    window = engine.window_for(gen.PLANTED_DAY, cfg.report["utc_offset"])
    assert window.start.isoformat() == "2026-12-16T00:00:00-03:00"


def test_no_runs_and_no_date_is_an_input_error():
    with pytest.raises(InputError):
        engine.infer_date(loaders.Inputs(runs=[], payouts=[], payments=[]), loaders._utc_offset("+00:00"))


# many generated days ------------------------------------------------------

def _alerts(folder, day=None):
    cfg = loaders.load_config(ROOT / "config.toml")
    inputs = loaders.load_inputs(folder)
    tz = cfg.report["utc_offset"]
    day = day or engine.infer_date(inputs, tz)
    return engine.run_checks(inputs, cfg, day, engine.window_for(day, tz)).alerts


@pytest.mark.parametrize("seed", range(1, 61))
def test_clean_days_with_other_seeds_are_quiet(tmp_path, seed):
    gen.write_day(tmp_path, gen.build_day(gen.CLEAN_DAY, planted=False, seed=seed))
    assert [(a.check, a.subject) for a in _alerts(tmp_path)] == []


@pytest.mark.parametrize("seed", range(1, 21))
def test_planted_days_with_other_seeds_report_exactly_the_planted_failures(tmp_path, seed):
    gen.write_day(tmp_path, gen.build_day(gen.PLANTED_DAY, planted=True, seed=seed))
    alerts = _alerts(tmp_path)
    found = sorted((a.check, a.severity) for a in alerts)
    assert found == sorted((p["check"], p["severity"]) for p in gen.PLANTED)
