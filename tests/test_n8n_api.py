"""The n8n API reader: every page by nextCursor, the key kept out of output, and the
--n8n-only and --since options of the CLI."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from conftest import ROOT

from growth_ops_watch import cli, engine, n8n_api
from growth_ops_watch.models import InputError

CONFIG = str(ROOT / "config.toml")
KEY = "test-key-must-never-be-printed"


def _execution(n, workflow="Hc5wJ9tYb3EuF6gZ", status="success", minute=0):
    start = f"2026-12-16T10:{minute:02d}:00.000Z"
    return {
        "id": str(n), "finished": status == "success", "mode": "trigger", "retryOf": None,
        "retrySuccessId": None, "startedAt": start, "stoppedAt": start, "workflowId": workflow,
        "waitTill": None, "status": status,
    }


class FakeApi:
    """Serves executions in pages the way n8n does: newest first, nextCursor until the last page."""

    def __init__(self, executions, page_size):
        self.pages = [executions[i:i + page_size] for i in range(0, len(executions), page_size)] or [[]]
        self.calls = []

    def __call__(self, url, api_key):
        assert api_key == KEY
        self.calls.append(url)
        index = int(url.split("cursor=")[1]) if "cursor=" in url else 0
        nxt = str(index + 1) if index + 1 < len(self.pages) else None
        return {"data": self.pages[index], "nextCursor": nxt}


def test_follows_next_cursor_until_null():
    executions = [_execution(n) for n in range(250, 0, -1)]
    api = FakeApi(executions, page_size=100)
    payload, pages = n8n_api.fetch_executions("http://127.0.0.1:5678", KEY, get=api)
    assert pages == 3
    assert [e["id"] for e in payload["data"]] == [e["id"] for e in executions]
    assert payload["nextCursor"] is None
    assert "cursor=" not in api.calls[0] and "cursor=1" in api.calls[1] and "cursor=2" in api.calls[2]
    assert all("limit=100" in c for c in api.calls)


def test_empty_instance_is_one_page():
    payload, pages = n8n_api.fetch_executions("http://x", KEY, get=FakeApi([], page_size=100))
    assert (payload["data"], pages) == ([], 1)


def test_cursor_that_does_not_move_stops():
    def stuck(url, api_key):
        return {"data": [_execution(len(url))], "nextCursor": "same"}

    with pytest.raises(InputError, match="did not move"):
        n8n_api.fetch_executions("http://x", KEY, get=stuck)


def test_overlapping_pages_stop():
    def repeat(url, api_key):
        return {"data": [_execution(1)], "nextCursor": None if "cursor=b" in url else ("a" if "cursor" not in url else "b")}

    with pytest.raises(InputError, match="came twice"):
        n8n_api.fetch_executions("http://x", KEY, get=repeat)


def test_settings_from_env_file_and_missing_key(tmp_path, monkeypatch):
    monkeypatch.delenv(n8n_api.ENV_URL, raising=False)
    monkeypatch.delenv(n8n_api.ENV_KEY, raising=False)
    env = tmp_path / "local.env"
    env.write_text(f"# comment\nN8N_URL=http://127.0.0.1:5678/\nN8N_API_KEY=\"{KEY}\"\n", encoding="utf-8")
    assert n8n_api.settings(env) == ("http://127.0.0.1:5678", KEY)
    env.write_text("N8N_URL=http://127.0.0.1:5678\n", encoding="utf-8")
    with pytest.raises(InputError, match="N8N_API_KEY not set"):
        n8n_api.settings(env)


def test_unreachable_instance_exits_2_without_showing_the_key(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(n8n_api.ENV_URL, "http://127.0.0.1:9")  # nothing listens on port 9
    monkeypatch.setenv(n8n_api.ENV_KEY, KEY)
    code = cli.main(["--n8n-api", "--n8n-only", "--config", CONFIG, "--out", str(tmp_path / "out")])
    out = capsys.readouterr()
    assert code == 2
    assert "not reachable" in out.err
    assert KEY not in out.out + out.err


def test_n8n_only_from_api_runs_only_run_checks(tmp_path, monkeypatch, capsys):
    executions = [_execution(n, status="error", minute=n) for n in range(5, 0, -1)]
    monkeypatch.setattr(n8n_api, "_http_get", FakeApi(executions, page_size=2))
    monkeypatch.setenv(n8n_api.ENV_URL, "http://127.0.0.1:5678")
    monkeypatch.setenv(n8n_api.ENV_KEY, KEY)
    code = cli.main([
        "--n8n-api", "--n8n-only", "--config", CONFIG, "--out", str(tmp_path / "out"),
        "--since", "2026-12-16T10:00:00Z", "--as-of", "2026-12-16T10:06:00Z",
    ])
    out = capsys.readouterr().out
    assert code == 1
    assert "Read 5 executions in 3 page(s)" in out
    assert "Marketplace stock sync (n8n): 5 failed runs in a row" in out
    assert "(make)" not in out  # Make flows in the config are not checked in --n8n-only
    assert "Not run: partner_commissions, --n8n-only" in out
    assert KEY not in out


def test_n8n_only_from_file_needs_no_other_files(tmp_path):
    folder = tmp_path / "n8n"
    folder.mkdir()
    payload = {"data": [_execution(n, minute=n) for n in range(3, 0, -1)], "nextCursor": None}
    (folder / "n8n_executions.json").write_text(json.dumps(payload), encoding="utf-8")
    code = cli.main([
        "--n8n-only", "--data", str(folder), "--config", CONFIG, "--out", str(tmp_path / "out"),
        "--since", "2026-12-16T10:00:00Z", "--as-of", "2026-12-16T10:04:00Z",
    ])
    assert code == 0


def test_since_moves_the_window_start_and_is_not_a_full_day():
    tz = timezone.utc
    day = datetime(2026, 12, 16).date()
    since = datetime(2026, 12, 16, 10, 0, tzinfo=tz)
    window = engine.window_for(day, tz, since=since)
    assert window.start == since and window.full_day is False
    with pytest.raises(InputError, match="--since"):
        engine.window_for(day, tz, since=datetime(2026, 12, 17, 1, 0, tzinfo=tz))


def test_live_read_without_as_of_checks_up_to_now(tmp_path, monkeypatch, capsys):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    if (now - timedelta(minutes=6)).date() != now.date():
        pytest.skip("too close to midnight UTC for a same-day window")
    executions = []
    for n, minutes_ago in enumerate(range(5, 0, -1)):
        start = (now - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        executions.append({**_execution(n), "startedAt": start, "stoppedAt": start})
    monkeypatch.setattr(n8n_api, "_http_get", FakeApi(executions[::-1], page_size=100))
    monkeypatch.setenv(n8n_api.ENV_URL, "http://127.0.0.1:5678")
    monkeypatch.setenv(n8n_api.ENV_KEY, KEY)
    config = tmp_path / "minutely.toml"
    text = (ROOT / "config.toml").read_text(encoding="utf-8").split("[[flows]]")[0]
    config.write_text(text + '[[flows]]\nsource = "n8n"\nid = "Hc5wJ9tYb3EuF6gZ"\nname = "Minutely"\ninterval_minutes = 1\n',
                      encoding="utf-8")
    since = (now - timedelta(minutes=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    code = cli.main(["--n8n-api", "--n8n-only", "--config", str(config), "--out", str(tmp_path / "out"), "--since", since])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "All clear" in out
