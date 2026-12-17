# growth-ops-watch: specification

Status: written before any code, then revised after an adversarial review of the first version (section 9 lists what changed and why). The tests in `tests/` are the acceptance criteria in section 8.

## 1. Problem

A growth team runs its daily work on automations it did not write line by line: n8n workflows, Make scenarios, and an internal app that calculates what each partner is owed. Money and data move through these flows every hour.

When one of them breaks, it usually breaks quietly:

- a workflow fails a few times in a row and nobody opens the n8n executions tab;
- a scheduled scenario simply stops running, which produces no error at all;
- a run that normally takes 40 seconds takes 30 minutes because an API is throttling it;
- a partner is paid twice, or not paid, or paid a different amount from what the app calculated.

Today these are found by a person, usually the partner who did not get paid. The goal is to find them first, with evidence, before anyone has to ask.

## 2. Users

- **Primary:** the engineer who owns the growth team's internal tools and automations. Reads the report every morning (or gets paged on a critical alert) and needs to know what broke, how sure the tool is, and where to look.
- **Secondary:** the growth or finance person who signs off partner payouts. Needs the payout section in plain words: who, how much, which side is missing.
- **Machine user:** a scheduler (cron, n8n itself) that runs the tool and acts on its exit code.

## 3. Inputs

All inputs are files in one folder, so the tool can run against a copy of production data before it is ever pointed at the real systems.

| File | Source | Format |
|---|---|---|
| `n8n_executions.json` | n8n public API, `GET /api/v1/executions` | The response as returned: `{"data": [...], "nextCursor": ...}`, each item with `id`, `workflowId`, `status`, `startedAt`, `stoppedAt`, `retryOf`, `retrySuccessId`. All pages must be fetched first: a non-null `nextCursor` stops the run. |
| `make_scenario_logs.json` | Make API, `GET /api/v2/scenarios/{scenarioId}/logs` | One response per scenario, keyed by the numeric `scenarioId`: `{"4281157": {"scenarioLogs": [...], "pg": {...}}}`. Each log has `status` (1 success, 2 warning, 3 error; absent while running or parked), `timestamp`, `duration` in ms, `operations`. Rows without a status or a RUNNING/WAITING display status (for example `type: modify`, a scenario edit) are not executions and are skipped. |
| `payouts_calculated.csv` | Internal app | `payout_id, partner_id, amount, currency, period_end` |
| `processor_statement.csv` | Payment processor statement | `transaction_id, payout_id, partner_id, amount, currency, paid_at, status` |

Timestamps are ISO 8601 with a timezone. Money is read as exact decimals, never floats; NaN, infinite and negative amounts are rejected.

Three things to know about the real systems, or the checks will give false alarms:

- n8n only lists successful executions if it saves them (`EXECUTIONS_DATA_SAVE_ON_SUCCESS` must not be `none`). Otherwise every flow looks silent to `missing_runs`.
- Make leaves "check runs" (a polling trigger that found nothing) out of the logs unless `showCheckRuns=true` is passed. Without it, a quiet polling scenario looks silent.
- The Make log `timestamp` is read as the start of the execution. If it turns out to be the end, durations are unchanged and start times shift by at most one run length.

Which flows exist, and how often each is supposed to run, comes from `config.toml`, not from the data. A flow that is missing from the data entirely is exactly the case the tool must catch.

## 4. Checks

Every check has a stable name, a severity rule and thresholds in `config.toml`.

| Check | What it finds | Default threshold | Severity |
|---|---|---|---|
| `consecutive_failures` | A flow failed N runs in a row | N = 3 | Critical if the streak is still going at the end of the window; warning if the flow recovered |
| `missing_runs` | A scheduled flow was silent for longer than its interval allows; an event-driven flow had fewer runs in a full day than `min_runs_per_day` | gap > interval x 1.5 | Critical if the flow is still silent at the end of the window; warning if it came back, and for event-driven flows |
| `slow_run` | A run took much longer than that flow usually does | > 3 x median duration, with at least 5 finished runs to compute the median | Warning |
| `duplicate_payout` | The same payout was paid more than once by the processor | any | Critical |
| `payout_unmatched` | Calculated and not paid, paid and not calculated, paid a different amount, or paid to a different partner | amount (or difference) above 50.00 | Critical above 1,000.00, warning below; a different partner is always critical |
| `daily_total_mismatch` | The day's totals disagree, per currency, and the per-payout alerts do not explain the gap | more than 50.00 not explained | Critical when more than 50.00 is unexplained; warning when the alerts above explain the gap; silent when only small noise is left |

Notes on the rules:

