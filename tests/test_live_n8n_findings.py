"""False alerts found by the first run against a real n8n instance (2026-12-17), reproduced
before fixing.

Each test was first committed as a strict xfail (it failed on the code as it was), then
the marker was removed in the commit that fixed it. The comment above each test is what
the live run printed.
"""

from datetime import datetime, timedelta, timezone

import pytest

from growth_ops_watch import checks
from growth_ops_watch.models import Flow, Run

START = datetime(2026, 12, 17, 10, 57, 41, tzinfo=timezone.utc)
MINUTELY = Flow("n8n", "w1", "Partner signups to CRM", 1)


def _runs(durations):
    runs = []
    for i, seconds in enumerate(durations):
        start = START + timedelta(minutes=i)
        runs.append(Run("n8n", "w1", str(i), "success", False, start, start + timedelta(seconds=seconds), f"run {i}"))
    return runs


# "Run at 11:00 UTC took 0 s, 5x the usual 0 s (median of 13 runs)." A workflow that takes
# a tenth of a second took half a second when four workflows fired in the same second.
@pytest.mark.xfail(strict=True, reason="live run finding L1, not fixed yet")
def test_sub_second_jitter_is_not_a_slow_run():
    durations = [0.1] * 12 + [0.5]
    assert checks.slow_run(_runs(durations), [MINUTELY], factor=3.0, min_runs=5, min_seconds=10.0) == []


# The same rule still catches a real slowdown on a fast flow.
@pytest.mark.xfail(strict=True, reason="live run finding L1, not fixed yet")
def test_fast_flow_that_takes_30_seconds_is_still_slow():
    durations = [2.0] * 12 + [30.0]
    alerts = checks.slow_run(_runs(durations), [MINUTELY], factor=3.0, min_runs=5, min_seconds=10.0)
    assert len(alerts) == 1 and "took 30 s" in alerts[0].summary


# "Silent for 0.0 h between 10:56 UTC and 10:57 UTC". A gap under an hour printed in hours
# says nothing; it has to be in minutes.
@pytest.mark.xfail(strict=True, reason="live run finding L2, not fixed yet")
def test_short_gap_is_shown_in_minutes():
    runs = _runs([0.1] * 3)
    gap_after = runs[1].started_at + timedelta(minutes=5)
    late = Run("n8n", "w1", "late", "success", False, gap_after, gap_after + timedelta(seconds=1), "late run")
    window = checks.Window(start=START, end=gap_after + timedelta(seconds=30), full_day=False)
    alerts = checks.missing_runs(runs[:2] + [late], [MINUTELY], window, gap_factor=1.5)
    assert len(alerts) == 1
    assert "Silent for 5 min between" in alerts[0].summary
