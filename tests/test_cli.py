"""Acceptance criteria 5, 7 and 8: bad input, config thresholds, report files."""

import json

from conftest import ROOT, gen

from growth_ops_watch import cli

CONFIG = str(ROOT / "config.toml")


def test_missing_input_file_exits_2(planted_dir, tmp_path, capsys):
    (planted_dir / "make_scenario_logs.json").unlink()
    code = cli.main(["--data", str(planted_dir), "--config", CONFIG, "--out", str(tmp_path / "out")])
    assert code == 2
    assert "make_scenario_logs.json" in capsys.readouterr().err


def test_missing_data_folder_exits_2(tmp_path):
    assert cli.main(["--data", str(tmp_path / "nope"), "--config", CONFIG, "--out", str(tmp_path / "out")]) == 2


def test_unknown_status_exits_2(planted_dir, tmp_path, capsys):
    path = planted_dir / "n8n_executions.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["data"][0]["status"] = "exploded"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert cli.main(["--data", str(planted_dir), "--config", CONFIG, "--out", str(tmp_path / "out")]) == 2
    assert "exploded" in capsys.readouterr().err


def test_bad_amount_exits_2(planted_dir, tmp_path):
    path = planted_dir / "payouts_calculated.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace(lines[1].split(",")[2], "12.5O")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert cli.main(["--data", str(planted_dir), "--config", CONFIG, "--out", str(tmp_path / "out")]) == 2


def test_row_with_extra_column_exits_2(planted_dir, tmp_path, capsys):
    # An unquoted thousands separator ("1,862.86") shifts every column after it.
    path = planted_dir / "payouts_calculated.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines[1] = lines[1].replace(lines[1].split(",")[2], "1,862.86")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert cli.main(["--data", str(planted_dir), "--config", CONFIG, "--out", str(tmp_path / "out")]) == 2
    assert "wrong number of columns" in capsys.readouterr().err


def test_missing_config_exits_2(planted_dir, tmp_path):
    assert cli.main(["--data", str(planted_dir), "--config", str(tmp_path / "none.toml"), "--out", str(tmp_path)]) == 2


def test_raising_a_threshold_in_config_changes_the_result(planted_dir, config_path, tmp_path, capsys):
    text = config_path.read_text(encoding="utf-8")
    assert "threshold = 3" in text
    config_path.write_text(text.replace("threshold = 3", "threshold = 5"), encoding="utf-8")
    cli.main(["--data", str(planted_dir), "--config", str(config_path), "--out", str(tmp_path / "out")])
    out = capsys.readouterr().out
    assert "consecutive_failures" not in out
    assert "missing_runs" in out  # the other checks still run


def test_disabling_a_check_in_config(planted_dir, config_path, tmp_path, capsys):
    text = config_path.read_text(encoding="utf-8")
    anchor = "[checks.slow_run]\nenabled = true"
    assert anchor in text
    config_path.write_text(text.replace(anchor, "[checks.slow_run]\nenabled = false"), encoding="utf-8")
    cli.main(["--data", str(planted_dir), "--config", str(config_path), "--out", str(tmp_path / "out")])
    out = capsys.readouterr().out
    assert "] slow_run" not in out
    assert "Not run: slow_run, disabled in config.toml" in out


def test_reports_are_written_with_evidence(planted_dir, tmp_path):
    out = tmp_path / "out"
    cli.main(["--data", str(planted_dir), "--config", CONFIG, "--out", str(out)])
    day = gen.PLANTED_DAY.isoformat()
    md = (out / f"{day}.md").read_text(encoding="utf-8")
    html = (out / f"{day}.html").read_text(encoding="utf-8")
    for text in (md, html):
        assert "13 critical, 5 warnings" in text
        assert "n8n_executions.json execution" in text
        assert "processor_statement.csv line" in text
        assert "partner_commissions_paid.csv line" in text
        assert "subscriptions.json subscription" in text
        assert "Suggested action" in text
    # critical alerts come first
    assert md.index("[CRITICAL]") < md.index("[WARNING]")


def test_as_of_stops_early_silence_from_being_flagged(planted_dir, tmp_path, capsys):
    # At 15:00 the Shopee import is still running normally, so no missing_runs critical for it yet.
    cli.main([
        "--data", str(planted_dir), "--config", CONFIG, "--out", str(tmp_path / "out"),
        "--as-of", "2026-12-16T15:00:00Z",
    ])
    out = capsys.readouterr().out
    assert "Shopee orders import" not in out