- n8n `error`, `crashed` and `unknown` are failures. `new`, `waiting`, `running` and `canceled` are neither a failure nor a success: they do not break or extend a failure streak, but they count as "the flow ran" for `missing_runs`. A failure that a retry completed (`retrySuccessId` set) closes a streak like a success.
- Make status 3 is a failure; 1 and 2 are successes.
- Only processor rows with `status = paid` count as paid. `failed`, `reversed` and `pending` are ignored for totals; any other status stops the run.
- The day's batch is the calculated payouts whose `period_end` is the day before (`period_end_days_before`). Statement rows count when they were paid inside the day (plus `late_payment_grace_hours`) and belong to the batch or to no calculated payout at all.
- The payout checks do not run before `checks_after` (12:00): the batch is paid around 09:00, and an hourly run at 08:00 must not report every payout as unpaid. The report says which checks did not run.
- `missing_runs` only applies to flows with a schedule. Event-driven flows (for example, onboarding emails) have no schedule and are never "silent".
- Small differences below the thresholds are left out on purpose. They show up in the daily total only if the part no alert explains adds up to more than 50.00, for example a new fee taken off every payment.
- The `daily_total_mismatch` alert splits the difference into the part already explained by `duplicate_payout` and `payout_unmatched`, and the part left over. A person approving payouts needs to know whether the alerts above account for the whole gap.

## 5. Output

- `alerts/YYYY-MM-DD.md` and `alerts/YYYY-MM-DD.html`, one section per alert, critical first.
- Each alert has: check name, severity, the flow or payout it is about, a one-line summary, the evidence (the actual source rows, with file and line number or execution id), and a suggested action.
- A day with no alerts still writes a report saying so, so the absence of a file is never mistaken for "all good".
- The report lists the checks that ran and the ones that did not (disabled, or payout batch not due yet), so "no alerts" is never read as more than it is.
- Exit code: `0` no critical alerts (warnings allowed), `1` at least one critical alert, `2` the watcher itself is broken: inputs or config could not be read, or any unexpected error. A crash never returns `1`.
- Without `--date`, the day checked is the one with the most runs (an export of the last 24 hours spills into two days). `utc_offset` in the config sets where the day starts.

## 6. Out of scope (for this version)

- Calling the n8n, Make or processor APIs directly. The loaders read exports; swapping them for API clients is the next step, not this one.
- Sending alerts to Slack or email.
- Multi-currency conversion. Totals are compared per currency; a payout with a different currency on each side is reported as a mismatch.
- Fixing anything. The tool reports and suggests; a person decides.
- Historical baselines across days. The median for `slow_run` is computed within the window.

## 7. Sample data

`scripts/generate_data.py` builds a realistic day of data with a fixed random seed, so every run produces the same files. It writes two days:

- `data/` : a day with failures planted on purpose, documented in `data/PLANTED_FAILURES.md`. It also plants noise that must NOT alert (differences below thresholds, `waiting` runs, a failure completed by a retry, a scenario edit in the Make log).
- `data/clean_day/` : a normal day with the same noise and no planted failures.

The generator takes a seed; the tests also run 60 clean days and 20 planted days built with other seeds.

## 8. Acceptance criteria

1. Every planted failure in `data/` is reported by the check that should catch it, with the expected severity.
2. Nothing else is reported for that day (no false alarms from the planted noise).
3. The clean day produces zero alerts and exit code `0`.
4. The planted day produces exit code `1`.
5. Missing or unreadable input produces exit code `2` and a clear message.
6. Each check has a unit test on a small hand-written input, including the boundary of its threshold.
7. Changing a threshold in `config.toml` changes the result (tested for at least one check).
8. The report files are written, and each alert in them shows its evidence rows.
9. Clean days built with 60 other seeds produce zero alerts; planted days built with 20 other seeds produce exactly the planted alerts.
10. Any unexpected error exits `2`, never `1`.

## 9. Changes after review

An adversarial review of the first version found these problems. Each is reproduced by a test in `tests/test_review_findings.py` (committed first as a failing test) or in `tests/test_inputs.py`.

| Finding | Change |
|---|---|
| The noise documented as harmless (0.40 short, 12.50 unpaid) raised a critical daily total alert on a clean day | Critical only when more than `max_unexplained` is not explained by other alerts; the clean day now carries the same noise |
| A bad config value or a NaN amount crashed with exit `1`, the code for "critical alert" | Config validated on load, NaN/infinite/negative amounts rejected, any exception exits `2` |
| The Make input was an invented CSV keyed by scenario name | The real `scenarioLogs` API response, keyed by numeric `scenarioId`, with `duration` |
| An n8n page with a `nextCursor` was read as the whole day | Stops with exit `2` |
| Real n8n statuses `new` and `unknown` stopped the watcher; retried failures still counted | All statuses accepted; `retrySuccessId` closes a streak |
| Payouts were not filtered by day; running hourly before the batch reported every payout unpaid | Batch by `period_end`, statement by `paid_at`, payout checks wait for `checks_after` |
| One run after midnight moved the checked day | Day with the most runs |
| The right amount paid to the wrong partner was not caught | Critical alert |
| Different currencies were summed into one total | Totals per currency |
